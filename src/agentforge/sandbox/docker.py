import asyncio
import contextlib
import hashlib
import os
import re
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

from agentforge.process.channel import AgentChannel, ContainerChannel
from agentforge.process.protocol import MAX_LINE
from agentforge.process.supervisor import MAX_WORK
from agentforge.sandbox.base import CheckOutput, Sandbox, SandboxError
from agentforge.sandbox.proxy import PORT

AGENT_IMAGE = "agentforge-agent"
PROXY_IMAGE = "agentforge-proxy"
PYTHON = "/opt/agentforge/bin/python"
OLDEST = (26, 0, 0)  # CVE-2024-29018: older engines resolve foreign names in internal networks
RUN = "agentforge.run"
OWNER = "agentforge.owner"
CHUNK = 64 * 1024
COMMAND_SECONDS = 60
DAY = 24 * 3600
GONE = re.compile(r"already in progress|No such container")

LOCKED = (
    *("--cap-drop", "ALL"),
    *("--security-opt", "no-new-privileges"),
    "--read-only",
)
AGENT_LIMITS = (
    *("--user", "10001:10001"),
    *("--tmpfs", "/tmp:size=512m,mode=1777"),  # nosec B108
    *("--tmpfs", "/home/agent:size=512m,uid=10001,gid=10001,mode=0700,exec"),
    *("--cpus", "2"),
    *("--memory", "2g", "--memory-swap", "2g"),
    *("--pids-limit", "512"),
    *("--mount", "type=volume,dst=/work"),
    *("--workdir", "/work"),
)
PROXY_LIMITS = ("--cpus", "1", "--memory", "128m", "--pids-limit", "64")


class DockerSandbox(Sandbox):
    """Adapter from the Sandbox interface to the `docker` command line."""

    def __init__(
        self,
        run_id: str,
        allow: Sequence[str] = (),
        image: str = AGENT_IMAGE,
        work_limit: int = MAX_WORK,
    ) -> None:
        self._run_id = run_id
        self._allow = tuple(allow)
        self._image = image
        self._work_limit = work_limit
        self._labels = (
            *("--label", f"{RUN}={run_id}"),
            *("--label", f"{OWNER}={os.getpid()}:{int(time.time())}"),
        )
        self._proxy: str | None = None
        self._proxy_start = asyncio.Lock()
        self._networks: dict[str, str] = {}
        self._processes: dict[str, asyncio.subprocess.Process] = {}

    async def open(self) -> None:
        version = await self._docker("version", "--format", "{{.Server.Version}}")
        numbers = tuple(map(int, re.findall(r"\d+", version)[:3]))

        if numbers < OLDEST:
            oldest = ".".join(map(str, OLDEST))
            raise SandboxError(f"Docker Engine {version} is too old, at least {oldest} is needed")

        await self._remove_leftovers()

        # A missing image is found here and not in the first attempt.
        await self.remove(await self.create("test", network=bool(self._allow)))

    async def create(self, name: str, *, network: bool, command: str | None = None) -> str:
        net = await self._own_network(name) if network and self._allow else None
        proxy = f"http://{self._proxy}:{PORT}"
        exits = [
            part
            for variable in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
            for part in ("--env", f"{variable}={proxy}")
        ]
        runtime = [self._image, "-I", "-m", "agentforge.agent", "/work"]
        entrypoint = (
            ["--interactive", "--entrypoint", PYTHON, *runtime]
            if command is None
            else ["--entrypoint", "sh", self._image, "-c", command]
        )

        try:
            c = await self._docker(
                *("create", "--pull", "never", "--name", self._unique(name)),
                *(*self._labels, *LOCKED, *AGENT_LIMITS),
                *("--network", net or "none"),
                *(exits if net else ()),
                *entrypoint,
            )
        except SandboxError as error:
            if net:
                await self._drop_network(net)

            raise SandboxError(f"{error} (`agentforge build-image` makes the images)") from error

        if net:
            self._networks[c] = net

        return c

    async def copy_in(self, c: str, view: bytes) -> None:
        await self._docker("cp", "-", f"{c}:/work", stdin=view)

    async def attach(self, c: str) -> AgentChannel:
        process = await asyncio.create_subprocess_exec(
            *("docker", "start", "--attach", "--interactive", c),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=MAX_LINE,
        )
        assert process.stdin is not None and process.stdout is not None
        self._processes[c] = process
        return ContainerChannel(process.stdout, process.stdin.write, process.stdin.close)

    async def run(self, c: str, seconds: float, max_output: int) -> CheckOutput:
        process = await asyncio.create_subprocess_exec(
            *("docker", "start", "--attach", c),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert process.stdout is not None
        self._processes[c] = process
        output = bytearray()

        try:
            async with asyncio.timeout(seconds):
                while chunk := await process.stdout.read(CHUNK):
                    output += chunk[: max_output - len(output)]

                return CheckOutput(await process.wait(), bytes(output))
        except TimeoutError:
            await self._stop(c)
            return CheckOutput(None, bytes(output))

    async def _stop(self, c: str) -> None:
        try:
            await self._docker("kill", c)
        except SandboxError as error:
            # It can end by itself just before.
            if "is not running" not in str(error):
                raise

    async def copy_out(self, c: str) -> bytes:
        stream = bytearray()

        async for chunk in self._read_work(c):
            stream += chunk

            if len(stream) > self._work_limit:
                raise SandboxError("/work is over its size limit")

        return bytes(stream)

    async def work_size(self, c: str) -> int:
        size = 0

        async for chunk in self._read_work(c):
            size += len(chunk)

            if size > self._work_limit:
                break

        return size

    async def pause(self, c: str) -> None:
        await self._docker("pause", c)

    async def unpause(self, c: str) -> None:
        await self._docker("unpause", c)

    async def remove(self, c: str) -> None:
        try:
            await self._remove_containers([c])
        finally:
            if process := self._processes.pop(c, None):
                with contextlib.suppress(ProcessLookupError):
                    process.kill()

                await process.wait()

            if net := self._networks.pop(c, None):
                await self._drop_network(net)

    async def close(self) -> None:
        """Also removes what a cancelled create() may have left."""
        label = f"label={RUN}={self._run_id}"
        await self._remove_containers(await self._ids("ps", "--all", "--filter", label))

        for net in await self._ids("network", "ls", "--filter", label):
            await self._docker("network", "rm", net)

        self._proxy = None

    async def _own_network(self, name: str) -> str:
        """An internal network that only this container and the proxy join."""
        proxy = await self._running_proxy()
        net = await self._docker(
            *("network", "create", "--internal", *self._labels),
            # Without an address of its own the host cannot be reached through the bridge.
            *("--opt", "com.docker.network.bridge.inhibit_ipv4=true"),
            self._unique(name),
        )

        try:
            await self._docker("network", "connect", net, proxy)
        except SandboxError:
            await self._docker("network", "rm", net)
            raise

        return net

    async def _drop_network(self, net: str) -> None:
        with contextlib.suppress(SandboxError):
            await self._docker("network", "disconnect", "--force", net, str(self._proxy))

        await self._docker("network", "rm", net)

    async def _running_proxy(self) -> str:
        async with self._proxy_start:
            if self._proxy is None:
                name = self._unique(f"{self._run_id}-proxy")
                await self._docker(
                    *("create", "--pull", "never", "--name", name),
                    *(*self._labels, *LOCKED, *PROXY_LIMITS, PROXY_IMAGE, *self._allow),
                )
                await self._start_proxy(name)
                self._proxy = name

            return self._proxy

    async def _start_proxy(self, name: str) -> None:
        """Returns when the proxy listens; a container that asks earlier would be refused."""
        process = await asyncio.create_subprocess_exec(
            *("docker", "start", "--attach", name),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        assert process.stdout is not None

        try:
            async with asyncio.timeout(COMMAND_SECONDS):
                line = await process.stdout.readline()
        except TimeoutError as error:
            raise SandboxError("the package proxy did not start") from error
        finally:
            # Ends only the command line client, the container goes on.
            with contextlib.suppress(ProcessLookupError):
                process.kill()

            await process.wait()

        if line.strip() != b"ready":
            raise SandboxError("the package proxy did not start")

    async def _remove_leftovers(self) -> None:
        """Containers and networks of runs whose process is gone."""
        line = f'{{{{.ID}}}} {{{{.Label "{OWNER}"}}}}'
        found = await self._docker("ps", "--all", "--filter", f"label={RUN}", "--format", line)
        await self._remove_containers(_dead(found))
        found = await self._docker("network", "ls", "--filter", f"label={RUN}", "--format", line)

        for net in _dead(found):
            await self._docker("network", "rm", net)

    async def _remove_containers(self, ids: list[str]) -> None:
        if not ids:
            return

        try:
            await self._docker("rm", "--force", "--volumes", *ids)
        except SandboxError as error:
            # Two removals can meet, e.g. of a cancelled attempt and of close().
            if not all(GONE.search(line) for line in str(error).splitlines()):
                raise

    async def _ids(self, *command: str) -> list[str]:
        return (await self._docker(*command, "--quiet")).split()

    async def _read_work(self, c: str) -> AsyncIterator[bytes]:
        process = await asyncio.create_subprocess_exec(
            *("docker", "cp", f"{c}:/work", "-"),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        assert process.stdout is not None

        try:
            while chunk := await process.stdout.read(CHUNK):
                yield chunk

            if await process.wait():
                raise SandboxError("/work could not be copied out")
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def _docker(self, *arguments: str, stdin: bytes | None = None) -> str:
        try:
            process = await asyncio.create_subprocess_exec(
                "docker",
                *arguments,
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as error:
            raise SandboxError("the command `docker` was not found") from error

        try:
            async with asyncio.timeout(COMMAND_SECONDS):
                out, err = await process.communicate(stdin)
        except TimeoutError as error:
            raise SandboxError(f"docker {arguments[0]} did not answer") from error
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

        if process.returncode:
            raise SandboxError(f"docker {arguments[0]}: {err.decode(errors='replace').strip()}")

        return out.decode().strip()

    @staticmethod
    def _unique(name: str) -> str:
        return f"agentforge-{name}-{os.urandom(3).hex()}"


def project_image(folder: Path) -> str:
    """Name of the image a user built from `.agentforge/image/` of this folder."""
    return f"agentforge-project-{hashlib.sha256(str(folder.resolve()).encode()).hexdigest()[:12]}"


def _dead(listing: str) -> list[str]:
    """Ids from lines of "<id> <pid>:<start time>" whose process does not run any more."""
    ids = []

    for line in listing.splitlines():
        id, _, owner = line.partition(" ")
        pid, _, started = owner.partition(":")

        if pid.isdigit() and started.isdigit() and not _is_alive(int(pid), int(started)):
            ids.append(id)

    return ids


def _is_alive(pid: int, started: int) -> bool:
    if os.name != "posix":
        # There is no harmless way to ask for a process here, so only old ones count as dead.
        return time.time() - started < DAY

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

    return True

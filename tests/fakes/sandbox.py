import asyncio
import contextlib
import io
import os
import shutil
import signal
import sys
import tarfile
import tempfile
from pathlib import Path

from agentforge.agent import serve
from agentforge.process.channel import AgentChannel, ContainerChannel, InProcessChannel
from agentforge.process.protocol import MAX_LINE
from agentforge.sandbox.base import CheckOutput, Sandbox


class FakeSandbox(Sandbox):
    """A temporary folder instead of a container. The agent is a task or a local process."""

    def __init__(self, *, processes: bool = False) -> None:
        self.processes = processes
        self.created: list[tuple[str, bool]] = []
        self.paused: list[str] = []
        self.live: set[str] = set()
        self.most_live = 0
        self._commands: dict[str, str | None] = {}
        self._work: dict[str, Path] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._pids: dict[str, asyncio.subprocess.Process] = {}

    async def open(self) -> None:
        pass

    async def create(self, name: str, *, network: bool, command: str | None = None) -> str:
        c = f"{name}-{len(self.created)}"
        self.created.append((c, network))
        self.live.add(c)
        self.most_live = max(self.most_live, len(self.live))
        self._commands[c] = command
        self._work[c] = Path(tempfile.mkdtemp(prefix="agentforge-"))
        return c

    async def copy_in(self, c: str, view: bytes) -> None:
        with tarfile.open(fileobj=io.BytesIO(view)) as tar:
            tar.extractall(self._work[c], filter="data")

    async def attach(self, c: str) -> AgentChannel:
        if self.processes:
            return await self._start_process(c)

        core, agent = InProcessChannel.pair()
        self._tasks[c] = asyncio.create_task(serve(agent, self._work[c]))
        return core

    async def run(self, c: str, seconds: float, max_output: int) -> CheckOutput:
        command = self._commands[c]
        assert command is not None
        process = await asyncio.create_subprocess_shell(
            command,
            cwd=self._work[c],
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )

        try:
            async with asyncio.timeout(seconds):
                output, _ = await process.communicate()
        except TimeoutError:
            os.killpg(process.pid, signal.SIGKILL)
            return CheckOutput(None, b"")

        return CheckOutput(process.returncode, output[:max_output])

    async def copy_out(self, c: str) -> bytes:
        buffer = io.BytesIO()

        with tarfile.open(fileobj=buffer, mode="w") as tar:
            tar.add(self._work[c], arcname="work")

        return buffer.getvalue()

    async def work_size(self, c: str) -> int:
        return sum(p.stat().st_size for p in self._work[c].rglob("*") if p.is_file())

    async def pause(self, c: str) -> None:
        self.paused.append(c)

    async def unpause(self, c: str) -> None:
        self.paused.remove(c)

    async def remove(self, c: str) -> None:
        if task := self._tasks.pop(c, None):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        if process := self._pids.pop(c, None):
            with contextlib.suppress(ProcessLookupError):
                process.kill()

            await process.wait()

        shutil.rmtree(self._work.pop(c), ignore_errors=True)
        self.live.discard(c)

    async def close(self) -> None:
        assert not self.live

    async def _start_process(self, c: str) -> AgentChannel:
        process = await asyncio.create_subprocess_exec(
            *(sys.executable, "-I", "-m", "agentforge.agent", str(self._work[c])),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=MAX_LINE,
            env={},
        )
        assert process.stdin is not None and process.stdout is not None
        self._pids[c] = process
        return ContainerChannel(process.stdout, process.stdin.write, process.stdin.close)

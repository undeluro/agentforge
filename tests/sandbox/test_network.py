import asyncio

import pytest

from agentforge.sandbox.docker import DockerSandbox
from tests.sandbox.test_docker import NO_NETWORK, sh

pytestmark = pytest.mark.sandbox

ASK = """
import os, socket, sys
host, port = os.environ["HTTPS_PROXY"].removeprefix("http://").split(":")
s = socket.create_connection((host, int(port)), 10)
s.sendall(f"CONNECT {sys.argv[1]} HTTP/1.1\\r\\n\\r\\n".encode())
print(s.recv(200).decode().splitlines()[0])
"""


REACH = """
import socket, sys
try: socket.create_connection((sys.argv[1], 8000), 2); print("reached")
except OSError: pass
"""


async def ask(docker: DockerSandbox, *targets: str) -> list[str]:
    commands = "; ".join(f"python3 -c '{ASK}' {t}" for t in targets)
    _, out = await sh(docker, commands, network=True)
    return out.splitlines()


async def test_container_cannot_reach_other_hosts(docker: DockerSandbox) -> None:
    direct = (
        "import socket\n"
        'for a in ("1.1.1.1", "140.82.121.4"):\n'
        "    try: socket.create_connection((a, 443), 3); print(a)\n"
        "    except OSError: pass\n"
    )
    status, out = await sh(docker, f"python3 -c '{direct}'", network=True)

    assert (status, out) == (0, "")
    assert "403" in (await ask(docker, "example.com:443"))[0]


async def test_proxy_refuses_ip_literal(docker: DockerSandbox) -> None:
    answers = await ask(docker, "1.1.1.1:443", "[2606:4700:4700::1111]:443", "pypi.org:80")
    assert len(answers) == 3 and all("403" in a for a in answers)


async def test_proxy_refuses_private_addresses(images: None, run_id: str) -> None:
    # Both names are on the list, but they lead to the user's own machine.
    docker = DockerSandbox(run_id, allow=["localhost", "host.docker.internal"])

    try:
        answers = await ask(docker, "localhost:443", "host.docker.internal:443")
    finally:
        await docker.close()

    assert "403" in answers[0]
    assert "200" not in answers[1]


async def serves(container: str) -> bool:
    """Asks from inside the container, so that a silent server cannot pass for a closed network."""
    process = await asyncio.create_subprocess_exec(
        *("docker", "exec", container, "python3", "-c", REACH, "127.0.0.1"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await process.communicate()
    return out == b"reached\n"


async def test_containers_cannot_reach_each_other(docker: DockerSandbox) -> None:
    server = await docker.create(
        "server", network=True, command="hostname -I; exec python3 -m http.server 8000"
    )
    running = asyncio.create_task(docker.run(server, 300, 1000))

    try:
        async with asyncio.timeout(50):
            while not await serves(server):  # noqa: ASYNC110 - Docker sends no signal
                await asyncio.sleep(0.5)

        address = (
            await docker._docker(
                "network",
                "inspect",
                docker._networks[server],
                "--format",
                "{{range .Containers}}{{.IPv4Address}} {{end}}",
            )
        ).split()
        tries = (f"python3 -c '{REACH}' {a.split('/')[0]}" for a in address)
        probe = "; ".join(tries)
        _, out = await sh(docker, probe, network=True)
    finally:
        await docker.remove(server)
        await asyncio.gather(running, return_exceptions=True)

    assert len(address) == 2
    assert "reached" not in out


async def test_host_is_not_reachable_through_the_bridge(docker: DockerSandbox) -> None:
    _, out = await sh(docker, "cat /proc/net/route | awk '$2 == \"00000000\"'", network=True)
    assert out == ""


async def test_no_allowed_host_means_no_network(images: None, run_id: str) -> None:
    docker = DockerSandbox(run_id, allow=[])

    assert await sh(docker, NO_NETWORK, network=True) == (0, "Network is unreachable\n")


async def test_pip_install_works(docker: DockerSandbox) -> None:
    command = "pip install -q iniconfig && python3 -c 'import iniconfig' && ls -A /work"
    status, out = await sh(docker, command, network=True)

    assert status == 0, out
    assert out.split() == ["notes"]

from pathlib import Path

import pytest

from agentforge.sandbox.base import SandboxError
from agentforge.sandbox.docker import DockerSandbox


def fake_docker(folder: Path, monkeypatch: pytest.MonkeyPatch, answer: str) -> DockerSandbox:
    """`start` hangs, `kill` fails with the given text."""
    script = folder / "docker"
    script.write_text(
        f'#!/bin/sh\n[ "$1" = start ] && exec /bin/sleep 5\necho "{answer}" >&2\nexit 1\n'
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return DockerSandbox("run", allow=[])


async def test_check_that_ended_at_the_limit_is_a_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = fake_docker(tmp_path, monkeypatch, "container c is not running")

    assert (await docker.run("c", 0.2, 100)).exit_code is None


async def test_other_kill_errors_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = fake_docker(tmp_path, monkeypatch, "permission denied")

    with pytest.raises(SandboxError, match="permission denied"):
        await docker.run("c", 0.2, 100)


def fake_proxy(folder: Path, monkeypatch: pytest.MonkeyPatch, start: str) -> DockerSandbox:
    """Like the real command, `start` waits for the container only with --attach."""
    script = folder / "docker"
    script.write_text(f'#!/bin/sh\n[ "$1 $2" = "start --attach" ] || exit 0\n{start}\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return DockerSandbox("run", allow=["pypi.org"])


async def test_proxy_is_used_only_when_it_listens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listens = tmp_path / "listens"
    start = f'/bin/sleep 0.3; : > "{listens}"; echo ready; exec /bin/sleep 5'
    await fake_proxy(tmp_path, monkeypatch, start)._running_proxy()

    assert listens.exists()


async def test_proxy_that_ends_at_once_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SandboxError, match="proxy"):
        await fake_proxy(tmp_path, monkeypatch, "exit 1")._running_proxy()

from pathlib import Path

import pytest

from agentforge import cli
from agentforge.agents.registry import default_registry
from agentforge.core.config import ReviewConfig, RunConfig
from agentforge.sandbox.base import SandboxError
from agentforge.sandbox.docker import DockerSandbox
from agentforge.tui.view import TuiView

ENV = {
    "AGENTFORGE_OPENROUTER_BASE_URL": "https://example.org/v1",
    "AGENTFORGE_KEY_PLANNER": "a",
    "AGENTFORGE_KEY_WORKER": "b",
    "AGENTFORGE_KEY_REVIEWER": "c",
}


def test_keys_come_from_the_environment() -> None:
    providers, keys = cli.connect(default_registry(), RunConfig(), ENV)

    assert list(providers) == ["openrouter"]
    assert keys.for_role("worker").get_secret_value() == "b"


def test_missing_variables_are_named() -> None:
    config = RunConfig(review=ReviewConfig(roles=("reviewer", "security_reviewer")))

    with pytest.raises(cli.SetupError, match="AGENTFORGE_KEY_SECURITY_REVIEWER"):
        cli.connect(default_registry(), config, ENV)


def test_problems_are_printed_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "agentforge.toml").write_text("[network]\nallowed = []\n")

    assert cli.main(["run", str(tmp_path / "missing")]) == 1
    assert cli.main(["run", str(tmp_path)]) == 1
    assert "agentforge.toml is not valid" in capsys.readouterr().err


async def test_cli_builds_only_docker_sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without Docker the run is refused. There is no other sandbox to fall back to."""
    opened: list[object] = []
    captured = {}

    async def no_docker(self: DockerSandbox) -> None:
        opened.append(self)
        raise SandboxError("Docker is not running")

    async def close(self: DockerSandbox) -> None:
        pass

    class App:
        def __init__(self, folder: Path, config: RunConfig, start: object, *_: object) -> None:
            captured["start"] = start

        def run(self) -> None:
            pass

    monkeypatch.setattr(DockerSandbox, "open", no_docker)
    monkeypatch.setattr(DockerSandbox, "close", close)
    monkeypatch.setattr(cli, "AgentForgeApp", App)
    monkeypatch.setattr(cli, "data_dir", lambda: tmp_path / "data")

    for name, value in ENV.items():
        monkeypatch.setenv(name, value)

    cli.run_app(tmp_path)

    with pytest.raises(SandboxError, match="not running"):
        await captured["start"]("task", 1.0, TuiView())  # type: ignore[operator]

    assert [type(s) for s in opened] == [DockerSandbox]

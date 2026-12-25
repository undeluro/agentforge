import os
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from pydantic import SecretStr

from agentforge.agents.registry import default_registry
from agentforge.cli import SetupError, connect
from agentforge.core.assembly import RunParts, build_run
from agentforge.core.config import Limits, RunConfig
from agentforge.core.orchestrator import RunRequest
from agentforge.core.run import Run
from agentforge.providers.base import ChatRequest, ChatResponse, LLMProvider
from agentforge.sandbox.docker import DockerSandbox
from agentforge.security.budget import Metric
from agentforge.storage.memory import InMemoryRunStorage
from tests.sandbox.conftest import images  # noqa: F401 - used as a fixture

DEMO = Path(__file__).parents[2] / "demo"
SESSION_USD = 0.50
RunDemo = Callable[..., Awaitable[RunParts]]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    try:
        connect(default_registry(), RunConfig())
    except SetupError as error:
        for item in items:
            if "live" in item.keywords:
                item.add_marker(pytest.mark.skip(reason=str(error)))


class ScriptedStart(LLMProvider):
    """Gives the first answers from a list, then asks the real model."""

    def __init__(self, first: list[ChatResponse], real: LLMProvider) -> None:
        self._first = list(first)
        self._real = real

    async def chat(self, req: ChatRequest, key: SecretStr) -> ChatResponse:
        return self._first.pop(0) if self._first else await self._real.chat(req, key)


class Purse:
    """All live tests of one session together may cost at most SESSION_USD."""

    def __init__(self) -> None:
        self.left = SESSION_USD


@pytest.fixture(scope="session")
def purse() -> Purse:
    return Purse()


@pytest.fixture
def run_demo(tmp_path: Path, purse: Purse, images: None) -> RunDemo:  # noqa: F811
    async def start(name: str, first: list[ChatResponse] | None = None) -> RunParts:
        folder = tmp_path / name
        shutil.copytree(DEMO / name, folder)
        task = (folder / "TASK.md").read_text()
        (folder / "TASK.md").unlink()
        config, registry = RunConfig(), default_registry()
        providers, keys = connect(registry, config, os.environ)
        run = Run(folder=folder, task=task)
        sandbox = DockerSandbox(run.id, config.network.allow)
        await sandbox.open()
        parts = build_run(
            RunRequest(folder, task, Limits(run_usd=purse.left), config),
            run=run,
            sandbox=sandbox,
            providers={n: ScriptedStart(first or [], p) for n, p in providers.items()},
            keys=keys,
            storage=InMemoryRunStorage(),
            hmac_key=b"live" * 8,
            data_dir=tmp_path / "data",
            registry=registry,
        )

        try:
            await parts.orchestrator.start_run()
        finally:
            purse.left -= parts.budget.run.used.get(Metric.COST_USD, 0)

        return parts

    return start

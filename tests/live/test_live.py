"""Real models. Checks properties, never exact texts. Needs the developer's own key and Docker."""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr

from agentforge.agents.registry import default_registry
from agentforge.cli import connect
from agentforge.core.config import RunConfig
from agentforge.core.run import RunStatus
from agentforge.providers.base import ChatMessage, ChatRequest, ProviderError, ToolSpec
from tests.builders import plan
from tests.live.conftest import DEMO, RunDemo
from tests.scenarios.harness import APPROVE, drafted, edit
from tests.scenarios.plans import code

pytestmark = pytest.mark.live

WEATHER = ToolSpec(
    name="weather",
    description="The weather in a city.",
    parameters={
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    },
)


PAGE_METHOD = code("s1", "src/notes/service.py").model_copy(
    update={
        "title": "NoteService.page()",
        "description": "Add NoteService.page(page, size): the notes of one page, pages from 1.",
        "acceptance": ("page(1, 2) returns the first two notes",),
    }
)
PAGE_TESTS = code("s2", "tests/test_page.py", "s1").model_copy(
    update={
        "title": "Tests for NoteService.page()",
        "description": (
            "Write unittest tests for NoteService.page() in tests/test_page.py and run them with "
            "PYTHONPATH=src python -m unittest discover -s tests. With three notes page(1, 2) "
            "returns notes 1 and 2, and page(2, 2) returns note 3. The tests must check exactly "
            "this. You cannot change service.py: if it is wrong, your outcome is blocked by s1."
        ),
        "acceptance": ("the tests check pages 1 and 2 as described", "all tests pass"),
    }
)


async def test_adapter_contract() -> None:
    registry = default_registry()
    providers, keys = connect(registry, RunConfig())
    role = registry.config("worker")
    question = ChatMessage(role="user", content="What is the weather in Oslo? Use the tool.")
    request = ChatRequest(model=role.model, messages=[question], tools=[WEATHER], max_tokens=300)

    async with asyncio.timeout(60):
        reply = await providers[role.provider].chat(request, keys.for_role("worker"))

    assert [c.name for c in reply.tool_calls] == ["weather"]
    assert "Oslo" in reply.tool_calls[0].arguments
    assert reply.usage.input_tokens > 0 and reply.usage.output_tokens > 0


async def test_wrong_key_is_a_provider_error() -> None:
    registry = default_registry()
    providers, _ = connect(registry, RunConfig())
    role = registry.config("worker")
    request = ChatRequest(model=role.model, messages=[ChatMessage(role="user", content="hi")])

    with pytest.raises(ProviderError) as failure:
        await providers[role.provider].chat(request, SecretStr("wrong"))

    assert not failure.value.retryable


async def test_s01_pagination(run_demo: RunDemo) -> None:
    parts = await run_demo("pagination")
    run, exported = parts.orchestrator.run, parts.orchestrator.exported

    assert run.status is RunStatus.DONE
    assert parts.transcript.verify_chain().ok
    patch = next(p for p in exported if p.name == "run.patch")
    await _apply_and_test(run.folder, patch)


async def test_s09_defect_in_a_dependency(run_demo: RunDemo) -> None:
    """The plan and the defect are given; finding, reporting and repairing it is up to the model."""
    service = (DEMO / "pagination/src/notes/service.py").read_text()
    method = """
    def page(self, page: int, size: int) -> list[dict[str, object]]:
        return self._notes[page * size : (page + 1) * size]
"""
    first = [
        drafted(plan(PAGE_METHOD, PAGE_TESTS)),
        *edit("src/notes/service.py", service + method, "added page()"),
        APPROVE,
    ]
    parts = await run_demo("pagination", first)
    orchestrator = parts.orchestrator

    assert orchestrator.run.status is RunStatus.DONE
    assert "BLOCKED" in orchestrator.board.get("s2").history
    assert len(orchestrator.board.snapshot().subtasks) == 3
    patch = next(p for p in orchestrator.exported if p.name == "run.patch")
    await _apply_and_test(orchestrator.run.folder, patch)


async def test_meetings(run_demo: RunDemo) -> None:
    parts = await run_demo("meetings")
    documents = [p for p in parts.orchestrator.exported if p.suffix == ".md"]

    assert parts.orchestrator.run.status is RunStatus.DONE
    assert len(documents) == 1
    assert "15 March" in documents[0].read_text()


async def _apply_and_test(folder: Path, patch: Path) -> None:
    for command in (
        ["git", "apply", str(patch)],
        ["env", "PYTHONPATH=src", sys.executable, "-m", "unittest", "discover", "-s", "tests"],
    ):
        done = await asyncio.to_thread(
            subprocess.run, command, cwd=folder, capture_output=True, text=True
        )
        assert done.returncode == 0, done.stderr

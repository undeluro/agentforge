import asyncio
from pathlib import Path

import pytest

from agentforge.core.config import Limits
from agentforge.core.events import Event, EventType, Observer
from agentforge.core.run import RunStatus
from agentforge.process.protocol import MessageType, ProtocolMessage
from agentforge.storage.base import TranscriptEntry
from agentforge.storage.memory import InMemoryRunStorage
from tests.builders import plan, spec
from tests.scenarios.harness import Harness, Script, call, document, drafted
from tests.scenarios.plans import ONE, code

PARALLEL = plan(code("s1", "a.txt"), code("s2", "b.txt"), spec("s3", "s1", "s2"))
HANG = call("shell", command="sleep 60")


async def until(condition: object) -> None:
    async with asyncio.timeout(20):
        while not condition():  # type: ignore[operator]  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def test_s12_user_cancel(tmp_path: Path) -> None:
    script = Script(planner=[drafted(PARALLEL)], worker__s1=[HANG], worker__s2=[HANG])
    h = Harness(tmp_path, script)
    task = asyncio.create_task(h.finish())
    await until(lambda: script.seen["worker/s1"] and script.seen["worker/s2"])
    h.parts.orchestrator.cancel()

    assert (await task).status is RunStatus.CANCELLED
    assert {h.state(s) for s in ("s1", "s2", "s3")} == {"CANCELLED"}
    assert h.out() == {}


async def test_s12_cancel_kills_check_containers(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(ONE)],
        worker__s1=document("a.md", "text"),
        reviewer__s1=[call("run_check", command="sleep 60")],
    )
    h = Harness(tmp_path, script)
    task = asyncio.create_task(h.finish())
    await until(lambda: any("check" in c for c in h.sandbox.live))
    h.parts.orchestrator.cancel()

    assert (await task).status is RunStatus.CANCELLED


async def test_s12_cancel_while_planning(tmp_path: Path) -> None:
    h = Harness(tmp_path, Script())
    task = asyncio.create_task(h.finish())
    await asyncio.sleep(0)
    h.parts.orchestrator.cancel()

    assert (await task).status is RunStatus.CANCELLED


async def test_s12_budget_in_parallel(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(PARALLEL)], worker__s1=[HANG], worker__s2=[call("list_files")] * 50
    )
    h = Harness(tmp_path, script, limits=Limits(run_model_calls=6, cancel_grace=0.1))

    assert (await h.finish()).status is RunStatus.BUDGET_EXCEEDED
    assert {h.state(s) for s in ("s1", "s2", "s3")} == {"BUDGET_EXCEEDED"}


async def test_run_time_limit(tmp_path: Path) -> None:
    script = Script(planner=[drafted(PARALLEL)], worker__s1=[HANG], worker__s2=[HANG])
    h = Harness(tmp_path, script, limits=Limits(run_seconds=1, cancel_grace=0.1))

    assert (await h.finish()).status is RunStatus.BUDGET_EXCEEDED


async def test_malformed_line_fails_subtask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text") * 2)
    h = Harness(tmp_path, script)
    real = ProtocolMessage.to_line
    broken: list[bool] = []

    def once_broken(m: ProtocolMessage) -> bytes:
        if m.type is MessageType.TOOL_CALL and not broken:
            broken.append(True)
            return b"not json\n"

        return real(m)

    monkeypatch.setattr(ProtocolMessage, "to_line", once_broken)

    assert (await h.finish()).status is RunStatus.DONE
    assert "RETRY" in h.history("s1")


class FailingStorage(InMemoryRunStorage):
    def append_entry(self, run: str, e: TranscriptEntry) -> None:
        if e.index >= 8:
            raise OSError("disk full")

        super().append_entry(run, e)


async def test_failed_critical_observer_stops_run(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script, storage=FailingStorage())

    assert (await h.finish()).status is RunStatus.CANCELLED
    assert h.state("s1") == "CANCELLED"
    assert h.out() == {}


class BrokenView(Observer):
    critical = False

    def on_event(self, e: Event) -> None:
        raise RuntimeError("the screen is gone")


async def test_failing_tui_does_not_stop_run(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script, view=BrokenView())

    assert (await h.finish()).status is RunStatus.DONE


@pytest.mark.parametrize("where", ["_handle", "_run_reviews"])
async def test_orchestrator_error_stops_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script)
    orchestrator = h.parts.orchestrator
    real = orchestrator._handle

    def broken_handle(e: Event) -> None:
        if e.type is EventType.SUBTASK_IN_REVIEW:
            raise RuntimeError("bug")

        real(e)

    async def broken_reviews(_: object) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr(
        orchestrator, where, broken_handle if where == "_handle" else broken_reviews
    )

    assert (await h.finish()).status is RunStatus.CANCELLED
    assert h.state("s1") == "CANCELLED"
    assert h.out() == {}

from pathlib import Path

import pytest

from agentforge.core.config import Limits
from agentforge.core.run import RunStatus
from agentforge.core.subtask_state import EscalationReason, HumanDecision
from agentforge.providers.base import ProviderError
from agentforge.security.errors import IllegalTransition
from tests.builders import plan, spec
from tests.fakes.provider import says
from tests.scenarios.harness import Harness, Script, call, document, drafted, reject
from tests.scenarios.plans import ONE

DOWN = ProviderError("no such model", retryable=False)
CHAIN = plan(spec("s1"), spec("s2", "s1"))


async def test_s03_worker_failure(tmp_path: Path) -> None:
    h = Harness(tmp_path, Script(planner=[drafted(CHAIN)], worker__s1=[DOWN, DOWN]))
    task = await h.until_waiting()

    assert h.history("s1") == ["PENDING", "IN_PROGRESS", "RETRY", "IN_PROGRESS", "ESCALATED"]
    assert h.board.get("s1").escalation is EscalationReason.WORKER_FAILED
    assert h.state("s2") == "PENDING"
    assert h.parts.budget.is_paused()

    h.decide("s1", HumanDecision.ABORT)

    assert (await task).status is RunStatus.CANCELLED
    assert (h.state("s1"), h.state("s2")) == ("CANCELLED", "CANCELLED")
    assert h.out() == {}


async def test_s03_one_failure_is_retried(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=[DOWN, *document("a.md", "text")])
    h = Harness(tmp_path, script)

    assert (await h.finish()).status is RunStatus.DONE


async def test_s05_endless_rejects(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(ONE)],
        worker__s1=[turn for i in range(4) for turn in document("a.md", f"text {i}")],
        reviewer__s1=[reject(f"no {i}") for i in range(3)],
    )
    h = Harness(tmp_path, script)
    task = await h.until_waiting()
    calls = len(h.provider.received)

    assert h.board.get("s1").escalation is EscalationReason.REVIEW_LIMIT
    assert h.board.get("s1").review_rounds == 3
    assert calls == 1 + 3 * 2 + 3

    h.decide("s1", HumanDecision.ONE_MORE_ROUND)

    assert (await task).status is RunStatus.DONE
    assert "no 2" in script.prompt("worker/s1", 3)


async def test_s05_token_limit(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=[call("list_files")] * 50)
    h = Harness(tmp_path, script, limits=Limits(run_model_calls=5, cancel_grace=0.1))
    run = await h.finish()

    assert run.status is RunStatus.BUDGET_EXCEEDED
    assert h.state("s1") == "BUDGET_EXCEEDED"
    assert len(h.provider.received) == 5
    assert h.out() == {}


async def test_s11_retry_after_worker_failed(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=[DOWN, DOWN, *document("a.md", "text")])
    h = Harness(tmp_path, script)
    task = await h.until_waiting()
    h.decide("s1", HumanDecision.RETRY)

    assert (await task).status is RunStatus.DONE
    assert not h.parts.budget.is_paused()


async def test_s11_abort_leaves_independent_work_running(tmp_path: Path) -> None:
    three = plan(spec("s1"), spec("s2"), spec("s3", "s1", "s2"))
    script = Script(
        planner=[drafted(three)], worker__s1=[DOWN, DOWN], worker__s2=document("b.md", "text")
    )
    h = Harness(tmp_path, script)
    task = await h.until_waiting()
    h.decide("s1", HumanDecision.ABORT)

    assert (await task).status is RunStatus.CANCELLED
    assert [h.state(s) for s in ("s1", "s2", "s3")] == ["CANCELLED", "DONE", "CANCELLED"]
    assert h.out() == {}


async def test_s13_reviewer_failure(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(ONE)], worker__s1=document("a.md", "text"), reviewer__s1=[DOWN, DOWN]
    )
    h = Harness(tmp_path, script)
    task = await h.until_waiting()
    candidate = h.board.artifact_refs("s1")

    assert h.board.get("s1").escalation is EscalationReason.REVIEW_FAILED
    h.decide("s1", HumanDecision.RETRY)

    assert (await task).status is RunStatus.DONE
    assert h.board.artifact_refs("s1") == candidate
    assert len(script.seen["worker/s1"]) == 2
    assert h.board.get("s1").review_rounds == 1


async def test_one_reviewer_crash_is_repaired_without_a_human(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(ONE)], worker__s1=document("a.md", "text"), reviewer__s1=[DOWN]
    )
    h = Harness(tmp_path, script)

    assert (await h.finish()).status is RunStatus.DONE


async def test_two_invalid_plans_wait_for_a_human(tmp_path: Path) -> None:
    empty = says('{"goal": "g", "subtasks": []}')
    script = Script(planner=[empty, empty, drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script)
    task = await h.until_waiting()

    assert h.parts.orchestrator.plan_failed
    h.decide(None, HumanDecision.RETRY)

    assert (await task).status is RunStatus.DONE


async def test_abort_after_two_invalid_plans(tmp_path: Path) -> None:
    empty = says('{"goal": "g", "subtasks": []}')
    h = Harness(tmp_path, Script(planner=[empty, empty]))
    task = await h.until_waiting()
    h.decide(None, HumanDecision.ABORT)

    assert (await task).status is RunStatus.CANCELLED


async def test_wrong_decision_is_refused(tmp_path: Path) -> None:
    h = Harness(tmp_path, Script(planner=[drafted(ONE)], worker__s1=[DOWN, DOWN]))
    task = await h.until_waiting()

    with pytest.raises(IllegalTransition):
        h.decide("s1", HumanDecision.AMEND)

    with pytest.raises(IllegalTransition):
        h.decide(None, HumanDecision.RETRY)

    h.decide("s1", HumanDecision.ABORT)
    h.board.get("s1")  # a second click before the first one is handled
    h.decide("s1", HumanDecision.RETRY)

    assert (await task).status is RunStatus.CANCELLED
    assert h.log("dropped_event")


async def test_attempt_limit_is_failure(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=[call("list_files")] * 50)
    h = Harness(tmp_path, script, limits=Limits(attempt_model_calls=3, cancel_grace=0.1))
    task = await h.until_waiting()

    assert h.board.get("s1").escalation is EscalationReason.WORKER_FAILED
    assert len(script.seen["worker/s1"]) == 6
    h.decide("s1", HumanDecision.ABORT)
    await task

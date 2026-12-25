from pathlib import Path

from agentforge.core.mediator import Mediator, ReviewRoute
from tests.builders import plan, spec
from tests.scenarios.harness import Harness, Script

NO = {"approve": False, "feedback": "old"}
YES = {"approve": True, "feedback": "ok"}


def in_review(tmp_path: Path) -> tuple[Harness, Mediator]:
    h = Harness(tmp_path, Script())
    h.board.add_subtasks(plan(spec("s1")))
    s = h.board.get("s1")
    s.start()
    s.submit()
    return h, h.parts.orchestrator._mediator


async def test_stale_verdict_dropped(tmp_path: Path) -> None:
    h, mediator = in_review(tmp_path)
    s = h.board.get("s1")
    old = mediator.open_round(s, ["reviewer"])
    mediator.connect("r1", ReviewRoute(old, "reviewer"))
    s.reject("first")
    s.submit()

    assert (await mediator.receive("r1", YES)).accepted
    assert h.state("s1") == "IN_REVIEW"
    assert h.log("dropped")
    assert mediator.reviews == []


async def test_second_verdict_of_a_decided_round_is_dropped(tmp_path: Path) -> None:
    h, mediator = in_review(tmp_path)
    round = mediator.open_round(h.board.get("s1"), ["reviewer", "security_reviewer"])
    mediator.connect("r1", ReviewRoute(round, "reviewer"))
    mediator.connect("r2", ReviewRoute(round, "security_reviewer"))
    await mediator.receive("r1", NO)
    await mediator.receive("r2", YES)

    assert h.state("s1") == "IN_PROGRESS"
    assert h.board.get("s1").review_rounds == 1


async def test_one_approval_of_two_is_not_enough(tmp_path: Path) -> None:
    h, mediator = in_review(tmp_path)
    round = mediator.open_round(h.board.get("s1"), ["reviewer", "security_reviewer"])
    mediator.connect("r1", ReviewRoute(round, "reviewer"))
    await mediator.receive("r1", YES)
    await mediator.receive("r1", YES)

    assert h.state("s1") == "IN_REVIEW"


async def test_unreadable_submit_is_sent_back(tmp_path: Path) -> None:
    h, mediator = in_review(tmp_path)
    round = mediator.open_round(h.board.get("s1"), ["reviewer"])
    mediator.connect("r1", ReviewRoute(round, "reviewer"))
    answer = await mediator.receive("r1", {"approve": "maybe"})

    assert not answer.accepted and answer.reason
    assert h.log("submit_rejected")

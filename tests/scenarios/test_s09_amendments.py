from pathlib import Path

from agentforge.core.config import Limits
from agentforge.core.run import RunStatus
from agentforge.core.subtask_state import EscalationReason, HumanDecision
from tests.builders import plan, spec
from tests.fakes.provider import Reply, says
from tests.scenarios.harness import Harness, Script, blocked, document, drafted, edit
from tests.scenarios.plans import PAGINATION, PAGINATION_FILES, code

FIX = drafted(plan(code("s4", "src/service.py", "s1")))
BLOCK = blocked("s1", "items() ignores the page")


def script(planner: list[Reply], s3: list[Reply]) -> Script:
    return Script(
        planner=[drafted(PAGINATION), *planner],
        worker__s1=edit("src/service.py", "broken\n"),
        worker__s2=edit("src/route.py", "route\n"),
        worker__s3=[*s3, *edit("tests/test_items.py", "test\n")],
        worker__s4=edit("src/service.py", "fixed\n"),
        worker__s5=edit("src/service.py", "fixed twice\n"),
    )


async def test_s09_defect_in_a_dependency(tmp_path: Path) -> None:
    turns = script([FIX], [BLOCK])
    h = Harness(tmp_path, turns, files=PAGINATION_FILES)
    run = await h.finish()

    assert run.status is RunStatus.DONE
    assert h.board.get("s3").depends_on == ["s1", "s2", "s4"]
    assert h.history("s3") == [
        "PENDING",
        "IN_PROGRESS",
        "BLOCKED",
        "PENDING",
        "IN_PROGRESS",
        "IN_REVIEW",
        "DONE",
    ]
    assert "+fixed" in h.out()["run.patch"] and "broken" not in h.out()["run.patch"]
    assert "ignores the page" in turns.prompt("planner", 1)
    assert "<untrusted-" in turns.prompt("planner", 1)


async def test_s09_no_amendment_left(tmp_path: Path) -> None:
    turns = script([FIX], [BLOCK, BLOCK])
    h = Harness(tmp_path, turns, files=PAGINATION_FILES)
    task = await h.until_waiting()

    assert h.board.get("s3").escalation is EscalationReason.BLOCKED
    assert len(turns.seen["planner"]) == 2
    h.decide("s3", HumanDecision.ABORT)

    assert (await task).status is RunStatus.CANCELLED
    assert h.out() == {}


async def test_s11_amend_after_blocked(tmp_path: Path) -> None:
    second = drafted(plan(code("s5", "src/service.py", "s1", "s4")))
    h = Harness(tmp_path, script([FIX, second], [BLOCK, BLOCK]), files=PAGINATION_FILES)
    task = await h.until_waiting()
    h.decide("s3", HumanDecision.AMEND)

    assert (await task).status is RunStatus.DONE
    assert "+fixed twice" in h.out()["run.patch"]


async def test_unusable_fix_waits_for_a_human(tmp_path: Path) -> None:
    wide = drafted(plan(code("s4", "src/route.py", "s1")))
    h = Harness(tmp_path, script([wide], [BLOCK]), files=PAGINATION_FILES)
    task = await h.until_waiting()

    assert h.board.get("s3").escalation is EscalationReason.BLOCKED
    assert [s.id for s in h.board.entries()] == ["s1", "s2", "s3"]
    h.decide("s3", HumanDecision.ABORT)
    await task


async def test_blocked_by_must_be_a_dependency(tmp_path: Path) -> None:
    turns = script([], [blocked("s9", "?")])
    h = Harness(tmp_path, turns, files=PAGINATION_FILES)

    assert (await h.finish()).status is RunStatus.DONE
    assert "BLOCKED" not in h.history("s3")
    assert "direct dependency" in turns.seen["worker/s3"][1].messages[-1].content


async def test_two_blocked_subtasks_share_one_fix(tmp_path: Path) -> None:
    tree = plan(code("s1", "a.txt"), spec("s2", "s1"), spec("s3", "s1"), spec("s4", "s2", "s3"))
    turns = Script(
        planner=[drafted(tree), drafted(plan(code("s5", "a.txt", "s1")))],
        worker__s1=edit("a.txt", "one\n"),
        worker__s2=[blocked("s1", "typo"), *document("2.md", "two")],
        worker__s3=[blocked("s1", "typo"), *document("3.md", "three")],
        worker__s4=document("4.md", "four"),
        worker__s5=edit("a.txt", "two\n"),
    )
    h = Harness(tmp_path, turns, limits=Limits(max_amendments=1, cancel_grace=0.1))

    assert (await h.finish()).status is RunStatus.DONE
    assert len(turns.seen["planner"]) == 2
    assert h.board.get("s2").depends_on == h.board.get("s3").depends_on == ["s1", "s5"]


async def test_planner_is_told_what_an_amendment_may_change(tmp_path: Path) -> None:
    turns = script([says("no JSON"), FIX], [BLOCK])
    h = Harness(tmp_path, turns, files=PAGINATION_FILES)

    assert (await h.finish()).status is RunStatus.DONE
    assert "src/service.py" in turns.prompt("planner", 1)

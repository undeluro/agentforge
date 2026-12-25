from collections.abc import Callable

import pytest
from hypothesis import given
from hypothesis import strategies as st

from agentforge.core.blackboard import Blackboard, SubtaskEntry
from agentforge.core.events import Event, EventBus, EventType, Observer
from agentforge.core.results import Result
from agentforge.core.subtask_state import ALLOWED_DECISIONS, EscalationReason, HumanDecision
from agentforge.security.errors import IllegalTransition
from tests.builders import plan, spec

Call = Callable[[SubtaskEntry], None]

CALLS: dict[str, Call] = {
    "start": lambda s: s.start(),
    "submit": lambda s: s.submit(),
    "block": lambda s: s.block(),
    "amend": lambda s: s.amend(),
    "escalate": lambda s: s.escalate(EscalationReason.BLOCKED),
    "approve": lambda s: s.approve(),
    "reject": lambda s: s.reject("again"),
    "fail": lambda s: s.fail(),
    "exceed": lambda s: s.exceed(),
    "cancel": lambda s: s.cancel(),
    **{f"decide_{d}": (lambda s, d=d: s.decide(d)) for d in HumanDecision},
}

PATHS: dict[str, list[str]] = {
    "PENDING": [],
    "IN_PROGRESS": ["start"],
    "IN_REVIEW": ["start", "submit"],
    "BLOCKED": ["start", "block"],
    "RETRY": ["start", "fail"],
    "DONE": ["start", "submit", "approve"],
    "CANCELLED": ["cancel"],
    "BUDGET_EXCEEDED": ["exceed"],
    "ESCALATED/worker_failed": ["start", "fail", "start", "fail"],
    "ESCALATED/blocked": ["start", "block", "escalate"],
    "ESCALATED/review_failed": ["start", "submit", "fail"],
    "ESCALATED/review_limit": ["start", *["submit", "reject"] * 3],
}

STOP = {"cancel": "CANCELLED", "exceed": "BUDGET_EXCEEDED"}
LEGAL: dict[str, dict[str, str]] = {
    "PENDING": {"start": "IN_PROGRESS", **STOP},
    "IN_PROGRESS": {"submit": "IN_REVIEW", "block": "BLOCKED", "fail": "RETRY", **STOP},
    "IN_REVIEW": {"approve": "DONE", "reject": "IN_PROGRESS", "fail": "ESCALATED", **STOP},
    "BLOCKED": {"amend": "PENDING", "escalate": "ESCALATED", **STOP},
    "RETRY": {"start": "IN_PROGRESS", **STOP},
    "DONE": {},
    "CANCELLED": {},
    "BUDGET_EXCEEDED": {},
    "ESCALATED/worker_failed": {
        "decide_retry": "IN_PROGRESS",
        "decide_abort": "CANCELLED",
        **STOP,
    },
    "ESCALATED/blocked": {"decide_amend": "BLOCKED", "decide_abort": "CANCELLED", **STOP},
    "ESCALATED/review_failed": {"decide_retry": "IN_REVIEW", "decide_abort": "CANCELLED", **STOP},
    "ESCALATED/review_limit": {
        "decide_one_more_round": "IN_PROGRESS",
        "decide_abort": "CANCELLED",
        **STOP,
    },
}


class Recorder(Observer):
    def __init__(self) -> None:
        self.events: list[Event] = []

    def on_event(self, e: Event) -> None:
        self.events.append(e)


def entry_in(state: str) -> tuple[SubtaskEntry, Recorder]:
    bus, recorder = EventBus(), Recorder()
    bus.subscribe(recorder)
    board = Blackboard(bus, "run")
    board.add_subtasks(plan(spec("s1")))
    entry = board.get("s1")

    for call in PATHS[state]:
        CALLS[call](entry)

    recorder.events.clear()
    return entry, recorder


@pytest.mark.parametrize("state", PATHS)
@pytest.mark.parametrize("call", CALLS)
def test_every_call_in_every_state(state: str, call: str) -> None:
    entry, recorder = entry_in(state)
    before = entry.state.name

    if call in LEGAL[state]:
        CALLS[call](entry)

        assert entry.state.name == LEGAL[state][call]
        assert recorder.events
        assert recorder.events[-1].payload["state"] == entry.state.name
    else:
        with pytest.raises(IllegalTransition):
            CALLS[call](entry)

        assert entry.state.name == before
        assert recorder.events == []


def test_last_reject_is_announced_as_reject_and_escalation() -> None:
    entry, recorder = entry_in("IN_REVIEW")
    entry.review_rounds = 2
    entry.reject("still wrong")

    assert [e.type for e in recorder.events] == [
        EventType.SUBTASK_REJECTED,
        EventType.SUBTASK_ESCALATED,
    ]
    assert entry.escalation is EscalationReason.REVIEW_LIMIT


def test_one_more_round_grants_exactly_one() -> None:
    entry, _ = entry_in("ESCALATED/review_limit")
    entry.decide(HumanDecision.ONE_MORE_ROUND)
    entry.submit()
    entry.reject("no")

    assert entry.escalation is EscalationReason.REVIEW_LIMIT


def test_human_retry_resets_the_retry_counter() -> None:
    entry, _ = entry_in("ESCALATED/worker_failed")
    entry.decide(HumanDecision.RETRY)
    entry.fail()

    assert entry.state.name == "RETRY"


@given(st.lists(st.sampled_from(sorted(CALLS)), max_size=40))
def test_done_only_after_approve_and_final_states_stay(calls: list[str]) -> None:
    entry, _ = entry_in("PENDING")
    final: str | None = None

    for call in calls:
        try:
            CALLS[call](entry)
        except IllegalTransition:
            continue

        assert final is None

        if entry.state.final:
            final = entry.state.name
            assert (final == "DONE") == (call == "approve")


def test_every_reason_can_be_aborted() -> None:
    assert all(HumanDecision.ABORT in d for d in ALLOWED_DECISIONS.values())


def test_ready_only_when_every_dependency_is_done() -> None:
    board = Blackboard(EventBus(), "run")
    board.add_subtasks(plan(spec("s1"), spec("s2"), spec("s3", "s1", "s2")))

    def finish(id: str) -> None:
        board.get(id).start()
        board.post_result(id, Result(subtask_id=id, outcome="done", summary="ok"))
        board.get(id).approve()

    assert [s.id for s in board.ready_subtasks()] == ["s1", "s2"]
    finish("s1")
    assert [s.id for s in board.ready_subtasks()] == ["s2"]
    finish("s2")
    assert [s.id for s in board.ready_subtasks()] == ["s3"]

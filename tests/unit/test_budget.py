import pytest

from agentforge.core.events import Event, EventType
from agentforge.providers.base import Usage
from agentforge.security.budget import BudgetGuard, Metric
from agentforge.security.errors import BudgetExceeded


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def guard(clock: Clock | None = None, **run: float) -> BudgetGuard:
    limits = {Metric.MODEL_CALLS: 10.0, Metric.TOKENS: 1000.0, Metric.WALL_TIME: 60.0}
    limits |= {Metric(k): v for k, v in run.items()}
    g = BudgetGuard(limits, {Metric.MODEL_CALLS: 3, Metric.TOKENS: 500}, clock or Clock())
    g.start_attempt("a1", "worker")
    return g


def test_reservation_is_replaced_by_real_usage() -> None:
    g = guard()
    g.authorize_call("a1", 400)
    assert g.run.used[Metric.TOKENS] == 400

    g.record_usage("a1", Usage(input_tokens=30, output_tokens=20), cost=0.5)
    assert g.run.used[Metric.TOKENS] == 50
    assert g.run.used[Metric.MODEL_CALLS] == 1
    assert g.per_role["worker"].used[Metric.COST_USD] == 0.5


def test_failed_call_uses_no_budget() -> None:
    g = guard()
    g.authorize_call("a1", 400)
    g.release("a1")

    assert g.run.used[Metric.TOKENS] == 0
    assert g.run.used[Metric.MODEL_CALLS] == 0


def test_attempt_and_run_limits_are_told_apart() -> None:
    with pytest.raises(BudgetExceeded) as attempt:
        guard().authorize_call("a1", 501)

    with pytest.raises(BudgetExceeded) as run:
        guard(tokens=100).authorize_call("a1", 101)

    assert not attempt.value.run_level
    assert run.value.run_level


def test_parallel_reservations_cannot_pass_the_run_limit_together() -> None:
    g = guard(tokens=700)
    g.start_attempt("a2", "worker")
    g.authorize_call("a1", 400)

    with pytest.raises(BudgetExceeded):
        g.authorize_call("a2", 400)


def test_timer_stands_still_while_any_question_is_open() -> None:
    clock = Clock()
    g = guard(clock)

    clock.now = 10
    g.on_event(Event(EventType.SUBTASK_ESCALATED, "run", "s1"))
    clock.now = 20
    g.pause_timer("approval")
    clock.now = 500
    g.on_event(Event(EventType.HUMAN_DECISION, "run", "s1"))
    assert g.time_left() == 50

    clock.now = 600
    g.resume_timer("approval")
    clock.now = 610
    assert g.time_left() == 40


def test_time_limit_refuses_the_next_call() -> None:
    clock = Clock()
    g = guard(clock)
    clock.now = 61

    with pytest.raises(BudgetExceeded) as error:
        g.authorize_call("a1", 1)

    assert error.value.run_level


def test_review_rounds_are_counted_from_events() -> None:
    g = guard()
    g.on_event(Event(EventType.SUBTASK_REJECTED, "run", "s1"))
    g.on_event(Event(EventType.SUBTASK_DONE, "run", "s1"))

    assert g.review_rounds == {"s1": 2}

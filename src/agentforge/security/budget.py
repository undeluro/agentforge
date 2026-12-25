import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from agentforge.core.events import Event, EventType, Observer
from agentforge.providers.base import Usage
from agentforge.security.errors import BudgetExceeded


class Metric(StrEnum):
    MODEL_CALLS = "model_calls"
    TOKENS = "tokens"
    COST_USD = "cost_usd"
    WALL_TIME = "wall_time"


@dataclass
class Budget:
    limits: Mapping[Metric, float]
    used: dict[Metric, float] = field(default_factory=dict)

    def remaining(self, m: Metric) -> float:
        return self.limits.get(m, float("inf")) - self.used.get(m, 0)

    def exceeded(self) -> Metric | None:
        return next((m for m in self.limits if self.remaining(m) < 0), None)

    def add(self, amounts: Mapping[Metric, float]) -> None:
        for m, n in amounts.items():
            self.used[m] = self.used.get(m, 0) + n

    def first_over(self, amounts: Mapping[Metric, float]) -> Metric | None:
        return next((m for m, n in amounts.items() if n > self.remaining(m)), None)


class BudgetGuard(Observer):
    """Asked before every model call; also counts review rounds and owns the run timer."""

    critical = True

    def __init__(
        self,
        run_limits: Mapping[Metric, float],
        attempt_limits: Mapping[Metric, float],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.run = Budget(run_limits)
        self.per_attempt: dict[str, Budget] = {}
        self.per_role: dict[str, Budget] = {}
        self.review_rounds: dict[str, int] = {}
        self._roles: dict[str, str] = {}
        self._attempt_limits = attempt_limits
        self._reserved: dict[str, dict[Metric, float]] = {}
        self._clock = clock
        self._started = clock()
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._questions: set[str] = set()

    def start_attempt(self, agent: str, role: str, share: float = 1.0) -> None:
        self._roles[agent] = role
        self.per_role.setdefault(role, Budget({}))
        self.per_attempt[agent] = Budget({m: n * share for m, n in self._attempt_limits.items()})

    def authorize_call(self, agent: str, est_tokens: int, est_cost: float = 0.0) -> None:
        """Reserves the call or raises BudgetExceeded."""
        if self.time_left() <= 0:
            raise BudgetExceeded("run limit: wall_time", run_level=True)

        wanted = {Metric.MODEL_CALLS: 1.0, Metric.TOKENS: est_tokens, Metric.COST_USD: est_cost}

        if over := self.run.first_over(wanted):
            raise BudgetExceeded(f"run limit: {over}", run_level=True)

        if over := self.per_attempt[agent].first_over(wanted):
            raise BudgetExceeded(f"attempt limit: {over}", run_level=False)

        self._book(agent, wanted)
        self._reserved[agent] = wanted

    def record_usage(self, agent: str, u: Usage, cost: float = 0.0) -> None:
        """Replaces the reservation by what the call really used."""
        self.release(agent)
        used = {Metric.MODEL_CALLS: 1.0, Metric.TOKENS: u.total, Metric.COST_USD: cost}
        self._book(agent, used)
        self.per_role[self._roles[agent]].add(used)

    def release(self, agent: str) -> None:
        reserved = self._reserved.pop(agent, {})
        self._book(agent, {m: -n for m, n in reserved.items()})

    def pause_timer(self, question: str) -> None:
        self._questions.add(question)

        if self._paused_at is None:
            self._paused_at = self._clock()

    def resume_timer(self, question: str) -> None:
        self._questions.discard(question)

        if not self._questions and self._paused_at is not None:
            self._paused_total += self._clock() - self._paused_at
            self._paused_at = None

    def is_paused(self) -> bool:
        return self._paused_at is not None

    def time_left(self) -> float:
        now = self._clock() if self._paused_at is None else self._paused_at
        elapsed = now - self._started - self._paused_total
        return self.run.limits.get(Metric.WALL_TIME, float("inf")) - elapsed

    def on_event(self, e: Event) -> None:
        subtask = e.subtask_id

        if subtask is None:
            return

        if e.type in (EventType.SUBTASK_DONE, EventType.SUBTASK_REJECTED):
            self.review_rounds[subtask] = self.review_rounds.get(subtask, 0) + 1
        elif e.type is EventType.SUBTASK_ESCALATED:
            self.pause_timer(subtask)
        elif e.type is EventType.HUMAN_DECISION:
            self.resume_timer(subtask)

    def _book(self, agent: str, amounts: Mapping[Metric, float]) -> None:
        self.run.add(amounts)
        self.per_attempt[agent].add(amounts)

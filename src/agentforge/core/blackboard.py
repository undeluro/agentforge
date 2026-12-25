from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from agentforge.core.events import Event, EventBus, EventType
from agentforge.core.results import ArtifactRef, Result, Scope
from agentforge.core.subtask_state import BudgetExceeded as BudgetExceededState
from agentforge.core.subtask_state import (
    Cancelled,
    Done,
    Escalated,
    EscalationReason,
    HumanDecision,
    Pending,
    SubtaskState,
)
from agentforge.planning.plan import OutputSpec, Plan, SubtaskSpec


class SubtaskView(BaseModel):
    id: str
    title: str
    role: str
    depends_on: list[str]
    state: str
    escalation: EscalationReason | None
    review_rounds: int
    retries: int
    summary: str | None
    history: list[str]


class BoardView(BaseModel):
    """A read-only picture of the board for the TUI, the storage and the report."""

    goal: str = ""
    subtasks: list[SubtaskView] = []


@dataclass(eq=False)
class SubtaskEntry:
    """Context of the State pattern: every call goes to the current state object."""

    id: str
    title: str
    description: str
    role: str
    toolsets: list[str]
    depends_on: list[str]
    scope: Scope
    expected_output: OutputSpec
    acceptance: list[str]
    bus: EventBus
    run_id: str
    max_review_rounds: int = 3
    max_retries: int = 1
    review_rounds: int = 0
    retries: int = 0
    result: Result | None = None
    feedback: list[str] = field(default_factory=list)
    finding: str | None = None
    failure: str = ""
    escalation: EscalationReason | None = None
    history: list[str] = field(default_factory=lambda: [Pending.name])
    _state: SubtaskState = field(default_factory=Pending)

    @property
    def state(self) -> SubtaskState:
        return self._state

    def spec(self) -> SubtaskSpec:
        return SubtaskSpec(
            id=self.id,
            title=self.title,
            description=self.description,
            role=self.role,
            toolsets=tuple(self.toolsets),
            depends_on=tuple(self.depends_on),
            scope=self.scope,
            expected_output=self.expected_output,
            acceptance=tuple(self.acceptance),
        )

    def start(self) -> None:
        self._state.start(self)

    def submit(self) -> None:
        self._state.submit(self)

    def block(self) -> None:
        self._state.block(self)

    def amend(self) -> None:
        self._state.amend(self)

    def escalate(self, r: EscalationReason) -> None:
        self._state.escalate(self, r)

    def approve(self) -> None:
        self._state.approve(self)

    def reject(self, feedback: str) -> None:
        self.feedback.append(feedback)
        self._state.reject(self)

    def fail(self) -> None:
        self._state.fail(self)

    def exceed(self) -> None:
        self._state.exceed(self)

    def cancel(self) -> None:
        self._state.cancel(self)

    def decide(self, d: HumanDecision) -> None:
        self._state.decide(self, d)

    def enter(self, new: SubtaskState, event: EventType, **payload: Any) -> None:
        """Called by the state objects only."""
        self._state = new
        self.history.append(new.name)
        self.bus.publish(Event(event, self.run_id, self.id, {"state": new.name, **payload}))

    def enter_escalated(self, reason: EscalationReason, first: EventType | None = None) -> None:
        self.escalation = reason

        if first is None:
            self.enter(Escalated(), EventType.SUBTASK_ESCALATED, reason=reason)
            return

        self.enter(Escalated(), first)
        payload = {"state": Escalated.name, "reason": reason}
        self.bus.publish(Event(EventType.SUBTASK_ESCALATED, self.run_id, self.id, payload))

    def view(self) -> SubtaskView:
        return SubtaskView(
            id=self.id,
            title=self.title,
            role=self.role,
            depends_on=list(self.depends_on),
            state=self._state.name,
            escalation=self.escalation,
            review_rounds=self.review_rounds,
            retries=self.retries,
            summary=self.result.summary if self.result else None,
            history=list(self.history),
        )


class Blackboard:
    """Shared state of a run. Every change is published on the event bus."""

    def __init__(
        self, bus: EventBus, run_id: str, *, max_review_rounds: int = 3, max_retries: int = 1
    ) -> None:
        self.goal = ""
        self._bus = bus
        self._run_id = run_id
        self._max_review_rounds = max_review_rounds
        self._max_retries = max_retries
        self._subtasks: dict[str, SubtaskEntry] = {}

    def add_subtasks(self, plan: Plan) -> None:
        self.goal = plan.goal

        for spec in plan.subtasks:
            self._add(spec)

    def add_fix(self, fix: SubtaskSpec, blocked: Iterable[str]) -> None:
        self._add(fix)

        for id in blocked:
            self.depend_on_fix(id, fix.id)

    def depend_on_fix(self, blocked: str, fix: str) -> None:
        entry = self._subtasks[blocked]
        entry.depends_on.append(fix)
        entry.amend()

    def get(self, id: str) -> SubtaskEntry:
        return self._subtasks[id]

    def entries(self) -> list[SubtaskEntry]:
        return list(self._subtasks.values())

    def plan(self) -> Plan:
        return Plan(goal=self.goal, subtasks=[s.spec() for s in self._subtasks.values()])

    def post_result(self, id: str, r: Result) -> None:
        entry = self._subtasks[id]
        entry.result = r

        if r.outcome == "blocked":
            entry.finding = r.finding
            entry.block()
        else:
            entry.submit()

    def results_of(self, ids: Iterable[str]) -> list[Result]:
        return [r for id in ids if (r := self._subtasks[id].result) is not None]

    def artifact_refs(self, id: str) -> list[ArtifactRef]:
        result = self._subtasks[id].result
        return list(result.artifacts) if result else []

    def ready_subtasks(self) -> list[SubtaskEntry]:
        return [s for s in self._subtasks.values() if self._is_ready(s)]

    def stopped_dependents(self) -> list[SubtaskEntry]:
        """Open subtasks that can never run, because a dependency was stopped."""
        return [
            s
            for s in self._subtasks.values()
            if not s.state.final
            and any(
                isinstance(self._subtasks[d].state, Cancelled | BudgetExceededState)
                for d in s.depends_on
            )
        ]

    def snapshot(self) -> BoardView:
        return BoardView(goal=self.goal, subtasks=[s.view() for s in self._subtasks.values()])

    def _is_ready(self, s: SubtaskEntry) -> bool:
        return isinstance(s.state, Pending) and all(
            isinstance(self._subtasks[d].state, Done) for d in s.depends_on
        )

    def _add(self, spec: SubtaskSpec) -> None:
        entry = SubtaskEntry(
            id=spec.id,
            title=spec.title,
            description=spec.description,
            role=spec.role,
            toolsets=list(spec.toolsets),
            depends_on=list(spec.depends_on),
            scope=spec.scope,
            expected_output=spec.expected_output,
            acceptance=list(spec.acceptance),
            bus=self._bus,
            run_id=self._run_id,
            max_review_rounds=self._max_review_rounds,
            max_retries=self._max_retries,
        )
        self._subtasks[spec.id] = entry
        payload = {"state": Pending.name, "spec": spec.model_dump(mode="json")}
        self._bus.publish(Event(EventType.SUBTASK_PENDING, self._run_id, spec.id, payload))

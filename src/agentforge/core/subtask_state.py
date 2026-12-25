from __future__ import annotations

from abc import ABC
from enum import StrEnum
from typing import TYPE_CHECKING

from agentforge.core.events import EventType
from agentforge.security.errors import IllegalTransition

if TYPE_CHECKING:
    from agentforge.core.blackboard import SubtaskEntry


class EscalationReason(StrEnum):
    WORKER_FAILED = "worker_failed"
    BLOCKED = "blocked"
    REVIEW_FAILED = "review_failed"
    REVIEW_LIMIT = "review_limit"


class HumanDecision(StrEnum):
    RETRY = "retry"
    ABORT = "abort"
    AMEND = "amend"
    ONE_MORE_ROUND = "one_more_round"
    ALLOW = "allow"
    DENY = "deny"


ALLOWED_DECISIONS: dict[EscalationReason, tuple[HumanDecision, ...]] = {
    EscalationReason.WORKER_FAILED: (HumanDecision.RETRY, HumanDecision.ABORT),
    EscalationReason.BLOCKED: (HumanDecision.AMEND, HumanDecision.ABORT),
    EscalationReason.REVIEW_FAILED: (HumanDecision.RETRY, HumanDecision.ABORT),
    EscalationReason.REVIEW_LIMIT: (HumanDecision.ONE_MORE_ROUND, HumanDecision.ABORT),
}


class SubtaskState(ABC):
    """Every call is illegal unless a concrete state overrides it."""

    name: str
    final: bool = False

    def start(self, s: SubtaskEntry) -> None:
        raise self._illegal("start", s)

    def submit(self, s: SubtaskEntry) -> None:
        raise self._illegal("submit", s)

    def block(self, s: SubtaskEntry) -> None:
        raise self._illegal("block", s)

    def amend(self, s: SubtaskEntry) -> None:
        raise self._illegal("amend", s)

    def escalate(self, s: SubtaskEntry, r: EscalationReason) -> None:
        raise self._illegal("escalate", s)

    def approve(self, s: SubtaskEntry) -> None:
        raise self._illegal("approve", s)

    def reject(self, s: SubtaskEntry) -> None:
        raise self._illegal("reject", s)

    def fail(self, s: SubtaskEntry) -> None:
        raise self._illegal("fail", s)

    def exceed(self, s: SubtaskEntry) -> None:
        raise self._illegal("exceed", s)

    def cancel(self, s: SubtaskEntry) -> None:
        raise self._illegal("cancel", s)

    def decide(self, s: SubtaskEntry, d: HumanDecision) -> None:
        raise self._illegal(f"decide({d})", s)

    def _illegal(self, call: str, s: SubtaskEntry) -> IllegalTransition:
        return IllegalTransition(f"{call} is not allowed for {s.id} in {self.name}")


class OpenState(SubtaskState):
    """A state that is not final: a stopped run can end it at any time."""

    def cancel(self, s: SubtaskEntry) -> None:
        s.enter(Cancelled(), EventType.SUBTASK_CANCELLED)

    def exceed(self, s: SubtaskEntry) -> None:
        s.enter(BudgetExceeded(), EventType.SUBTASK_BUDGET_EXCEEDED)


class Pending(OpenState):
    name = "PENDING"

    def start(self, s: SubtaskEntry) -> None:
        s.enter(InProgress(), EventType.SUBTASK_IN_PROGRESS)


class InProgress(OpenState):
    name = "IN_PROGRESS"

    def submit(self, s: SubtaskEntry) -> None:
        s.enter(InReview(), EventType.SUBTASK_IN_REVIEW)

    def block(self, s: SubtaskEntry) -> None:
        s.enter(Blocked(), EventType.SUBTASK_BLOCKED)

    def fail(self, s: SubtaskEntry) -> None:
        if s.retries < s.max_retries:
            s.retries += 1
            s.enter(Retry(), EventType.SUBTASK_RETRY)
        else:
            s.enter_escalated(EscalationReason.WORKER_FAILED)


class InReview(OpenState):
    name = "IN_REVIEW"

    def approve(self, s: SubtaskEntry) -> None:
        s.review_rounds += 1
        s.enter(Done(), EventType.SUBTASK_DONE)

    def reject(self, s: SubtaskEntry) -> None:
        s.review_rounds += 1

        if s.review_rounds < s.max_review_rounds:
            s.enter(InProgress(), EventType.SUBTASK_REJECTED)
        else:
            s.enter_escalated(EscalationReason.REVIEW_LIMIT, first=EventType.SUBTASK_REJECTED)

    def fail(self, s: SubtaskEntry) -> None:
        s.enter_escalated(EscalationReason.REVIEW_FAILED)


class Blocked(OpenState):
    name = "BLOCKED"

    def amend(self, s: SubtaskEntry) -> None:
        s.enter(Pending(), EventType.SUBTASK_PENDING)

    def escalate(self, s: SubtaskEntry, r: EscalationReason) -> None:
        s.enter_escalated(r)


class Retry(OpenState):
    name = "RETRY"

    def start(self, s: SubtaskEntry) -> None:
        s.enter(InProgress(), EventType.SUBTASK_IN_PROGRESS)


class Escalated(OpenState):
    name = "ESCALATED"

    def decide(self, s: SubtaskEntry, d: HumanDecision) -> None:
        reason = s.escalation

        if reason is None or d not in ALLOWED_DECISIONS[reason]:
            raise self._illegal(f"decide({d})", s)

        s.escalation = None

        if d is HumanDecision.ABORT:
            s.enter(Cancelled(), EventType.SUBTASK_CANCELLED)
        elif d is HumanDecision.AMEND:
            s.enter(Blocked(), EventType.SUBTASK_BLOCKED)
        elif d is HumanDecision.ONE_MORE_ROUND:
            s.max_review_rounds += 1
            s.enter(InProgress(), EventType.SUBTASK_IN_PROGRESS)
        elif reason is EscalationReason.REVIEW_FAILED:
            s.enter(InReview(), EventType.SUBTASK_IN_REVIEW)
        else:
            s.retries = 0
            s.enter(InProgress(), EventType.SUBTASK_IN_PROGRESS)


class Done(SubtaskState):
    name = "DONE"
    final = True


class BudgetExceeded(SubtaskState):
    name = "BUDGET_EXCEEDED"
    final = True


class Cancelled(SubtaskState):
    name = "CANCELLED"
    final = True

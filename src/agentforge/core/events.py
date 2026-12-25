import logging
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from agentforge.security.errors import AgentForgeError, RunStopped

log = logging.getLogger(__name__)


class EventType(StrEnum):
    SUBTASK_PENDING = "subtask_pending"
    SUBTASK_IN_PROGRESS = "subtask_in_progress"
    SUBTASK_RETRY = "subtask_retry"
    SUBTASK_IN_REVIEW = "subtask_in_review"
    SUBTASK_DONE = "subtask_done"
    SUBTASK_REJECTED = "subtask_rejected"
    SUBTASK_BLOCKED = "subtask_blocked"
    SUBTASK_FAILED = "subtask_failed"
    SUBTASK_ESCALATED = "subtask_escalated"
    SUBTASK_CANCELLED = "subtask_cancelled"
    SUBTASK_BUDGET_EXCEEDED = "subtask_budget_exceeded"
    AMENDMENT_READY = "amendment_ready"
    AMENDMENT_FAILED = "amendment_failed"
    HUMAN_DECISION = "human_decision"
    PROGRESS = "progress"
    RUN_STATUS = "run_status"
    RUN_STOP = "run_stop"


class StopReason(StrEnum):
    USER_CANCEL = "user_cancel"
    BUDGET = "budget"
    OBSERVER_FAILED = "observer_failed"


@dataclass(frozen=True)
class Event:
    type: EventType
    run_id: str
    subtask_id: str | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)
    ts: datetime = field(default_factory=lambda: datetime.now(UTC))


class Observer(ABC):
    critical: bool = True

    @abstractmethod
    def on_event(self, e: Event) -> None: ...


class EventBus:
    """Calls the observers one after another, in the order in which they were subscribed."""

    def __init__(self) -> None:
        self._observers: list[Observer] = []

    def subscribe(self, o: Observer) -> None:
        self._observers.append(o)

    def publish(self, e: Event) -> None:
        for o in list(self._observers):
            try:
                o.on_event(e)
            except Exception as error:
                log.exception("observer %s failed on %s", type(o).__name__, e.type)

                if o.critical:
                    self._observers.remove(o)
                    self.stop_run(e.run_id, StopReason.OBSERVER_FAILED, repr(error))
                    return

    def stop_run(self, run_id: str, reason: StopReason, detail: str = "") -> None:
        payload = {"reason": reason, "detail": detail}
        self.publish(Event(EventType.RUN_STOP, run_id, payload=payload))

    @contextmanager
    def critical(self, run_id: str) -> Iterator[None]:
        """For direct calls to the transcript or the budget: if they break, the run stops."""
        try:
            yield
        except AgentForgeError:
            raise
        except Exception as error:
            log.exception("transcript or budget failed")
            self.stop_run(run_id, StopReason.OBSERVER_FAILED, repr(error))
            raise RunStopped(repr(error)) from error

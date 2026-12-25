import uuid
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field


class RunStatus(StrEnum):
    RUNNING = "running"
    WAITING_FOR_HUMAN = "waiting_for_human"
    DONE = "done"
    BUDGET_EXCEEDED = "budget_exceeded"
    CANCELLED = "cancelled"
    UNTRUSTED = "untrusted"


class Run(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    folder: Path
    task: str
    status: RunStatus = RunStatus.RUNNING
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def is_trusted(self) -> bool:
        return self.status is not RunStatus.UNTRUSTED

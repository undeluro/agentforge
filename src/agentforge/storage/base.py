from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, ConfigDict

from agentforge.core.blackboard import BoardView


class TranscriptEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    index: int
    prev_hash: str
    payload: dict[str, Any]
    hash: str
    mac: str
    ts: str


class RunStorage(ABC):
    """Keeps entries and boards. It knows nothing about hashes, so it cannot weaken them."""

    @abstractmethod
    def run_ids(self) -> list[str]:
        """Stored runs, the newest first."""

    @abstractmethod
    def append_entry(self, run: str, e: TranscriptEntry) -> None: ...

    @abstractmethod
    def load_entries(self, run: str) -> list[TranscriptEntry]: ...

    @abstractmethod
    def save_board(self, run: str, b: BoardView) -> None: ...

    @abstractmethod
    def load_board(self, run: str) -> BoardView: ...

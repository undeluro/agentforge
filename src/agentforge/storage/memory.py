from agentforge.core.blackboard import BoardView
from agentforge.storage.base import RunStorage, TranscriptEntry


class InMemoryRunStorage(RunStorage):
    def __init__(self) -> None:
        self.rows: dict[str, list[TranscriptEntry]] = {}
        self.boards: dict[str, BoardView] = {}

    def run_ids(self) -> list[str]:
        return list(reversed(self.rows))

    def append_entry(self, run: str, e: TranscriptEntry) -> None:
        self.rows.setdefault(run, []).append(e)

    def load_entries(self, run: str) -> list[TranscriptEntry]:
        return list(self.rows.get(run, []))

    def save_board(self, run: str, b: BoardView) -> None:
        self.boards[run] = b

    def load_board(self, run: str) -> BoardView:
        return self.boards.get(run, BoardView())

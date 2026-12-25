import sqlite3
from pathlib import Path

from pydantic import ValidationError

from agentforge.core.blackboard import BoardView
from agentforge.storage.base import RunStorage, TranscriptEntry

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    run TEXT NOT NULL, position INTEGER NOT NULL, entry TEXT NOT NULL,
    PRIMARY KEY (run, position)
);
CREATE TABLE IF NOT EXISTS boards (run TEXT PRIMARY KEY, board TEXT NOT NULL);
"""


class SqliteRunStorage(RunStorage):
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.executescript(SCHEMA)

    def run_ids(self) -> list[str]:
        rows = self._db.execute("SELECT run FROM entries GROUP BY run ORDER BY min(rowid) DESC")
        return [row[0] for row in rows]

    def append_entry(self, run: str, e: TranscriptEntry) -> None:
        self._db.execute(
            "INSERT INTO entries (run, position, entry) VALUES (?, ?, ?)",
            (run, e.index, e.model_dump_json()),
        )

    def load_entries(self, run: str) -> list[TranscriptEntry]:
        rows = self._db.execute(
            "SELECT entry FROM entries WHERE run = ? ORDER BY position", (run,)
        ).fetchall()
        return [_read(row[0]) for row in rows]

    def save_board(self, run: str, b: BoardView) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO boards (run, board) VALUES (?, ?)", (run, b.model_dump_json())
        )

    def load_board(self, run: str) -> BoardView:
        row = self._db.execute("SELECT board FROM boards WHERE run = ?", (run,)).fetchone()
        return BoardView.model_validate_json(row[0]) if row else BoardView()

    def close(self) -> None:
        self._db.close()


def _read(text: str) -> TranscriptEntry:
    try:
        return TranscriptEntry.model_validate_json(text)
    except ValidationError:
        # Somebody changed it. An entry that cannot be right makes the chain check fail here.
        return TranscriptEntry(index=-1, prev_hash="", payload={}, hash="", mac="", ts="")

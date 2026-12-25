import json
import sqlite3
from pathlib import Path

import pytest

from agentforge.security.transcript import RUN_END, TranscriptStore, verify_entries, verify_finished
from agentforge.storage.base import RunStorage, TranscriptEntry
from agentforge.storage.memory import InMemoryRunStorage
from agentforge.storage.sqlite import SqliteRunStorage

KEY = b"k" * 32


@pytest.fixture(params=["memory", "sqlite"])
def storage(request: pytest.FixtureRequest, tmp_path: Path) -> RunStorage:
    return (
        InMemoryRunStorage()
        if request.param == "memory"
        else SqliteRunStorage(tmp_path / "run.sqlite")
    )


def filled(storage: RunStorage) -> tuple[TranscriptStore, list[TranscriptEntry]]:
    store = TranscriptStore(storage, "run", KEY)

    for text in ("a", "b", "c"):
        store.append({"kind": "note", "text": text})

    store.append({"kind": RUN_END})
    return store, store.entries()


def test_untouched_chain_verifies(storage: RunStorage) -> None:
    store, entries = filled(storage)

    assert store.verify_chain().ok
    assert verify_finished(entries, KEY).ok


def test_edit_delete_reorder_and_insert_are_found(storage: RunStorage) -> None:
    _, e = filled(storage)
    edited = e[1].model_copy(update={"payload": {"kind": "note", "text": "x"}})

    assert verify_entries([e[0], edited, *e[2:]], KEY).first_broken == 1
    assert verify_entries([e[0], *e[2:]], KEY).first_broken == 1
    assert verify_entries([e[0], e[2], e[1], e[3]], KEY).first_broken == 1
    assert verify_entries([e[0], e[0], *e[1:]], KEY).first_broken == 1


def test_cut_off_tail_is_found(storage: RunStorage) -> None:
    _, entries = filled(storage)

    assert verify_finished(entries[:-1], KEY).first_broken == 3


def test_chain_recomputed_without_the_key_is_found(storage: RunStorage) -> None:
    forged = TranscriptStore(InMemoryRunStorage(), "run", b"other key")
    forged.append({"kind": RUN_END})

    assert not verify_finished(forged.entries(), KEY).ok


def test_edit_in_the_database_file_is_found(tmp_path: Path) -> None:
    path = tmp_path / "run.sqlite"
    store, entries = filled(SqliteRunStorage(path))
    changed = json.loads(entries[2].model_dump_json())
    changed["payload"]["text"] = "changed"

    with sqlite3.connect(path) as db:
        db.execute("UPDATE entries SET entry = ? WHERE position = 2", (json.dumps(changed),))

    assert store.verify_chain().first_broken == 2

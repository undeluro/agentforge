import sqlite3
from pathlib import Path

import pytest

from agentforge.core.run import RunStatus
from agentforge.core.stored import load_run
from agentforge.storage.sqlite import SqliteRunStorage
from agentforge.workspace.export import ExportRefused, export
from tests.scenarios.harness import KEY, Harness, Script, document, drafted
from tests.scenarios.plans import ONE


async def finished(tmp_path: Path) -> tuple[Harness, Path]:
    db = tmp_path / "runs.db"
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script, storage=SqliteRunStorage(db))
    await h.finish()
    return h, db


def tamper(db: Path, statement: str) -> None:
    connection = sqlite3.connect(db)
    changed = connection.execute(statement).rowcount
    connection.commit()
    connection.close()
    assert changed


async def test_stored_run_can_be_opened(tmp_path: Path) -> None:
    h, db = await finished(tmp_path)
    stored = load_run(SqliteRunStorage(db), h.run.id, KEY)

    assert stored.chain.ok
    assert stored.run.status is RunStatus.DONE
    assert [s.state for s in stored.board.subtasks] == ["DONE"]


async def test_s06_transcript_tampering(tmp_path: Path) -> None:
    h, db = await finished(tmp_path)
    tamper(db, "UPDATE entries SET entry = replace(entry, 'the task', 'x') WHERE position = 0")
    stored = load_run(SqliteRunStorage(db), h.run.id, KEY)

    assert stored.chain.first_broken == 0
    assert stored.run.status is RunStatus.UNTRUSTED

    with pytest.raises(ExportRefused):
        export(h.parts.workspace, stored.run, "s1", {}, tmp_path / "again")


async def test_s06_cut_off_tail_is_found(tmp_path: Path) -> None:
    h, db = await finished(tmp_path)
    tamper(db, "DELETE FROM entries WHERE position = (SELECT max(position) FROM entries)")

    assert load_run(SqliteRunStorage(db), h.run.id, KEY).run.status is RunStatus.UNTRUSTED


async def test_s06_tampering_during_the_run_stops_the_export(tmp_path: Path) -> None:
    db = tmp_path / "runs.db"

    def write_and_tamper(_: object) -> object:
        tamper(db, "UPDATE entries SET entry = replace(entry, 'planner', 'worker')")
        return document("a.md", "text")[0]

    script = Script(
        planner=[drafted(ONE)],
        worker__s1=[write_and_tamper, document("a.md", "text")[1]],  # type: ignore[list-item]
    )
    h = Harness(tmp_path, script, storage=SqliteRunStorage(db))

    assert (await h.finish()).status is RunStatus.UNTRUSTED
    assert h.out() == {}

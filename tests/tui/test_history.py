from pathlib import Path

from textual.widgets import OptionList

from agentforge.core.config import RunConfig
from agentforge.core.stored import load_run
from agentforge.storage.sqlite import SqliteRunStorage
from agentforge.tui.app import AgentForgeApp
from agentforge.tui.history import describe
from tests.scenarios.harness import KEY, Harness, Script, document, drafted
from tests.scenarios.plans import ONE
from tests.tui.test_tui import SIZE


async def test_old_run_can_be_opened(tmp_path: Path) -> None:
    storage = SqliteRunStorage(tmp_path / "runs.db")
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script, storage=storage)
    await h.finish()

    async def start(*_: object) -> None:
        raise AssertionError("an old run is never started again")

    app = AgentForgeApp(tmp_path, RunConfig(), start, storage, KEY)  # type: ignore[arg-type]

    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await pilot.press("f2")
        await pilot.pause()
        assert app.screen.query_one(OptionList).option_count == 1
        app.screen.query_one(OptionList).focus()
        await pilot.press("home", "enter")
        await pilot.pause()
        shown = str(app.screen.query_one("#stored").render())
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen.query("#task")

    assert "done" in shown and "the task" in shown and "IN_REVIEW → DONE" in shown


async def test_changed_run_is_marked(tmp_path: Path) -> None:
    storage = SqliteRunStorage(tmp_path / "runs.db")
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script, storage=storage)
    await h.finish()
    storage._db.execute("UPDATE entries SET entry = 'x' WHERE position = 3")
    text = describe(load_run(storage, h.run.id, KEY))

    assert "untrusted" in text and "from entry 3" in text

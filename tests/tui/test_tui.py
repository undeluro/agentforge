import asyncio
from collections.abc import Callable
from pathlib import Path

from textual.pilot import Pilot
from textual.widgets import Button, Checkbox, DataTable, Input, Label, TextArea

from agentforge.core.assembly import RunParts
from agentforge.core.config import NetworkConfig, ReviewConfig, RunConfig
from agentforge.core.run import RunStatus
from agentforge.core.subtask_state import ALLOWED_DECISIONS, EscalationReason, HumanDecision
from agentforge.providers.base import ProviderError
from agentforge.storage.memory import InMemoryRunStorage
from agentforge.tui.app import AgentForgeApp
from agentforge.tui.board import BoardScreen
from agentforge.tui.dialogs import DecisionDialog
from agentforge.tui.sanitize import sanitize
from agentforge.tui.view import TuiView
from tests.builders import plan
from tests.fakes.provider import says
from tests.scenarios.harness import KEY, Harness, Script, call, document, drafted, edit, reject
from tests.scenarios.plans import ONE, code

DOWN = ProviderError("no such model", retryable=False)
EMPTY = says('{"goal": "g", "subtasks": []}')
SIZE = (140, 50)


class Bench:
    """The real app around a run on fakes."""

    def __init__(self, tmp_path: Path, script: Script, config: RunConfig | None = None) -> None:
        self.harness: Harness | None = None
        self.budget = 0.0

        async def start(task: str, budget: float, view: TuiView) -> RunParts:
            self.budget = budget
            self.harness = Harness(tmp_path, script, view=view, storage=self.storage)
            return self.harness.parts

        self.storage = InMemoryRunStorage()
        self.app = AgentForgeApp(tmp_path, config or RunConfig(), start, self.storage, KEY)

    @property
    def status(self) -> RunStatus:
        assert self.harness is not None
        return self.harness.run.status

    def text(self, selector: str) -> str:
        return str(self.app.screen.query_one(selector, Label).content)

    async def begin(self, pilot: Pilot[None]) -> None:
        self.app.screen.query_one("#task", TextArea).text = "do it"
        self.app.screen.query_one("#start", Button).press()
        await until(pilot, lambda: self.harness is not None)

    async def dialog(self, pilot: Pilot[None]) -> set[str]:
        await until(pilot, lambda: isinstance(self.app.screen, DecisionDialog))
        await pilot.pause()
        return {b.id or "" for b in self.app.screen.query(Button)} - {"cancel_run"}

    async def press(self, pilot: Pilot[None], button: str) -> None:
        dialog = self.app.screen
        dialog.query_one(f"#{button}", Button).press()
        await until(pilot, lambda: self.app.screen is not dialog)

    async def end(self, pilot: Pilot[None]) -> None:
        await until(
            pilot,
            lambda: isinstance(self.app.screen, BoardScreen) and not self.app.screen.running,
        )
        await pilot.pause()


async def until(pilot: Pilot[None], condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(20):
        while not condition():  # noqa: ASYNC110
            await pilot.pause(0.02)


async def test_start_form_and_board(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    bench = Bench(tmp_path, script)

    async with bench.app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        bench.app.screen.query_one("#start", Button).press()
        await pilot.pause()
        assert "Describe the task" in bench.text("#error")

        bench.app.screen.query_one("#budget", Input).value = "0.25"
        await bench.begin(pilot)
        await bench.end(pilot)
        table = bench.app.screen.query_one(DataTable)

        assert bench.budget == 0.25
        assert bench.status is RunStatus.DONE
        assert str(table.get_cell("s1", "state")) == "DONE"
        assert "IN_REVIEW → DONE" in str(table.get_cell("s1", "history"))
        assert "Transcript verified: yes" in bench.text("#report")
        assert "report.json" in bench.text("#report")


async def test_unsafe_config_requires_confirmation(tmp_path: Path) -> None:
    config = RunConfig(
        network=NetworkConfig(allow=("evil.example",)), review=ReviewConfig(roles=("reviewer",))
    )
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    bench = Bench(tmp_path, script, config)

    async with bench.app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert "evil.example" in bench.text("#unsafe")
        bench.app.screen.query_one("#task", TextArea).text = "do it"
        bench.app.screen.query_one("#start", Button).press()
        await pilot.pause()
        assert bench.harness is None
        assert "Confirm" in bench.text("#error")

        bench.app.screen.query_one("#confirm", Checkbox).value = True
        await bench.begin(pilot)
        await bench.end(pilot)
        assert bench.status is RunStatus.DONE


async def test_reason_not_to_start_is_shown(tmp_path: Path) -> None:
    async def start(*_: object) -> RunParts:
        raise ValueError("Docker is not running")

    app = AgentForgeApp(tmp_path, RunConfig(), start, InMemoryRunStorage(), KEY)

    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.screen.query_one("#task", TextArea).text = "do it"
        app.screen.query_one("#start", Button).press()
        await pilot.pause()
        await pilot.pause()
        assert "Docker is not running" in str(app.screen.query_one("#error", Label).content)
        assert not app.screen.query_one("#start", Button).disabled


async def test_escalations_offer_only_allowed_decisions(tmp_path: Path) -> None:
    script = Script(
        planner=[EMPTY, EMPTY, drafted(ONE)],
        worker__s1=[DOWN, DOWN, *(t for i in range(4) for t in document("a.md", f"{i}"))],
        reviewer__s1=[DOWN, DOWN, *(reject(f"no {i}") for i in range(3))],
    )
    bench = Bench(tmp_path, script)

    async with bench.app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await bench.begin(pilot)
        assert await bench.dialog(pilot) == {"retry", "abort"}  # no valid plan
        await bench.press(pilot, "retry")

        for reason, answer in (
            (EscalationReason.WORKER_FAILED, HumanDecision.RETRY),
            (EscalationReason.REVIEW_FAILED, HumanDecision.RETRY),
            (EscalationReason.REVIEW_LIMIT, HumanDecision.ONE_MORE_ROUND),
        ):
            assert await bench.dialog(pilot) == set(ALLOWED_DECISIONS[reason])
            focused = bench.app.focused
            assert focused is not None and focused.id == "abort"
            await bench.press(pilot, answer)

        await bench.end(pilot)
        assert bench.status is RunStatus.DONE


async def test_cancel_stops_the_run(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(plan(code("s1", "a.txt")))], worker__s1=[call("shell", command="sleep 60")]
    )
    bench = Bench(tmp_path, script)

    async with bench.app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await bench.begin(pilot)
        await until(pilot, lambda: bool(script.seen["worker/s1"]))
        await pilot.press("c")
        await until(pilot, lambda: bool(bench.app.screen.query("#yes")))
        bench.app.screen.query_one("#yes", Button).press()
        await bench.end(pilot)

        assert bench.status is RunStatus.CANCELLED
        assert "Nothing was exported" in bench.text("#report")


async def test_quit_stops_the_run_first(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(plan(code("s1", "a.txt")))], worker__s1=[call("shell", command="sleep 60")]
    )
    bench = Bench(tmp_path, script)

    async with bench.app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await bench.begin(pilot)
        await until(pilot, lambda: bool(script.seen["worker/s1"]))
        await pilot.press("ctrl+q")

    assert bench.status is RunStatus.CANCELLED
    assert bench.harness is not None and bench.harness.sandbox.live == set()


async def test_report_names_flagged_files_and_the_command(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(plan(code("s1", "Makefile")))], worker__s1=edit("Makefile", "all:\n")
    )
    bench = Bench(tmp_path, script)

    async with bench.app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await bench.begin(pilot)
        await bench.end(pilot)
        report = bench.text("#report")

    assert "can run code" in report and "  Makefile" in report
    assert "git -C " in report and "run.patch" in report


def test_tui_sanitizes_control_chars() -> None:
    assert sanitize("a\x1b[2Jb\x07\r\n\tc\u202ed\u200be\x9b") == "a[2Jb\n\tcde"


async def test_model_text_cannot_use_markup(tmp_path: Path) -> None:
    evil = plan(ONE.subtasks[0].model_copy(update={"title": "[bold]x[/] \x1b[31mred"}))
    script = Script(planner=[drafted(evil)], worker__s1=document("a.md", "text"))
    bench = Bench(tmp_path, script)

    async with bench.app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await bench.begin(pilot)
        await bench.end(pilot)
        title = bench.app.screen.query_one(DataTable).get_cell("s1", "title")

    assert str(title) == "[bold]x[/] [31mred"

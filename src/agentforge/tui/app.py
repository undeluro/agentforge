from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import ClassVar

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Footer, Input, Label, TextArea

from agentforge.core.assembly import RunParts
from agentforge.core.config import Limits, RunConfig
from agentforge.core.stored import StoredRun, load_run
from agentforge.storage.base import RunStorage
from agentforge.tui.board import BoardScreen
from agentforge.tui.history import HistoryScreen
from agentforge.tui.sanitize import sanitize
from agentforge.tui.view import TuiView

StartRun = Callable[[str, float, TuiView], Awaitable[RunParts]]


class StartScreen(Screen[None]):
    """Asks for the task and the budget, and for a confirmation of unusual settings."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("f2", "history", "Old runs")]

    def __init__(
        self, folder: Path, config: RunConfig, start: StartRun, storage: RunStorage, hmac_key: bytes
    ) -> None:
        super().__init__()
        self._storage = storage
        self._hmac_key = hmac_key
        self._folder = folder
        self._differences = config.unsafe_differences()
        self._start = start

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Label(f"Folder: {sanitize(str(self._folder))}", markup=False)
            yield Label("Task", classes="title")
            yield TextArea(id="task")
            yield Label("Budget in USD", classes="title")
            yield Input(str(Limits().run_usd), id="budget", type="number")

            if self._differences:
                yield Label("agentforge.toml in this folder changes the safe defaults:")
                yield Label(sanitize("\n".join(self._differences)), id="unsafe", markup=False)
                yield Checkbox("I have read them and want to use them", id="confirm")

            yield Button("Start", id="start", variant="primary")
            yield Label("", id="error", markup=False)

        yield Footer()

    def action_history(self) -> None:
        def open_run(run_id: str) -> StoredRun:
            return load_run(self._storage, run_id, self._hmac_key)

        self.app.push_screen(HistoryScreen(self._storage.run_ids(), open_run))

    async def on_button_pressed(self) -> None:
        task = self.query_one("#task", TextArea).text.strip()

        if problem := self._problem(task):
            self._show_error(problem)
            return

        button = self.query_one("#start", Button)
        button.disabled = True
        self._show_error("Starting…")
        view = TuiView()

        try:
            parts = await self._start(task, float(self.query_one("#budget", Input).value), view)
        except Exception as error:  # every reason not to start is shown to the user
            self._show_error(str(error) or repr(error))
            button.disabled = False
            return

        self.app.switch_screen(BoardScreen(parts, view))

    def _problem(self, task: str) -> str | None:
        if not task:
            return "Describe the task first."

        try:
            budget = float(self.query_one("#budget", Input).value)
        except ValueError:
            budget = 0

        if not 0 < budget < float("inf"):
            return "The budget must be a number over 0."

        if self._differences and not self.query_one("#confirm", Checkbox).value:
            return "Confirm the settings of agentforge.toml first."

        return None

    def _show_error(self, text: str) -> None:
        self.query_one("#error", Label).update(sanitize(text))


class AgentForgeApp(App[None]):
    TITLE = "AgentForge"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [Binding("ctrl+q", "quit", "Quit", priority=True)]
    CSS = """
    .title { text-style: bold; margin-top: 1; }
    #task { height: 8; }
    #error { color: $error; margin-top: 1; }
    #unsafe { color: $warning; margin: 1 2; }
    #start { margin-top: 1; }
    #status { background: $panel; width: 100%; padding: 0 1; }
    #board { height: auto; max-height: 50%; }
    #runs { height: 40%; }
    #end { height: auto; max-height: 50%; border: round $primary; padding: 0 1; }
    #log { height: 1fr; }
    ModalScreen { align: center middle; }
    .dialog { width: 90; height: auto; max-height: 80%; border: thick $warning; padding: 1 2; }
    .dialog VerticalScroll { height: auto; max-height: 20; margin: 1 0; }
    .dialog Label { width: 100%; }
    .buttons { height: auto; margin-top: 1; }
    .buttons Button { margin-right: 2; }
    """

    def __init__(
        self, folder: Path, config: RunConfig, start: StartRun, storage: RunStorage, hmac_key: bytes
    ) -> None:
        super().__init__()
        self._first = StartScreen(folder, config, start, storage, hmac_key)

    def on_mount(self) -> None:
        self.push_screen(self._first)

    async def action_quit(self) -> None:
        for screen in self.screen_stack:
            if isinstance(screen, BoardScreen):
                await screen.stop()

        self.exit()

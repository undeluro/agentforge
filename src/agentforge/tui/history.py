from collections.abc import Callable
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Label, OptionList
from textual.widgets.option_list import Option

from agentforge.core.stored import StoredRun
from agentforge.tui.sanitize import sanitize

OpenRun = Callable[[str], StoredRun]


class HistoryScreen(Screen[None]):
    """Old runs, to look at only. Each one is verified when it is opened."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, run_ids: list[str], open_run: OpenRun) -> None:
        super().__init__()
        self._run_ids = run_ids
        self._open_run = open_run

    def compose(self) -> ComposeResult:
        yield Label("Old runs, the newest first" if self._run_ids else "There are no old runs.")
        yield OptionList(*(Option(id, id=id) for id in self._run_ids), id="runs")

        with VerticalScroll():
            yield Label("", id="stored", markup=False)

        yield Footer()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        stored = self._open_run(str(event.option.id))
        self.query_one("#stored", Label).update(Text(sanitize(describe(stored))))


def describe(stored: StoredRun) -> str:
    run, chain = stored.run, stored.chain
    lines = [f"Run {run.id}: {run.status.replace('_', ' ')}"]

    if chain.ok:
        lines += [f"Started: {run.created_at:%Y-%m-%d %H:%M} UTC", f"Task: {run.task}"]
    else:
        lines += [
            f"The transcript is not complete or was changed, from entry {chain.first_broken}."
        ]
        lines += ["Do not trust what is shown here."]

    for s in stored.board.subtasks:
        lines += ["", f"{s.id} {s.title}: {s.state}", f"  {' → '.join(s.history)}"]
        lines += [f"  {s.summary}"] if s.summary else []

    return "\n".join(lines)

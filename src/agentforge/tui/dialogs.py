from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Label

from agentforge.core.subtask_state import HumanDecision
from agentforge.tui.sanitize import sanitize

LABELS = {
    HumanDecision.RETRY: "Try again",
    HumanDecision.ABORT: "Give up",
    HumanDecision.AMEND: "Plan a fix",
    HumanDecision.ONE_MORE_ROUND: "One more round",
    HumanDecision.ALLOW: "Allow once",
    HumanDecision.DENY: "Deny",
}
SAFE = (HumanDecision.ABORT, HumanDecision.DENY)
CANCEL_RUN = "cancel_run"


class DecisionDialog(ModalScreen[HumanDecision | None]):
    """One question of the core. Returns the decision, or None to cancel the whole run."""

    def __init__(self, title: str, details: str, choices: tuple[HumanDecision, ...]) -> None:
        super().__init__()
        self._title = title
        self._details = details
        self._choices = choices

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(sanitize(self._title), markup=False, classes="title")

            with VerticalScroll():
                yield Label(sanitize(self._details), markup=False, id="details")

            with Horizontal(classes="buttons"):
                for choice in self._choices:
                    yield Button(LABELS[choice], id=choice.value)

                yield Button("Cancel the run", id=CANCEL_RUN, variant="error")

    def on_mount(self) -> None:
        # A key pressed by accident must not allow anything.
        safe = next(c for c in self._choices if c in SAFE)
        self.query_one(f"#{safe.value}", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        chosen = event.button.id or CANCEL_RUN
        self.dismiss(None if chosen == CANCEL_RUN else HumanDecision(chosen))


class ConfirmDialog(ModalScreen[bool]):
    def __init__(self, question: str) -> None:
        super().__init__()
        self._question = question

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._question, markup=False, classes="title")

            with Horizontal(classes="buttons"):
                yield Button("No", id="no")
                yield Button("Yes", id="yes", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

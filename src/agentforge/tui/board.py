import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Label, RichLog

from agentforge.core.assembly import RunParts
from agentforge.core.blackboard import SubtaskEntry
from agentforge.core.events import Event, EventType
from agentforge.core.run import Run
from agentforge.core.subtask_state import ALLOWED_DECISIONS, EscalationReason, HumanDecision
from agentforge.security.budget import Metric
from agentforge.security.errors import IllegalTransition
from agentforge.tui.dialogs import ConfirmDialog, DecisionDialog
from agentforge.tui.report import final_report
from agentforge.tui.sanitize import sanitize
from agentforge.tui.view import TuiView

REASONS = {
    EscalationReason.WORKER_FAILED: "The worker failed again.",
    EscalationReason.BLOCKED: "It is blocked by a defect in a finished subtask.",
    EscalationReason.REVIEW_FAILED: "The reviewer failed twice. The result is still there.",
    EscalationReason.REVIEW_LIMIT: "The reviewer rejected every round.",
}
STATE_COLUMN, ROUNDS_COLUMN, HISTORY_COLUMN = "state", "rounds", "history"


@dataclass(frozen=True)
class Question:
    """Something only the user can decide."""

    key: str
    title: str
    details: str
    choices: tuple[HumanDecision, ...]
    answer: Callable[[HumanDecision], None]


class BoardScreen(Screen[None]):
    """The task board. It only reads the core and sends decisions."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("c", "cancel_run", "Cancel the run")]

    def __init__(self, parts: RunParts, view: TuiView) -> None:
        super().__init__()
        self._parts = parts
        self._view = view
        self._run: asyncio.Task[Run] | None = None
        self._asking = False
        # The core handles an answer a little later; until then the question still looks open.
        self._answered: set[str] = set()

    def compose(self) -> ComposeResult:
        yield Label("", id="status", markup=False)
        yield DataTable(id="board", cursor_type="none")

        with VerticalScroll(id="end"):
            yield Label("", id="report", markup=False)

        yield RichLog(id="log", markup=False, wrap=True, max_lines=2000)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)

        for key in ("subtask", "title", "role", STATE_COLUMN, ROUNDS_COLUMN, HISTORY_COLUMN):
            table.add_column(key, key=key)

        self.query_one("#end").display = False
        self._view.connect(self._on_core_event)
        self._parts.approvals.listen(self._look_for_questions)
        self._run = asyncio.create_task(self._parts.orchestrator.start_run())
        self._run.add_done_callback(self._on_end)
        self.set_interval(1, self._show_status)

    @property
    def running(self) -> bool:
        return self._run is not None and not self._run.done()

    async def stop(self) -> None:
        """Cancels the run and waits until every container is gone."""
        if self._run is not None and self.running:
            self._parts.orchestrator.cancel()
            await asyncio.wait({self._run})

    def action_cancel_run(self) -> None:
        if not self.running or self._asking:
            return

        def answered(yes: bool | None) -> None:
            self._asking = False

            if yes:
                self._cancel()

            self._look_for_questions()

        self._asking = True
        self.app.push_screen(ConfirmDialog("Cancel the run? Nothing will be exported."), answered)

    def _cancel(self) -> None:
        if self.running:
            self._parts.orchestrator.cancel()

    def _on_core_event(self, e: Event) -> None:
        if e.type is EventType.PROGRESS:
            self._write(f"{e.payload['agent']}: {e.payload['text']}")
        else:
            about = (e.subtask_id, e.payload.get("status"), e.payload.get("reason"))
            self._write(" ".join(["—", e.type, *(str(a) for a in about if a)]))

        self._show_board()
        self._show_status()
        # The state changes before the core has handled the event, so the question comes after it.
        self.call_later(self._look_for_questions)

    def _write(self, line: str) -> None:
        self.query_one(RichLog).write(Text(sanitize(line)))

    def _show_board(self) -> None:
        table = self.query_one(DataTable)

        for s in self._parts.orchestrator.board.snapshot().subtasks:
            state = f"{s.state} ({s.escalation})" if s.escalation else s.state
            history = " → ".join(s.history)

            if s.id not in table.rows:
                cells = (s.id, s.title, s.role, state, str(s.review_rounds), history)
                table.add_row(*(Text(sanitize(c)) for c in cells), key=s.id)
                continue

            table.update_cell(s.id, STATE_COLUMN, Text(state), update_width=True)
            table.update_cell(s.id, ROUNDS_COLUMN, Text(str(s.review_rounds)))
            table.update_cell(s.id, HISTORY_COLUMN, Text(history), update_width=True)

    def _show_status(self) -> None:
        budget = self._parts.budget
        used, limits = budget.run.used, budget.run.limits
        status = self._parts.orchestrator.run.status.replace("_", " ")
        parts = [
            f"Run {self._parts.orchestrator.run.id}: {status}",
            f"USD {used.get(Metric.COST_USD, 0):.4f} of {limits[Metric.COST_USD]:.2f}",
            f"{used.get(Metric.TOKENS, 0):.0f} of {limits[Metric.TOKENS]:.0f} tokens",
            f"{used.get(Metric.MODEL_CALLS, 0):.0f} of {limits[Metric.MODEL_CALLS]:.0f} calls",
        ]

        if self.running:
            left = max(int(budget.time_left()), 0)
            paused = " (paused)" if budget.is_paused() else ""
            parts.append(f"{left // 60}:{left % 60:02} left{paused}")

        self.query_one("#status", Label).update(" · ".join(parts))

    def _look_for_questions(self) -> None:
        if self._asking or not self.running:
            return

        question = next((q for q in self._questions() if q.key not in self._answered), None)

        if question is None:
            return

        def answered(d: HumanDecision | None) -> None:
            self._asking = False

            if d is None:
                self._cancel()
                return

            self._answered.add(question.key)

            try:
                question.answer(d)
            except (IllegalTransition, KeyError):
                self._write("this question is no longer open")

            self.call_later(self._look_for_questions)

        self._asking = True
        dialog = DecisionDialog(question.title, question.details, question.choices)
        self.app.push_screen(dialog, answered)

    def _questions(self) -> Iterator[Question]:
        approvals, orchestrator = self._parts.approvals, self._parts.orchestrator

        for item in approvals.pending():
            yield Question(
                item.id,
                f"Agent {item.agent_id} wants to run {item.command}",
                f"Target: {item.target}\nThe answer is valid for this one call.",
                (HumanDecision.ALLOW, HumanDecision.DENY),
                lambda d, id=item.id: approvals.resolve(id, d),  # type: ignore[misc]
            )

        if orchestrator.plan_failed:
            yield Question(
                f"plan:{len(orchestrator.plan_failures)}",
                "There is no valid plan",
                orchestrator.plan_failures[-1],
                (HumanDecision.RETRY, HumanDecision.ABORT),
                lambda d: orchestrator.resolve(None, d),
            )

        for s in orchestrator.board.entries():
            if s.escalation is not None:
                yield Question(
                    f"{s.id}:{len(s.history)}",
                    f"{s.id} needs a decision: {s.title}",
                    _details(s, s.escalation),
                    ALLOWED_DECISIONS[s.escalation],
                    lambda d, id=s.id: orchestrator.resolve(id, d),  # type: ignore[misc]
                )

    def _on_end(self, run: asyncio.Task[Run]) -> None:
        if run.cancelled() or not self.is_attached:
            return

        if error := run.exception():
            text = f"The result could not be written: {error}"
        else:
            orchestrator, workspace = self._parts.orchestrator, self._parts.workspace
            text = final_report(run.result(), orchestrator.exported, workspace.folder_changed())

        self.query_one("#report", Label).update(sanitize(text))
        self.query_one("#end").display = True
        self._show_board()
        self._show_status()


def _details(s: SubtaskEntry, reason: EscalationReason) -> str:
    lines = [REASONS[reason]]

    if reason is EscalationReason.BLOCKED and s.finding:
        lines += ["", "What the worker found:", s.finding]

    if reason is EscalationReason.REVIEW_LIMIT and s.feedback:
        lines += ["", "Last review:", s.feedback[-1]]

    if s.failure and reason in (EscalationReason.WORKER_FAILED, EscalationReason.REVIEW_FAILED):
        lines += ["", s.failure]

    return "\n".join(lines)

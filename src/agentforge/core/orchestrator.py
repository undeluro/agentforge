import asyncio
import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentforge.core.blackboard import Blackboard, SubtaskEntry
from agentforge.core.config import Limits, RunConfig
from agentforge.core.events import Event, EventBus, EventType, Observer, StopReason
from agentforge.core.launcher import AgentLauncher
from agentforge.core.mediator import Mediator
from agentforge.core.report import build_report
from agentforge.core.run import Run, RunStatus
from agentforge.core.subtask_state import (
    ALLOWED_DECISIONS,
    Blocked,
    Done,
    Escalated,
    EscalationReason,
    HumanDecision,
    InProgress,
    InReview,
    Retry,
)
from agentforge.planning.plan import SubtaskSpec
from agentforge.planning.strategy import DecompositionStrategy, PlanFailed
from agentforge.planning.validation import PlanRules, check_fix, sinks
from agentforge.process.supervisor import AgentFailed, AgentSupervisor
from agentforge.sandbox.base import SandboxError
from agentforge.security.budget import BudgetGuard
from agentforge.security.errors import IllegalTransition, RunStopped
from agentforge.security.transcript import RUN_END, TranscriptStore
from agentforge.storage.base import RunStorage
from agentforge.workspace.export import export
from agentforge.workspace.workspace import Workspace

log = logging.getLogger(__name__)

PLAN = "plan"
FINAL_EVENTS = {
    EventType.SUBTASK_DONE,
    EventType.SUBTASK_CANCELLED,
    EventType.SUBTASK_BUDGET_EXCEEDED,
}


@dataclass(frozen=True)
class RunRequest:
    folder: Path
    task: str
    limits: Limits = field(default_factory=Limits)
    config: RunConfig = field(default_factory=RunConfig)


@dataclass(frozen=True)
class _Crash:
    error: BaseException


class Orchestrator(Observer):
    """Plain code that drives a run. Events come one at a time from one queue."""

    critical = True

    def __init__(
        self,
        *,
        run: Run,
        request: RunRequest,
        bus: EventBus,
        board: Blackboard,
        strategy: DecompositionStrategy,
        rules: Callable[[], PlanRules],
        launcher: AgentLauncher,
        supervisor: AgentSupervisor,
        mediator: Mediator,
        workspace: Workspace,
        budget: BudgetGuard,
        transcript: TranscriptStore,
        storage: RunStorage,
        out: Path,
    ) -> None:
        self.run = run
        self.board = board
        self.exported: list[Path] = []
        self.plan_failures: list[str] = []
        self._limits = request.limits
        self._review_roles = request.config.review.roles
        self._bus = bus
        self._strategy = strategy
        self._rules = rules
        self._launcher = launcher
        self._supervisor = supervisor
        self._mediator = mediator
        self._workspace = workspace
        self._budget = budget
        self._transcript = transcript
        self._storage = storage
        self._out = out

        self._queue: asyncio.Queue[Event | _Crash] = asyncio.Queue()
        self._tasks: dict[str, set[asyncio.Task[None]]] = {}
        self._planning = True
        self._plan_failed = False
        self._ended: RunStatus | None = None
        self._amendments_left = request.limits.max_amendments
        self._amending: dict[str, list[str]] = {}
        self._fixes: dict[str, list[str]] = {}

    # -- called from outside -------------------------------------------------

    async def start_run(self) -> Run:
        """Runs to the end. An unexpected error stops every container and exports nothing."""
        try:
            with self._bus.critical(self.run.id):
                self._transcript.append(
                    {"kind": "run_start", "run": self.run.model_dump(mode="json")}
                )

            self._spawn(PLAN, self._plan())
            self._spawn("timer", self._watch_time())
            await self._loop()
        except Exception:
            log.exception("the run is stopped by an error in the orchestrator")
            self._stop(StopReason.OBSERVER_FAILED)
        finally:
            await self._cancel_everything()

        self._finish_run()
        return self.run

    def on_event(self, e: Event) -> None:
        self._queue.put_nowait(e)

    def resolve(self, subtask: str | None, d: HumanDecision) -> None:
        """A decision of the user, for an escalated subtask or (None) for a failed plan."""
        if not self._is_allowed(subtask, d):
            raise IllegalTransition(f"{d} is not possible for {subtask or 'the plan'} now")

        event = Event(EventType.HUMAN_DECISION, self.run.id, subtask, {"decision": d})
        self._bus.publish(event)

    def cancel(self) -> None:
        self._bus.stop_run(self.run.id, StopReason.USER_CANCEL)

    @property
    def plan_failed(self) -> bool:
        return self._plan_failed

    # -- the run loop --------------------------------------------------------

    async def _loop(self) -> None:
        while self._ended is None:
            item = await self._queue.get()

            if isinstance(item, _Crash):
                raise item.error

            self._handle(item)
            self.step()

    def step(self) -> None:
        """Cancels what can never run, starts what is ready, sets the status of the run."""
        if self._ended is not None:
            return

        while stopped := self.board.stopped_dependents():
            for s in stopped:
                self._cancel_tasks(s.id)
                s.cancel()

        for s in self.board.ready_subtasks():
            s.start()
            self._spawn(s.id, self._work(s))

        # A state changes before its event is handled, so the end is judged on an empty queue.
        if self._queue.empty():
            self._set_status(self._next_status())

    def _next_status(self) -> RunStatus:
        entries = self.board.entries()
        active = [
            s for s in entries if isinstance(s.state, InProgress | Retry | InReview | Blocked)
        ]

        if self._planning or active:
            return RunStatus.RUNNING

        if self._plan_failed or any(isinstance(s.state, Escalated) for s in entries):
            return RunStatus.WAITING_FOR_HUMAN

        if entries and all(isinstance(s.state, Done) for s in entries):
            return RunStatus.DONE

        return RunStatus.CANCELLED

    def _set_status(self, status: RunStatus) -> None:
        if status not in (RunStatus.RUNNING, RunStatus.WAITING_FOR_HUMAN):
            self._ended = status
        elif status is not self.run.status:
            self.run.status = status
            self._publish_status()

    def _handle(self, e: Event) -> None:
        if e.type is EventType.RUN_STOP:
            self._stop(StopReason(e.payload["reason"]))
            return

        if e.subtask_id is None:
            if e.type is EventType.HUMAN_DECISION:
                self._on_plan_decision(HumanDecision(e.payload["decision"]))

            return

        s = self.board.get(e.subtask_id)

        if s.state.final and e.type not in FINAL_EVENTS:
            self._note("dropped_event", type=e.type, subtask=s.id)
            return

        match e.type:
            case EventType.SUBTASK_IN_REVIEW:
                self._spawn(s.id, self._run_reviews(s))
            case EventType.SUBTASK_DONE:
                self._workspace.accept(s.id)
            case EventType.SUBTASK_REJECTED if isinstance(s.state, InProgress):
                self._spawn(s.id, self._work(s))
            case EventType.SUBTASK_BLOCKED:
                self._on_blocked(s)
            case EventType.AMENDMENT_READY:
                self._on_amendment(SubtaskSpec.model_validate(e.payload["fix"]), s)
            case EventType.AMENDMENT_FAILED:
                self._give_up_amendment(s)
            case EventType.SUBTASK_FAILED:
                self._on_failed(s, e.payload["reason"])
            case EventType.HUMAN_DECISION:
                self._on_decision(s, HumanDecision(e.payload["decision"]))
            case _:
                pass

    # -- reactions -----------------------------------------------------------

    def _on_failed(self, s: SubtaskEntry, reason: str) -> None:
        s.failure = reason
        s.fail()

        if isinstance(s.state, Retry):
            s.start()
            self._spawn(s.id, self._work(s))

    def _on_decision(self, s: SubtaskEntry, d: HumanDecision) -> None:
        if not self._is_allowed(s.id, d):
            self._note("dropped_event", type=EventType.HUMAN_DECISION, subtask=s.id)
            return

        if d is HumanDecision.AMEND:
            self._amendments_left += 1

        s.decide(d)

        if isinstance(s.state, InProgress):
            self._spawn(s.id, self._work(s))

    def _on_plan_decision(self, d: HumanDecision) -> None:
        if not self._is_allowed(None, d):
            self._note("dropped_event", type=EventType.HUMAN_DECISION, subtask=None)
            return

        self._plan_failed = False
        self._resume_timer(PLAN)

        if d is HumanDecision.ABORT:
            self._ended = RunStatus.CANCELLED
        else:
            self._planning = True
            self._spawn(PLAN, self._plan())

    def _is_allowed(self, subtask: str | None, d: HumanDecision) -> bool:
        if subtask is None:
            return self._plan_failed and d in (HumanDecision.RETRY, HumanDecision.ABORT)

        reason = self.board.get(subtask).escalation
        return reason is not None and d in ALLOWED_DECISIONS[reason]

    def _on_blocked(self, s: SubtaskEntry) -> None:
        cause = _blocked_by(s)
        new_fixes = [f for f in self._fixes.get(cause, []) if f not in s.depends_on]

        if new_fixes:
            self.board.depend_on_fix(s.id, new_fixes[-1])
        elif cause in self._amending:
            self._amending[cause].append(s.id)
        elif self._amendments_left > 0:
            self._amendments_left -= 1
            self._amending[cause] = [s.id]
            self._spawn(s.id, self._amend(s))
        else:
            s.escalate(EscalationReason.BLOCKED)

    def _on_amendment(self, fix: SubtaskSpec, s: SubtaskEntry) -> None:
        cause = _blocked_by(s)
        waiting = self._amending[cause]
        fixes = sum(map(len, self._fixes.values()))
        errors = check_fix(self.board.plan(), fix, waiting, cause, self._rules(), fixes)

        if errors:
            self._note("amendment_refused", subtask=s.id, reason="; ".join(map(str, errors)))
            self._give_up_amendment(s)
            return

        del self._amending[cause]
        self._fixes.setdefault(cause, []).append(fix.id)
        self.board.add_fix(fix, waiting)

    def _give_up_amendment(self, s: SubtaskEntry) -> None:
        for id in self._amending.pop(_blocked_by(s)):
            self.board.get(id).escalate(EscalationReason.BLOCKED)

    def _stop(self, reason: StopReason) -> None:
        over_budget = reason is StopReason.BUDGET
        self._ended = RunStatus.BUDGET_EXCEEDED if over_budget else RunStatus.CANCELLED

        for key in list(self._tasks):
            self._cancel_tasks(key)

        for s in self.board.entries():
            if not s.state.final:
                s.exceed() if over_budget else s.cancel()

    # -- background work -----------------------------------------------------

    async def _plan(self) -> None:
        try:
            plan = await self._strategy.decompose(self.run.task)
        except PlanFailed as error:
            self._planning = False
            self._plan_failed = True
            self.plan_failures.append(str(error))
            self._note("plan_failed", reason=str(error))

            with self._bus.critical(self.run.id):
                self._budget.pause_timer(PLAN)
        else:
            self._planning = False
            self.board.add_subtasks(plan)

        self.step()

    async def _work(self, s: SubtaskEntry) -> None:
        try:
            await self._launcher.run_worker(s)
        except AgentFailed as error:
            payload = {"reason": str(error)}
            self._bus.publish(Event(EventType.SUBTASK_FAILED, self.run.id, s.id, payload))

    async def _run_reviews(self, s: SubtaskEntry) -> None:
        """One round: every reviewer role looks at the same candidate at the same time."""
        round = self._mediator.open_round(s, self._review_roles)
        reviews = {asyncio.create_task(self._review(role, s, round)) for role in self._review_roles}
        decided = asyncio.create_task(round.decided.wait())
        waiting: set[asyncio.Task[Any]] = {*reviews, decided}

        try:
            while not round.decided.is_set():
                done, waiting = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)

                for task in done:
                    task.result()
        except AgentFailed as error:
            if not round.decided.is_set():
                round.decided.set()
                self._note("review_failed", subtask=s.id, reason=str(error))
                s.failure = str(error)
                s.fail()
        finally:
            for task in (*reviews, decided):
                task.cancel()

            await asyncio.gather(*reviews, decided, return_exceptions=True)

    async def _review(self, role: str, s: SubtaskEntry, round: Any) -> None:
        try:
            await self._launcher.run_reviewer(role, round)
        except AgentFailed as error:
            self._note("reviewer_restarted", subtask=s.id, role=role, reason=str(error))
            await self._launcher.run_reviewer(role, round)

    async def _amend(self, s: SubtaskEntry) -> None:
        try:
            fix = await self._strategy.amend(self.board.plan(), s)
        except PlanFailed as error:
            failure = {"reason": str(error)}
            self._bus.publish(Event(EventType.AMENDMENT_FAILED, self.run.id, s.id, failure))
        else:
            ready = {"fix": fix.model_dump(mode="json")}
            self._bus.publish(Event(EventType.AMENDMENT_READY, self.run.id, s.id, ready))

    async def _watch_time(self) -> None:
        while (left := self._budget.time_left()) > 0:  # noqa: ASYNC110 - the timer can be paused
            await asyncio.sleep(min(left, 1.0))

        self._bus.stop_run(self.run.id, StopReason.BUDGET, "run limit: wall_time")

    # -- tasks, notes, end ---------------------------------------------------

    def _spawn(self, key: str, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.setdefault(key, set()).add(task)

        def finished(t: asyncio.Task[None]) -> None:
            self._tasks[key].discard(t)

            if t.cancelled() or (error := t.exception()) is None:
                return

            # RunStopped is only the echo of a RUN_STOP that is already in the queue.
            if not isinstance(error, RunStopped):
                self._queue.put_nowait(_Crash(error))

        task.add_done_callback(finished)

    def _cancel_tasks(self, key: str) -> None:
        for task in self._tasks.get(key, ()):
            task.cancel()

    async def _cancel_everything(self) -> None:
        tasks = [t for group in self._tasks.values() for t in group]

        for task in tasks:
            task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)

        try:
            await self._supervisor.close()
        except SandboxError:
            log.exception("containers of the run may be left")

    def _resume_timer(self, question: str) -> None:
        with self._bus.critical(self.run.id):
            self._budget.resume_timer(question)

    def _note(self, kind: str, **data: Any) -> None:
        with self._bus.critical(self.run.id):
            self._transcript.append({"kind": kind, **data})

    def _publish_status(self) -> None:
        payload = {"status": self.run.status}
        self._bus.publish(Event(EventType.RUN_STATUS, self.run.id, payload=payload))

    def _finish_run(self) -> None:
        """Verifies the transcript, closes it and exports, but only a finished and trusted run."""
        assert self._ended is not None
        self.run.status = self._ended

        try:
            chain = self._transcript.verify_chain()

            if not chain.ok:
                self.run.status = RunStatus.UNTRUSTED

            self._publish_status()
            board = self.board.snapshot()
            self._storage.save_board(self.run.id, board)
            self._transcript.append(
                {"kind": RUN_END, "status": self.run.status, "board": board.model_dump(mode="json")}
            )
        except Exception:
            log.exception("the transcript could not be closed")
            self.run.status = (
                RunStatus.CANCELLED if self.run.status is RunStatus.DONE else self.run.status
            )

        if self.run.status is RunStatus.DONE:
            report = build_report(
                self.run, self.board, self._workspace, self._mediator, self._budget, chain
            )
            sink = sinks(self.board.plan())[0]
            self.exported = export(self._workspace, self.run, sink, report, self._out)


def _blocked_by(s: SubtaskEntry) -> str:
    assert s.result is not None and s.result.blocked_by is not None
    return s.result.blocked_by

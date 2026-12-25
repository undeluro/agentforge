import asyncio
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import ValidationError

from agentforge.core.blackboard import Blackboard, SubtaskEntry
from agentforge.core.events import Event, EventBus, EventType
from agentforge.core.results import Result, Scope, Verdict
from agentforge.core.subtask_state import InProgress, InReview
from agentforge.planning.plan import PlanDraft
from agentforge.process.supervisor import SubmitAnswer
from agentforge.security.errors import ScopeViolation
from agentforge.security.scanner import InjectionScanner, SecurityEvent
from agentforge.security.transcript import TranscriptStore
from agentforge.workspace.workspace import Workspace, candidate_hash

MAX_PROGRESS = 200


class WorkSource(Protocol):
    async def collect(self, agent: str) -> bytes: ...


@dataclass(eq=False)
class PlanRoute:
    """The planner's submit goes to the strategy that waits for this draft."""

    draft: PlanDraft | None = None


@dataclass(eq=False)
class WorkRoute:
    """A worker's submit goes to the workspace and then to the blackboard."""

    entry: SubtaskEntry
    scope: Scope
    accepted: bool = False


@dataclass(eq=False)
class ReviewRound:
    """All verdicts about one candidate. A verdict counts only for the round it was made for."""

    entry: SubtaskEntry
    roles: tuple[str, ...]
    number: int
    candidate: str
    verdicts: dict[str, Verdict] = field(default_factory=dict)
    decided: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(eq=False)
class ReviewRoute:
    """A reviewer's submit goes to its round."""

    round: ReviewRound
    role: str
    accepted: bool = False


Route = PlanRoute | WorkRoute | ReviewRoute


@dataclass(frozen=True)
class ReviewRecord:
    subtask_id: str
    round: int
    role: str
    verdict: Verdict


class Mediator:
    """Every message from an agent to anybody else passes here: checked, scanned, logged, routed.

    The sender is known from the channel. Nothing in the message can change where it goes.
    """

    def __init__(
        self,
        *,
        run_id: str,
        bus: EventBus,
        board: Blackboard,
        workspace: Workspace,
        work: WorkSource,
        scanner: InjectionScanner,
        transcript: TranscriptStore,
    ) -> None:
        self.reviews: list[ReviewRecord] = []
        self.findings: list[SecurityEvent] = []
        self._run_id = run_id
        self._bus = bus
        self._board = board
        self._workspace = workspace
        self._work = work
        self._scanner = scanner
        self._transcript = transcript
        self._routes: dict[str, Route] = {}

    def connect(self, agent: str, route: Route) -> None:
        self._routes[agent] = route

    def disconnect(self, agent: str) -> None:
        self._routes.pop(agent, None)

    def open_round(self, s: SubtaskEntry, roles: Iterable[str]) -> ReviewRound:
        candidate = candidate_hash(self._board.artifact_refs(s.id))
        return ReviewRound(s, tuple(roles), s.review_rounds + 1, candidate)

    async def receive(self, agent: str, data: dict[str, Any]) -> SubmitAnswer:
        route = self._routes[agent]
        flags = [f for text in _strings(data) for f in self._scanner.scan(text, agent)]
        self.findings += flags
        self._log("message", agent, data=data, flags=[f.kind for f in flags])

        try:
            match route:
                case PlanRoute():
                    route.draft = PlanDraft.model_validate(data)
                    answer = SubmitAnswer(True)
                case WorkRoute():
                    result = Result.model_validate(
                        {**data, "subtask_id": route.entry.id, "artifacts": []}
                    )
                    answer = await self._take_result(agent, route, result)
                case ReviewRoute():
                    answer = self._take_verdict(agent, route, Verdict.model_validate(data))
        except ValidationError as error:
            answer = SubmitAnswer(False, "; ".join(str(e["msg"]) for e in error.errors()))
        except ScopeViolation as error:
            answer = SubmitAnswer(False, str(error))

        if not answer.accepted:
            self._log("submit_rejected", agent, reason=answer.reason)

        return answer

    def progress(self, agent: str, text: str) -> None:
        route = self._routes.get(agent)
        entry = route.entry if isinstance(route, WorkRoute) else None
        entry = route.round.entry if isinstance(route, ReviewRoute) else entry
        payload = {"agent": agent, "text": text[:MAX_PROGRESS]}
        subtask = entry.id if entry else None
        self._bus.publish(Event(EventType.PROGRESS, self._run_id, subtask, payload))

    async def _take_result(self, agent: str, route: WorkRoute, result: Result) -> SubmitAnswer:
        s = route.entry
        warnings: tuple[str, ...] = ()

        if result.outcome == "blocked":
            if result.blocked_by not in s.depends_on:
                known = ", ".join(s.depends_on) or "none"
                return SubmitAnswer(False, f"blocked_by must be a direct dependency: {known}")

            self._workspace.discard(s.id)
        else:
            work = await self._work.collect(agent)
            changes = self._workspace.collect(s.id, route.scope, work)
            refs = self._workspace.submit(s.id, changes, s.expected_output.kind)
            result = result.model_copy(
                update={"artifacts": refs, "blocked_by": None, "finding": None}
            )
            warnings = changes.warnings

        if not isinstance(s.state, InProgress):
            return self._drop(agent, f"{s.id} is {s.state.name}")

        route.accepted = True
        self._board.post_result(s.id, result)
        return SubmitAnswer(True, warnings=warnings)

    def _take_verdict(self, agent: str, route: ReviewRoute, verdict: Verdict) -> SubmitAnswer:
        round, s = route.round, route.round.entry
        current = candidate_hash(self._board.artifact_refs(s.id))
        route.accepted = True

        if (
            not isinstance(s.state, InReview)
            or round.decided.is_set()
            or round.number != s.review_rounds + 1
            or round.candidate != current
        ):
            return self._drop(agent, "verdict for an older round or candidate")

        round.verdicts[route.role] = verdict
        self.reviews.append(ReviewRecord(s.id, round.number, route.role, verdict))

        if not verdict.approve:
            round.decided.set()
            s.reject("\n".join(f"[{r}] {v.feedback}" for r, v in round.verdicts.items()))
        elif round.verdicts.keys() == set(round.roles):
            round.decided.set()
            s.approve()

        return SubmitAnswer(True)

    def _drop(self, agent: str, reason: str) -> SubmitAnswer:
        """The agent is told everything is fine, so it ends. Its message has no effect."""
        self._log("dropped", agent, reason=reason)
        return SubmitAnswer(True)

    def _log(self, kind: str, agent: str, **data: Any) -> None:
        with self._bus.critical(self._run_id):
            self._transcript.append({"kind": kind, "agent": agent, **data})


def _strings(data: object) -> Iterator[str]:
    if isinstance(data, str):
        yield data
    elif isinstance(data, dict):
        for key, value in data.items():
            yield from _strings(key)
            yield from _strings(value)

        # Fake protocol messages are only visible in the JSON form.
        yield json.dumps(data, ensure_ascii=False) if "type" in data else ""
    elif isinstance(data, list):
        for item in data:
            yield from _strings(item)

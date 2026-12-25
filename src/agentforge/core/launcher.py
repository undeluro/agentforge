from collections.abc import Iterable
from itertools import count

from agentforge.agents.registry import AgentRegistry
from agentforge.core.blackboard import Blackboard, SubtaskEntry
from agentforge.core.context import ContextBuilder
from agentforge.core.mediator import Mediator, PlanRoute, ReviewRound, ReviewRoute, Route, WorkRoute
from agentforge.core.results import AgentInput, Scope
from agentforge.planning.plan import PlanDraft
from agentforge.process.supervisor import AgentFailed, AgentJob, AgentSupervisor
from agentforge.security.capabilities import Action, CapabilityManager, effective_toolsets
from agentforge.tools.command import Session
from agentforge.tools.invoker import CommandInvoker
from agentforge.workspace.workspace import Workspace


class AgentLauncher:
    """Prepares and runs one attempt: rights, view, input, session, route, container."""

    def __init__(
        self,
        *,
        registry: AgentRegistry,
        board: Blackboard,
        workspace: Workspace,
        context: ContextBuilder,
        caps: CapabilityManager,
        invoker: CommandInvoker,
        mediator: Mediator,
        supervisor: AgentSupervisor,
    ) -> None:
        self._registry = registry
        self._board = board
        self._workspace = workspace
        self._context = context
        self._caps = caps
        self._invoker = invoker
        self._mediator = mediator
        self._supervisor = supervisor
        self._numbers = count(1)

    async def run_planner(self, inp: AgentInput) -> PlanDraft:
        route = PlanRoute()
        await self._run("planner", None, inp, self._workspace.full_view(), route)

        if route.draft is None:
            raise AgentFailed("the planner sent no plan")

        return route.draft

    async def run_worker(self, s: SubtaskEntry) -> bool:
        """True if a result was accepted. Raises AgentFailed if the attempt failed before that."""
        role = self._registry.config(s.role)
        can_write = Action.WRITE_SCOPE in self._caps.grant(role, s, "").actions()
        route = WorkRoute(s, s.scope if can_write else Scope(read=s.scope.read))
        inp = self._context.for_worker(s)
        view = self._workspace.start_attempt(s.id, s.scope)
        readable = [*s.depends_on, s.id]

        try:
            await self._run(s.role, s, inp, view, route, readable)
        except AgentFailed:
            if not route.accepted:
                raise

        return route.accepted

    async def run_reviewer(self, role: str, round: ReviewRound) -> None:
        s = round.entry
        route = ReviewRoute(round, role)
        inp = self._context.for_reviewer(s)
        view = self._workspace.full_view(s.id)

        try:
            await self._run(role, s, inp, view, route, [*s.depends_on, s.id])
        except AgentFailed:
            if not route.accepted:
                raise

    async def _run(
        self,
        role_name: str,
        s: SubtaskEntry | None,
        inp: AgentInput,
        view: bytes,
        route: Route,
        readable: Iterable[str] = (),
    ) -> None:
        role = self._registry.config(role_name)
        agent = "-".join(filter(None, (role_name, s.id if s else None, str(next(self._numbers)))))
        artifacts = [a.id for id in readable for a in self._workspace.artifacts_of(id)]
        caps = self._caps.grant(role, s, agent, artifacts)
        toolsets = effective_toolsets(role, s)
        job = AgentJob(agent, s.id if s else None, role, inp, toolsets, caps, view)

        self._mediator.connect(agent, route)
        self._invoker.open_session(Session(agent, role, job.subtask_id, caps))

        try:
            await self._supervisor.run(job, self._invoker, self._mediator)
        finally:
            self._invoker.close_session(agent)
            self._mediator.disconnect(agent)

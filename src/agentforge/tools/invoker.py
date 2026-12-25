from typing import Any

from pydantic import ValidationError

from agentforge.core.config import Limits
from agentforge.core.events import EventBus, StopReason
from agentforge.core.results import ToolResult
from agentforge.core.subtask_state import HumanDecision
from agentforge.providers.base import ChatRequest, ChatResponse, LLMProvider, ProviderError, Usage
from agentforge.security.budget import BudgetGuard
from agentforge.security.capabilities import CapabilityManager, CapabilitySet
from agentforge.security.errors import (
    AgentForgeError,
    BudgetExceeded,
    CapabilityDenied,
    RunStopped,
)
from agentforge.security.keys import RoleKeys
from agentforge.security.transcript import TranscriptStore
from agentforge.tools.approvals import ApprovalQueue, PendingItem
from agentforge.tools.command import Command, CommandContext, Containers, Session
from agentforge.tools.commands import CallModel
from agentforge.tools.toolsets import CORE_TOOLSETS, Toolset
from agentforge.workspace.workspace import Workspace

MILLION = 1_000_000


class CommandInvoker:
    """The one path for model calls and core tools: rights, budget, log, approval, execute."""

    def __init__(
        self,
        *,
        run_id: str,
        bus: EventBus,
        caps: CapabilityManager,
        budget: BudgetGuard,
        transcript: TranscriptStore,
        approvals: ApprovalQueue,
        workspace: Workspace,
        containers: Containers,
        providers: dict[str, LLMProvider],
        keys: RoleKeys,
        limits: Limits,
        toolsets: dict[str, Toolset] = CORE_TOOLSETS,
    ) -> None:
        self._run_id = run_id
        self._bus = bus
        self._caps = caps
        self._budget = budget
        self._transcript = transcript
        self._approvals = approvals
        self._workspace = workspace
        self._containers = containers
        self._providers = providers
        self._keys = keys
        self._limits = limits
        self._commands = {c.name: c for t in toolsets.values() for c in t.commands}
        self._sessions: dict[str, Session] = {}

    def open_session(self, session: Session) -> None:
        self._sessions[session.agent_id] = session

        with self._bus.critical(self._run_id):
            self._budget.start_attempt(
                session.agent_id, session.role.name, session.role.budget_share
            )

    def close_session(self, agent: str) -> None:
        """The rights of an attempt end with its container."""
        self._sessions.pop(agent, None)

    async def on_model_request(self, agent: str, req: ChatRequest) -> ChatResponse:
        session = self._session(agent)
        command = CallModel.for_role(
            session.role.model, session.role.system_prompt, req, self._limits.max_reply_tokens
        )
        return await self.invoke(command, session.caps)

    async def on_tool_call(self, agent: str, name: str, args: dict[str, Any]) -> ToolResult:
        session = self._session(agent)
        kind = self._commands.get(name)

        if kind is None:
            self._log("refusal", agent, command=name, reason="unknown tool")
            return ToolResult(ok=False, error=f"unknown tool {name!r}")

        try:
            command = kind.model_validate(args)
        except ValidationError as error:
            reason = "; ".join(
                f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()
            )
            self._log("refusal", agent, command=name, reason=reason)
            return ToolResult(ok=False, error=f"invalid arguments: {reason}")

        try:
            return await self.invoke(command, session.caps)
        except RunStopped:
            raise
        except AgentForgeError as error:
            return ToolResult(ok=False, error=str(error))

    async def invoke[R](self, cmd: Command[R], token: CapabilitySet) -> R:
        agent = token.agent_id
        session = self._session(agent)
        about = {"command": cmd.name, "target": cmd.target()}

        try:
            self._caps.check(token, cmd.required_action(), cmd.target())
            self._reserve(cmd, session)
        except (CapabilityDenied, BudgetExceeded) as refusal:
            self._log("refusal", agent, **about, reason=str(refusal))

            if isinstance(refusal, BudgetExceeded) and refusal.run_level:
                self._bus.stop_run(self._run_id, StopReason.BUDGET, str(refusal))

            raise

        try:
            self._log("command", agent, **about, args=cmd.model_dump(mode="json"))

            if cmd.dangerous and await self._ask(cmd, session) is not HumanDecision.ALLOW:
                raise CapabilityDenied(f"{cmd.name} was not allowed by the user")

            result = await cmd.execute(self._context(session))
        except BaseException as error:
            self._release(cmd, agent)

            if isinstance(error, ProviderError | AgentForgeError) and not isinstance(
                error, RunStopped
            ):
                self._log("command_failed", agent, **about, reason=str(error))

            raise

        self._account(cmd, session, result)
        dumped = (
            result.model_dump(mode="json")
            if isinstance(result, ToolResult | ChatResponse)
            else None
        )
        self._log("result", agent, **about, result=dumped)
        return result

    async def _ask(self, cmd: Command[Any], session: Session) -> HumanDecision:
        """The container and both timers stand still while the user decides."""
        item = PendingItem(session.agent_id, session.subtask_id, cmd.name, cmd.target())

        with self._bus.critical(self._run_id):
            self._budget.pause_timer(item.id)

        await self._containers.pause(session.agent_id)

        try:
            decision = await self._approvals.decision(self._approvals.enqueue(item))
        finally:
            with self._bus.critical(self._run_id):
                self._budget.resume_timer(item.id)

        await self._containers.unpause(session.agent_id)
        self._log("approval", session.agent_id, command=cmd.name, decision=decision, item=item.id)
        return decision

    def _reserve(self, cmd: Command[Any], session: Session) -> None:
        if not isinstance(cmd, CallModel):
            return

        prompt, reply = cmd.estimated_input(), cmd.request.max_tokens
        cost = _cost(session, Usage(input_tokens=prompt, output_tokens=reply))

        with self._bus.critical(self._run_id):
            self._budget.authorize_call(session.agent_id, prompt + reply, cost)

    def _release(self, cmd: Command[Any], agent: str) -> None:
        if isinstance(cmd, CallModel):
            with self._bus.critical(self._run_id):
                self._budget.release(agent)

    def _account(self, cmd: Command[Any], session: Session, result: object) -> None:
        if not isinstance(cmd, CallModel) or not isinstance(result, ChatResponse):
            return

        usage = result.usage

        if usage.total == 0:
            # Some local servers do not report usage; without this a call would be free.
            usage = Usage(
                input_tokens=cmd.estimated_input(), output_tokens=len(result.content) // 3 + 1
            )

        with self._bus.critical(self._run_id):
            self._budget.record_usage(session.agent_id, usage, _cost(session, usage))

    def _log(self, kind: str, agent: str, **data: Any) -> None:
        subtask = self._sessions[agent].subtask_id if agent in self._sessions else None

        with self._bus.critical(self._run_id):
            self._transcript.append({"kind": kind, "agent": agent, "subtask": subtask, **data})

    def _session(self, agent: str) -> Session:
        try:
            return self._sessions[agent]
        except KeyError:
            raise CapabilityDenied(f"{agent} has no open session") from None

    def _context(self, session: Session) -> CommandContext:
        return CommandContext(
            session, self._workspace, self._containers, self._providers, self._keys, self._limits
        )


def _cost(session: Session, u: Usage) -> float:
    role = session.role
    return (u.input_tokens * role.price_in + u.output_tokens * role.price_out) / MILLION

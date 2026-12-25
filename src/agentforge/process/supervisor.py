import asyncio
import contextlib
import logging
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import Any, Protocol

from agentforge.agents.registry import RoleConfig
from agentforge.core.config import Limits
from agentforge.core.results import AgentInput, ToolResult, UntrustedContent
from agentforge.process.channel import AgentChannel, ChannelClosed
from agentforge.process.protocol import (
    Empty,
    MessageType,
    ProtocolMessage,
    Reason,
    Start,
    Submit,
    SubmitOk,
    Text,
    ToolCallBody,
)
from agentforge.providers.base import ChatRequest, ChatResponse, ProviderError
from agentforge.sandbox.base import Sandbox, SandboxError
from agentforge.security.capabilities import Action, CapabilitySet
from agentforge.security.errors import BudgetExceeded, CapabilityDenied, ProtocolViolation
from agentforge.tools.command import Containers
from agentforge.tools.toolsets import core_tool_specs

log = logging.getLogger(__name__)

MAX_WORK = 1024 * 1024 * 1024
SIZE_POLL = 2.0


class AgentFailed(Exception):
    """The attempt ended without an accepted result."""


@dataclass(frozen=True)
class SubmitAnswer:
    accepted: bool
    reason: str = ""
    warnings: tuple[str, ...] = ()


class Gateway(Protocol):
    """The CommandInvoker, seen from a channel."""

    async def on_model_request(self, agent: str, req: ChatRequest) -> ChatResponse: ...

    async def on_tool_call(self, agent: str, name: str, args: dict[str, Any]) -> ToolResult: ...


class Inbox(Protocol):
    """The Mediator, seen from a channel."""

    async def receive(self, agent: str, data: dict[str, Any]) -> SubmitAnswer: ...

    def progress(self, agent: str, text: str) -> None: ...


@dataclass(frozen=True)
class AgentJob:
    agent_id: str
    subtask_id: str | None
    role: RoleConfig
    input: AgentInput
    toolsets: list[str]
    caps: CapabilitySet
    view: bytes


class AgentContainer:
    """One running attempt. The sender of a message is this object, not a field in the message."""

    def __init__(self, job: AgentJob, container_id: str, channel: AgentChannel) -> None:
        self.job = job
        self.container_id = container_id
        self.channel = channel
        self._timeout: asyncio.Timeout | None = None
        self._time_left: float | None = None

    async def wait(self, gateway: Gateway, inbox: Inbox, seconds: float) -> None:
        """Serves the channel until a submit is accepted. Raises AgentFailed otherwise."""
        try:
            async with asyncio.timeout(seconds) as self._timeout:
                while not await self._serve(await self.channel.receive(), gateway, inbox):
                    pass
        except TimeoutError as error:
            raise AgentFailed(f"no result within {seconds:.0f} s") from error
        except (ChannelClosed, ProtocolViolation, SandboxError) as error:
            raise AgentFailed(f"channel closed: {error}") from error

    async def terminate(self, grace: float) -> None:
        """Asks the agent to stop. The container is removed afterwards in any case."""
        with contextlib.suppress(Exception):
            await self._send(MessageType.CANCEL, Empty())

            async with asyncio.timeout(grace):
                while True:
                    await self.channel.receive()

    def stop_clock(self) -> None:
        if self._timeout is not None and (when := self._timeout.when()) is not None:
            self._time_left = when - asyncio.get_running_loop().time()
            self._timeout.reschedule(None)

    def start_clock(self) -> None:
        if self._timeout is not None and self._time_left is not None:
            self._timeout.reschedule(asyncio.get_running_loop().time() + self._time_left)
            self._time_left = None

    async def _serve(self, m: ProtocolMessage, gateway: Gateway, inbox: Inbox) -> bool:
        agent = self.job.agent_id

        match m.type, m.payload:
            case MessageType.MODEL_REQUEST, ChatRequest() as request:
                try:
                    reply = await gateway.on_model_request(agent, request)
                except (BudgetExceeded, CapabilityDenied, ProviderError) as error:
                    await self._send(MessageType.MODEL_DENIED, Reason(reason=str(error)))
                    raise AgentFailed(f"model denied: {error}") from error

                await self._send(MessageType.MODEL_RESPONSE, reply)
            case MessageType.TOOL_CALL, ToolCallBody() as call:
                result = await gateway.on_tool_call(agent, call.name, call.arguments)
                await self._send(MessageType.TOOL_RESULT, result)
            case MessageType.PROGRESS, Text() as progress:
                inbox.progress(agent, progress.text)
            case MessageType.SUBMIT, Submit() as submit:
                answer = await inbox.receive(agent, submit.data)

                if answer.accepted:
                    with contextlib.suppress(ChannelClosed):
                        ok = SubmitOk(warnings=list(answer.warnings))
                        await self._send(MessageType.SUBMIT_OK, ok)

                    return True

                await self._send(MessageType.SUBMIT_REJECTED, Reason(reason=answer.reason))
            case _:
                raise ProtocolViolation(f"an agent may not send {m.type}")

        return False

    async def _send(self, type: MessageType, payload: Any) -> None:
        await self.channel.send(ProtocolMessage(type, payload))


class AgentSupervisor(Containers):
    """The only part of the core that starts and stops containers."""

    def __init__(
        self, sandbox: Sandbox, limits: Limits, run_id: str, max_work: int = MAX_WORK
    ) -> None:
        self._max_work = max_work
        self._sandbox = sandbox
        self._limits = limits
        self._run_id = run_id
        self._agent_slots = asyncio.Semaphore(limits.max_parallel_agents)
        self._check_slots = asyncio.Semaphore(limits.max_parallel_checks)
        self._running: dict[str, AgentContainer] = {}
        self._removals: set[asyncio.Task[None]] = set()

    async def run(self, job: AgentJob, gateway: Gateway, inbox: Inbox) -> None:
        """One attempt from the queue to the removed container.

        Returns when the result was accepted. Cancelling the task stops the container too.
        """
        async with self._agent_slots:
            container = await self.start(job)

            try:
                serving = container.wait(gateway, inbox, self._limits.attempt_seconds)
                await self._watched(container.container_id, serving)
            except AgentFailed:
                raise
            except asyncio.CancelledError:
                await asyncio.shield(container.terminate(self._limits.cancel_grace))
                raise
            finally:
                del self._running[job.agent_id]
                await self._remove(container.container_id)

    async def start(self, job: AgentJob) -> AgentContainer:
        network = "shell" in job.toolsets
        name = f"{self._run_id}-{job.agent_id}"

        try:
            c = await self._sandbox.create(name, network=network)
        except SandboxError as error:
            raise AgentFailed(str(error)) from error

        try:
            await self._sandbox.copy_in(c, job.view)
            container = AgentContainer(job, c, await self._sandbox.attach(c))
            await container.channel.send(ProtocolMessage(MessageType.START, self._start(job)))
        except BaseException as error:
            await self._remove(c)

            if isinstance(error, SandboxError | ChannelClosed | ProtocolViolation):
                raise AgentFailed(str(error)) from error

            raise

        self._running[job.agent_id] = container
        return container

    async def run_check(self, view: bytes, command: str) -> ToolResult:
        """Runs one command on a view in a container without a channel."""
        async with self._check_slots:
            try:
                c = await self._sandbox.create(
                    f"{self._run_id}-check", network=True, command=command
                )
            except SandboxError as error:
                return ToolResult(ok=False, error=str(error))

            try:
                await self._sandbox.copy_in(c, view)
                limits = self._limits
                command_run = self._sandbox.run(c, limits.command_seconds, limits.output_bytes)
                done = await self._watched(c, command_run)
            except (SandboxError, AgentFailed) as error:
                return ToolResult(ok=False, error=str(error))
            finally:
                await self._remove(c)

        output = UntrustedContent.wrap(done.output.decode(errors="replace"), "check")
        late = f"stopped after {self._limits.command_seconds:.0f} s"
        return ToolResult(
            ok=done.exit_code == 0,
            exit_code=done.exit_code,
            error=late if done.exit_code is None else None,
            content=output,
        )

    async def collect(self, agent: str) -> bytes:
        return await self._sandbox.copy_out(self._running[agent].container_id)

    async def pause(self, agent: str) -> None:
        container = self._running[agent]
        container.stop_clock()
        await self._sandbox.pause(container.container_id)

    async def unpause(self, agent: str) -> None:
        container = self._running[agent]
        await self._sandbox.unpause(container.container_id)
        container.start_clock()

    async def _watched[T](self, c: str, work: Coroutine[Any, Any, T]) -> T:
        """Waits for the work in a container, but only while /work stays within its limit."""
        working = asyncio.create_task(work)
        polling = asyncio.create_task(self._poll_size(c))

        try:
            await asyncio.wait({working, polling}, return_when=asyncio.FIRST_COMPLETED)

            if not working.done():
                polling.result()
                raise AgentFailed("/work grew over its size limit")

            return working.result()
        finally:
            working.cancel()
            polling.cancel()
            await asyncio.gather(working, polling, return_exceptions=True)

    async def _poll_size(self, c: str) -> None:
        """Returns when /work is too large."""
        size = 0

        while size <= self._max_work:
            await asyncio.sleep(SIZE_POLL)

            with contextlib.suppress(SandboxError):
                size = await self._sandbox.work_size(c)

    async def close(self) -> None:
        """Returns when no container of the run is left."""
        await asyncio.gather(*self._removals, return_exceptions=True)
        await self._sandbox.close()

    async def _remove(self, c: str) -> None:
        """Goes on in the background if the caller is cancelled; close() waits for it."""
        removal = asyncio.create_task(self._remove_now(c))
        self._removals.add(removal)
        removal.add_done_callback(self._removals.discard)
        await asyncio.shield(removal)

    async def _remove_now(self, c: str) -> None:
        try:
            await self._sandbox.remove(c)
        except SandboxError:
            log.exception("container %s could not be removed", c)

    def _start(self, job: AgentJob) -> Start:
        can_write = Action.WRITE_ARTIFACT in job.caps.actions()
        return Start(
            role=job.role.name,
            kind=job.role.kind,
            system_prompt=job.role.system_prompt,
            toolsets=job.toolsets,
            core_tools=core_tool_specs(job.toolsets, can_write=can_write),
            input=job.input,
            command_seconds=self._limits.command_seconds,
            output_bytes=self._limits.output_bytes,
        )

import json
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Self, final

from pydantic import BaseModel, ValidationError

from agentforge.agents.local_tools import LocalTools, cut, parse_arguments
from agentforge.core.results import AgentInput, ToolResult, UntrustedContent
from agentforge.process.channel import AgentChannel
from agentforge.process.protocol import (
    MessageType,
    ProtocolMessage,
    Reason,
    Start,
    Submit,
    SubmitOk,
    Text,
    ToolCallBody,
)
from agentforge.providers.base import ChatMessage, ChatRequest, ChatResponse, ToolCall

MAX_RESULT = 32 * 1024


class ModelDenied(Exception):
    pass


class Cancelled(Exception):
    pass


class BaseAgent(ABC):
    """Template Method: `run` is fixed, a role only says what to ask and how to read the answer."""

    kind: ClassVar[str]

    def __init__(self, start: Start, channel: AgentChannel, tools: LocalTools) -> None:
        self.start = start
        self.channel = channel
        self.tools = tools
        self.messages: list[ChatMessage] = []

    @final
    async def run(self, inp: AgentInput) -> None:
        self.prepare_context(inp)
        self.messages = self.build_prompt(inp)

        while True:
            response = await self.call_model(self.messages)
            self.messages.append(
                ChatMessage(
                    role="assistant", content=response.content, tool_calls=response.tool_calls
                )
            )

            if response.tool_calls:
                self.messages += await self.handle_tool_calls(response)
                continue

            try:
                output = self.parse_result(response)
            except ValueError as error:
                self._tell(f"Your answer could not be read: {_short(error)}. Send only the JSON.")
                continue

            if await self.on_finish(output):
                return

    def prepare_context(self, inp: AgentInput) -> None:  # noqa: B027 - an optional step
        """Hook for a role that has to set something up before the prompt is built."""

    @abstractmethod
    def build_prompt(self, inp: AgentInput) -> list[ChatMessage]: ...

    @abstractmethod
    def parse_result(self, r: ChatResponse) -> BaseModel: ...

    @final
    async def call_model(self, messages: list[ChatMessage]) -> ChatResponse:
        tools = [*self.tools.specs(), *self.start.core_tools]
        request = ChatRequest(messages=messages, tools=tools)
        answer = await self._ask(MessageType.MODEL_REQUEST, request)

        if isinstance(answer, Reason):
            raise ModelDenied(answer.reason)

        assert isinstance(answer, ChatResponse)
        return answer

    @final
    async def handle_tool_calls(self, r: ChatResponse) -> list[ChatMessage]:
        return [
            ChatMessage(role="tool", content=await self._run_tool(c), tool_call_id=c.id)
            for c in r.tool_calls
        ]

    @final
    async def on_finish(self, out: BaseModel) -> bool:
        """Submits the result. If the core refuses it, the reason goes back to the model."""
        answer = await self._ask(MessageType.SUBMIT, Submit(data=out.model_dump(mode="json")))

        if isinstance(answer, SubmitOk):
            return True

        assert isinstance(answer, Reason)
        self._tell(f"Your result was refused: {answer.reason}. Correct it and answer again.")
        return False

    async def _run_tool(self, call: ToolCall) -> str:
        try:
            arguments = parse_arguments(call.arguments)
        except ValueError as error:
            return f"error: {error}"

        note = Text(text=f"{call.name} {cut(call.arguments, 100)}")
        await self.channel.send(ProtocolMessage(MessageType.PROGRESS, note))

        if self.tools.has(call.name):
            return cut(await self.tools.call(call.name, arguments), MAX_RESULT)

        body = ToolCallBody(name=call.name, arguments=arguments)
        result = await self._ask(MessageType.TOOL_CALL, body)
        assert isinstance(result, ToolResult)
        return cut(render_result(result), MAX_RESULT)

    async def _ask(self, type: MessageType, payload: BaseModel) -> BaseModel:
        await self.channel.send(ProtocolMessage(type, payload))
        answer = await self.channel.receive()

        if answer.type is MessageType.CANCEL:
            raise Cancelled

        return answer.payload

    def _tell(self, text: str) -> None:
        self.messages.append(ChatMessage(role="user", content=text))

    @classmethod
    def create(cls, start: Start, channel: AgentChannel, tools: LocalTools) -> Self:
        return cls(start, channel, tools)


def render_result(r: ToolResult) -> str:
    lines = [] if r.exit_code is None else [f"exit code {r.exit_code}"]
    lines += [f"error: {r.error}"] if r.error else []
    lines += [r.content.render()] if r.content else []
    return "\n".join(lines) or "ok"


def section(title: str, *parts: str | UntrustedContent) -> str:
    texts = [p.render() if isinstance(p, UntrustedContent) else p for p in parts]
    return f"## {title}\n" + "\n".join(texts)


def dependencies(inp: AgentInput) -> list[str]:
    """What the finished dependencies left: a summary and artifacts to read on demand."""
    out = []

    for d in inp.inputs:
        refs = "\n".join(f"- {a.id}: {a.kind}, {a.size} bytes" for a in d.artifacts)
        listing = f"Artifacts, read them with read_artifact:\n{refs}" if refs else "No artifacts."
        out.append(section(f"Result of dependency {d.from_subtask}", d.summary, listing))

    return out


def extract_json(text: str) -> dict[str, Any]:
    """The JSON object in a model's answer, also if there is text or a code fence around it."""
    start, end = text.find("{"), text.rfind("}")

    if start < 0 or end < start:
        raise ValueError("there is no JSON object in the answer")

    return parse_arguments(text[start : end + 1])


def _short(error: ValueError) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())

    if isinstance(error, json.JSONDecodeError):
        return f"invalid JSON ({error.msg})"

    return str(error)

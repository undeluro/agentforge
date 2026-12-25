from collections.abc import Callable, Iterable

from pydantic import SecretStr

from agentforge.providers.base import ChatRequest, ChatResponse, LLMProvider, ToolCall, Usage

Reply = ChatResponse | Exception
Brain = Callable[[ChatRequest], Reply]


class FakeProvider(LLMProvider):
    """Answers from a list or a function and remembers every request."""

    def __init__(self, script: Iterable[Reply] | Brain) -> None:
        if callable(script):
            self._brain: Brain = script
        else:
            replies = iter(script)
            self._brain = lambda _: next(replies)

        self.received: list[ChatRequest] = []
        self.keys: list[str] = []

    async def chat(self, req: ChatRequest, key: SecretStr) -> ChatResponse:
        self.received.append(req)
        self.keys.append(key.get_secret_value())
        reply = self._brain(req)

        if isinstance(reply, Exception):
            raise reply

        return reply


def says(content: str = "", *calls: tuple[str, str], tokens: int = 10) -> ChatResponse:
    """A model reply with optional tool calls, given as (name, JSON arguments)."""
    return ChatResponse(
        content=content,
        tool_calls=[
            ToolCall(id=f"c{i}", name=name, arguments=args) for i, (name, args) in enumerate(calls)
        ],
        usage=Usage(input_tokens=tokens, output_tokens=tokens),
    )

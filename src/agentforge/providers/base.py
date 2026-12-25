"""Provider-neutral chat types. Also used by the agent runtime, so only Pydantic here."""

from abc import ABC, abstractmethod
from typing import Any, Literal

from pydantic import BaseModel, SecretStr


class ToolSpec(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: str
    """JSON text exactly as the model wrote it; it may be invalid."""


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: list[ToolCall] = []
    tool_call_id: str | None = None


class ChatRequest(BaseModel):
    model: str = ""
    messages: list[ChatMessage]
    tools: list[ToolSpec] = []
    max_tokens: int = 4096


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class ChatResponse(BaseModel):
    content: str
    tool_calls: list[ToolCall] = []
    usage: Usage = Usage()


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class LLMProvider(ABC):
    @abstractmethod
    async def chat(self, req: ChatRequest, key: SecretStr) -> ChatResponse: ...

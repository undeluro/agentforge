"""One JSON object per line between the core and a container. Used on both sides."""

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, ValidationError

from agentforge.core.results import AgentInput, ToolResult
from agentforge.providers.base import ChatRequest, ChatResponse, ToolSpec
from agentforge.security.errors import ProtocolViolation

MAX_LINE = 1024 * 1024


class MessageType(StrEnum):
    START = "start"
    MODEL_REQUEST = "model_request"
    MODEL_RESPONSE = "model_response"
    MODEL_DENIED = "model_denied"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    PROGRESS = "progress"
    SUBMIT = "submit"
    SUBMIT_OK = "submit_ok"
    SUBMIT_REJECTED = "submit_rejected"
    CANCEL = "cancel"


class Body(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Start(Body):
    role: str
    kind: str
    system_prompt: str
    toolsets: list[str]
    core_tools: list[ToolSpec]
    input: AgentInput
    command_seconds: float
    output_bytes: int


class ToolCallBody(Body):
    name: str
    arguments: dict[str, Any]


class Reason(Body):
    reason: str


class Text(Body):
    text: str


class Submit(Body):
    data: dict[str, Any]


class SubmitOk(Body):
    warnings: list[str] = []


class Empty(Body):
    pass


BODIES: dict[MessageType, type[BaseModel]] = {
    MessageType.START: Start,
    MessageType.MODEL_REQUEST: ChatRequest,
    MessageType.MODEL_RESPONSE: ChatResponse,
    MessageType.MODEL_DENIED: Reason,
    MessageType.TOOL_CALL: ToolCallBody,
    MessageType.TOOL_RESULT: ToolResult,
    MessageType.PROGRESS: Text,
    MessageType.SUBMIT: Submit,
    MessageType.SUBMIT_OK: SubmitOk,
    MessageType.SUBMIT_REJECTED: Reason,
    MessageType.CANCEL: Empty,
}


@dataclass(frozen=True)
class ProtocolMessage:
    type: MessageType
    payload: BaseModel

    def to_line(self) -> bytes:
        data = {"type": self.type, "payload": self.payload.model_dump(mode="json")}
        line = json.dumps(data, ensure_ascii=False).encode() + b"\n"

        if len(line) > MAX_LINE:
            raise ProtocolViolation(f"{self.type} message of {len(line)} bytes is too long")

        return line

    @classmethod
    def parse(cls, line: bytes) -> Self:
        if len(line) > MAX_LINE:
            raise ProtocolViolation("line too long")

        try:
            data = json.loads(line)
            # Lone surrogates (\ud800) pass json.loads but break every later encode().
            json.dumps(data, ensure_ascii=False).encode()
            type = MessageType(data["type"])
            return cls(type, BODIES[type].model_validate(data["payload"]))
        except (ValueError, KeyError, TypeError, RecursionError, ValidationError) as error:
            raise ProtocolViolation(f"malformed message: {type_name(error)}") from error


def type_name(error: Exception) -> str:
    return type(error).__name__

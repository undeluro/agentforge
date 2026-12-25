import json

import httpx
import pytest
from pydantic import SecretStr

from agentforge.providers.base import ChatMessage, ChatRequest, ProviderError, ToolCall, ToolSpec
from agentforge.providers.openai_compatible import OpenAICompatibleProvider

REPLY = {
    "choices": [
        {
            "message": {
                "content": None,
                "tool_calls": [
                    {"id": "c1", "function": {"name": "read_file", "arguments": '{"path": "a"}'}}
                ],
            }
        }
    ],
    "usage": {"prompt_tokens": 12, "completion_tokens": 5},
}


def provider(
    status: int = 200, body: object = REPLY
) -> tuple[OpenAICompatibleProvider, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, content=json.dumps(body))

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    return OpenAICompatibleProvider("https://api.example.org/v1/", client), seen


REQUEST = ChatRequest(
    model="m",
    messages=[
        ChatMessage(
            role="assistant", content="", tool_calls=[ToolCall(id="c0", name="t", arguments="{}")]
        ),
        ChatMessage(role="tool", content="result", tool_call_id="c0"),
    ],
    tools=[ToolSpec(name="t", description="d", parameters={"type": "object"})],
)


async def test_request_and_reply_are_mapped() -> None:
    p, seen = provider()
    reply = await p.chat(REQUEST, SecretStr("k1"))
    body = json.loads(seen[0].content)

    assert str(seen[0].url) == "https://api.example.org/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer k1"
    assert "k1" not in seen[0].content.decode()
    assert body["messages"][0]["tool_calls"][0]["function"]["name"] == "t"
    assert body["messages"][1]["tool_call_id"] == "c0"
    assert body["tools"][0]["function"]["name"] == "t"
    assert reply.tool_calls == [ToolCall(id="c1", name="read_file", arguments='{"path": "a"}')]
    assert reply.usage.total == 17


@pytest.mark.parametrize(
    ("status", "retryable"), [(429, True), (500, True), (503, True), (400, False), (401, False)]
)
async def test_http_errors(status: int, retryable: bool) -> None:
    with pytest.raises(ProviderError) as error:
        await provider(status, {"error": "x"})[0].chat(REQUEST, SecretStr("k1"))

    assert error.value.retryable is retryable
    assert "k1" not in str(error.value)


@pytest.mark.parametrize("body", [{}, {"choices": []}, {"error": {"code": 502}}, "text"])
async def test_reply_that_does_not_match_the_schema(body: object) -> None:
    with pytest.raises(ProviderError):
        await provider(200, body)[0].chat(REQUEST, SecretStr(""))


def test_adapter_requires_https_for_remote() -> None:
    for bad in ("http://192.168.1.5:11434/v1", "http://localhost.evil.org/v1", "ftp://x"):
        with pytest.raises(ValueError, match="https"):
            OpenAICompatibleProvider(bad)

    OpenAICompatibleProvider("http://127.0.0.1:11434/v1")
    OpenAICompatibleProvider("https://gpu.lan/v1")

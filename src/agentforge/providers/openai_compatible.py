from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from agentforge.providers.base import (
    ChatMessage,
    ChatRequest,
    ChatResponse,
    LLMProvider,
    ProviderError,
    ToolCall,
    Usage,
)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
TIMEOUT = 300  # only a last resort: CallModel stops a call much earlier
EXCERPT = 200


class OpenAICompatibleProvider(LLMProvider):
    """OpenRouter, Ollama, vLLM: every server with POST /chat/completions."""

    def __init__(self, base_url: str, client: httpx.AsyncClient | None = None) -> None:
        url = urlsplit(base_url)

        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in LOCAL_HOSTS):
            raise ValueError(f"{base_url!r}: a remote provider needs https")

        self._url = base_url.rstrip("/") + "/chat/completions"
        self._client = client or httpx.AsyncClient(timeout=TIMEOUT)

    async def chat(self, req: ChatRequest, key: SecretStr) -> ChatResponse:
        body: dict[str, Any] = {
            "model": req.model,
            "messages": [_message(m) for m in req.messages],
            "max_tokens": req.max_tokens,
        }

        if req.tools:
            body["tools"] = [{"type": "function", "function": t.model_dump()} for t in req.tools]

        secret = key.get_secret_value()
        headers = {"Authorization": f"Bearer {secret}"} if secret else {}

        try:
            reply = await self._client.post(self._url, json=body, headers=headers)
        except httpx.HTTPError as error:
            raise ProviderError(f"no answer: {type(error).__name__}", retryable=True) from error

        if reply.status_code != 200:
            retryable = reply.status_code == 429 or reply.status_code >= 500
            text = reply.text[:EXCERPT]
            raise ProviderError(f"HTTP {reply.status_code}: {text}", retryable=retryable)

        return _response(reply)


def _message(m: ChatMessage) -> dict[str, Any]:
    out: dict[str, Any] = {"role": m.role, "content": m.content}

    if m.tool_calls:
        out["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.name, "arguments": c.arguments},
            }
            for c in m.tool_calls
        ]

    if m.tool_call_id is not None:
        out["tool_call_id"] = m.tool_call_id

    return out


def _response(reply: httpx.Response) -> ChatResponse:
    try:
        data = reply.json()
        message = data["choices"][0]["message"]
        usage = data.get("usage") or {}
        return ChatResponse(
            content=message.get("content") or "",
            tool_calls=[
                ToolCall(
                    id=c["id"],
                    name=c["function"]["name"],
                    arguments=c["function"].get("arguments") or "{}",
                )
                for c in message.get("tool_calls") or []
            ],
            usage=Usage(
                input_tokens=usage.get("prompt_tokens") or 0,
                output_tokens=usage.get("completion_tokens") or 0,
            ),
        )
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        raise ProviderError(f"unexpected reply: {reply.text[:EXCERPT]}", retryable=True) from error

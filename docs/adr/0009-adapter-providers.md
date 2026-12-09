# ADR-0009: Adapter for model providers, OpenAI-compatible HTTP first

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (providers are called only by the core) · **Pattern:** Adapter · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png), threat T-I1

## Context / Problem

Models are reached over HTTP APIs that differ in format (OpenAI-compatible chat completions, Anthropic Messages, …). Tests must run offline without keys. The week-6 hidden change may well be "add another provider".

## Decision

- The core depends only on `LLMProvider.chat(ChatRequest) -> ChatResponse`.
- Baseline adapters: `OpenAICompatibleProvider` (httpx; covers OpenRouter in the cloud and a self-hosted inference server — Ollama or vLLM on a separate GPU machine in the LAN behind a TLS reverse proxy) and `FakeProvider` (scripted replies, records every request for assertions; lives in `tests/`, never in the installed package).
- The adapters run **only in the core** (model gateway). An agent sends `model_request`; the `CallModel` command (ADR-0005) picks the provider and model from the role file, takes that role's key from `RoleKeys`, checks the budget, calls the adapter (retrying HTTP 429, 5xx and timeouts twice with backoff; a failed call uses no budget, after the last failure the agent gets `model_denied`) and logs request and response. Agent containers hold no key and cannot reach a provider (ADR-0001, ADR-0013); keys never enter a prompt or a channel message.
- Each role file chooses its provider: e.g. a cloud model on OpenRouter for the planner and a local model on the inference server for workers.
- A new API format (e.g. Anthropic) is a new adapter class only.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Vendor SDKs used directly in agents | Core imports vendor code; changing provider touches every role |
| LiteLLM or a similar multi-provider library | Hides the adapter we must show; extra dependency |
| Anthropic + OpenAI adapters from day one | More work now; Anthropic is kept as the likely week-6 change |

## Trade-offs

- ✅ Provider change is local; tests are offline and free.
- ❌ Our `ChatRequest/ChatResponse` must cover tool calls and usage for every provider; vendor-specific features are not exposed.

## Verification

Adapter tests against recorded responses; an integration test scans every request the fake provider received and asserts no API key appears in it. Live tests (`tests/live/`, run by a developer with their own key, never in CI) call OpenRouter and the LAN inference server and check that tool calls, usage and errors map to `ChatResponse` the same way (adapter contract test, including the retry and `model_denied` after a provider error).

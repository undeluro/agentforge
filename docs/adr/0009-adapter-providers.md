# ADR-0009: Adapter for model providers, OpenAI-compatible HTTP first

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-02 · **Pattern:** Adapter · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png), threat T-I1

## Context / Problem

Models are reached over HTTP APIs that differ in format (OpenAI-compatible chat completions, Anthropic Messages, …). Tests must run offline without keys. The week-6 hidden change may well be "add another provider".

## Decision

- The core depends only on `LLMProvider.chat(ChatRequest) -> ChatResponse`.
- Baseline adapters: `OpenAICompatibleProvider` (httpx; covers OpenRouter in the cloud and a self-hosted inference server — Ollama or vLLM on a separate GPU machine in the LAN behind a TLS reverse proxy) and `FakeProvider` (scripted replies, records every request for assertions).
- The adapter runs **inside the agent process** and reads the key from that process's environment, which contains only the role's own key (ADR-0001); keys never enter a prompt or a channel message.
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

Adapter tests against recorded responses; an integration test scans every request the fake provider received and asserts no API key appears in it.

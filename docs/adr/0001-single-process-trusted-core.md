# ADR-0001: Single process with a trusted plain-code core

**Status:** Proposed · **Date:** 2026-11-26 · **Related:** [Physical architecture](../architecture/Architecture_Physical.png), ADR-0003, ADR-0005

## Context / Problem

AgentForge lets language models plan, write and review code changes. Model output can be wrong or malicious (prompt injection, role impersonation, endless loops). Something must decide what actually happens — which agent runs, what it may touch, when a run stops — and that decision must not depend on a model behaving well. The course grades design and security, not code volume, and the team has 4 people and about 8 weeks.

## Decision

- The whole system runs as **one Python process** on the developer machine: Textual TUI, core, agents and provider adapters. There is no server and no network listener.
- The **Orchestrator is plain code**, not a model. Only the core spawns agents, grants capabilities, changes subtask state and touches files or keys.
- Agents return **proposals** (plan, file changes, verdict); the core validates and applies them.
- Agents run **sequentially** in dependency order.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Client/server split (FastAPI + TypeScript/Ink client, SSE) | Two languages, an API contract and event replay to maintain; none of it is graded; adds a network surface |
| LLM as orchestrator (as in Claude Code) | The component that grants permissions would be untrusted; breaks "only the orchestrator grants capabilities" |
| Claude Agent SDK / an existing agent framework as engine | Patterns would live inside the framework, not in our code; no offline deterministic tests; locks us to one vendor (bad for the week-6 change) |
| Parallel workers | File conflicts between workers, nondeterministic tests; can be added later as a scheduling strategy |

## Trade-offs

- ✅ Small attack surface, every guarantee is unit-testable with a fake provider.
- ✅ All patterns are in our own code and can be explained at the defense.
- ❌ No multi-user or remote use; a web or IDE client would need an API layer later.
- ❌ Sequential runs are slower than parallel ones.

## Verification

All six scenario tests run in-process on `FakeProvider`.

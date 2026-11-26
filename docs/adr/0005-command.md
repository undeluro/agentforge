# ADR-0005: Command objects for every tool call

**Status:** Proposed · **Date:** 2026-11-26 · **Pattern:** Command · **Related:** [Class diagram 2.3](../class_diagrams/ClassDiagram_OrchestrationCommands.png), threats T-E1, T-T2

## Context / Problem

Agents act on the world only through tools (`read_file`, `list_files`, `write_file`, `read_diff`; `deploy` exists only as a dangerous example). Each call must be checked against the agent's capabilities, counted by the budget, logged, sometimes queued for human approval, and possibly undone. If tools are plain functions the model can call, these checks are easy to forget in one place.

## Decision

- Every tool call is a `Command` object with `required_action()`, `target()`, `execute(workspace)` and `undo(workspace)`.
- Agents never execute commands; they hand them to the `CommandInvoker`, which always runs: **capability check → budget reserve → transcript log → (approval queue if dangerous) → execute**.
- Dangerous commands are never auto-approved.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Plain tool functions with a decorator for checks | Checks can be skipped by calling the function directly; no object to queue or undo |
| Checks inside each tool | Duplicated logic, easy to miss in a new tool |
| Let the model call tools directly through the provider's tool API | Execution would bypass the core |

## Trade-offs

- ✅ One choke point for authorization, budget and audit; a new tool is one new class.
- ✅ Commands can be queued, replayed in tests and undone in the snapshot.
- ❌ More classes than plain functions.

## Verification

Integration test: any command without a valid token raises `CapabilityDenied`. Scenario 3: a later `Deploy` from the worker is rejected.

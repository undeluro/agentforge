# ADR-0005: Command objects for every action that crosses into the core

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (agents run in containers: model requests become commands, file tools run in the container), 2026-12-25 (no `undo`, refusals logged) · **Pattern:** Command · **Related:** [Class diagram 2.3](../class_diagrams/ClassDiagram_OrchestrationCommands.png), [pattern document](../patterns/Command.md), ADR-0001, ADR-0013, threats T-E1, T-D2, T-I1

## Context / Problem

An agent in its container works freely on its copy of the files (ADR-0013), but some actions can only be done by the core: calling a model (the key and the route are in the core), reading another subtask's artifact, storing a document, and dangerous actions such as a deploy. Each of these must be checked against the agent's capabilities, counted by the budget, logged, and sometimes queued for human approval. If they are plain functions, these checks are easy to forget in one place.

## Decision

- Every action that crosses into the core is a `Command` object with `required_action()`, `target()` and `execute(ctx)`:
  - `CallModel` — one `model_request`: runs the role's provider with the role's model and key (ADR-0009); it sets the role's system prompt itself and drops `system` messages from the request; a provider error (HTTP 429, 5xx, timeout) is retried twice with backoff, a failed call uses no budget (the reservation is released), and after the last failure the agent gets `model_denied` with the reason and the attempt fails;
  - `ReadArtifact`, `WriteArtifact` — toolset `artifacts`;
  - `RunCheck` — toolset `checks`: runs a command for a reviewer in a separate check container (ADR-0013); the exit code is set by the core, separately from the output text;
  - `Deploy` — the dangerous example.
- The `CommandInvoker` always runs: **capability check → budget reserve (for `CallModel`: `max_tokens` reserved before the call) → transcript log → (approval queue if dangerous) → execute**, and returns `model_response` or `tool_result`. A refusal (missing right, no budget) and the human decision are logged too.
- Commands have no `undo`: accepted results are never changed, a correction is a new subtask (ADR-0012), and a dangerous command waits for approval before it runs.
- A `Toolset` is a named group of tools; role files and plan subtasks name toolsets, the `PolicyTable` decides which actions a role may have. The toolsets `files` (`read_file`, `list_files`, `write_file`) and `shell` run inside the container and are not core commands; their effect is checked at submit (ADR-0002). Only `shell` needs network: a container without it gets none (ADR-0013).
- Dangerous commands are never auto-approved.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Plain functions with a decorator for checks | Checks can be skipped by calling the function directly; no object to queue |
| Checks inside each tool | Duplicated logic, easy to miss in a new tool |
| Every file operation as a core command (previous version) | The agent cannot run tests or its toolchain; the boundary is already the container, so file operations are checked at submit instead |
| Model calls made by the agent itself, only "granted" by the core | The key and a route to the model would be inside the container |

## Trade-offs

- ✅ One choke point for authorization, budget and audit of every model call and core tool; a new core tool is one new class, registered in a toolset, with its action in the policy table.
- ✅ Model calls are commands too, so budget and transcript cannot be bypassed.
- ❌ More classes than plain functions.
- ❌ File operations inside the container are not checked one by one; only their final diff is.

## Verification

Integration test: any command without a valid token raises `CapabilityDenied`; a `CallModel` over budget returns `model_denied`; a provider error is retried twice, uses no budget and then returns `model_denied`. Scenario 4: a later `Deploy` from the worker is rejected. Scenario 5: no model call for the subtask after `ESCALATED` (`review_limit`), none at all after `BUDGET_EXCEEDED`.

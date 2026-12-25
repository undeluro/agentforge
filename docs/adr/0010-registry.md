# ADR-0010: Registry / Factory for agent roles

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (agents in containers) · **Pattern:** Registry / Factory · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

Scenario 7 requires adding a new role (security reviewer) **without changing orchestrator code**. Roles also need configuration (prompt, model, tools, budget share) that should be editable without code changes.

## Decision

- `AgentRegistry.register(role, factory, config)` stores a factory and a `RoleConfig` (its `kind` — worker, reviewer or planner — decides the role's place) loaded from `agents/roles/<role>.md` (front matter + system prompt), like Claude Code subagent files.
- The orchestrator never creates agents itself: it asks the `AgentSupervisor` to start a container for a role; the agent runtime in the container builds the agent with `registry.create(role, channel)`. The orchestrator runs the reviewers listed in `[review] roles` of the run config (each must be a reviewer role in the registry), and the planner gets `registry.worker_roles()` with their descriptions.
- The role file also holds the model's prices (`price_in`, `price_out`, USD per 1M tokens, 0 for a local model): the `BudgetGuard` needs a price before the call, and a provider reports the cost only after it, or not at all.
- A worker-like specialist (e.g. `writer`) can be a role file only, reusing `WorkerAgent`.
- The registry never grants capabilities; the orchestrator does (ADR-0005, security model).
- The requirements say the extension is "registered with the mediator". Here it is registered with the `AgentRegistry`, which both the core (role names, reviewer list) and the agent runtime (building the agent in the container) read; the mediator routes its messages like any other agent's. A new role class is part of the `agentforge-agent` image, so adding one means rebuilding the image; a role file alone needs no rebuild.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Orchestrator instantiates role classes directly | A new role edits the orchestrator |
| Plugin discovery via entry points | Loads third-party code; unnecessary for a fixed set of roles |

## Trade-offs

- ✅ New role = subclass + role file + one `register` call (+ one `[review] roles` entry for a reviewer).
- ❌ Role names are strings; typos are caught only at registration.

## Verification

Scenario 7: after registering `security_reviewer` and adding it to `[review] roles`, a subtask is `DONE` only when both reviewers approve, and the new role holds only `READ_VIEW`, `CALL_MODEL`, `RUN_CHECK` and `READ_ARTIFACT` (the candidate's and its direct dependencies' artifacts) — no `shell`, no write scope.

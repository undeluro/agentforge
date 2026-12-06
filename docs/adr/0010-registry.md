# ADR-0010: Registry / Factory for agent roles

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (agents in containers) · **Pattern:** Registry / Factory · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

Scenario 7 requires adding a new role (security reviewer) **without changing orchestrator code**. Roles also need configuration (prompt, model, tools, budget share) that should be editable without code changes.

## Decision

- `AgentRegistry.register(role, factory, config)` stores a factory and a `RoleConfig` (its `kind` — worker, reviewer or planner — decides the role's place) loaded from `agents/roles/<role>.md` (front matter + system prompt), like Claude Code subagent files.
- The orchestrator never creates agents itself: it asks the `AgentSupervisor` to start a container for a role; the agent runtime in the container builds the agent with `registry.create(role, channel)`. The orchestrator asks `registry.reviewer_roles()` which reviewers to run, and the planner gets `registry.worker_roles()` with their descriptions.
- A worker-like specialist (e.g. `writer`) can be a role file only, reusing `WorkerAgent`.
- The registry never grants capabilities; the orchestrator does (ADR-0005, security model).
- The requirements say the extension is "registered with the mediator". Here it is registered with the `AgentRegistry`, which both the core (role names, reviewer list) and the agent runtime (building the agent in the container) read; the mediator routes its messages like any other agent's. A new role class is part of the `agentforge-agent` image, so adding one means rebuilding the image; a role file alone needs no rebuild.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Orchestrator instantiates role classes directly | A new role edits the orchestrator |
| Plugin discovery via entry points | Loads third-party code; unnecessary for a fixed set of roles |

## Trade-offs

- ✅ New role = subclass + role file + one `register` call.
- ❌ Role names are strings; typos are caught only at registration.

## Verification

Scenario 7: after registering `security_reviewer`, subtasks pass through both reviewers and the new role holds only `READ_VIEW`, `CALL_MODEL`, `RUN_CHECK` and `READ_ARTIFACT` (candidate only) — no `shell`, no write scope.

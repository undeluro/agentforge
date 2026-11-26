# ADR-0010: Registry / Factory for agent roles

**Status:** Proposed · **Date:** 2026-11-26 · **Pattern:** Registry / Factory · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

Scenario 6 requires adding a new role (security reviewer) **without changing orchestrator code**. Roles also need configuration (prompt, model, tools, budget share) that should be editable without code changes.

## Decision

- `AgentRegistry.register(role, factory, config, reviewer=...)` stores a factory and a `RoleConfig` loaded from `agents/roles/<role>.md` (front matter + system prompt), like Claude Code subagent files.
- The orchestrator creates agents only via `registry.create(role, deps)` and asks `registry.reviewer_roles()` which reviewers to run.
- The registry never grants capabilities; the orchestrator does (ADR-0005, security model).

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Orchestrator instantiates role classes directly | A new role edits the orchestrator |
| Plugin discovery via entry points | Loads third-party code; unnecessary for a fixed set of roles |

## Trade-offs

- ✅ New role = subclass + role file + one `register` call.
- ❌ Role names are strings; typos are caught only at registration.

## Verification

Scenario 6: after registering `security_reviewer`, subtasks pass through both reviewers and the new role holds only `READ_DIFF`.

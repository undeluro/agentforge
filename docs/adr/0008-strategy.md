# ADR-0008: Strategy for task decomposition

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (plan amendments; planner in a container) · **Pattern:** Strategy · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

A task must be split into subtasks with dependencies, roles, toolsets, scopes, expected outputs and criteria. During a run a worker may find a defect in an accepted dependency, and the plan needs one more subtask to fix it. In a live run a model does it; in tests the split must be deterministic; later a dedicated planning model or a simple "one subtask" mode may be wanted. At the consultation "LLMPlanner" was unclear: it was not visible what is the model and what is our code.

## Decision

- `DecompositionStrategy` with `decompose(task, workspace) -> Plan` and `amend(plan, blocked) -> Plan`, chosen per run.
- Two things with different trust:
  - `PlannerAgent` is an **agent role** (untrusted, own container with a copy of the whole snapshot whose changes are discarded; toolset `files` only, no network). It reads the task, the available roles and the folder and returns a `PlanDraft` (JSON).
  - `LLMPlannerStrategy` is **plain code** in the core. It starts the planner container, validates the draft and returns a `Plan`.
- `FixedTemplateStrategy` returns a fixed plan (e.g. "endpoint = route + service + tests") without any model, for tests and demos.
- Every plan is validated (`Plan.validate`, rules 1–8 in [design.md](../design.md#planner-and-llmplannerstrategy)) whatever strategy produced it: schema, unique ids matching `^[a-z0-9_-]{1,32}$`, existing dependencies, acyclic graph, known worker roles and allowed toolsets, scopes inside the folder root without `..` or deny-listed paths and write scopes inside `scope.read` (except a literal new file) and with a literal prefix matching `[scope] write_max` (a plan-time pre-check by literal prefix; at submit every changed path must match `write_max`), no overlapping write scopes between subtasks that may run in parallel, `max_subtasks`, exactly one sink subtask.
- **Amendment** (subtask `BLOCKED` by a defect in its direct dependency `d`): runs in the background and reports `AMENDMENT_READY` or `AMENDMENT_FAILED`; the amendment counter is reserved when it starts. The strategy starts the planner with the finding and asks for one fix subtask with role `worker` that depends on `d` (not on the blocked subtask or its descendants), whose `scope.write` is inside `d`'s write scope and `scope.read` inside `d`'s `scope.read` ∪ `scope.write`; the amended plan passes rules 1–8 in full (rule 7 again against the plan at the moment of applying), then the blocked subtask gets the fix as a new dependency. A second subtask blocked by the same `d` gets the existing fix as a dependency (or waits for the running amendment), without a new amendment; a subtask that already depends on that fix and blocks on `d` again is a new block and needs a new amendment. At most `max_amendments` amendments per run (default 1), more only by a human `AMEND`; a block when they are used up, a planner crash, timeout or used-up per-attempt limit, or an invalid fix makes the subtask `ESCALATED` (`blocked`) — an amendment gets no re-plan. `FixedTemplateStrategy.amend` always escalates.
- An invalid draft (or a planner crash, timeout or used-up per-attempt limit) is sent back with the errors to a new planner container **once**; a second invalid draft puts the run into `WAITING_FOR_HUMAN` with a run-level `HUMAN_DECISION`: `RETRY` (a new planner attempt, the re-plan counter reset) or `ABORT` (run `CANCELLED`). The full example is in [design.md](../design.md#planner-and-llmplannerstrategy).

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Planner hard-coded in the orchestrator | Tests would need scripted model replies for every plan; no other modes |
| Configuration flag with `if/else` | Each new mode edits the orchestrator |
| Trust the planner's JSON as it is | A malformed or malicious plan (cycles, foreign roles, paths outside the snapshot) would reach the scheduler |
| Let the blocked worker fix the dependency itself | It would change an accepted result outside its own scope, without the dependency's review |

## Trade-offs

- ✅ Deterministic tests, new modes without touching the orchestrator.
- ❌ One more interface; strategies must all return the same validated `Plan`.

## Verification

Scenario 1 runs with `FixedTemplateStrategy`; separate tests run scripted planner drafts through `LLMPlannerStrategy`: a valid draft, a cyclic draft (re-plan), two invalid drafts (`WAITING_FOR_HUMAN`, then `RETRY` and `ABORT`), a draft with a path outside the folder or with `..`, a write scope outside `write_max`, a draft with two sinks; an amendment that widens the write scope or depends on the blocked subtask (rejected); scenario 9 (one amendment; a block when the limit is used up escalates with reason `blocked`).

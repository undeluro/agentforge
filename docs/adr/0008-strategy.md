# ADR-0008: Strategy for task decomposition

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (plan amendments; planner in a container) · **Pattern:** Strategy · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

A task must be split into subtasks with dependencies, roles, toolsets, scopes, expected outputs and criteria. During a run a worker may find a defect in an accepted dependency, and the plan needs one more subtask to fix it. In a live run a model does it; in tests the split must be deterministic; later a dedicated planning model or a simple "one subtask" mode may be wanted. At the consultation "LLMPlanner" was unclear: it was not visible what is the model and what is our code.

## Decision

- `DecompositionStrategy` with `decompose(task, workspace) -> Plan` and `amend(plan, blocked) -> Plan`, chosen per run.
- Two things with different trust:
  - `PlannerAgent` is an **agent role** (untrusted, own container with a copy of the whole snapshot whose changes are discarded). It reads the task, the available roles and the folder and returns a `PlanDraft` (JSON).
  - `LLMPlannerStrategy` is **plain code** in the core. It starts the planner container, validates the draft and returns a `Plan`.
- `FixedTemplateStrategy` returns a fixed plan (e.g. "endpoint = route + service + tests") without any model, for tests and demos.
- Every plan is validated (`Plan.validate`) whatever strategy produced it: schema, unique ids, existing dependencies, acyclic graph, known worker roles and allowed toolsets, scopes inside the snapshot, no overlapping write scopes between subtasks that may run in parallel, `max_subtasks`.
- **Amendment** (subtask `BLOCKED` by a defect in dependency `d`): the strategy starts the planner with the finding and asks for one fix subtask that depends on `d` and whose `scope.write` is inside `d`'s write scope; after validation the blocked subtask gets the fix as a new dependency. At most `max_amendments` per run (default 1); otherwise, or if the draft is invalid, the subtask is `ESCALATED`. `FixedTemplateStrategy.amend` always escalates.
- An invalid draft is sent back with the errors to a new planner container **once**; a second invalid draft puts the run into `WAITING_FOR_HUMAN`. The full example is in [design.md](../design.md#planner-and-llmplannerstrategy).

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

Scenario 1 runs with `FixedTemplateStrategy`; separate tests run scripted planner drafts through `LLMPlannerStrategy`: a valid draft, a cyclic draft (re-plan), two invalid drafts (`WAITING_FOR_HUMAN`), a draft with a path outside the snapshot; an amendment that widens the write scope (rejected); scenario 9 (one amendment, second block escalates).

# ADR-0008: Strategy for task decomposition

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-02 · **Pattern:** Strategy · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

A task must be split into subtasks with dependencies, roles, toolsets, scopes, expected outputs and criteria. In a live run a model does it; in tests the split must be deterministic; later a dedicated planning model or a simple "one subtask" mode may be wanted. At the consultation "LLMPlanner" was unclear: it was not visible what is the model and what is our code.

## Decision

- `DecompositionStrategy.decompose(task, workspace) -> Plan`, chosen per run.
- Two things with different trust:
  - `PlannerAgent` is an **agent role** (untrusted, own process). It reads the task, the available roles and the allowed files and returns a `PlanDraft` (JSON).
  - `LLMPlannerStrategy` is **plain code** in the core. It spawns the planner process, validates the draft and returns a `Plan`.
- `FixedTemplateStrategy` returns a fixed plan (e.g. "endpoint = route + service + tests") without any model, for tests and demos.
- Every plan is validated (`Plan.validate`) whatever strategy produced it: schema, unique ids, existing dependencies, acyclic graph, known worker roles and allowed toolsets, scopes inside the allow-list, no overlapping write scopes between subtasks that may run in parallel, `max_subtasks`.
- An invalid draft is sent back with the errors to a new planner process **once**; a second invalid draft puts the run into `WAITING_FOR_HUMAN`. The full example is in [design.md](../design.md#planner-and-llmplannerstrategy).

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Planner hard-coded in the orchestrator | Tests would need scripted model replies for every plan; no other modes |
| Configuration flag with `if/else` | Each new mode edits the orchestrator |
| Trust the planner's JSON as it is | A malformed or malicious plan (cycles, foreign roles, paths outside the allow-list) would reach the scheduler |

## Trade-offs

- ✅ Deterministic tests, new modes without touching the orchestrator.
- ❌ One more interface; strategies must all return the same validated `Plan`.

## Verification

Scenario 1 runs with `FixedTemplateStrategy`; separate tests run scripted planner drafts through `LLMPlannerStrategy`: a valid draft, a cyclic draft (re-plan), two invalid drafts (`WAITING_FOR_HUMAN`), a draft with a path outside the allow-list.

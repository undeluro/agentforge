# ADR-0008: Strategy for task decomposition

**Status:** Proposed · **Date:** 2026-11-26 · **Pattern:** Strategy · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

A task must be split into subtasks with dependencies, file scopes and criteria. In a live run a model does it; in tests the split must be deterministic; later a dedicated planning model or a simple "one subtask" mode may be wanted.

## Decision

- `DecompositionStrategy.decompose(task, workspace) -> Plan`, chosen per run.
- `LLMPlannerStrategy` spawns the Planner agent; `FixedTemplateStrategy` returns a fixed plan (e.g. "endpoint = route + service + tests") for tests and demos.
- Every plan is validated (`Plan.validate`) against limits and allow-lists, whatever strategy produced it.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Planner hard-coded in the orchestrator | Tests would need scripted model replies for every plan; no other modes |
| Configuration flag with `if/else` | Each new mode edits the orchestrator |

## Trade-offs

- ✅ Deterministic tests, new modes without touching the orchestrator.
- ❌ One more interface; strategies must all return the same validated `Plan`.

## Verification

Scenario 1 runs with `FixedTemplateStrategy`; a separate test runs the scripted planner through `LLMPlannerStrategy`.

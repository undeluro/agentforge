# ADR-0012: Passing results between dependent subtasks (summary + artifact references)

**Status:** Proposed · **Date:** 2026-12-02 · **Related:** [Class diagram 2.5](../class_diagrams/ClassDiagram_ProcessesResults.png), ADR-0001, ADR-0003, ADR-0004, threats T-E5, T-I2

## Context / Problem

A plan is a dependency graph: subtask s3 may need the results of s1 and s2 (fan-in). The consultation asked how several agents' results become the input of one agent. Questions to answer:

- **When** may s3 start?
- **What** does s3 receive — full outputs, a summary, or something produced by an extra agent?
- **Who** decides what s3 may read, so that a result cannot be used to inject instructions or to read another subtask's data?
- What happens if s1 and s2 both changed the same file, or one of them failed?

## Decision

- Every agent ends with a structured **`Result`**: `subtask_id`, a `summary` (≤ 2,000 characters) and a list of **`ArtifactRef`** (`id`, `kind`: `changeset | document | data`, `title`, `sha256`, `size`). Artifact content is stored on the blackboard, not in the result.
- A subtask is **ready** only when all its `depends_on` are `DONE`. Ready subtasks without a dependency path between them run in parallel.
- The **`ContextBuilder`** (core) builds the new agent's `AgentInput`: task, subtask spec, review feedback, and for each **direct** dependency a `DependencyInput` with its summary as `UntrustedContent` (source subtask, hash) and its artifact refs.
- Full artifacts are read on demand with the **`read_artifact`** command. The `CapabilityManager` grants it only for artifacts of the subtask's direct dependencies and its own; everything else is `CapabilityDenied`. Content comes back as `UntrustedContent`.
- **Conflicts:** approved change sets are committed to the snapshot in completion order; parallel subtasks cannot have overlapping write scopes (plan validation, ADR-0008), so two change sets never touch the same file. Contradictions between documents are resolved by the dependent agent and checked by its reviewer.
- **Failures:** a dependency that ends `CANCELLED` or `BUDGET_EXCEEDED` cancels its dependents; while it is `ESCALATED`, dependents stay `PENDING`.
- The run output is the artifacts of the **sink** subtasks plus one patch of all approved change sets.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Paste all dependency outputs in full into the prompt | Context grows with every level of the graph; more injected text reaches the model; cost |
| Separate Aggregator agent that merges s1 and s2 before s3 | An extra model call and an extra place where results can be distorted; the dependent agent can merge itself, and a plan can still add an explicit "merge" subtask when needed |
| Agents ask each other directly ("s3 asks s1") | Breaks the mediator and the process boundary (ADR-0001, ADR-0003); s1 has already finished |
| Shared scratch directory that all agents read and write | No ownership and no capability check per artifact; parallel writes conflict |
| Transitive access to all ancestors' artifacts | More than the subtask needs; the planner can add an explicit dependency instead |

## Trade-offs

- ✅ Small, predictable context: summaries in the prompt, details only when the agent asks.
- ✅ Every read of another agent's work is a checked, logged command; injection in a result stays data.
- ✅ Works the same for code (change sets) and non-code work (documents).
- ❌ Quality depends on good summaries; a reviewer checks the summary together with the result.
- ❌ An agent may need extra tool calls (and budget) to read artifacts.

## Verification

Scenario 2 (fan-in): s1 and s2 run in parallel, s3 starts only after both are `DONE`, its input contains both summaries as `UntrustedContent`, `read_artifact` on s1's document succeeds and on an artifact of an unrelated subtask raises `CapabilityDenied`. Unit tests: readiness with multiple dependencies, cancellation propagation, summary length limit.

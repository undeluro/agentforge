# ADR-0012: Passing results between dependent subtasks (summary + artifact references)

**Status:** Proposed · **Date:** 2026-12-02, revised 2026-12-06 (core fills the artifact list, generic `accept`, blocked results) · **Related:** [Class diagram 2.5](../class_diagrams/ClassDiagram_ProcessesResults.png), ADR-0001, ADR-0003, ADR-0004, threats T-E5, T-I2

## Context / Problem

A plan is a dependency graph: subtask s3 may need the results of s1 and s2 (fan-in). The consultation asked how several agents' results become the input of one agent. Questions to answer:

- **When** may s3 start?
- **What** does s3 receive — full outputs, a summary, or something produced by an extra agent?
- **Who** decides what s3 may read, so that a result cannot be used to inject instructions or to read another subtask's data?
- What happens if s1 and s2 both changed the same file, or one of them failed?
- What happens if s3 finds that the accepted result of s1 is wrong?

## Decision

- Every worker ends with a structured **`Result`**: `subtask_id`, `outcome` (`done | blocked`), a `summary` (≤ 2,000 characters), for `blocked` also `blocked_by` and `finding`, and a list of **`ArtifactRef`** (`id`, `kind`: `changeset | document | data`, `title`, `sha256`, `size`). The blackboard keeps the artifact records; their content is stored by the `Workspace`, not in the result.
- The **core fills the artifact list**: the change set it copied out of the container at submit plus the documents and data the subtask stored with `write_artifact`. Refs written by the agent are ignored.
- A subtask is **ready** only when all its `depends_on` are `DONE`. Ready subtasks without a dependency path between them run in parallel.
- The **`ContextBuilder`** (core) builds the new agent's `AgentInput`: task, subtask spec, review feedback, and for each **direct** dependency a `DependencyInput` with its summary as `UntrustedContent` (source subtask, hash) and its artifact refs.
- Full artifacts are read on demand with the **`read_artifact`** command. The `CapabilityManager` grants it only for artifacts of the subtask's direct dependencies and its own (a reviewer: only the candidate's); everything else is `CapabilityDenied`. Content comes back as `UntrustedContent`.
- **Accept:** when a subtask is `DONE`, the orchestrator calls `workspace.accept(s)`: its artifacts are frozen, readable for dependents and part of the output; a change set is also applied to the accepted view, so dependents find the changed files in their containers.
- **Conflicts:** change sets are accepted in completion order; parallel subtasks cannot have overlapping write scopes (plan validation, ADR-0008), so two change sets never touch the same file. Contradictions between documents are resolved by the dependent agent and checked by its reviewer.
- **Failures:** a dependency that ends `CANCELLED` or `BUDGET_EXCEEDED` cancels its dependents; while it is `ESCALATED` or `BLOCKED`, dependents stay `PENDING`.
- **Defect in an accepted dependency:** accepted artifacts are never changed. The worker submits `outcome: blocked` with `blocked_by` (must be an ancestor) and a `finding`; the subtask becomes `BLOCKED`, the strategy adds one fix subtask (ADR-0008), and the blocked subtask returns to `PENDING` with the fix as a new dependency; its `/work` is discarded and it starts again from the accepted view with its finding in its input. The fix's write scope must not overlap any subtask that is neither its ancestor nor its descendant (plan rules 5 and 7). If the subtask is escalated after a block, the human can allow one more amendment. A second block in the run escalates to the human.
- The run output is the artifacts of the **sink** subtasks plus one patch of all accepted change sets.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Paste all dependency outputs in full into the prompt | Context grows with every level of the graph; more injected text reaches the model; cost |
| Separate Aggregator agent that merges s1 and s2 before s3 | An extra model call and an extra place where results can be distorted; the dependent agent can merge itself, and a plan can still add an explicit "merge" subtask when needed |
| Agents ask each other directly ("s3 asks s1") | Breaks the mediator and the container boundary (ADR-0001, ADR-0003); s1 has already finished |
| Agent-written artifact refs | An agent could claim another subtask's artifact; the core knows what it copied out and stored |
| Re-open the accepted dependency (s1 back to `IN_PROGRESS`) | Its dependents may already have used it; history and review of s1 would be rewritten |
| Shared scratch directory that all agents read and write | No ownership and no capability check per artifact; parallel writes conflict |
| Transitive access to all ancestors' artifacts | More than the subtask needs; the planner can add an explicit dependency instead |

## Trade-offs

- ✅ Small, predictable context: summaries in the prompt, details only when the agent asks.
- ✅ Every read of another agent's work is a checked, logged command; injection in a result stays data.
- ✅ Works the same for code (change sets) and non-code work (documents).
- ❌ Quality depends on good summaries; a reviewer checks the summary together with the result.
- ❌ An agent may need extra tool calls (and budget) to read artifacts.

## Verification

Scenario 2 (fan-in): s1 and s2 run in parallel, s3 starts only after both are `DONE`, its input contains both summaries as `UntrustedContent`, `read_artifact` on s1's document succeeds and on an artifact of an unrelated subtask raises `CapabilityDenied`. Scenario 9: s3 blocked by s1 → fix subtask → s3 `DONE`. Unit tests: readiness with multiple dependencies, cancellation propagation, summary length limit, agent-written refs ignored.

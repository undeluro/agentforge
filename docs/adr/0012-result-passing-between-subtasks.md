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
- The **core fills the artifact list**: the change set it copied out of the container at submit plus the documents and data the subtask stored with `write_artifact`. Refs written by the agent are ignored. `write_artifact` takes at most 512 KiB. Until accept, a repeated `write_artifact` with the same title replaces the record, a rework round's artifacts replace the previous round's, and a blocked attempt's artifacts are discarded with its `/work`. A `done` submit without an artifact of the `expected_output.kind` (for `changeset`: a non-empty change set) is refused.
- A subtask is **ready** only when all its `depends_on` are `DONE`. Ready subtasks without a dependency path between them run in parallel.
- The **`ContextBuilder`** (core) builds the new agent's `AgentInput`: task, subtask spec, review feedback, and for each **direct** dependency a `DependencyInput` with its summary as `UntrustedContent` (source subtask, hash) and its artifact refs. The fields written by the planner (`goal`, title, description, acceptance, `expected_output.description`), review feedback and a blocked finding are `UntrustedContent` too (sources `planner`, `reviewer`, `subtask`). A reviewer's input holds the candidate's summary, the subtask's `acceptance` and `expected_output` and the candidate's `DependencyInput`s.
- Full artifacts are read on demand with the **`read_artifact`** command. The `CapabilityManager` grants it only for artifacts of the subtask's direct dependencies and its own (a reviewer: the candidate's and those of the candidate's direct dependencies); everything else is `CapabilityDenied`. Content comes back as `UntrustedContent`.
- **Accept:** when a subtask is `DONE`, the orchestrator calls `workspace.accept(s)`: its artifacts are frozen and readable for dependents; a change set is also applied to the accepted view, so dependents find the changed files in their containers.
- **Conflicts:** change sets are accepted in completion order; parallel subtasks cannot have overlapping write scopes (plan validation, ADR-0008), so two change sets never touch the same file. Contradictions between documents are resolved by the dependent agent and checked by its reviewer.
- **Failures:** a dependency that ends `CANCELLED` or `BUDGET_EXCEEDED` cancels its dependents; while it is `ESCALATED` or `BLOCKED`, dependents stay `PENDING`.
- **Defect in an accepted dependency:** accepted artifacts are never changed. The worker submits `outcome: blocked` with `blocked_by` (must be a direct dependency, otherwise `submit_rejected`) and a `finding`; the subtask becomes `BLOCKED`, the strategy adds one fix subtask (ADR-0008), and the blocked subtask returns to `PENDING` with the fix as a new dependency; its `/work` is discarded and it starts again from the accepted view with its finding in its input. The fix's write scope must not overlap any subtask that is neither its ancestor nor its descendant (plan rules 5 and 7). A subtask that already depends on the fix for `blocked_by` and blocks on it again needs a new amendment. A block when `max_amendments` is used up escalates the subtask (`ESCALATED`, reason `blocked`); the human can then allow one more amendment (`AMEND`) or abort.
- **Exactly one sink subtask** (plan rule 8; nobody depends on it) for every task: its acceptance states the result of the whole task (code: integration + the full test suite; documents: the summary) and it depends directly on the subtasks whose artifacts it combines. The run output is the document and data artifacts of the sink + `run.patch` from all accepted change sets (only if non-empty) + `report.json`; a stopped run exports nothing.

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
| The core adds a summary subtask when the plan has several sinks | A subtask the planner did not plan and the reviewers did not expect; the planner can make the sink itself |
| Several sinks, the artifacts of all of them exported | The output has no single result whose acceptance states the whole task; intermediate documents end up in the output |

## Trade-offs

- ✅ Small, predictable context: summaries in the prompt, details only when the agent asks.
- ✅ Every read of another agent's work is a checked, logged command; injection in a result stays data.
- ✅ Works the same for code (change sets) and non-code work (documents).
- ❌ Quality depends on good summaries; a reviewer checks the summary together with the result.
- ❌ An agent may need extra tool calls (and budget) to read artifacts.

## Verification

Scenario 2 (fan-in): s1 and s2 run in parallel, s3 starts only after both are `DONE`, its input contains both summaries as `UntrustedContent`, `read_artifact` on s1's document succeeds and on an artifact of an unrelated subtask raises `CapabilityDenied`; exactly one document artifact of the sink (title `summary.md`) is exported, as `s3-<artifact_id>.md`. Scenario 9: s3 blocked by s1 → fix subtask → s3 `DONE`. Unit tests: readiness with multiple dependencies, cancellation propagation, summary length limit, agent-written refs ignored.

# ADR-0002: Read-only snapshot; results leave only as a patch and documents

**Status:** Proposed · **Date:** 2026-12-02 (revised: generalised from code-only; first version 2026-11-26) · **Related:** [Class diagram 2.3](../class_diagrams/ClassDiagram_OrchestrationCommands.png), ADR-0005, ADR-0012

## Context / Problem

Agents produce results: changed files (code or any text), new documents (reports, summaries), structured data. Writing directly into the user's files means a malicious or wrong change is applied before anyone reviewed it, and parallel or rejected attempts leave the files in an unknown state. Running the user's code (tests, shell) would require real sandboxing. The framework must not assume that every task is about code.

## Decision

- At run start the core reads the **explicitly allowed input files** (source code, notes, data — any text) into an in-memory `Workspace` snapshot. The user's files are never written.
- Results are **artifacts** of three kinds:
  - `changeset` — a worker's `write_file` commands change only its subtask's change set in the snapshot (toolset `files`);
  - `document` and `data` — created with `write_artifact` (toolset `artifacts`).
- After all reviewers approve, a change set is committed to the approved snapshot version, so dependent subtasks read the updated files; documents are stored with the subtask's `Result`.
- At the end the user gets, only for a completed, trusted run: one **unified diff (`run.patch`)** of all approved change sets, the **documents of the sink subtasks** as files under `runs/<id>/out/`, and `report.json`.
- No shell and no test execution in the baseline.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Write into the user's files with confirmation (Claude Code / pi style) | Unreviewed changes touch real files; hard to undo after a rejected round or with parallel agents |
| Git worktree per worker + run tests | Code-only; needs merge logic and process sandboxing |
| Only a patch as output | Non-code tasks (reports, summaries) have no natural "diff" |

## Trade-offs

- ✅ Nothing reaches the user's files without review; tampering or budget stops leave them untouched.
- ✅ Scope checks are simple: a path is allowed or not; an artifact belongs to a subtask or not.
- ✅ The same mechanism serves code and non-code tasks.
- ❌ No real test execution — review is the only quality gate (stated explicitly in the report).
- ❌ Large inputs need explicit allow-lists.

## Verification

Unit tests: writes outside `scope.write` are rejected; `export()` is refused for an `UNTRUSTED` run; scenario 1 exports a patch, scenario 2 exports `summary.md`.

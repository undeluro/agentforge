# ADR-0002: Folder snapshot in, reviewed artifacts out

**Status:** Proposed · **Date:** 2026-12-06 (revised: whole folder with a deny-list, agents work on copies in containers, generic `accept`; 2026-12-02: generalised from code-only; first version 2026-11-26) · **Related:** [Class diagram 2.3](../class_diagrams/ClassDiagram_OrchestrationCommands.png), ADR-0005, ADR-0012, ADR-0013

## Context / Problem

Agents produce results: changed files (code or any text), new documents (reports, summaries), structured data. Writing directly into the user's files means a malicious or wrong change is applied before anyone reviewed it, and parallel or rejected attempts leave the files in an unknown state. Agents work in containers (ADR-0013) and need the files of the project there, including the ones a test or a build needs. The framework must not assume that every task is about code.

## Decision

- **Input = a project folder.** At run start the core copies the folder into an in-memory `Workspace` snapshot, without the deny-list: `.git/`, `.env*`, keys and certificates, `.ssh/`, `agentforge.toml`, files matched by `.gitignore`, files over 10 MiB, plus `[snapshot] exclude` from the run config. The user's folder is never written.
- **Views.** Each agent container gets a view: the accepted version of the snapshot (only `scope.read` for workers, everything for the planner) plus, for a worker, its own earlier changes; a reviewer gets the candidate's changes on top.
- **Artifacts** are the results, of three kinds:
  - `changeset` — at submit the core copies the container's `/work` out, diffs it against the accepted view (so a rework's change set stays complete) and keeps only changes inside `scope.write` (outside → `submit_rejected`);
  - `document` and `data` — stored with `write_artifact` (core tool).
- **Accept.** When a subtask is `DONE`, `Workspace.accept(s)` freezes all its artifacts, makes them readable for dependents and part of the output; for a `changeset` it also applies the changes to the accepted view. The core does the same for every task; only the `changeset` kind touches the file view. Accepted artifacts are never changed; a fix is a new subtask (ADR-0012).
- **Output**, only for a completed, trusted run: one **unified diff (`run.patch`)** from the original snapshot to the accepted view, the **documents of the sink subtasks** under `runs/<id>/out/`, and `report.json` (cost, review rounds, plan amendments, dependency-file changes).

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Write into the user's files with confirmation (Claude Code / pi style) | Unreviewed changes touch real files; hard to undo after a rejected round or with parallel agents |
| Explicit file allow-list (previous version) | Tests and builds need many files the user does not think of; every forgotten file breaks a run |
| Mount the project folder into the containers | Agents would write into the real files; host paths differ between platforms |
| Git worktree per worker | Code-only; needs git and merge logic; non-code tasks have no repository |
| Only a patch as output | Non-code tasks (reports, summaries) have no natural "diff" |

## Trade-offs

- ✅ Nothing reaches the user's files without review; tampering or budget stops leave them untouched.
- ✅ Agents see a real project tree, so tests and builds work.
- ✅ The same `accept` and the same output path serve code and non-code tasks.
- ❌ Everything not on the deny-list may be sent to the model provider; the user must keep secrets out of the folder or add them to `exclude`.
- ❌ Large folders cost memory and copy time; the 10 MiB file limit and `exclude` keep it small.

## Verification

Unit tests: deny-listed files never enter the snapshot; changes outside `scope.write` are refused at submit; `accept` applies a change set and freezes documents; `export()` is refused for an `UNTRUSTED` run; scenario 1 exports a patch, scenario 2 exports `summary.md`.

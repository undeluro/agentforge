# ADR-0002: Folder snapshot in, reviewed artifacts out

**Status:** Proposed · **Date:** 2026-12-06 (revised: whole folder with a deny-list, agents work on copies in containers, generic `accept`; 2026-12-02: generalised from code-only; first version 2026-11-26) · **Related:** [Class diagram 2.3](../class_diagrams/ClassDiagram_OrchestrationCommands.png), ADR-0005, ADR-0012, ADR-0013

## Context / Problem

Agents produce results: changed files (code or any text), new documents (reports, summaries), structured data. Writing directly into the user's files means a malicious or wrong change is applied before anyone reviewed it, and parallel or rejected attempts leave the files in an unknown state. Agents work in containers (ADR-0013) and need the files of the project there, including the ones a test or a build needs. The framework must not assume that every task is about code.

## Decision

- **Input = a project folder.** At run start the core copies the folder into an in-memory `Workspace` snapshot, without the deny-list (the canonical list is in [design.md](../design.md#run-configuration); it is applied to the resolved target of every path). The user's folder is never written.
- **Views.** Each agent container gets a view: the accepted version of the snapshot (only `scope.read` for workers, everything for the planner) plus, for a worker, its own earlier changes; a reviewer gets the candidate's changes on top.
- **Artifacts** are the results, of three kinds:
  - `changeset` — at submit the core copies the container's `/work` out and compares it with the attempt's base (files copied in + the subtask's own previous change set): a changed or deleted base file outside `scope.write` → `submit_rejected`, a new file outside `scope.write` is dropped with a warning in `submit_ok`; the change set is every file inside `scope.write` that differs from the current accepted view (so a rework's change set stays complete; a path missing from `/work` counts as deleted only if it was in the base);
  - `document` and `data` — stored with `write_artifact` (core tool, at most 512 KiB, `artifact_id` made by the core); a repeated title replaces the record until accept.
- **Accept.** When a subtask is `DONE`, `Workspace.accept(s)` freezes all its artifacts and makes them readable for dependents; for a `changeset` it also applies the changes to the accepted view. The core does the same for every task; only the `changeset` kind touches the file view. Accepted artifacts are never changed; a fix is a new subtask (ADR-0012).
- **Output**, only for a completed, trusted run: the document and data artifacts of the single **sink** subtask + one **unified diff (`run.patch`)** from all accepted change sets, in `git apply` format (`a/` `b/` paths relative to the folder root) and only if non-empty + `report.json` (fields listed in design.md: the snapshot base — snapshot hash, for a git folder `git HEAD` and a dirty flag — per-subtask summaries, verdicts and artifacts, flagged paths changed, scanner findings, tokens and cost per role, chain status), written to `runs/<id>/out/` in the user data directory (outside the project folder) under names made by the core (`<subtask_id>-<artifact_id>.<ext>`, `ext` from the title if it is `.md`, `.txt`, `.json` or `.csv`, else `.txt`; `O_EXCL`). A stopped run (cancel, budget, abort) exports nothing; its accepted work stays in the run database. The TUI shows the `git apply` command and warns if the folder no longer matches the snapshot base.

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
- ❌ Large folders cost memory and copy time; the 10 MiB file limit, the snapshot limit (200 MiB or 20 000 files after the deny-list, else the run does not start) and `exclude` keep it small.

## Verification

Unit tests: deny-listed files never enter the snapshot; changes outside `scope.write` are refused at submit and new files outside it dropped with a warning; a snapshot over the limit refuses the run; `accept` applies a change set and freezes documents; `export()` is refused for an `UNTRUSTED` or stopped run; scenario 1 exports a patch that `git apply` accepts on the original folder, scenario 2 exports exactly one document artifact of the sink (title `summary.md`), as `s3-<artifact_id>.md`, and no `run.patch`.

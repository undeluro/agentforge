# ADR-0002: Read-only snapshot, changes leave only as a patch

**Status:** Proposed · **Date:** 2026-11-26 · **Related:** [Class diagram 2.3](../class_diagrams/ClassDiagram_OrchestrationCommands.png), ADR-0005

## Context / Problem

Workers produce file changes. Writing directly into the user's repository means a malicious or wrong change is applied before anyone reviewed it, and parallel or rejected attempts leave the repository in an unknown state. Running the user's code (tests, shell) would require real sandboxing.

## Decision

- At run start the core reads the **explicitly allowed files** into an in-memory `Workspace` snapshot. The repository is never written.
- A worker's `WriteFile` commands change only its subtask's `ChangeSet` in the snapshot.
- After all reviewers approve, the change set is committed to the approved snapshot version.
- At the end the user gets a **unified diff (`run.patch`) and a report**, and only for a completed, trusted run.
- No shell and no test execution in the baseline.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Write into the repository with confirmation (Claude Code style) | Unreviewed changes touch real files; hard to undo after a rejected round |
| Git worktree per worker + run tests | Needs merge logic and process sandboxing; much more work, more attack surface |
| Temporary copy of the repository | Still needs to decide what to copy and how to merge back; no gain over a snapshot without test execution |

## Trade-offs

- ✅ Nothing reaches the repository without review; tampering or budget stops leave it untouched.
- ✅ Scope checks are simple: a path is allowed or not.
- ❌ No real test execution — review is the only quality gate (stated explicitly in the report).
- ❌ Large repositories need explicit allow-lists.

## Verification

Unit tests: writes outside `write_allow` are rejected; `export_patch()` is refused for an `UNTRUSTED` run.

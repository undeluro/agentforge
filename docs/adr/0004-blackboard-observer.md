# ADR-0004: Blackboard for shared state, Observer for change propagation

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (review, accept and blocked events) · **Patterns:** Blackboard, Observer · **Related:** [Class diagram 2.1](../class_diagrams/ClassDiagram_CoreState.png)

## Context / Problem

Several parties need the same run state: the scheduler needs subtask states and dependencies, reviewers need artifacts, the TUI must show a live task board, the transcript must record every change and the budget guard must count usage. If each component keeps its own copy or polls others, state diverges and coupling grows.

## Decision

- **Blackboard:** one `Blackboard` owned by the core (main process) holds subtasks, their states, their `Result`s and the artifact records (content is stored by the `Workspace`). Agent containers never see it; the core posts their results, and the `ContextBuilder` reads dependency results from it (ADR-0012).
- **Observer:** every blackboard change is published as an `Event` on the `EventBus`. `Orchestrator`, `TuiView`, `TranscriptRecorder` and `BudgetGuard` implement `Observer` and react; nobody polls. The orchestrator reacts to subtask events:
  - `SUBTASK_IN_REVIEW` → `run_reviews(s)` starts the reviewer containers;
  - `SUBTASK_DONE` → `workspace.accept(s)`, then the next scheduling round `step()`, which starts every subtask that became ready, in parallel;
  - `SUBTASK_REJECTED` → rework of `s` with the review feedback;
  - `SUBTASK_BLOCKED` → plan amendment (ADR-0008, ADR-0012), then `step()`;
  - `SUBTASK_FAILED` → retry in a new container, or escalation after the retry;
  - a human decision on an escalation → retry, abort or one more amendment, then `step()`.
- The run ends when no subtask is active or can become ready (all `DONE` → verify and export).

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Each agent keeps its own state, results passed along | No single source of truth for the board and the transcript |
| Polling the board from the UI and guards | Wasted work, missed intermediate transitions, harder to test |
| External message broker (Redis, RabbitMQ) | Overkill: all agent containers are started by one core on one machine |

## Trade-offs

- ✅ New consumers (e.g. a metrics view, a web dashboard) subscribe without touching producers.
- ✅ Transcript and budget see every change in the same order.
- ❌ Observer order and exceptions in observers must be defined (a failing observer must not break the run).
- ❌ The blackboard can grow into a "global variable"; access stays through methods, not raw fields.

## Verification

Scenario 1: the board shows each subtask's history `PENDING → IN_PROGRESS → IN_REVIEW → DONE`; the TUI view received every transition. Scenario 2: the `SUBTASK_DONE` event of the last dependency starts the dependent subtask without polling.

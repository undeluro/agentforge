# ADR-0004: Blackboard for shared state, Observer for change propagation

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (review, accept and blocked events) · **Patterns:** Blackboard, Observer · **Related:** [Class diagram 2.1](../class_diagrams/ClassDiagram_CoreState.png)

## Context / Problem

Several parties need the same run state: the scheduler needs subtask states and dependencies, reviewers need artifacts, the TUI must show a live task board, the transcript must record every change and the budget guard must count usage. If each component keeps its own copy or polls others, state diverges and coupling grows.

## Decision

- **Blackboard:** one `Blackboard` owned by the core (main process) holds subtasks, their states, their `Result`s and the artifact records (content is stored by the `Workspace`). Agent containers never see it; the core posts their results, and the `ContextBuilder` reads dependency results from it (ADR-0012).
- **Observer:** every blackboard change is published as an `Event` on the `EventBus`. `Orchestrator`, `TuiView`, `TranscriptRecorder` and `BudgetGuard` implement `Observer` and react; nobody polls. The orchestrator handles events strictly one at a time from one asyncio queue; long actions (reviews, amendments) run in the background and report back as new events; cancelling a subtask also cancels its background tasks and their containers, and an event for a terminal subtask or a stopped run is dropped and logged to the transcript. It reacts to:
  - `SUBTASK_IN_REVIEW` → `run_reviews(s)` starts the reviewer containers of the round in the background (the first reject cancels the other reviewers and their check containers);
  - `SUBTASK_DONE` → `workspace.accept(s)`;
  - `SUBTASK_REJECTED` → rework of `s` with the review feedback, or `ESCALATED` (`review_limit`) after the last round;
  - `SUBTASK_BLOCKED` → plan amendment in the background (ADR-0008, ADR-0012), reported as `AMENDMENT_READY` / `AMENDMENT_FAILED`;
  - `SUBTASK_FAILED` → retry in a new container, or escalation after the retry;
  - `SUBTASK_ESCALATED`, `SUBTASK_CANCELLED`, `SUBTASK_BUDGET_EXCEEDED` → nothing more;
  - `HUMAN_DECISION` → the decision allowed for the escalation reason (retry, abort, one more amendment or review round), or, for a run waiting after two invalid plans, a new planner attempt or abort;
  - `RUN_STOP` (`user_cancel` | `budget`) → cancel the background tasks, `cancel` to every container, every non-terminal subtask `CANCELLED` or `BUDGET_EXCEEDED`.
- After **every** event the orchestrator calls `step()`: 1) cancel the dependents of `CANCELLED` / `BUDGET_EXCEEDED` subtasks, 2) start every ready subtask into free slots, in parallel, 3) check the end of the run.
- A subtask is **active** while `IN_PROGRESS`, `RETRY`, `IN_REVIEW`, or `BLOCKED` with an amendment running. The run is `RUNNING` while a subtask is active or can become ready; when none is: an open escalation or plan failure → `WAITING_FOR_HUMAN` (back to `RUNNING` after `RETRY`, `AMEND` or one more round); all `DONE` → verify and export, `DONE`; stopped by budget or ended by a `BUDGET_EXCEEDED` subtask → `BUDGET_EXCEEDED`; otherwise `CANCELLED`; the last two export nothing.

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

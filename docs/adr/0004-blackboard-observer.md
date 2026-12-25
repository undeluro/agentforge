# ADR-0004: Blackboard for shared state, Observer for change propagation

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (review, accept and blocked events), 2026-12-25 (failing observer, events for every state) · **Patterns:** Blackboard, Observer · **Related:** [Class diagram 2.1](../class_diagrams/ClassDiagram_CoreState.png), [pattern document](../patterns/Observer.md)

## Context / Problem

Several parties need the same run state: the scheduler needs subtask states and dependencies, reviewers need artifacts, the TUI must show a live task board, the transcript must record every change and the budget guard must count usage. If each component keeps its own copy or polls others, state diverges and coupling grows.

## Decision

- **Blackboard:** one `Blackboard` owned by the core (main process) holds subtasks, their states, their `Result`s and the artifact records (content is stored by the `Workspace`). Agent containers never see it; the core posts their results, and the `ContextBuilder` reads dependency results from it (ADR-0012).
- **Observer:** every blackboard change is published as an `Event` on the `EventBus`. `Orchestrator`, `TuiView`, `TranscriptRecorder` and `BudgetGuard` implement `Observer` and react; nobody polls. The orchestrator handles events strictly one at a time from one asyncio queue; long actions (reviews, amendments) run in the background and report back as new events; cancelling a subtask also cancels its background tasks and their containers, and an event for a terminal subtask or a stopped run is dropped and logged to the transcript. It reacts to:
  - `SUBTASK_IN_REVIEW` → `run_reviews(s)` starts the reviewer containers of the round in the background (the first reject cancels the other reviewers and their check containers);
  - `SUBTASK_DONE` → `workspace.accept(s)`;
  - `SUBTASK_REJECTED` → rework of `s` with the review feedback; after the last round `reject()` has already set `ESCALATED` (`review_limit`) and only `step()` follows;
  - `SUBTASK_BLOCKED` → plan amendment in the background (ADR-0008, ADR-0012), reported as `AMENDMENT_READY` / `AMENDMENT_FAILED`;
  - `SUBTASK_FAILED` → retry in a new container, or escalation after the retry;
  - `SUBTASK_ESCALATED`, `SUBTASK_CANCELLED`, `SUBTASK_BUDGET_EXCEEDED` → nothing more;
  - `HUMAN_DECISION` → the decision allowed for the escalation reason (retry, abort, one more amendment or review round), or, for a run waiting after two invalid plans, a new planner attempt or abort;
  - `RUN_STATUS` → nothing; the orchestrator publishes it when the status of the run changes, for the transcript and the TUI;
  - `RUN_STOP` (`user_cancel` | `budget` | `observer_failed`) → cancel the background tasks, `cancel` to every container, every non-terminal subtask `CANCELLED` (`budget`: `BUDGET_EXCEEDED`).
- **Order and failures:** the bus calls the observers in the order in which they are subscribed: `TranscriptRecorder`, `BudgetGuard`, `Orchestrator`, `TuiView` (first the record, then the reaction, then the display). Each observer has a flag `critical`. An exception in `TuiView` (`critical = False`) is logged and the run goes on. An exception in a critical observer stops the run, because without the record or the budget a security property is lost: the bus stops delivering the event, drops the failed observer and sends `RUN_STOP` (`observer_failed`) to the others.
  - The same applies when `TranscriptStore.append` or a call to the `BudgetGuard` raises outside the bus (`CommandInvoker`, `Mediator`): the command is not executed or its result is not returned, and `RUN_STOP` (`observer_failed`) is sent. `BudgetExceeded` is not such a failure: it is the normal refusal (`model_denied`). If the transcript itself is broken, the reason goes to the diagnostic log and the TUI.
  - The orchestrator is critical too. Its `on_event` only puts the event on its queue; an unhandled error in its event loop or in a background task it started (reviews, amendment) is caught in `start_run()`: all containers are killed, the run ends `CANCELLED` and nothing is exported.
- **`BudgetGuard` as an observer:** token usage reaches it directly from the `CommandInvoker`. From events it counts the review rounds (the limit itself is checked by the state `InReview`) and pauses the run timer from `SUBTASK_ESCALATED` until the `HUMAN_DECISION`. For the approval queue and a failed plan there is no subtask event, so the `CommandInvoker` and the `Orchestrator` call `pause_timer()` and `resume_timer()` directly. The timer stays paused while at least one question is open.
- **Events without a reaction:** `SUBTASK_PENDING`, `SUBTASK_IN_PROGRESS`, `SUBTASK_RETRY` and `PROGRESS` (text from an agent) are for the transcript and the TUI, so that they see every state change. The orchestrator ignores them.
- After **every** event it handles, the orchestrator calls `step()`: 1) cancel the dependents of `CANCELLED` / `BUDGET_EXCEEDED` subtasks, 2) start every ready subtask into free slots, in parallel, 3) check the end of the run.
- A subtask is **active** while `IN_PROGRESS`, `RETRY`, `IN_REVIEW`, or `BLOCKED` with an amendment running. A run stopped by `RUN_STOP`, or by `ABORT` after two invalid plans, ends with the status of the reason (`budget` → `BUDGET_EXCEEDED`, otherwise `CANCELLED`) and exports nothing, even if every subtask is already `DONE`. Otherwise the run is `RUNNING` while a subtask is active or can become ready; when none is: an open escalation or plan failure → `WAITING_FOR_HUMAN` (back to `RUNNING` after `RETRY`, `AMEND` or one more round); all `DONE` → verify and export, `DONE`; otherwise (`ABORT`) `CANCELLED`, and nothing is exported.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Each agent keeps its own state, results passed along | No single source of truth for the board and the transcript |
| Polling the board from the UI and guards | Wasted work, missed intermediate transitions, harder to test |
| External message broker (Redis, RabbitMQ) | Overkill: all agent containers are started by one core on one machine |

## Trade-offs

- ✅ New consumers (e.g. a metrics view, a web dashboard) subscribe without touching producers.
- ✅ Transcript and budget see every change in the same order.
- ❌ The order of the observers matters and each new observer must decide whether it is critical.
- ❌ The blackboard can grow into a "global variable"; access stays through methods, not raw fields.

## Verification

Scenario 1: the board shows each subtask's history `PENDING → IN_PROGRESS → IN_REVIEW → DONE`; the TUI view received every transition. Scenario 2: the `SUBTASK_DONE` event of the last dependency starts the dependent subtask without polling. Unit tests: an exception in the TUI view does not stop the run (`test_failing_tui_does_not_stop_run`); an exception in the recorder or the budget guard stops it and nothing is exported (`test_failed_critical_observer_stops_run`, also when it fails on the last `SUBTASK_DONE`); an unhandled error in the orchestrator loop ends the run `CANCELLED` (`test_orchestrator_error_stops_run`).

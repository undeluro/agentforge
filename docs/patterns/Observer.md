# Observer

**Decision record:** [ADR-0004](../adr/0004-blackboard-observer.md) · **Code:** `core/events.py`

## Idea

One object announces that something has changed, and all interested objects are told about it. The one that announces does not know who listens or what they do.

## Roles

| Role in the pattern | In AgentForge |
|---|---|
| Subject | `EventBus`: `subscribe(o)` and `publish(e)` |
| Main source of events | `Blackboard`: publishes an `Event` for every state change of a subtask. Human decisions, changes of the run status, run stops and agent progress come from other parts of the core |
| Observer | `Observer`: `on_event(e)` and the flag `critical` |
| ConcreteObserver | `TranscriptRecorder`, `BudgetGuard`, `Orchestrator`, `TuiView` |

**Difference from the textbook:** there the subject holds the state and notifies about itself. Here these are two classes: the `Blackboard` holds the state, the `EventBus` only delivers.

**Not a message queue:** the `EventBus` calls the observers directly, one after another, in the same process. Only the orchestrator puts the event on its own queue, because its reaction takes longer.

## Classes

![Observer pattern: classes](Observer_Class.png)

## Behaviour

![Observer pattern: sequence](Observer_Sequence.png)

## Why we use it

When a subtask changes, four parts of the system must know: the transcript, the budget, the orchestrator and the screen.

- **Each observer has its own reason.** The recorder writes the audit trail, the `BudgetGuard` counts review rounds and pauses the run timer while a human is asked (token usage reaches it directly from the `CommandInvoker`), the orchestrator starts the next work, the TUI redraws the board.
- **Nobody polls.** The orchestrator starts the next subtasks when the event arrives. It does not ask the board again and again, and no short-lived state is missed.
- **Same order for everyone.** All observers get the same events in the same order, so the transcript shows what the orchestrator reacted to.
- **Easy to extend.** A web view or metrics are one new observer. The blackboard does not change.

**Without it** the blackboard would call the transcript, the budget, the orchestrator and the screen itself, and each new listener would mean changing it.

## When an observer fails

- `TuiView` is not critical: the exception is logged and the run goes on.
- `TranscriptRecorder` and `BudgetGuard` are critical: the run stops with `RUN_STOP` (`observer_failed`) and exports nothing. A run without a record or a budget limit is not safe to continue. The same holds when they fail in a direct call from the `CommandInvoker` or the `Mediator`. A used-up budget is not a failure but a normal refusal.
- `Orchestrator`: its `on_event` only fills a queue. An unhandled error in its loop or in its background tasks is caught in `start_run()`: all containers are killed, the run ends `CANCELLED` and exports nothing.

## Cost

The flow is harder to follow than direct calls, because the publisher does not show who reacts. The order of the observers matters and has to be fixed.

**Sources:** `Observer_Class.drawio`, `Observer_Sequence.drawio` (draw.io)

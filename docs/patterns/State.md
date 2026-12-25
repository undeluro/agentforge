# State

**Decision record:** [ADR-0006](../adr/0006-state.md) · **Code (planned):** `core/subtask_state.py`

## Idea

An object behaves differently depending on its state. Instead of `if` / `else` on a status field, each state is its own class, and the object passes every call to its current state object.

## Roles

| Role in the pattern | In AgentForge |
|---|---|
| Client | `Mediator` (results and verdicts: `submit()`, `reject()`, …) and `Orchestrator` (`start()`, `fail()`, …). They report what happened and never set the state |
| Context | `SubtaskEntry`: holds the current state and the counters `review_rounds` and `retries` |
| State | `SubtaskState`: every method raises `IllegalTransition` by default |
| ConcreteState | `Pending`, `InProgress`, `InReview`, `Blocked`, `Retry`, `Escalated`, `Done`, `BudgetExceeded`, `Cancelled`. The state object itself sets the next state on the entry |

## Classes

![State pattern: classes](State_Class.png)

## Behaviour

![State pattern: sequence](State_Sequence.png)

The full graph of all transitions is in [design.md](../design.md#subtask-states).

## Why we use it

A subtask has nine states and eleven possible calls, and most combinations are not allowed. Several subtasks change at the same time, because agents run in parallel.

- **Forbidden by default.** A state class lists only its legal moves. A move nobody thought about raises an error instead of passing silently.
- **No result without a review.** Only `InReview` overrides `approve()`, so `Done` cannot be reached in another way. This is the most important rule of the system, and here the structure enforces it.
- **Rules live where they apply.** "Retry once, then escalate" is in `InProgress`, "at most `max_review_rounds` rounds" (3 by default) is in `InReview`, "which human decisions are allowed" is in `Escalated`.

**Without it** these rules would be spread over `if` / `else` chains in the orchestrator, and each new state would mean checking all of them again.

## Cost

Nine small classes, and the whole graph is not visible in one place in the code. A table of transitions would be shorter, but the counters and the rules of `Escalated` would need extra guard functions, and what happens on entering a state would be scattered in the orchestrator.

## State or Strategy?

The class diagrams look the same. In Strategy the client chooses one algorithm and it stays (here: `DecompositionStrategy`, chosen per run). In State the object changes its own state during its life, and each state knows which one may follow.

**Sources:** `State_Class.drawio`, `State_Sequence.drawio` (draw.io)

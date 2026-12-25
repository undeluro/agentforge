# ADR-0006: State pattern for the subtask lifecycle

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (state `BLOCKED`) · **Pattern:** State · **Related:** [Class diagram 2.1](../class_diagrams/ClassDiagram_CoreState.png), [pattern document](../patterns/State.md)

## Context / Problem

A subtask moves through `PENDING, IN_PROGRESS, IN_REVIEW, BLOCKED, RETRY, ESCALATED, DONE, BUDGET_EXCEEDED, CANCELLED`. Which move is legal depends on the current state (e.g. no `DONE` without review, one retry then escalation, a pending subtask is cancelled when a dependency fails). Several subtasks are active at once, because independent subtasks run in parallel agent containers. With an enum and `if/else` chains in the orchestrator, illegal jumps are easy to introduce and hard to see.

## Decision

- `SubtaskState` is an abstract class whose transition methods (`start`, `submit`, `block`, `amend`, `escalate`, `approve`, `reject`, `fail`, `exceed`, `cancel`, `decide`) **raise `IllegalTransition` by default**.
- Each concrete state overrides only its legal moves and sets the next state on the `SubtaskEntry`.
- Counters (`review_rounds`, `retries`) live on the entry and are checked by the states: `InProgress.fail` goes to `RETRY` once, then to `ESCALATED` (`worker_failed`); `InReview.reject` in round `max_review_rounds` (3) goes to `ESCALATED` (`review_limit`), not to `BUDGET_EXCEEDED`. A human `RETRY` resets `retries`; `review_rounds` never resets, "one more round" grants +1; a block resets nothing.
- An agent container that crashes, times out, sends an invalid message, uses up a per-attempt limit (calls, tokens, time) or gets `model_denied` for a provider error counts as a worker failure (`fail`). `BUDGET_EXCEEDED` is reached only through a run-level limit (`RUN_STOP` `budget`). A reviewer container that fails is started again once; a second failure escalates the subtask (`InReview.fail`, `review_failed`).
- `BLOCKED` is entered when a worker reports a defect in an accepted dependency; `amend` moves it back to `PENDING` with the fix subtask as a new dependency, or to `ESCALATED` (`blocked`) when no amendment is possible (ADR-0012).
- `ESCALATED` stores its reason; `Escalated.decide` accepts only the decisions allowed for it: `worker_failed` → `RETRY` (`IN_PROGRESS`); `blocked` → `AMEND` (`BLOCKED`); `review_failed` → `RETRY` (`IN_REVIEW`, same candidate, every role of the round); `review_limit` → one more round (`IN_PROGRESS`); every reason → `ABORT` (`CANCELLED`).
- A run stop (`RUN_STOP`) moves every non-terminal subtask, in any state, to `CANCELLED` (user, failed critical observer) or `BUDGET_EXCEEDED` (budget).

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Enum + transition table (dict) | Compact, but behaviour on entering a state (e.g. queue an escalation) ends up scattered in the orchestrator |
| `if/else` in the orchestrator | Illegal transitions are not prevented structurally |
| State-machine library | External dependency for nine states; pattern is no longer visible in our code |

## Trade-offs

- ✅ Illegal transitions cannot happen silently; each state is small and testable.
- ❌ Nine small classes; the full transition graph is spread across them (documented in the design).

## Verification

Unit tests for every legal and illegal transition; a Hypothesis state-machine test checks that no path reaches `DONE` without `IN_REVIEW`. Scenario 3: `IN_PROGRESS → RETRY → IN_PROGRESS → ESCALATED` (the second failure escalates directly). A per-attempt limit takes the same path (`test_attempt_limit_is_failure`), never `BUDGET_EXCEEDED`. Scenario 5: three rejects → `ESCALATED` (`review_limit`). Scenario 9: `IN_PROGRESS → BLOCKED → PENDING → IN_PROGRESS → IN_REVIEW → DONE`. Scenarios 11 and 13: each human decision only from its reason; a decision not allowed for the reason raises.

# ADR-0006: State pattern for the subtask lifecycle

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-02 · **Pattern:** State · **Related:** [Class diagram 2.1](../class_diagrams/ClassDiagram_CoreState.png)

## Context / Problem

A subtask moves through `PENDING, IN_PROGRESS, IN_REVIEW, RETRY, ESCALATED, DONE, BUDGET_EXCEEDED, CANCELLED`. Which move is legal depends on the current state (e.g. no `DONE` without review, one retry then escalation, a pending subtask is cancelled when a dependency fails). Several subtasks are active at once, because independent subtasks run in parallel agent processes. With an enum and `if/else` chains in the orchestrator, illegal jumps are easy to introduce and hard to see.

## Decision

- `SubtaskState` is an abstract class whose transition methods (`start`, `submit`, `approve`, `reject`, `fail`, `exceed`, `cancel`) **raise `IllegalTransition` by default**.
- Each concrete state overrides only its legal moves and sets the next state on the `SubtaskEntry`.
- Counters (`review_rounds`, `retries`) live on the entry; limits are checked by the budget guard.
- An agent process that crashes or sends an invalid message counts as a worker failure (`fail`).

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Enum + transition table (dict) | Compact, but behaviour on entering a state (e.g. queue an escalation) ends up scattered in the orchestrator |
| `if/else` in the orchestrator | Illegal transitions are not prevented structurally |
| State-machine library | External dependency for eight states; pattern is no longer visible in our code |

## Trade-offs

- ✅ Illegal transitions cannot happen silently; each state is small and testable.
- ❌ Eight small classes; the full transition graph is spread across them (documented in the design).

## Verification

Unit tests for every legal and illegal transition; a Hypothesis state-machine test checks that no path reaches `DONE` without `IN_REVIEW`. Scenario 3: `IN_PROGRESS → RETRY → IN_PROGRESS → ESCALATED`.

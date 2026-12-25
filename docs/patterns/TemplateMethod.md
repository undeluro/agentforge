# Template Method

**Decision record:** [ADR-0007](../adr/0007-template-method.md) · **Code:** `agents/base.py`, `agents/planner.py`, `agents/worker.py`, `agents/reviewer.py`

## Idea

A base class fixes the order of the steps of an algorithm. Subclasses fill in single steps, but they cannot change the order or leave a step out.

## Roles

| Role in the pattern | In AgentForge |
|---|---|
| AbstractClass | `BaseAgent` |
| Template method | `run(inp)`: marked `@final`, never overridden |
| Fixed steps | `call_model`, `handle_tool_calls`, `on_finish`: also `@final` |
| Abstract steps | `build_prompt(inp)` and `parse_result(response)`: every role has its own |
| Hook | `prepare_context(inp)`: empty by default, a role may override it |
| ConcreteClass | `PlannerAgent`, `WorkerAgent`, `ReviewerAgent`, and `SecurityReviewerAgent` as the extension |
| Client | `serve()` in `agent.py`: creates the role from the registry and calls `run()` |

**Difference from the textbook:** some fixed steps wait for the core, which runs in another process. `call_model` sends a message and continues when the answer arrives, so the steps are `async`.

## Classes

![Template Method pattern: classes](TemplateMethod_Class.png)

## Behaviour

![Template Method pattern: sequence](TemplateMethod_Sequence.png)

## Why we use it

Every role does the same: build a prompt, ask the model, run the tools it wants, read the answer, submit it, and continue if the core refuses the result.

- **The loop exists once.** A mistake in it is corrected in one place, and no role can forget a step, e.g. to go on after `submit_rejected`.
- **A role is short.** It answers two questions: what do I ask, and how do I read the answer? `SecurityReviewerAgent` changes only the question.
- **It is easy to test.** The loop is tested with one role, each role only with its prompt and its parser.

**Without it** each role would have its own copy of the loop, and after some changes the copies would differ.

## What it is not used for

The template is not a security boundary. It runs in the agent's container, which we do not trust. Rights, budget and the transcript are checked in the core for every `model_request` and every core tool (see [Command](Command.md)), even if somebody replaced the whole loop.

## Cost

Inheritance ties all roles to `BaseAgent`: a change of `run()` changes all of them. A role that needs another loop does not fit in; until now none does. The alternative, one loop that gets the two steps as functions, is discussed in the ADR.

**Sources:** `TemplateMethod_Class.drawio`, `TemplateMethod_Sequence.drawio` (draw.io)

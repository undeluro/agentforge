# Command

**Decision record:** [ADR-0005](../adr/0005-command.md) · **Code (planned):** `tools/`

## Idea

A request is turned into an object. The code that runs the request does not need to know what it does, so it can check, log, queue or refuse every request in the same way.

## Roles

| Role in the pattern | In AgentForge |
|---|---|
| Client | The agent in its container. It cannot create objects in the core, it only sends a `model_request` or `tool_call` over its `AgentChannel` |
| Invoker | `CommandInvoker`. It turns the message into a command object and runs it |
| Command | `Command`: `required_action()`, `target()`, `execute(ctx)` and the flag `dangerous` |
| ConcreteCommand | `CallModel`, `ReadArtifact`, `WriteArtifact`, `RunCheck`, `Deploy` (example of a dangerous command) |
| Receiver | `LLMProvider`, `Workspace`, `AgentSupervisor` (starts the check container): they do the real work. A command reaches them through its `CommandContext` |

**Difference from the textbook:** there the client creates the command. Here the invoker creates it, because the client is untrusted and sits on the other side of a container boundary. There is also no `undo()`: accepted results are never changed, a correction is a new subtask, and a dangerous command waits for approval before it runs.

## Classes

![Command pattern: classes](Command_Class.png)

## Behaviour

![Command pattern: sequence](Command_Sequence.png)

## Why we use it

An agent may do what it wants inside its container, but model calls and core tools need the core. (Results and progress messages also leave the container, but they go through the `Mediator`.) Each command must pass the same steps in the same order: rights → budget (model calls) → log → human approval (dangerous commands) → execution. With commands these steps are written once, in `invoke()`.

- **No way around the checks.** A model call is a command too, so budget and transcript cannot be skipped.
- **Approval needs an object.** A dangerous request has to wait in the `ApprovalQueue` until a person decides. The object holds all data of the request, so it can be shown to the person and run later.
- **Everything is logged,** also refusals and human decisions.
- **Easy to extend.** A new core tool is one new class, registered in a toolset, with its action in the policy table. The invoker does not change.

**Without it** every tool would repeat the checks, and one forgotten check in one tool would be a security hole.

## Cost

More classes than plain functions, and one extra step between the request and the work. We accept this because the invoker is the security boundary of the system.

**Sources:** `Command_Class.drawio`, `Command_Sequence.drawio` (draw.io)

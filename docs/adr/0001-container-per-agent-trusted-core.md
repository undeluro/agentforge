# ADR-0001: Trusted core on the host, one container per agent

**Status:** Proposed · **Date:** 2026-12-06 (revised: agents run in containers, the core calls the models; 2026-12-02: one child process per agent; first version 2026-11-26: single process) · **Related:** [Physical architecture](../architecture/Architecture_Physical.png), ADR-0003, ADR-0005, ADR-0009, ADR-0012, ADR-0013

## Context / Problem

AgentForge lets language models plan, do and review work. Model output can be wrong or malicious (prompt injection, role impersonation, endless loops). Something must decide what actually happens — which agent runs, what it may touch, when a run stops — and that decision must not depend on a model behaving well.

The first version ran everything in one Python process; after the consultation each agent became its own child process with no tools, and every tool call was executed by the core. A walkthrough of a real task (add pagination, run the tests) showed the limits of that: agents must be able to run tests, use the project's toolchain and install packages, or a worker cannot check its own work. Doing all of that through core-side tools needs approval steps, command allow-lists and file lists for every command, and the agent process itself still runs on the host without isolation.

## Decision

- **Main process `agentforge` on the host:** Textual TUI and the trusted core — orchestrator, mediator, blackboard, context builder, `CommandInvoker` with the model gateway (provider adapters), security services, workspace, storage, `AgentSupervisor`. It is plain code, not a model. Only the core starts agents, grants capabilities, calls models, changes subtask state and accepts results. It is the only Docker client.
- **One Docker container per agent attempt** (planner, each worker, each reviewer), started by the `AgentSupervisor` through the `Sandbox` interface (ADR-0013). It runs the `BaseAgent.run()` loop for one role and its local tools (files, shell) on a copy of its part of the folder. Inside, the agent may do what its work needs: edit files, run tests, install packages.
- **Communication:** only an `AgentChannel` — one JSON object per line on the container's stdin/stdout, validated on both sides (message list in [design.md](../design.md#agent-channel-protocol-jsonl-over-the-containers-stdinstdout)). The core binds a channel to one `agent_id` and `subtask_id`.
- **The core is the only way out:**
  - **models** are called by the core: the agent sends `model_request`, the core checks the budget, calls the role's provider with the role's key, logs request and response and returns `model_response`. The container holds no key and has no route to a model;
  - **core tools** (artifacts, dangerous tools) are `tool_call`s executed by the `CommandInvoker`;
  - **file changes** leave only at `submit`: the core copies `/work` out, compares it with the attempt's base (the files copied in plus the subtask's own previous change set), rejects changes outside `scope.write` and sends the change set (files inside `scope.write` that differ from the current accepted view) to review;
  - **network** is limited to an allow-listed package proxy, on a separate internal network per container (ADR-0013).
- Independent subtasks run **in parallel**, up to `max_parallel_agents` (default 3); every container start goes through one `AgentSupervisor` queue.
- For unit tests the channel and the sandbox have **in-process / local implementations** (`FakeSandbox`, in `tests/` only), so most tests are fast, deterministic and need no Docker. A real run always uses `DockerSandbox`; without Docker it is refused.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Everything in one process (first version) | Trust boundaries and per-agent keys only by convention; no parallel subtasks without threads |
| One child process per agent on the host, all tools in the core (previous version) | Agents cannot run tests or the project's toolchain without approval steps and command lists; the agent process itself is not isolated from the user's files |
| Agent processes on the host, only commands in containers | Two isolation models; packages need a separate approval phase; a compromised agent process still runs with the user's rights |
| Agent containers that call the model themselves | The role key and a route to the Internet would sit next to agent-written code, which could steal the key or bypass the budget |
| Client/server split (FastAPI server + separate UI client) | Adds an HTTP API, auth and a second UI stack without solving isolation |
| Threads or asyncio tasks for agents | Shared memory: no boundary for keys and state |
| LLM as orchestrator (as in Claude Code) | The component that grants permissions would be untrusted |
| Use an existing agent (e.g. pi) as the agent runtime | Patterns would live in someone else's code; pi is only a reference (see design.md), copying it would be plagiarism |

## Trade-offs

- ✅ Each agent is isolated from the host and from the other agents; a crashing, hanging or compromised agent is killed with its container.
- ✅ Agents can do real work (tests, linters, package installs) without approvals or command allow-lists.
- ✅ Keys never leave the core; every model call is budgeted and logged in one place, so the transcript holds the whole conversation of every agent.
- ✅ Independent subtasks run in parallel; the same Linux environment on every host OS.
- ❌ Real runs need Docker; starting a container costs about a second per agent attempt.
- ❌ Inside the container the core does not check each file operation; the boundary is what leaves the container (submit, model requests, core tools).
- ❌ A protocol to define, validate and test; debugging across containers is harder (mitigated by the in-process channel, `FakeSandbox` and a transcript of every message).

## Verification

Unit tests on the in-process channel and `FakeSandbox`; scenario tests with `FakeProvider`; `tests/sandbox/` against real Docker. Checks: the container environment holds no key; a model request is answered only by the core; a container that does not answer `cancel` within 2 s is killed; a malformed or oversized line closes the channel and fails the subtask (`RETRY`); changes outside `scope.write` are refused at submit (scenario 8).

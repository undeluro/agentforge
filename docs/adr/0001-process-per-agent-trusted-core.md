# ADR-0001: Trusted core in the main process, one child process per agent

**Status:** Proposed · **Date:** 2026-12-02 (revised after the consultation; first version 2026-11-26: single process) · **Related:** [Physical architecture](../architecture/Architecture_Physical.png), ADR-0003, ADR-0005, ADR-0012

## Context / Problem

AgentForge lets language models plan, do and review work. Model output can be wrong or malicious (prompt injection, role impersonation, endless loops). Something must decide what actually happens — which agent runs, what it may touch, when a run stops — and that decision must not depend on a model behaving well.

The first version ran everything (TUI, core, agents) in one Python process. At the consultation this was questioned: AgentForge is a program made of cooperating parts, and real agents are separate running units. In one process the trust boundary between agents and the per-agent credentials exist only as code conventions: any agent object could reach every key and every other agent's memory. Independent subtasks could also not run at the same time without threads.

## Decision

- **Main process `agentforge`:** Textual TUI and the trusted core — orchestrator, mediator, blackboard, state machine, `CommandInvoker` with all tools, security services, storage, `AgentSupervisor`. It is plain code, not a model. Only the core spawns agents, grants capabilities, executes tools, changes subtask state and touches files or keys.
- **One child process `agentforge-agent` per running agent** (planner, each worker, each reviewer). It runs the `BaseAgent.run()` loop for one role and its provider adapter, and nothing else.
- **Communication:** only an `AgentChannel` — one JSON object per line on the child's stdin/stdout, validated on both sides (message list in [design.md](../design.md#agent-channel-protocol-jsonl-over-stdinstdout)). The core binds a channel to one `agent_id` and `subtask_id`.
- **The child has no tools.** A model's tool call is forwarded to the core as `tool_call`; the core checks and executes it and returns `tool_result`. Each model call must first be granted by the core (`call_request` → `call_granted`).
- **Start-up:** `AgentSupervisor` starts the child with `asyncio.create_subprocess_exec`, an empty temporary working directory and a minimal environment containing only that role's API key. It kills the child on cancel, budget stop or timeout.
- Independent subtasks run **in parallel**, up to `max_parallel_agents` (default 3).
- For unit tests the same channel interface has an **in-process implementation**, so most tests stay fast and deterministic.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Everything in one process (first version) | Trust boundaries and per-agent keys only by convention; no parallel subtasks without threads; does not show that the system is several cooperating programs |
| Client/server split (FastAPI server + separate UI client) | Adds an HTTP API, auth and a second language/UI stack; still leaves agents inside one server process |
| Agents as separate network services (one HTTP service per role) | Needs ports, auth and service discovery on one machine; pipes give the same isolation without a network listener |
| Threads or asyncio tasks for agents | Shared memory: no OS boundary for keys and state |
| LLM as orchestrator (as in Claude Code) | The component that grants permissions would be untrusted |
| Use an existing agent (e.g. pi) or framework as the agent process | Patterns would live in someone else's code; pi is only a reference (see design.md), copying it would be plagiarism |

## Trade-offs

- ✅ Real OS boundary between agents: one key per process, separate memory, a crashing or hanging agent is killed without affecting the core.
- ✅ Independent subtasks run in parallel.
- ✅ All tools and checks stay in one trusted place; the child cannot act without the core.
- ❌ A protocol to define, validate and test; process start-up costs ~100 ms per agent.
- ❌ Children run as the same OS user; without an OS sandbox a compromised child process could still read user files (residual risk, see the threat model). The child contains no code that does this.
- ❌ Debugging is harder across processes; mitigated by the in-process channel for tests and by logging every message to the transcript.

## Verification

Unit tests on the in-process channel; scenario tests through real child processes with `FakeProvider`. Process tests: the child environment contains exactly one key; a child that does not answer `cancel` within 2 s is killed; a malformed or oversized line closes the channel and fails the subtask (`RETRY`).

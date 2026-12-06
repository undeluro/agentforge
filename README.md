# AgentForge — Architecture Documentation Package

**Subject system:** AgentForge — a small multi-agent task framework in which planner, worker and reviewer agents, each running in its own OS process, cooperate on tasks (changing code, writing documents, summarising notes, …) through a trusted orchestration core
**Team:** 4 students
**Stack:** Python 3.12 · asyncio · Pydantic · httpx · Textual · SQLite · pytest
**Standard:** ISO/IEC/IEEE 42010:2011 (architecture description framing)
**Design summary:** [docs/design.md](docs/design.md) · **Course requirements:** [docs/requirements/](docs/requirements/)

---

## Table of Contents

1. [Architecture Diagrams](#1-architecture-diagrams)
   - 1.1 [Logical Architecture](#11-logical-architecture)
   - 1.2 [Physical Architecture](#12-physical-architecture)
   - 1.3 [Run Flow](#13-run-flow)
2. [Class Diagrams](#2-class-diagrams)
   - 2.1 [Run, Blackboard and Subtask State](#21-run-blackboard-and-subtask-state)
   - 2.2 [Agents, Decomposition and Model Providers](#22-agents-decomposition-and-model-providers)
   - 2.3 [Orchestration, Mediator and Tool Commands](#23-orchestration-mediator-and-tool-commands)
   - 2.4 [Security Model](#24-security-model)
   - 2.5 [Agent Processes and Result Passing](#25-agent-processes-and-result-passing)
3. [Design Decisions](#3-design-decisions)
4. [Security](#4-security)
5. [Change Readiness](#5-change-readiness)
6. [How to Open Source Files](#6-how-to-open-source-files)

---

# 1. Architecture Diagrams

## 1.1 Logical Architecture

The logical architecture is split by process. The left frame is the **main process** (`agentforge`, trusted code): Presentation, Orchestration Core, Process Management, Tool Layer, Security Services and Data & Workspace. The right frame is one **agent process** (`agentforge-agent`, one per running agent, untrusted): the agent roles built on `BaseAgent` and the Provider Layer that calls the model. The two frames meet only at the `AgentChannel` (JSON lines over the agent's stdin/stdout); the `AgentSupervisor` spawns and kills the agent processes. Every box is connected. Solid arrows show who calls whom, dashed arrows are events from the `EventBus` (Observer). The circled numbers ①–⑬ give the order of one run; the box on the right of the diagram lists the steps. The `DecompositionStrategy` returns the checked plan to the `Orchestrator` (⑥), which writes the subtasks as `PENDING`, asks the `Blackboard` for all ready subtasks (⑦) and starts one agent process per ready subtask in parallel (⑨). Steps ⑦–⑫ repeat: every `DONE` or reject event that the `EventBus` delivers to the `Orchestrator` starts the next round, until every subtask is `DONE`. The `Blackboard` holds the subtasks together with their states (State pattern) and results. Every agent result — plan, result or verdict — goes through the `Mediator`, which scans it and routes it by type. An agent's `tool_call` goes to the `CommandInvoker`, which runs four checks in order (1 rights, 2 budget, 3 log, 4 human approval if the tool is dangerous) before a toolset touches the Workspace. The `commands` toolset runs tests and linters only in a throw-away Docker container below the main process (no network, no host files); new packages reach the image only after human approval. Green **[ code ]** boxes are plain Python; red **[ AGENT · LLM ]** boxes are language-model roles. The run flow in 1.3 shows the same order over time.

![Logical Architecture Diagram](docs/architecture/Architecture_Logical.png)

**Source file:** `docs/architecture/Architecture_Logical.drawio` (draw.io)

**Alternative view — layered style (as in the course lecture):** the same components as stacked layers, each using only the layer below it.

![Logical Architecture — layered view](docs/architecture/Architecture_Logical_Lecture.png)

**Source file:** `docs/architecture/Architecture_Logical_Lecture.drawio` (draw.io)

---

## 1.2 Physical Architecture

The physical architecture uses swimlane boundaries to represent actual machine boundaries. The **Developer Machine** swimlane holds the terminal, the main process `agentforge` (Textual TUI, trusted core, tools and the agent supervisor; no network listener) and the child processes `agentforge-agent` — one per running agent, at most three in parallel — connected to the main process by stdin/stdout pipes carrying JSON lines. Each child holds only its own role's API key and makes the model calls; it never touches files. Commands such as tests run in throw-away containers of the local **Docker Engine** (rootless on Linux, Docker Desktop on Windows and macOS), started only by the main process, without network; only the approved image build for new packages reaches the package registry (PyPI). Local files are the read-only user input files, role definition files, the per-run SQLite file and the output directory (patch, documents, report). The **Inference Server** swimlane is a separate Linux machine with an NVIDIA GPU in the team LAN: a TLS reverse proxy with a bearer token in front of Ollama (or vLLM), which listens only on its own loopback interface. The **External Services** swimlane contains the OpenRouter API, the model vendors behind it, the package registry and the GitHub repository. A push to GitHub triggers the **CI** swimlane — tests on the fake provider, linters, SAST, dependency and secret scanning, without any API keys. Inter-machine edges carry explicit protocol and port labels.

![Physical Architecture Diagram](docs/architecture/Architecture_Physical.png)

**Source file:** `docs/architecture/Architecture_Physical.drawio` (draw.io)

**Alternative view — device style (as in the course lecture):** the same deployment drawn as hardware icons, with the protocol on every connection.

![Physical Architecture — device view](docs/architecture/Architecture_Physical_Lecture.png)

**Source file:** `docs/architecture/Architecture_Physical_Lecture.drawio` (draw.io)

---

## 1.3 Run Flow

The run flow shows one run from task to result as numbered steps across four lanes: the developer, the main process (trusted code), the agent processes (LLM) and the model server. The example is a fan-in: subtasks s1 and s2 run in parallel, and s3 starts only when both are approved, with their summaries and artifact links as input. Blue arrows are JSON lines between the main process and an agent process; orange arrows are HTTPS calls to the model. The step numbers are the same as on the logical diagram (①–⑬), so each step can be found there as a call between components; steps ⑦–⑫ appear twice because they repeat for s3.

![Run Flow](docs/architecture/Architecture_RunFlow.png)

**Source file:** `docs/architecture/Architecture_RunFlow.drawio` (draw.io)

---

# 2. Class Diagrams

## 2.1 Run, Blackboard and Subtask State

The core class diagram models shared run state and the subtask lifecycle. A **Run** owns one **Blackboard** («Blackboard»), which holds the **SubtaskEntry** records and the **Artifact**s produced by agents — change sets, documents or data (**ArtifactKind**); artifact content is always `UntrustedContent`. A SubtaskEntry carries what the plan said about it (role, toolsets, `depends_on`, scope, expected output, acceptance criteria) and, once finished, its `Result`; `is_ready()` is true when every dependency is `DONE`. Every change is published to the **EventBus** («Subject»), which notifies registered **Observer**s — the **Orchestrator** (starts the next round of ready subtasks on `SUBTASK_DONE` / `SUBTASK_REJECTED`), **TuiView**, **TranscriptRecorder** and **BudgetGuard** — so that nothing polls (Observer pattern). Each SubtaskEntry delegates its transitions to its current **SubtaskState** (State pattern): the abstract state raises `IllegalTransition` by default, and each of the eight concrete states overrides only the moves that are legal from it (a `Pending` subtask can also be cancelled when a dependency fails). **RunStatus** carries the run-level outcome, including `UNTRUSTED`.

![Class Diagram — Run, Blackboard and Subtask State](docs/class_diagrams/ClassDiagram_CoreState.png)

**Source file:** `docs/class_diagrams/ClassDiagram_CoreState.drawio` (draw.io)

---

## 2.2 Agents, Decomposition and Model Providers

The agent class diagram models how roles are defined, created and connected to models. **BaseAgent** fixes the lifecycle in `run()` and lets roles override only `build_prompt()` and `parse_result()` (Template Method); the fixed steps talk to the core over the agent's channel — a model call is first granted by the core, a tool call is forwarded and its result awaited. **PlannerAgent**, **WorkerAgent**, **ReviewerAgent** and the extension **SecurityReviewerAgent** return a `PlanDraft`, a `Result` or a `Verdict`. Each role is described by a **RoleConfig** loaded from `agents/roles/*.md`, and the **AgentRegistry** («Registry / Factory») creates agents by role name, so a new role is registered without touching the orchestrator. Task splitting is a **DecompositionStrategy** (Strategy). **LLMPlannerStrategy** is trusted code: it starts the planner process, reads its untrusted **PlanDraft**, validates it and re-plans once; **FixedTemplateStrategy** needs no model. Both return a validated **Plan** of **SubtaskSpec**s. Models sit behind the **LLMProvider** interface (Adapter) with **OpenAICompatibleProvider** (key read from the agent process's own environment), the scripted **FakeProvider** for tests, and a dashed **AnthropicProvider** showing where a new API would plug in.

![Class Diagram — Agents and Providers](docs/class_diagrams/ClassDiagram_AgentsProviders.png)

**Source file:** `docs/class_diagrams/ClassDiagram_AgentsProviders.drawio` (draw.io)

---

## 2.3 Orchestration, Mediator and Tool Commands

The orchestration class diagram models who drives a run and how agents act. The **Orchestrator** («Observer» of the event bus) takes a **RunRequest**, launches every ready subtask (in parallel, through the agent supervisor), handles results and reviews and applies **HumanDecision**s for escalations and approvals. All agent messages go through the **Mediator** («Mediator»), which knows the sender from the channel, never from the **Message**, and hands content to other agents only as **UntrustedContent** (source, subtask, hash, text). Every tool call arriving from an agent process becomes a **Command** object (`ReadFile`, `ListFiles`, `WriteFile`, `ReadDiff`, `ReadArtifact`, `WriteArtifact`) executed by the **CommandInvoker**, which checks the capability token and budget, records the call and routes dangerous commands to the **ApprovalQueue** (Command pattern). The toolset `commands` adds **RunCommand** (a command name from the run config) and **InstallDeps** (dangerous): they do not run anything on the host but hand the work to the **Sandbox** interface — **DockerSandbox** in real runs, **FakeSandbox** in tests (Adapter) — and new packages are installed by a **DependencyInstaller** (**PipInstaller** in the baseline; Strategy). Commands are grouped into **Toolset**s (`files`, `artifacts`, `commands`) and operate on the **Workspace** — the in-memory snapshot of allowed input files with one **ChangeSet** per subtask, plus the artifacts — which exports the final patch and documents.

![Class Diagram — Orchestration and Commands](docs/class_diagrams/ClassDiagram_OrchestrationCommands.png)

**Source file:** `docs/class_diagrams/ClassDiagram_OrchestrationCommands.drawio` (draw.io)

---

## 2.4 Security Model

The security class diagram models the six security properties. The **CapabilityManager** mints an immutable **CapabilitySet** of **Capability** tokens for each agent as role policy (**PolicyTable**) ∩ subtask scope, plus read access to the artifacts of the subtask's direct dependencies, and checks every **Action** against it, raising `CapabilityDenied`. The **BudgetGuard** («Observer») grants each model call an agent process asks for, keeps a run **Budget** and one per subtask over each **Metric** and raises `BudgetExceeded`. The **TranscriptStore** appends **TranscriptEntry** records linked and signed by **HashChain** (SHA-256 + HMAC), persists them through the **RunStorage** interface (**SqliteRunStorage**, **InMemoryRunStorage** for tests) and returns a **VerifyResult** with the first broken index. The **InjectionScanner** emits **SecurityEvent**s for role impersonation and permission requests. **RoleKeys** holds one API key per role and is used only by the agent supervisor to build one child process environment.

![Class Diagram — Security Model](docs/class_diagrams/ClassDiagram_Security.png)

**Source file:** `docs/class_diagrams/ClassDiagram_Security.drawio` (draw.io)

---

## 2.5 Agent Processes and Result Passing

This diagram answers two questions: how agents run as separate processes, and how the results of several agents become the input of one agent. The **AgentSupervisor** starts an **AgentProcess** per agent (at most `max_parallel`), with an environment containing only that role's key, and kills it on cancel, budget stop or timeout. Each process is reached through an **AgentChannel** — **SubprocessChannel** (JSON lines on stdin/stdout, 1 MiB line limit) or **InProcessChannel** for tests — which carries **ProtocolMessage**s of the types in **MessageType**. Every agent ends with one **Result**: a short summary and a list of **ArtifactRef**s. When a subtask's dependencies are all `DONE`, the **ContextBuilder** builds its **AgentInput**: the task, the subtask spec, review feedback and one **DependencyInput** per direct dependency (summary as `UntrustedContent` + artifact refs). The agent reads full artifacts with `read_artifact`, which is allowed only for its dependencies' artifacts (see [ADR-0012](docs/adr/0012-result-passing-between-subtasks.md)).

![Class Diagram — Agent Processes and Result Passing](docs/class_diagrams/ClassDiagram_ProcessesResults.png)

**Source file:** `docs/class_diagrams/ClassDiagram_ProcessesResults.drawio` (draw.io)

---

# 3. Design Decisions

Each pattern and key architectural choice is justified in an Architecture Decision Record (problem, decision, rejected alternatives, trade-offs, verification) in [`docs/adr/`](docs/adr/). The ideas taken from the [pi](https://pi.dev) coding agent, used only as a reference, are listed in [design.md](docs/design.md#reference-pi-pidev).

| ADR | Decision | Pattern | Where in code |
|---|---|---|---|
| [0001](docs/adr/0001-process-per-agent-trusted-core.md) | Trusted core in the main process, one child process per agent, JSONL channel | — | `core/orchestrator.py`, `process/` |
| [0002](docs/adr/0002-snapshot-and-artifacts.md) | Read-only snapshot; results leave only as a patch and documents | — | `workspace/` |
| [0003](docs/adr/0003-mediator.md) | All agent messages go through one mediator | **Mediator** | `core/mediator.py` |
| [0004](docs/adr/0004-blackboard-observer.md) | Shared board; changes pushed to observers | **Blackboard + Observer** | `core/blackboard.py`, `core/events.py` |
| [0005](docs/adr/0005-command.md) | Every tool call is a checked command object, executed in the core | **Command** | `tools/` |
| [0006](docs/adr/0006-state.md) | Subtask lifecycle as state objects | **State** | `core/subtask_state.py` |
| [0007](docs/adr/0007-template-method.md) | One fixed agent lifecycle | **Template Method** | `agents/base.py` |
| [0008](docs/adr/0008-strategy.md) | Task decomposition chosen per run; planner output validated | **Strategy** | `planning/` |
| [0009](docs/adr/0009-adapter-providers.md) | Providers behind one interface, OpenAI-compatible first | Adapter | `providers/` |
| [0010](docs/adr/0010-registry.md) | Roles created by name from a registry | Registry / Factory | `agents/registry.py` |
| [0011](docs/adr/0011-storage-repository.md) | Storage behind an interface | Repository | `storage/` |
| [0012](docs/adr/0012-result-passing-between-subtasks.md) | Dependent subtasks get summaries + artifact references | — | `core/context.py` |
| [0013](docs/adr/0013-docker-command-sandbox.md) | Tests, linters and builds run as named commands in a throw-away Docker container; packages only after approval | Adapter (`Sandbox`), Strategy (`DependencyInstaller`) | `sandbox/` |

---

# 4. Security

The full STRIDE analysis — assets, trust boundaries, threats with mitigations and tests, and residual risks — is in [`docs/security/threat-model.md`](docs/security/threat-model.md).

| Required property | Mechanism | Proof |
|---|---|---|
| Trust boundaries between agents | Own OS process per agent; channel bound to one agent; mediator wraps peer output as `UntrustedContent` | Scenario 4, channel tests |
| Capability propagation | Capabilities = role policy ∩ subtask scope (+ dependencies' artifacts), minted only by the orchestrator | Scenarios 2 and 4, inheritance test |
| Infinite-loop and cost protection | Every model call granted by `BudgetGuard`; process time limit; `BUDGET_EXCEEDED` | Scenario 5 |
| Transcript integrity | SHA-256 hash chain + HMAC, `verify_chain()` → `UNTRUSTED` | Scenario 6 |
| Injection spreading between agents | Output and summaries quoted as data, `InjectionScanner`; capabilities hold even if detection fails | Scenarios 2 and 4, adversarial corpus |
| Per-agent scoped credentials | One key per role, only in that agent process's environment | No-key-in-prompt test, child-env test |
| Isolated command execution | Named commands from the run config only; one Docker container per command with no network, no host files, no keys, non-root user and limits; new packages only after human approval | Scenario 8, `tests/sandbox/` |

**Automated security tests:** negative and abuse cases in `tests/security/`, channel and supervisor tests in `tests/process/`, scenarios 2, 4–6 and 8 in `tests/scenarios/`, all offline on `FakeProvider` and `FakeSandbox`; sandbox tests against real Docker in `tests/sandbox/`.
**CI:** SAST (bandit), dependency scanning (pip-audit), secret scanning (gitleaks), tests — every push, without API keys.
**No secrets in the repository:** keys only from environment variables; `.env` is ignored, `.env.example` is committed.

---

# 5. Change Readiness

The week-6 hidden change request should be absorbed by adding a class or a configuration entry, not by editing the core.

| Likely change | Absorbed by | Core changes |
|---|---|---|
| New model provider / API format | New `LLMProvider` adapter (ADR-0009) | None |
| New agent role or reviewer | Subclass of `BaseAgent` + role file + `registry.register` (ADR-0010); a worker-like specialist is a role file only | None |
| New kind of work (e.g. web research, data analysis) | New `Command` subclasses grouped in a new toolset + policy entries (ADR-0005) | None |
| New way to split tasks | New `DecompositionStrategy` (ADR-0008) | None |
| New storage backend | New `RunStorage` implementation (ADR-0011) | None |
| New permission or limit rule | `PolicyTable` / `Metric` configuration | None for new values; a new rule *kind* adds a check in `CapabilityManager` or `BudgetGuard` |
| Stronger agent isolation (containers, OS sandbox) | Different start-up in `AgentSupervisor`; the channel protocol stays the same (ADR-0001) | None outside `process/` |
| Other container engine (e.g. Podman) | New `Sandbox` implementation (ADR-0013) | None |
| Other package manager (npm, …) | New `DependencyInstaller` implementation (ADR-0013) | None |
| New command (e.g. `build`) | Entry in the user's run config | None |
| New UI (web, IDE) | New `Observer` on the event bus | An API layer would be needed |

---

# 6. How to Open Source Files

**draw.io** (`.drawio`) — open at [app.diagrams.net](https://app.diagrams.net) or in the draw.io desktop app via **File → Open**. To re-export a PNG with the desktop CLI:

```bash
drawio -x -f png -s 1.2 -b 20 -o docs/architecture/Architecture_Logical.png docs/architecture/Architecture_Logical.drawio
```

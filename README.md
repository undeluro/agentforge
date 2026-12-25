# AgentForge — Architecture Documentation Package

**Subject system:** AgentForge — a small multi-agent task framework in which planner, worker and reviewer agents, each running in its own throw-away Docker container on a copy of the project folder, cooperate on tasks (changing code, writing documents, summarising notes, …) through a trusted orchestration core
**Team:** 4 students
**Stack:** Python 3.12 · asyncio · Pydantic · httpx · Textual · SQLite · Docker · pytest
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
   - 2.3 [Orchestration, Mediator and Core Commands](#23-orchestration-mediator-and-core-commands)
   - 2.4 [Security Model](#24-security-model)
   - 2.5 [Agent Containers and Result Passing](#25-agent-containers-and-result-passing)
   - 2.6 [Design Patterns in Detail](#26-design-patterns-in-detail)
3. [Design Decisions](#3-design-decisions)
4. [Security](#4-security)
5. [Change Readiness](#5-change-readiness)
6. [How to Open Source Files](#6-how-to-open-source-files)
7. [Install and Run](#7-install-and-run)

---

# 1. Architecture Diagrams

## 1.1 Logical Architecture

The logical architecture is split by trust. The left frame is the **main process** (`agentforge`, trusted code on the host): Presentation, Orchestration Core, Agent Management, Tool Layer (core commands), Security Services, Data & Workspace and the Provider Layer — the model gateway, so only the core ever calls a model (OpenRouter or the team's inference server) and holds the keys. The right frame is one **agent container** (Docker, image `agentforge-agent`, one per agent attempt, untrusted): the agent roles built on `BaseAgent` and their local tools (files, shell), working on `/work`, a copy of the agent's part of the project folder. Below it is the **package proxy** container, the only network exit of agent containers (allow-list, default PyPI); each agent container whose agent has the `shell` toolset has its own internal network shared only with the proxy; the others (planner, reviewers, non-code workers) have no network. The frames meet only at the `AgentChannel` (JSON lines over the container's stdin/stdout); the `AgentSupervisor` starts and kills the containers, copies the view in and `/work` out. Every box is connected. Solid arrows show who calls whom, dashed arrows are events from the `EventBus` (Observer). The circled numbers ①–⑬ give the order of one run; the box on the right lists the steps. The `DecompositionStrategy` starts the Planner with input from the `ContextBuilder` (④) and returns the checked plan to the `Orchestrator` (⑥), which writes the subtasks as `PENDING`, asks the `Blackboard` for all ready subtasks (⑦), builds their input (⑧) and starts one container per ready subtask in parallel (⑨). The agent works freely inside its container; its model requests and core tools go to the `CommandInvoker`, which runs four checks in order (1 rights, 2 budget, 3 log, 4 human approval if the tool is dangerous) (⑩). Its result is submitted through the `Mediator` (⑪), which has the `Workspace` copy the changed files out and check them against the write scope before review. The `Orchestrator` grants each agent its rights through the `CapabilityManager` (④⑨) and reacts to events one at a time, calling `step()` after each: `IN_REVIEW` starts the reviewer containers (⑫), `DONE` accepts the subtask and starts the next round, a reject starts the rework, `BLOCKED` asks the strategy for a plan amendment (`AMENDMENT_READY` / `AMENDMENT_FAILED`), a failed container is retried once and then escalated to the human (`ESCALATED`, run `WAITING_FOR_HUMAN`), `RUN_STOP` stops every container; when all subtasks are `DONE` it verifies the transcript chain and exports (⑬). Green **[ code ]** boxes are plain Python; red **[ AGENT · LLM ]** boxes are language-model roles. The run flow in 1.3 shows the same order over time.

![Logical Architecture Diagram](docs/architecture/Architecture_Logical.png)

**Source file:** `docs/architecture/Architecture_Logical.drawio` (draw.io)

**Alternative view — layered style (as in the course lecture):** the same components as stacked layers, each using only the layer below it.

![Logical Architecture — layered view](docs/architecture/Architecture_Logical_Lecture.png)

**Source file:** `docs/architecture/Architecture_Logical_Lecture.drawio` (draw.io)

---

## 1.2 Physical Architecture

The physical architecture uses swimlane boundaries to represent actual machine boundaries. The **Developer Machine** swimlane holds the terminal, the main process `agentforge` (Textual TUI, trusted core, command invoker with the provider adapters, agent supervisor; no network listener) and the local **Docker Engine** (rootless on Linux, Docker Desktop on Windows and macOS), used only by the main process. In Docker run the **agent containers** — one per agent attempt, at most three in parallel, plus short-lived check containers for reviewers' test commands (at most two) — connected to the main process by the container's stdin/stdout carrying JSON lines; they hold no keys and no host folders, each sits on its own internal network (or none, if its agent has no `shell`), and their only network exit is the **package proxy** container, which allows the configured hosts (default PyPI). All model calls are made by the main process with the role's key. Local files are the read-only project folder, role definition files and the environment with the keys (main process only); outside the project folder, in the user data directory, are the HMAC key (mode 0600) and the run data `runs/<id>/`: the SQLite file and the output directory (patch, documents, report). The **Inference Server** swimlane is a separate Linux machine with an NVIDIA GPU in the team LAN: a TLS reverse proxy with a bearer token in front of Ollama (or vLLM), which listens only on its own loopback interface. The **External Services** swimlane contains the OpenRouter API, the model vendors behind it, the package registry and the GitHub repository. A push to GitHub triggers the **CI** swimlane — tests on the fake provider, Docker sandbox tests, linters, SAST, dependency and secret scanning, without any API keys. Inter-machine edges carry explicit protocol and port labels.

![Physical Architecture Diagram](docs/architecture/Architecture_Physical.png)

**Source file:** `docs/architecture/Architecture_Physical.drawio` (draw.io)

**Alternative view — device style (as in the course lecture):** the same deployment drawn as hardware icons, with the protocol on every connection.

![Physical Architecture — device view](docs/architecture/Architecture_Physical_Lecture.png)

**Source file:** `docs/architecture/Architecture_Physical_Lecture.drawio` (draw.io)

---

## 1.3 Run Flow

The run flow shows one run from task to result as numbered steps across four lanes: the developer, the main process (trusted code), the agent containers (LLM) and the model calls, which always go through the core's `CallModel` before reaching OpenRouter or the team's server. The example is a fan-in: subtasks s1 and s2 run in parallel, and s3 starts only when both are approved and accepted, with their summaries and artifact links as input. Blue arrows are JSON lines between the main process and an agent container; orange arrows are model requests. The step numbers are the same as on the logical diagram (①–⑬), so each step can be found there as a call between components; steps ⑦–⑫ appear twice because they repeat for s3. A submitted result goes through the `Mediator` to the `Blackboard`; its events reach the `Orchestrator` one at a time, which starts the reviewer (whose `Verdict` comes back through the `Mediator`), accepts the approved subtasks, has the `ContextBuilder` build the input of s3 and starts it; at the end the `Orchestrator` verifies the log and exports.

![Run Flow](docs/architecture/Architecture_RunFlow.png)

**Source file:** `docs/architecture/Architecture_RunFlow.drawio` (draw.io)

---

# 2. Class Diagrams

## 2.1 Run, Blackboard and Subtask State

The core class diagram models shared run state and the subtask lifecycle. A **Run** (project folder, task, budget) owns one **Blackboard** («Blackboard»), which holds the **SubtaskEntry** records and the **Artifact**s produced by agents — change sets, documents or data (**ArtifactKind**); artifact content is always `UntrustedContent`. A SubtaskEntry carries what the plan said about it (role, toolsets, `depends_on`, scope, expected output, acceptance criteria) and, once finished, its `Result`; `is_ready()` is true when every dependency is `DONE`; `add_fix()` adds a plan amendment. Every change is published to the **EventBus** («Subject»), which notifies registered **Observer**s — the **Orchestrator** (one **EventType** at a time, `step()` after each: `IN_REVIEW` → reviews, `DONE` → accept + next round, `REJECTED` → rework, `BLOCKED` → amendment, `AMENDMENT_READY` / `AMENDMENT_FAILED`, a failed container → retry or escalation, `HUMAN_DECISION`, `RUN_STOP`), **TuiView**, **TranscriptRecorder** and **BudgetGuard** — so that nothing polls (Observer pattern). An error in a `critical` observer stops the run; an error in the TUI is only logged. Each SubtaskEntry delegates its transitions to its current **SubtaskState** (State pattern): the abstract state raises `IllegalTransition` by default, and each of the nine concrete states overrides only the moves that are legal from it (`Blocked` goes back to `Pending` when a fix subtask is added, or to `Escalated`); `Escalated` keeps an **EscalationReason** and its `decide()` accepts only the human decisions allowed for that reason. **RunStatus** carries the run-level outcome, including `UNTRUSTED`.

![Class Diagram — Run, Blackboard and Subtask State](docs/class_diagrams/ClassDiagram_CoreState.png)

**Source file:** `docs/class_diagrams/ClassDiagram_CoreState.drawio` (draw.io)

---

## 2.2 Agents, Decomposition and Model Providers

The agent class diagram models how roles are defined, created and connected to models. **BaseAgent** fixes the lifecycle in `run()` and lets roles override only `build_prompt()` and `parse_result()` (Template Method); it runs inside the agent container with local tools on `/work`, and the fixed steps talk to the core over the agent's channel — a model call is a `model_request` answered by the core, a core tool is a `tool_call`, the result is a `submit` that the core may reject. **PlannerAgent**, **WorkerAgent**, **ReviewerAgent** and the extension **SecurityReviewerAgent** return a `PlanDraft`, a `Result` or a `Verdict`. Each role is described by a **RoleConfig** loaded from `agents/roles/*.md` (including its provider and model), and the **AgentRegistry** («Registry / Factory») creates agents by role name, so a new role is registered without touching the orchestrator. Task splitting is a **DecompositionStrategy** (Strategy) with `decompose()` and `amend()`. **LLMPlannerStrategy** is trusted code: it starts the planner container with input from the `ContextBuilder`, reads its untrusted **PlanDraft**, validates it (including exactly one sink subtask) and re-plans once, and adds one fix subtask when a subtask is blocked (at most `max_amendments`); **FixedTemplateStrategy** needs no model. Both return a validated **Plan** of **SubtaskSpec**s. Models sit behind the **LLMProvider** interface (Adapter), used only in the core: **OpenAICompatibleProvider** (the role's key from `RoleKeys` is passed with each call, so one adapter serves all roles), the scripted **FakeProvider** for tests, and a dashed **AnthropicProvider** showing where a new API would plug in.

![Class Diagram — Agents and Providers](docs/class_diagrams/ClassDiagram_AgentsProviders.png)

**Source file:** `docs/class_diagrams/ClassDiagram_AgentsProviders.drawio` (draw.io)

---

## 2.3 Orchestration, Mediator and Core Commands

The orchestration class diagram models who drives a run and how agents reach the core. The **Orchestrator** («Observer» of the event bus) takes a **RunRequest** (project folder, task, limits), launches every ready subtask (in parallel, through the agent supervisor), starts reviews, accepts finished subtasks, asks for amendments and applies **HumanDecision**s for escalations and approvals. All agent messages go through the **Mediator** («Mediator»), which knows the sender from the channel, never from the **Message**, and hands content to other agents only as **UntrustedContent** (source, subtask, hash, text). Every action that crosses from a container into the core is a **Command** object — **CallModel** (each model request, through the role's provider and key), **ReadArtifact**, **WriteArtifact**, **RunCheck** (a reviewer's test command, run by the core in a separate check container) and the dangerous **Deploy** example — executed by the **CommandInvoker**, which checks the capability token and budget, records the call and routes dangerous commands to the **ApprovalQueue** (Command pattern). Commands are grouped into **Toolset**s. The **Workspace** holds the folder snapshot, builds each container's view, collects the changes at submit and rejects changes to files outside the write scope (new files there are dropped with a warning), keeps one **ChangeSet** per subtask plus the artifacts, accepts a subtask's results and exports the final patch and documents.

![Class Diagram — Orchestration and Commands](docs/class_diagrams/ClassDiagram_OrchestrationCommands.png)

**Source file:** `docs/class_diagrams/ClassDiagram_OrchestrationCommands.drawio` (draw.io)

---

## 2.4 Security Model

The security class diagram models the six security properties. The **CapabilityManager** mints an immutable **CapabilitySet** of **Capability** tokens for each agent as role policy (**PolicyTable**) ∩ subtask scope, plus read access to the artifacts of the subtask's direct dependencies; the tokens decide what is copied into the container, which changes are accepted at submit, which model and core tools the agent may use, and every **Action** is checked against them (`CapabilityDenied`). The **BudgetGuard** («Observer») authorises each model call the core makes for an agent, keeps a run **Budget** and one per attempt over each **Metric** and raises `BudgetExceeded`. The **TranscriptStore** appends **TranscriptEntry** records linked and signed by **HashChain** (SHA-256 + HMAC), persists them through the **RunStorage** interface (**SqliteRunStorage**, **InMemoryRunStorage** for tests) and returns a **VerifyResult** with the first broken index. The **InjectionScanner** emits **SecurityEvent**s for role impersonation and permission requests. **RoleKeys** holds one API key per role and is used only by `CallModel` in the core.

![Class Diagram — Security Model](docs/class_diagrams/ClassDiagram_Security.png)

**Source file:** `docs/class_diagrams/ClassDiagram_Security.drawio` (draw.io)

---

## 2.5 Agent Containers and Result Passing

This diagram answers two questions: how agents run in their own containers, and how the results of several agents become the input of one agent. The **AgentSupervisor** starts an **AgentContainer** per agent attempt (one start queue, at most `max_parallel_agents`; check containers for `run_check` have their own limit `max_parallel_checks`) through the **Sandbox** interface (Adapter: **DockerSandbox** in real runs, **FakeSandbox** in tests), copies the agent's view in and `/work` out, and kills the container on cancel, budget stop or timeout. Each container is reached through an **AgentChannel** — **ContainerChannel** (JSON lines on the container's stdin/stdout, 1 MiB line limit; `write_artifact` takes at most 512 KiB) or **InProcessChannel** for tests — which carries **ProtocolMessage**s of the types in **MessageType**. Every worker ends with one **Result**: `done` or `blocked` (with the dependency and the finding), a short summary and a list of **ArtifactRef**s that the core fills itself; every reviewer ends with one **Verdict** (approve, feedback), accepted only for the review round and candidate its channel is bound to. When a subtask's dependencies are all `DONE`, the **ContextBuilder** builds its **AgentInput**: the task, the subtask spec, review feedback and one **DependencyInput** per direct dependency (summary as `UntrustedContent` + artifact refs). The agent reads full artifacts with `read_artifact`, which is allowed only for its dependencies' artifacts and its own, for a reviewer the candidate's and those of the candidate's direct dependencies (see [ADR-0012](docs/adr/0012-result-passing-between-subtasks.md)).

![Class Diagram — Agent Containers and Result Passing](docs/class_diagrams/ClassDiagram_ProcessesResults.png)

**Source file:** `docs/class_diagrams/ClassDiagram_ProcessesResults.drawio` (draw.io)

---

## 2.6 Design Patterns in Detail

The diagrams above are split by subsystem, so one picture shows several patterns. Four patterns are also described on their own, each with a class diagram that names the roles, a sequence diagram and the reason why the project needs it.

| Pattern | What it does here | Document | Classes | Sequence |
|---|---|---|---|---|
| **Command** | Every model call and core tool passes the same checks before it runs | [Command.md](docs/patterns/Command.md) | [PNG](docs/patterns/Command_Class.png) | [PNG](docs/patterns/Command_Sequence.png) |
| **State** | A subtask allows only the legal moves of its current state; no result without a review | [State.md](docs/patterns/State.md) | [PNG](docs/patterns/State_Class.png) | [PNG](docs/patterns/State_Sequence.png) |
| **Observer** | A change on the board reaches the transcript, the budget, the orchestrator and the screen without polling | [Observer.md](docs/patterns/Observer.md) | [PNG](docs/patterns/Observer_Class.png) | [PNG](docs/patterns/Observer_Sequence.png) |
| **Template Method** | Every role runs the same loop and only says what to ask and how to read the answer | [TemplateMethod.md](docs/patterns/TemplateMethod.md) | [PNG](docs/patterns/TemplateMethod_Class.png) | [PNG](docs/patterns/TemplateMethod_Sequence.png) |

---

# 3. Design Decisions

Each pattern and key architectural choice is justified in an Architecture Decision Record (problem, decision, rejected alternatives, trade-offs, verification) in [`docs/adr/`](docs/adr/). The ideas taken from the [pi](https://pi.dev) coding agent, used only as a reference, are listed in [design.md](docs/design.md#reference-pi-pidev).

| ADR | Decision | Pattern | Where in code |
|---|---|---|---|
| [0001](docs/adr/0001-container-per-agent-trusted-core.md) | Trusted core on the host is the only way out; one Docker container per agent, JSONL channel | — | `core/orchestrator.py`, `process/` |
| [0002](docs/adr/0002-snapshot-and-artifacts.md) | Folder snapshot in (deny-list); reviewed artifacts out as a patch and documents; generic `accept` | — | `workspace/` |
| [0003](docs/adr/0003-mediator.md) | All agent messages go through one mediator | **Mediator** | `core/mediator.py` |
| [0004](docs/adr/0004-blackboard-observer.md) | Shared board; changes pushed to observers | **Blackboard + Observer** | `core/blackboard.py`, `core/events.py` |
| [0005](docs/adr/0005-command.md) | Every model call and core tool is a checked command object, executed in the core | **Command** | `tools/` |
| [0006](docs/adr/0006-state.md) | Subtask lifecycle as state objects (incl. `BLOCKED`) | **State** | `core/subtask_state.py` |
| [0007](docs/adr/0007-template-method.md) | One fixed agent lifecycle | **Template Method** | `agents/base.py` |
| [0008](docs/adr/0008-strategy.md) | Task decomposition and plan amendments chosen per run; planner output validated | **Strategy** | `planning/` |
| [0009](docs/adr/0009-adapter-providers.md) | Providers behind one interface, OpenAI-compatible first, called only by the core | Adapter | `providers/` |
| [0010](docs/adr/0010-registry.md) | Roles created by name from a registry | Registry / Factory | `agents/registry.py` |
| [0011](docs/adr/0011-storage-repository.md) | Storage behind an interface | Repository | `storage/` |
| [0012](docs/adr/0012-result-passing-between-subtasks.md) | Dependent subtasks get summaries + artifact references; defects in accepted work become fix subtasks | — | `core/context.py` |
| [0013](docs/adr/0013-agent-containers.md) | Agents run in throw-away Docker containers: no keys, no host files, network only through a package proxy | Adapter (`Sandbox`) | `sandbox/`, `process/` |

---

# 4. Security

The full STRIDE analysis — assets, trust boundaries, threats with mitigations and tests, and residual risks — is in [`docs/security/threat-model.md`](docs/security/threat-model.md).

| Required property | Mechanism | Proof |
|---|---|---|
| Trust boundaries between agents | Own Docker container per agent; channel bound to one agent; `ContextBuilder` wraps peer output as `UntrustedContent`; reviewers run the candidate's code only in separate check containers | Scenario 4, channel tests, `test_reviewer_has_no_shell` |
| Capability propagation | Capabilities = role policy ∩ subtask scope (+ dependencies' artifacts), minted only by the orchestrator; they decide the view copied in, the core tools and the accepted changes | Scenarios 2, 4 and 8, inheritance test |
| Infinite-loop and cost protection | Every model call made by the core after a `BudgetGuard` check (per attempt and per run); container limits; review-round and per-attempt limits → `RETRY` / `ESCALATED`; run-level limit → `BUDGET_EXCEEDED` | Scenarios 5 and 12 |
| Transcript integrity | SHA-256 hash chain + HMAC, `verify_chain()` → `UNTRUSTED` | Scenario 6 |
| Injection spreading between agents | Output and summaries quoted as data, `InjectionScanner`; capabilities hold even if detection fails | Scenarios 2 and 4, adversarial corpus |
| Per-agent scoped credentials | One key per role, held by the core and used only for that role's model calls; no key in any container | No-key-in-prompt test, container-env test |
| Isolated agent execution | One Docker container per agent attempt: no host files, no keys, non-root, limits, own internal network, exit only through the package proxy; changes leave only at submit after a scope check and review | Scenario 8, `tests/sandbox/` |

**Automated security tests:** negative and abuse cases in `tests/security/`, channel and supervisor tests in `tests/process/`, scenarios 1–13 in `tests/scenarios/`, all offline on `FakeProvider` and `FakeSandbox` (test doubles, never used in a real run); sandbox tests against real Docker in `tests/sandbox/`; live tests against real models in `tests/live/`, run by a developer with their own key, never in CI.
**CI:** SAST (bandit), dependency scanning (pip-audit), secret scanning (gitleaks), tests — every push, without API keys.
**No secrets in the repository:** keys only from environment variables; `.env` is ignored, `.env.example` is committed.

---

# 5. Change Readiness

The week-6 hidden change request should be absorbed by adding a class or a configuration entry, not by editing the core.

| Likely change | Absorbed by | Core changes |
|---|---|---|
| New model provider / API format | New `LLMProvider` adapter (ADR-0009) | None |
| New agent role or reviewer | Subclass of `BaseAgent` + role file + `registry.register` (ADR-0010), a reviewer also added to `[review] roles` in the run config; a worker-like specialist is a role file only | None |
| New kind of work (e.g. web research, data analysis) | New `Command` subclasses grouped in a new toolset + policy entries (ADR-0005) | None |
| New way to split tasks | New `DecompositionStrategy` (ADR-0008) | None |
| New storage backend | New `RunStorage` implementation (ADR-0011) | None |
| New permission or limit rule | `PolicyTable` / `Metric` configuration | None for new values; a new rule *kind* adds a check in `CapabilityManager` or `BudgetGuard` |
| Another kind of agent isolation (e.g. a VM) | New `Sandbox` implementation; the channel protocol stays the same (ADR-0001, ADR-0013) | None outside `sandbox/` |
| Other container engine (e.g. Podman) | New `Sandbox` implementation (ADR-0013) | None |
| Other toolchain or language in the agent containers | Project `Dockerfile` `FROM agentforge-agent` in `.agentforge/image/` (ADR-0013) | None |
| Other network access for agents (e.g. npm registry) | Host added to the proxy allow-list in the run config | None |
| New UI (web, IDE) | New `Observer` on the event bus | An API layer would be needed |

---

# 6. How to Open Source Files

**draw.io** (`.drawio`) — open at [app.diagrams.net](https://app.diagrams.net) or in the draw.io desktop app via **File → Open**. To re-export a PNG with the desktop CLI:

```bash
drawio -x -f png -s 1.2 -b 20 -o docs/architecture/Architecture_Logical.png docs/architecture/Architecture_Logical.drawio
```

---

# 7. Install and Run

**You need:** Python 3.12, [uv](https://docs.astral.sh/uv/), Docker Engine 26 or newer (on Linux best in rootless mode, on Windows and macOS Docker Desktop) and a key of a model provider.

```bash
uv sync                          # installs AgentForge into .venv
uv run agentforge build-image    # builds the images agentforge-agent and agentforge-proxy
```

**Configuration** comes only from environment variables. [`.env.example`](.env.example) lists them; the program does not read an `.env` file itself.

```bash
export AGENTFORGE_OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
export AGENTFORGE_KEY_PLANNER=...
export AGENTFORGE_KEY_WORKER=...
export AGENTFORGE_KEY_REVIEWER=...
```

Every role has its own key, so each one can get its own spending limit at the provider; the same key three times works too. The model of a role and its price stand in `src/agentforge/agents/roles/<role>.md`. The price is needed for the budget in USD: change it together with the model.

**Start:**

```bash
uv run agentforge run path/to/folder
```

The program asks for the task and the budget. It never writes into the folder: the result is stored in the user data directory, and the last screen shows the files and the `git apply` command. Keys: `c` cancels the run, `F2` on the start form shows old runs, `Ctrl+Q` quits.

**Two demo tasks:** [`demo/pagination`](demo/pagination) (code) and [`demo/meetings`](demo/meetings) (documents). Copy the folder, then paste the text of its `TASK.md` as the task.

**Settings of a project** (`agentforge.toml`) are described in [design.md](docs/design.md#run-configuration). Settings that differ from the safe defaults have to be confirmed before the run starts.

**Tests:**

```bash
uv run pytest                    # offline, without Docker and without keys
uv run pytest -m sandbox         # needs Docker
uv run pytest -m live            # needs Docker and your own key, costs at most USD 0.50
```

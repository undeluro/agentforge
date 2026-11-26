# AgentForge — Architecture Documentation Package

**Subject system:** AgentForge — a small multi-agent coding assistant in which planner, worker and reviewer agents cooperate on development tasks through a trusted orchestration core
**Team:** 4 students
**Stack:** Python 3.12 · Pydantic · httpx · Textual · SQLite · pytest
**Standard:** ISO/IEC/IEEE 42010:2011 (architecture description framing)
**Design summary:** [docs/design.md](docs/design.md) · **Course requirements:** [docs/requirements/](docs/requirements/)

---

## Table of Contents

1. [Architecture Diagrams](#1-architecture-diagrams)
   - 1.1 [Logical Architecture](#11-logical-architecture)
   - 1.2 [Physical Architecture](#12-physical-architecture)
2. [Class Diagrams](#2-class-diagrams)
   - 2.1 [Run, Blackboard and Subtask State](#21-run-blackboard-and-subtask-state)
   - 2.2 [Agents, Decomposition and Model Providers](#22-agents-decomposition-and-model-providers)
   - 2.3 [Orchestration, Mediator and Tool Commands](#23-orchestration-mediator-and-tool-commands)
   - 2.4 [Security Model](#24-security-model)
3. [Design Decisions](#3-design-decisions)
4. [Security](#4-security)
5. [Change Readiness](#5-change-readiness)
6. [How to Open Source Files](#6-how-to-open-source-files)

---

# 1. Architecture Diagrams

## 1.1 Logical Architecture

The logical architecture organises AgentForge into seven colour-coded tier bands. The **Presentation Tier** holds the Textual TUI. The **Orchestration Core** contains the trusted plain-code components — Orchestrator, DecompositionStrategy, Subtask State Machine, Mediator, Blackboard and Event Bus. The **Agent Layer** holds the untrusted roles, all built on the `BaseAgent.run()` template and created through the AgentRegistry. Agents reach files only through the **Tool Layer** (CommandInvoker and Commands), where every call is checked by the **Security Services** (CapabilityManager, BudgetGuard, InjectionScanner, TranscriptStore). Changes accumulate in the in-memory Workspace Snapshot of the **Data & Workspace** tier and leave only as a patch; history is persisted in SQLite. Models are reached through the **Provider Layer** (LLMProvider interface, OpenAI-compatible adapter, FakeProvider). **External Interfaces** are the user repository (read-only), the environment with role keys, OpenRouter and a local Ollama. Edges carry the interaction they represent.

![Logical Architecture Diagram](docs/architecture/Architecture_Logical.png)

**Source file:** `docs/architecture/Architecture_Logical.drawio` (draw.io)

**Alternative view — layered style (as in the course lecture):** the same components as stacked layers, each using only the layer below it.

![Logical Architecture — layered view](docs/architecture/Architecture_Logical_Lecture.png)

**Source file:** `docs/architecture/Architecture_Logical_Lecture.drawio` (draw.io)

---

## 1.2 Physical Architecture

The physical architecture uses swimlane boundaries to represent actual machine boundaries. The **Developer Machine** swimlane holds the terminal and a single `agentforge` Python process — Textual TUI, trusted core, in-process agents and the HTTP provider adapter — with no network listener. Local files are the read-only user repository, role definition files, the per-run SQLite file and the exported patch; API keys and the HMAC key come from the environment. An optional local Ollama server listens on `localhost:11434` for development. The **External Services** swimlane contains the OpenRouter API, the model vendors behind it and the GitHub repository; the only Internet connection at run time is HTTPS :443 to OpenRouter. A push to GitHub triggers the **CI** swimlane — tests on the fake provider, linters, SAST and dependency scanning, without any API keys. Inter-machine edges carry explicit protocol and port labels.

![Physical Architecture Diagram](docs/architecture/Architecture_Physical.png)

**Source file:** `docs/architecture/Architecture_Physical.drawio` (draw.io)

**Alternative view — device style (as in the course lecture):** the same deployment drawn as hardware icons, with the protocol on every connection.

![Physical Architecture — device view](docs/architecture/Architecture_Physical_Lecture.png)

**Source file:** `docs/architecture/Architecture_Physical_Lecture.drawio` (draw.io)

---

# 2. Class Diagrams

## 2.1 Run, Blackboard and Subtask State

The core class diagram models shared run state and the subtask lifecycle. A **Run** owns one **Blackboard** («Blackboard»), which holds the **SubtaskEntry** records and the **Artifact**s posted by agents (diffs, reviews, plans; their content is always `UntrustedContent`). Every change is published to the **EventBus** («Subject»), which notifies registered **Observer**s — **TuiView**, **TranscriptRecorder** and **BudgetGuard** — so that nothing polls (Observer pattern). Each SubtaskEntry delegates its transitions to its current **SubtaskState** (State pattern): the abstract state raises `IllegalTransition` by default, and each of the eight concrete states (`Pending`, `InProgress`, `InReview`, `Retry`, `Escalated`, `Done`, `BudgetExceeded`, `Cancelled`) overrides only the moves that are legal from it. **RunStatus** carries the run-level outcome, including `UNTRUSTED`.

![Class Diagram — Run, Blackboard and Subtask State](docs/class_diagrams/ClassDiagram_CoreState.png)

**Source file:** `docs/class_diagrams/ClassDiagram_CoreState.drawio` (draw.io)

---

## 2.2 Agents, Decomposition and Model Providers

The agent class diagram models how roles are defined, created and connected to models. **BaseAgent** fixes the lifecycle in `run()` and lets roles override only `build_prompt()` and `parse_result()` (Template Method); **PlannerAgent**, **WorkerAgent**, **ReviewerAgent** and the extension **SecurityReviewerAgent** return a `Plan`, a `ChangeSet` or a `Verdict`. Each role is described by a **RoleConfig** loaded from `agents/roles/*.md`, and the **AgentRegistry** («Registry / Factory») creates agents by role name, so a new role is registered without touching the orchestrator. Task splitting is a **DecompositionStrategy** (Strategy) with **LLMPlannerStrategy** and **FixedTemplateStrategy**; both return a validated **Plan** of **SubtaskSpec**s. Models sit behind the **LLMProvider** interface (Adapter) with **OpenAICompatibleProvider**, the scripted **FakeProvider** for tests, and a dashed **AnthropicProvider** showing where a new API would plug in.

![Class Diagram — Agents and Providers](docs/class_diagrams/ClassDiagram_AgentsProviders.png)

**Source file:** `docs/class_diagrams/ClassDiagram_AgentsProviders.drawio` (draw.io)

---

## 2.3 Orchestration, Mediator and Tool Commands

The orchestration class diagram models who drives a run and how agents act. The **Orchestrator** takes a **RunRequest**, schedules ready subtasks, runs workers and reviewers and applies **HumanDecision**s for escalations and approvals. All agent messages go through the **Mediator** («Mediator»), which receives a **Message** and hands it to other agents only as **UntrustedContent** (source, subtask, hash, text). Every tool call is a **Command** object (`ReadFile`, `ListFiles`, `WriteFile`, `ReadDiff`) executed by the **CommandInvoker**, which checks the capability token and budget, records the call and routes dangerous commands to the **ApprovalQueue** (Command pattern). Commands operate on the **Workspace** — the in-memory snapshot of allowed files with one **ChangeSet** per subtask — which produces diffs and the final patch.

![Class Diagram — Orchestration and Commands](docs/class_diagrams/ClassDiagram_OrchestrationCommands.png)

**Source file:** `docs/class_diagrams/ClassDiagram_OrchestrationCommands.drawio` (draw.io)

---

## 2.4 Security Model

The security class diagram models the six security properties. The **CapabilityManager** mints an immutable **CapabilitySet** of **Capability** tokens for each agent as role policy (**PolicyTable**) ∩ subtask scope and checks every **Action** against it, raising `CapabilityDenied`. The **BudgetGuard** («Observer») keeps a run **Budget** and one per subtask over each **Metric** and raises `BudgetExceeded`. The **TranscriptStore** appends **TranscriptEntry** records linked and signed by **HashChain** (SHA-256 + HMAC), persists them through the **RunStorage** interface (**SqliteRunStorage**, **InMemoryRunStorage** for tests) and returns a **VerifyResult** with the first broken index. The **InjectionScanner** emits **SecurityEvent**s for role impersonation and permission requests. **RoleKeys** holds one API key per role and is used only by provider adapters.

![Class Diagram — Security Model](docs/class_diagrams/ClassDiagram_Security.png)

**Source file:** `docs/class_diagrams/ClassDiagram_Security.drawio` (draw.io)

---

# 3. Design Decisions

Each pattern and key architectural choice is justified in an Architecture Decision Record (problem, decision, rejected alternatives, trade-offs, verification) in [`docs/adr/`](docs/adr/).

| ADR | Decision | Pattern | Where in code |
|---|---|---|---|
| [0001](docs/adr/0001-single-process-trusted-core.md) | One process, plain-code orchestrator, sequential agents | — | `core/orchestrator.py` |
| [0002](docs/adr/0002-snapshot-and-patch.md) | Read-only snapshot; changes leave only as a patch | — | `workspace/` |
| [0003](docs/adr/0003-mediator.md) | All agent messages go through one mediator | **Mediator** | `core/mediator.py` |
| [0004](docs/adr/0004-blackboard-observer.md) | Shared board; changes pushed to observers | **Blackboard + Observer** | `core/blackboard.py`, `core/events.py` |
| [0005](docs/adr/0005-command.md) | Every tool call is a checked command object | **Command** | `tools/` |
| [0006](docs/adr/0006-state.md) | Subtask lifecycle as state objects | **State** | `core/subtask_state.py` |
| [0007](docs/adr/0007-template-method.md) | One fixed agent lifecycle | **Template Method** | `agents/base.py` |
| [0008](docs/adr/0008-strategy.md) | Task decomposition chosen per run | **Strategy** | `planning/` |
| [0009](docs/adr/0009-adapter-providers.md) | Providers behind one interface, OpenAI-compatible first | Adapter | `providers/` |
| [0010](docs/adr/0010-registry.md) | Roles created by name from a registry | Registry / Factory | `agents/registry.py` |
| [0011](docs/adr/0011-storage-repository.md) | Storage behind an interface | Repository | `storage/` |

---

# 4. Security

The full STRIDE analysis — assets, trust boundaries, 18 threats with mitigations and tests, and residual risks — is in [`docs/security/threat-model.md`](docs/security/threat-model.md).

| Required property | Mechanism | Proof |
|---|---|---|
| Trust boundaries between agents | Mediator wraps peer output as `UntrustedContent` | Scenario 3 |
| Capability propagation | Capabilities = role policy ∩ subtask scope, minted only by the orchestrator | Scenario 3, inheritance test |
| Infinite-loop and cost protection | `BudgetGuard` → `BUDGET_EXCEEDED` | Scenario 4 |
| Transcript integrity | SHA-256 hash chain + HMAC, `verify_chain()` → `UNTRUSTED` | Scenario 5 |
| Injection spreading between agents | Output quoted as data, `InjectionScanner`; capabilities hold even if detection fails | Scenario 3, adversarial corpus |
| Per-agent scoped credentials | One key per role, attached only by the provider adapter | No-key-in-prompt test |

**Automated security tests:** negative and abuse cases in `tests/security/`, scenarios 3–5 in `tests/scenarios/`, all offline on `FakeProvider`.
**CI:** SAST (bandit), dependency scanning (pip-audit), secret scanning (gitleaks), tests — every push, without API keys.
**No secrets in the repository:** keys only from environment variables; `.env` is ignored, `.env.example` is committed.

---

# 5. Change Readiness

The week-6 hidden change request should be absorbed by adding a class or a configuration entry, not by editing the core.

| Likely change | Absorbed by | Core changes |
|---|---|---|
| New model provider / API format | New `LLMProvider` adapter (ADR-0009) | None |
| New agent role or reviewer | Subclass of `BaseAgent` + role file + `registry.register` (ADR-0010) | None |
| New way to split tasks | New `DecompositionStrategy` (ADR-0008) | None |
| New tool | New `Command` subclass + policy entry (ADR-0005) | None |
| New storage backend | New `RunStorage` implementation (ADR-0011) | None |
| New permission or limit rule | `PolicyTable` / `Metric` configuration | None for new values; a new rule *kind* adds a check in `CapabilityManager` or `BudgetGuard` |
| New UI (web, IDE) | New `Observer` on the event bus | An API layer would be needed (ADR-0001) |

---

# 6. How to Open Source Files

**draw.io** (`.drawio`) — open at [app.diagrams.net](https://app.diagrams.net) or in the draw.io desktop app via **File → Open**. To re-export a PNG with the desktop CLI:

```bash
drawio -x -f png -s 1.5 -b 10 -o docs/architecture/Architecture_Logical.png docs/architecture/Architecture_Logical.drawio
```

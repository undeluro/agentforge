# MAOF system architecture

This document describes the planned system, based on the professor's requirements and the design discussion. MAOF is one Python application with a reusable core and a command-based CLI. Dashed connections indicate the proposed test-execution extension, which is not part of the agreed patch-only baseline.

## 1. Components and boundaries

```mermaid
flowchart TB
    User["User / human operator"]
    Repo["User repository<br/>Explicitly selected text files"]
    Env["Environment configuration<br/>Separate role API keys"]
    Protected["Protected local state<br/>Integrity key + trusted checkpoint"]
    Remote["External LLM service<br/>OpenRouter adapter first"]

    subgraph App["MAOF — one Python application"]
        CLI["CLI — Typer + Rich<br/>run / demo / status / inspect<br/>resolve / verify / export"]
        Commands["Typed commands<br/>User actions + validated agent proposals<br/>Command pattern"]
        Orch["Orchestrator / Mediator<br/>Route work and results<br/>Schedule sequential subtasks"]
        Guards["Authorization + budget guards<br/>Dependency readiness / file scopes<br/>Calls / tokens / time / revisions"]
        States["Task state objects<br/>Allowed actions and transitions<br/>State pattern"]
        Board["Shared blackboard<br/>Tasks / dependencies / decisions<br/>Usage / approved artifact references"]
        Store[("SQLite persistence<br/>Snapshots / commands / events / reservations<br/>Authenticated event chain")]
        Context["Context builder<br/>Role instructions + task + scoped files<br/>Approved dependencies + review feedback"]
        Agents["Agent lifecycle — Template Method<br/>Planner / Worker / Reviewer<br/>Registered role implementations"]
        Strategy["Task decomposition — Strategy<br/>Scripted demo / model-driven plan"]
        Model["ModelProvider interface<br/>Scripted offline adapter<br/>Live HTTPX adapter"]
        Clients["Role-bound client configuration<br/>Select the configured role key<br/>No separate credential broker"]
        Workspace["Workspace and change validator<br/>Immutable source snapshot<br/>Candidate / approved virtual versions<br/>Create / modify / delete / rename"]
        Progress["Progress observer<br/>Committed task and usage updates"]
        Export["Verified export<br/>Unified diff + Markdown + JSON<br/>Review outcome and validation limits"]
    end

    User --> CLI
    CLI --> Commands --> Orch
    Orch --> Guards
    Guards --> States
    Orch -->|"Validated state changes"| Board
    Board -->|"Persist events and projections atomically"| Store
    Protected -->|"Authenticate history / detect truncation"| Store
    Board -->|"Committed events — Observer pattern"| Progress
    Progress --> CLI
    Orch -->|"Prepare one role invocation"| Context
    Board -->|"Relevant verified state"| Context
    Repo -->|"Read permitted files only"| Workspace
    Workspace -->|"Scoped snapshot versions"| Context
    Context --> Agents
    Strategy -->|"Planner decomposition behavior"| Agents
    Agents -->|"Typed proposal / review decision"| Commands
    Agents -->|"Authorized and budget-reserved calls"| Model
    Env -->|"Read keys at startup"| Clients
    Clients -->|"Bind credentials to live requests"| Model
    Model -->|"HTTPS — live mode only"| Remote
    Remote -->|"Model output + usage"| Model
    Model -->|"Validated model result"| Agents
    Orch -->|"Validate candidates / commit approved changes"| Workspace
    CLI -->|"Export request"| Export
    Store -->|"Verified run history"| Export
    Workspace -->|"Approved combined changes"| Export
    Export -->|"Patch only for a trusted, completed run"| User

    subgraph Optional["Optional extension — separately isolated execution"]
        Tests["TestRunner in a constrained container<br/>Apply candidate to disposable workspace<br/>Run configured checks / collect exit code and logs<br/>No provider keys or source-repository writes"]
    end
    Workspace -. "Candidate workspace" .-> Tests
    Tests -. "Results returned through the orchestrator" .-> Orch
```

The arrows describe component responsibilities and data dependencies; the execution diagram below defines ordering.

- Agents return proposals. The orchestrator is the authority for permissions and state changes; a message cannot grant privileges.
- Each role receives its own context and configured model client. Role classes and the provider interface allow extension without changing the orchestration loop.
- The source repository is read-only to the application. Changes accumulate in virtual snapshots and leave as a patch.
- Keys are used by live-provider clients, never included in model context or exported logs. Configuration selects role keys; there is no broker service.
- Python role implementations are trusted. In-process scopes constrain model-driven operations; they are not an OS sandbox against malicious Python code.

## 2. Task execution and review loop

```mermaid
sequenceDiagram
    actor U as User
    participant O as Orchestrator
    participant S as State / persistence
    participant P as Planner
    participant W as Worker
    participant V as Virtual workspace
    participant R as Reviewer

    U->>O: run(task, read paths, write paths, limits)
    O->>V: Snapshot explicitly permitted source files
    V-->>O: Original contents and base hashes
    O->>S: Persist run, policies, limits and snapshot
    Note over O,S: On resume, verify authenticated history first<br/>Restore spent budgets and original snapshot

    O->>S: Reserve allowance for Planner invocation
    O->>P: Role context + goal + selected source context
    P-->>O: Proposed task graph, criteria and file scopes
    O->>O: Validate graph, task count and permissions
    O->>S: Record accepted plan and reconcile usage

    loop Each dependency-ready subtask, sequentially
        O->>S: Check state and limits; reserve call allowance
        O->>V: Read permitted approved file versions
        V-->>O: Scoped context and base hashes
        O->>W: Subtask + criteria + files + relevant feedback
        W-->>O: Typed file operations + usage
        O->>V: Validate paths, grants, base hashes and operation conflicts
        V-->>O: Candidate changes or validation failure
        O->>S: Record attempt, result and usage

        alt Valid candidate
            O->>S: Reserve Reviewer allowance
            O->>R: Criteria + source + candidate diff
            Note over V,R: Baseline: review and structural validation only<br/>Optional TestRunner would provide execution results here
            R-->>O: Approve or request changes + targeted feedback
            O->>S: Record review and reconcile usage
            alt Approved
                O->>V: Commit candidate to approved virtual version
                O->>S: Mark subtask APPROVED
            else Changes requested
                O->>S: Increment revision count; queue bounded rework
            end
        else Worker or candidate validation fails
            O->>S: First failure RETRY; second consecutive failure ESCALATED
            opt Human intervention required
                O-->>U: Persist waiting run and explain failure
                U->>O: resolve(retry with guidance / abort)
                O->>S: Verify history; retain budgets and record human action
            end
        end
    end

    O->>S: Reserve final-review allowance
    O->>R: Original task + combined approved diff + acceptance criteria
    R-->>O: Approve or identify tasks requiring revision
    alt Final approval
        O->>S: Complete run; verify authenticated history
        O->>V: Render combined unified diff
        O-->>U: Patch + Markdown/JSON report
    else Final revision required
        O->>S: Reopen earliest affected task; invalidate subsequent results
        O->>V: Restore preceding approved virtual version
        Note over O,V: Continue the same bounded task/review loop
    end

    Note over O,S: At every step: exhausted limits stop with BUDGET_EXCEEDED<br/>Integrity failure blocks execution/export and marks UNTRUSTED
```

Every agent invocation uses the same fixed lifecycle: prepare scoped context, authorize and reserve budget, invoke the configured provider, validate output, reconcile usage, and record the outcome. Individual roles supply their instructions and result behavior. Reports label absent test execution explicitly.

## 3. Subtask state machine and run-level stops

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> READY: dependencies approved
    READY --> RUNNING: authorized; allowance reserved
    RUNNING --> IN_REVIEW: valid candidate
    RUNNING --> RETRY: first consecutive worker failure
    RETRY --> RUNNING: limits permit next attempt
    RUNNING --> ESCALATED: second consecutive worker failure
    IN_REVIEW --> APPROVED: reviewer accepts
    IN_REVIEW --> READY: changes requested; revision allowance remains
    APPROVED --> READY: final review reopens task or invalidates later work
    ESCALATED --> READY: audited human retry within original scope
    ESCALATED --> CANCELLED: audited human abort
    APPROVED --> [*]: final run review accepts
    CANCELLED --> [*]

    note right of ESCALATED
        Persist and wait for a human.
        Retain spent budgets and snapshot.
    end note
```

`APPROVED` means the subtask result has been accepted into the virtual snapshot. The run is complete only after all subtasks and the final combined review are approved.

Run-level guards apply across all nonterminal task states:

| Condition | Run outcome | Further behavior |
|---|---|---|
| A call, token, active-time or revision ceiling prevents continuation | `BUDGET_EXCEEDED` | Stop new work; preserve history; human retry cannot replenish the original run |
| Authenticated history or the trusted checkpoint fails verification | `UNTRUSTED` | Block resume and approved-patch export |
| A worker escalates | Waiting for human | Inspect, retry with guidance, or abort through an audited command |
| Human abort | Cancelled | Stop scheduling; retain history and diagnostic reports |

Starter limits: 5 subtasks, 20 model calls, 100,000 total tokens, 4,096 output tokens per call, 3 revisions per subtask, 2 consecutive worker failures before escalation, 10 minutes of active run time, and a 120-second call timeout. Provider retries consume the same run budgets.

## Scope status

| Included in the agreed baseline | Discussed extension, not yet adopted |
|---|---|
| Python CLI with progress tables and reusable core | Full-screen TUI |
| Scoped file snapshots and proposed patches | Dynamic agent tool-calling for repository exploration |
| Model-based review and structural patch checks | Running repository tests in a constrained container |
| Offline scenarios and configurable OpenRouter adapter | General-purpose shell access |
| Separate role-key configuration | OS isolation of untrusted third-party agent plugins |

Full-screen TUI was explicitly deferred. TestRunner was recommended later in the discussion but has not been confirmed as an addition. General-purpose shell access is not a prerequisite for a configured TestRunner.

Multi-agent dev framework · from the implementation plan

# One request, end to end

What happens from the moment a user types a task in the terminal client until the run closes: the client and server calls, how the orchestrator spawns subagents, and every way a run can stop early. Nothing is built yet, so this follows the plan. Steps the plan leaves open are marked ASSUMPTION.

## 1. The big picture

The client only sends HTTP requests and listens to one event stream. Inside the server, the orchestrator is the only thing that spawns agents or grants capabilities, and agents only talk through the mediator.

```mermaid
flowchart TB
  U(["User"]) --> REPL
  subgraph CLIENT["Client: TypeScript, React + Ink"]
    direction LR
    REPL["Promptslash commands, @mentions"] --> TR["TransportHTTP + SSE"]
    TR --> UI["Store + widgetschat, subagent tree, task board,permission dialog, status line"]
  end
  TR -- "POST /runs, /approvals, /messages" --> API
  BUS -- "SSE /runs/id/events" --> TR
  subgraph SERVER["Server: Python, trusted core"]
    API["FastAPI app"] --> ORCH["Orchestrator + SchedulerStrategy, AgentRegistry"]
    ORCH --> CAP["CapabilityManager+ BudgetGuard"]
    ORCH <--> MED["MediatorInjectionScanner, untrusted envelope"]
    MED --> BB[("Blackboard")]
    BB --> BUS["EventBus"]
    BUS --> TS[("Transcripthash chain")]
    INV["CommandInvoker+ CredentialVault"] --> CAP
    INV --> TOOLS["Toolsread, write, test, git, deploy"]
  end
  ORCH -. "spawns with scoped caps" .-> AGENTS
  subgraph AGENTS["Agents: untrusted models"]
    direction LR
    PL["Planner"] ~~~ EX["Explorer"] ~~~ WK["Workers x N"] ~~~ TE["Tester"] ~~~ RV["Reviewer(s)"]
  end
  AGENTS -- "results, requests" --> MED
  AGENTS -- "tool calls" --> INV
  AGENTS -- "chat" --> PROV["LLMProviderAnthropic, OpenAI, Ollama, Fake"]
  classDef client fill:#e3f5ee,stroke:#0f8a6a,color:#10372c
  classDef core fill:#e7edfb,stroke:#2f5bd3,color:#14234d
  classDef agent fill:#f3f3f3,stroke:#8a8f99,color:#222,stroke-dasharray: 4 3
  class REPL,TR,UI client
  class API,ORCH,CAP,MED,BB,BUS,TS,INV,TOOLS core
  class PL,EX,WK,TE,RV,PROV agent
```

Client (holds no secrets) Trusted core (plain code) Untrusted (models)

## 2. Step by step: a happy-path run

The example is the plan's own: "add a pagination endpoint", split into 3 subtasks. Two workers run in parallel and the tester is chained after both. Yellow notes are assumptions.

```mermaid
sequenceDiagram
  autonumber
  actor User
  participant C as Client (Ink TUI)
  participant API as Server API
  participant O as Orchestrator + Scheduler
  participant M as Mediator
  participant B as Blackboard + EventBus
  participant K as CapabilityManager + BudgetGuard
  participant A as Agents (via BaseAgent.run)
  participant T as CommandInvoker + Tools

  Note over C,API: ASSUMPTION: the plan does not say how the client finds or starts the server, or how the session token is issued
  User->>C: types "add a pagination endpoint"
  C->>C: parse input: slash command or task, expand @file mentions
  C->>API: POST /runs (task, mode, strategy, budget) + session token
  API->>O: start run
  O->>B: create Task, state RUNNING
  API-->>C: run id
  C->>API: GET /runs/id/events (SSE, stays open)
  B-->>C: every change from here on is streamed as an event

  rect rgba(47,91,211,0.08)
  Note over O,A: Planning
  O->>O: choose DecompositionStrategy (LLM planner, fixed template or single task)
  O->>K: grant planner caps (read-only repo search) + budget share
  O->>A: spawn Planner from AgentRegistry
  A->>M: plan as JSON (subtasks, dependencies, file scopes)
  M->>O: validated with Pydantic schema
  O->>B: 3 subtasks in PENDING + dependency graph
  end

  opt Plan mode (Shift+Tab)
    B-->>C: plan approval request
    User->>C: approve plan (keypress)
    C->>API: POST /runs/id/approvals/item
    Note over O,B: ASSUMPTION: in Build mode the plan runs without asking
  end

  rect rgba(15,138,106,0.08)
  Note over O,T: Execution: once per ready subtask, in parallel up to the concurrency limit
  O->>A: spawn Explorer (read file, grep, list) for context
  A->>M: summary of relevant files
  O->>K: grant worker caps = role policy AND subtask scope (never copied from planner)
  O->>A: spawn Worker, subtask PENDING to ASSIGNED to IN_PROGRESS
  loop tool loop inside BaseAgent.run
    A->>T: tool call, for example write_file(src/routes/items.py)
    T->>K: check capability token
    T->>T: execute in temp git worktree, secrets from CredentialVault go to the tool only
    T-->>A: result
    K->>K: count tokens, cost, calls, iterations
  end
  opt dangerous command (deploy, delete, network)
    T->>B: put in approval queue
    B-->>C: permission request event
    User->>C: allow or deny (real keypress)
    C->>API: POST /runs/id/approvals/item
  end
  A->>M: diff as result
  M->>M: InjectionScanner + wrap in UntrustedContent envelope
  M->>B: store diff as Artifact
  end

  rect rgba(122,82,0,0.07)
  Note over O,A: Chained and review steps
  O->>A: spawn Tester after workers 1 and 2 are DONE
  A->>M: test results
  O->>B: subtask to IN_REVIEW
  O->>A: spawn Reviewer (read file, read diff) and any registered extra reviewers
  A->>M: verdict
  alt approve
    O->>B: subtask to DONE
  else reject
    O->>A: send feedback to a worker, back to IN_PROGRESS, review cycle +1
  end
  end

  Note over O,T: ASSUMPTION: the plan names a final integration check but not what it runs, or how worktree diffs get merged
  O->>T: final integration check (for example run all tests)
  O->>B: verify_chain() on transcript, run closed
  B-->>C: run finished event
  C->>User: status line shows cost, tokens, transcript verified
```

## 3. How a subtask ends

Not every run reaches `DONE`. Each subtask is in one state at a time, and the budget guard or the transcript check can stop the run early. These map to scenarios 2, 4 and 5.

```mermaid
flowchart LR
  P["PENDING"] --> AS["ASSIGNED"] --> IP["IN_PROGRESS"]
  IP -- "diff ready" --> IR["IN_REVIEW"]
  IR -- "approve" --> D(["DONE"])
  IR -- "reject, cycle +1" --> IP
  IP -- "worker fails once" --> R["RETRY"]
  R --> IP
  R -- "fails again (max_retries = 1)" --> E(["ESCALATEDwaits for a human in the client"])
  IP -- "budget hit: tokens, cost, iterations,review cycles > 3, time, depth" --> BX(["BUDGET_EXCEEDED"])
  IR -- "budget hit" --> BX
  IP -- "user presses Esc or /cancel" --> CX(["CANCELLED"])
  D --> ALL{"all subtasks DONE?"}
  ALL -- "yes" --> V{"verify_chain() ok?"}
  V -- "yes" --> OK(["Run closed, trusted"])
  V -- "no: an entry was edited" --> UT(["Run UNTRUSTED,resume refused"])
  classDef good fill:#e3f5ee,stroke:#0f8a6a,color:#10372c
  classDef bad fill:#fde8e6,stroke:#b3261e,color:#5c120e
  classDef wait fill:#fff4d6,stroke:#b07a00,color:#4d3500
  class D,OK good
  class BX,CX,UT bad
  class E,R wait
```

## What guards each step

| Stage | What happens | Pattern | Security property |
| --- | --- | --- | --- |
| 1 | Client sends the task, opens the event stream | Command (client command layer) | Client holds only a session token, never provider keys |
| 2 | Orchestrator picks how to split the task | Strategy | Planner gets read-only capabilities |
| 3 | Agents are created by role name and run one shared lifecycle | Registry / Factory, Template Method | Budget and security hooks are inside `BaseAgent.run()` |
| 4 | All agent replies pass one router | Mediator | Trust boundaries, injection wrapped as untrusted data |
| 5 | Each tool call is an object checked before it runs | Command | Capability check, scoped credentials, approval for dangerous commands |
| 6 | Shared state changes are pushed to the UI, transcript and budget | Blackboard, Observer | Hash-chained transcript, cost and loop limits |
| 7 | Subtask moves between states | State | Illegal transitions raise, so the board cannot be corrupted |

**Open points the plan does not define yet**

- How the client locates or starts the server, and how the session token is issued.
- Whether Build mode asks for plan approval. The diagram assumes it does not.
- What the final integration check runs, and how each worker's worktree diff is merged into the repo.
- Whether every worker gets its own explorer or one explorer serves all. The plan says only "before workers".
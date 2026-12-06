# Pi — Architecture Notes

**Subject system:** [Pi](https://pi.dev), a coding agent that runs in the terminal
**Stack:** TypeScript · Node.js 22.19+ · own terminal UI library · JSONL session files
**License:** MIT
**Version studied:** commit [`d5f8a97`](https://github.com/earendil-works/pi/tree/d5f8a9727909a021e414f64e6030048cbf3b53de) (2 December 2026)
**Purpose:** find ideas for AgentForge. The structure follows our [README](../README.md).

**What was studied:** the `pi` command, so mainly the packages `ai`, `agent` and `coding-agent`, plus the subagent example. The newer apps (`p2`–`p4`) and the packages `durable` and `chord` were not studied. Nothing was run; these notes come from reading parts of the code and documentation. Pi does not name design patterns, so the pattern names below are our own reading.

---

## Table of Contents

1. [Pi in One Minute](#1-pi-in-one-minute)
2. [Architecture Diagrams](#2-architecture-diagrams)
   - 2.1 [Logical Architecture](#21-logical-architecture)
   - 2.2 [Physical Architecture](#22-physical-architecture)
3. [How One Request Works](#3-how-one-request-works)
   - 3.1 [The Agent Loop](#31-the-agent-loop)
   - 3.2 [One Tool Call](#32-one-tool-call)
   - 3.3 [Subagents](#33-subagents)
4. [Class Diagrams](#4-class-diagrams)
   - 4.1 [Agent and Tools](#41-agent-and-tools)
   - 4.2 [Model Providers](#42-model-providers)
   - 4.3 [Sessions and Extensions](#43-sessions-and-extensions)
5. [Design Decisions](#5-design-decisions)
6. [Security](#6-security)
7. [Change Readiness](#7-change-readiness)
8. [Ideas for AgentForge](#8-ideas-for-agentforge)
9. [Where to Look in the Code](#9-where-to-look-in-the-code)

---

# 1. Pi in One Minute

Pi is one agent in a loop. It asks the model what to do, runs the tools the model requests, shows the results to the model, and repeats until the model is done.

The core is small on purpose. Subagents and plan mode are left out; users add them as extensions.

| | Pi | AgentForge |
|---|---|---|
| Who decides the next step | The model | Our orchestrator code |
| Agents | One; more through extensions | Planner, workers, reviewers |
| Where agents work | On the user's real files, with the user's rights | Each agent in its own Docker container, on a copy of its part of the project folder |
| File changes | Written to disk at once | Leave the container only at submit, after a scope check and review; exported as a patch |
| Permissions | None built in | The core is the only way out of a container: every model call and core tool is checked |
| History | JSONL file, a tree of entries | SQLite, entries protected by a hash chain |

---

# 2. Architecture Diagrams

## 2.1 Logical Architecture

The logical architecture organises Pi into seven colour-coded tier bands. **Interfaces** are four ways to use the same agent. The **Coding Agent** tier joins everything: `AgentSession` controls the agent, saves history through `SessionManager` and calls plugins through `ExtensionRunner`. The **Agent Core** holds the agent's state and the loop. The loop calls tools in the **Tool Layer** and models in the **Model Layer**. History and login data are in the **Data** tier. **External Interfaces** are the model services and the user's files and shell.

A new interface does not need a new agent, because all four use the same `AgentSession`.

![Pi Logical Architecture](pi_diagrams/Pi_Architecture_Logical.png)

**Source file:** `docs/pi_diagrams/Pi_Architecture_Logical.drawio` (draw.io)

---

## 2.2 Physical Architecture

The agent, the file tools and the extensions run in **one Node.js process**, so an extension can do everything Pi can do. Shell commands run as separate processes. The subagent example also starts separate `pi` processes. Project files are changed directly. The main Internet connection is HTTPS to the model services; tools and extensions can open their own.

![Pi Physical Architecture](pi_diagrams/Pi_Architecture_Physical.png)

**Source file:** `docs/pi_diagrams/Pi_Architecture_Physical.drawio` (draw.io)

---

# 3. How One Request Works

## 3.1 The Agent Loop

A **turn** is one model answer plus the tools it asked for.

```mermaid
flowchart TB
  S(["User message"]) --> B["Build the request:<br/>system prompt, history, tools"]
  B --> M["Stream the model's answer"]
  M --> E{"Error or cancelled?"}
  E -->|"yes"| X(["Stop this run"])
  E -->|"no"| T{"Tools requested?"}
  T -->|"yes"| L{"Answer cut off<br/>by the token limit?"}
  L -->|"yes"| F["Run nothing;<br/>return an error for each call"]
  L -->|"no"| R["Check and run the tools"]
  F --> G["Add results to history"]
  R --> G
  G --> Q
  T -->|"no"| Q{"New user messages<br/>or tool results?"}
  Q -->|"yes"| B
  Q -->|"no"| D(["Done"])
```

This is simplified: hooks can also end the run or ask for one more turn.

The user can type while the agent works:

- **Steering message:** delivered after the current turn. It corrects the agent on the way.
- **Follow-up message:** delivered when the agent would otherwise stop.

The loop sends events such as `turn_start`, `message_end` and `tool_execution_end`. The agent updates its state, the session is saved, and the interface is redrawn from these events.

## 3.2 One Tool Call

```mermaid
sequenceDiagram
  participant M as Model
  participant L as Agent loop
  participant H as Extension hooks
  participant T as Tool

  M->>L: tool call with arguments
  L->>L: find the tool and validate arguments
  alt unknown tool or bad arguments
    L-->>M: error result
  else valid
    L->>H: before the call
    alt hook blocks it or fails
      L-->>M: error result
    else allowed
      L->>T: execute
      T-->>L: result
      L->>H: after the call (may change the result)
      L-->>M: result
    end
  end
```

A failed tool does not crash the run. The model gets the error as a result and can try something else.

If one answer contains several calls, Pi **checks them one by one, then runs them at the same time**. Results go back to the model in the original order. A tool can be marked `sequential`; then the whole group runs one by one. Edits and writes to the same file always wait for each other.

## 3.3 Subagents

Subagents are an example extension. Each one is a **separate `pi` process**, so it starts with a clean context. The parent reads its JSON events and returns the final text to the main model.

| Mode | What happens |
|---|---|
| Single | One agent, one task |
| Chain | Agents run one after another; `{previous}` inserts the last result; stops at the first failure |
| Parallel | Up to 8 tasks, at most 4 at a time |

One call uses exactly one mode. "A first, then B and C together" needs two calls, and the **model** decides to make them.

---

# 4. Class Diagrams

Simplified: only the parts that matter for the design are shown. Pi is written in TypeScript, so some boxes are interfaces, functions or modules; the label in «» says which.

## 4.1 Agent and Tools

**Agent** keeps the state and the message queues. The loop is a separate function, **runAgentLoop**, and receives everything through **AgentLoopConfig**. **AgentSession** fills in the hooks before and after each tool call and listens to **AgentEvent**s (Observer). Every tool is an **AgentTool**. Built-in tools receive their file or shell operations from outside, so the same tool can work on another machine.

![Class Diagram — Pi Agent and Tools](pi_diagrams/Pi_ClassDiagram_AgentTools.png)

**Source file:** `docs/pi_diagrams/Pi_ClassDiagram_AgentTools.drawio` (draw.io)

---

## 4.2 Model Providers

Pi separates **who serves the model** (**Provider**) from **how to talk to it** (an API module that implements **ProviderStreams**, Adapter). Several providers can share one API module. **FauxProviderHandle** contains a fake provider with prepared answers, the same role as our `FakeProvider`.

![Class Diagram — Pi Model Providers](pi_diagrams/Pi_ClassDiagram_Providers.png)

**Source file:** `docs/pi_diagrams/Pi_ClassDiagram_Providers.drawio` (draw.io)

---

## 4.3 Sessions and Extensions

**SessionManager** stores entries in a file. Each entry points to its parent, so history is a **tree**: the user can return to an old message and continue from there, and the other branch stays. When history gets too long, a **CompactionEntry** adds a summary; the model sees the summary and the recent messages, and the old entries stay in the file. **ExtensionRunner** calls the handlers of each **Extension**. Extensions register handlers, tools and commands through **ExtensionAPI**.

![Class Diagram — Pi Sessions and Extensions](pi_diagrams/Pi_ClassDiagram_SessionsExtensions.png)

**Source file:** `docs/pi_diagrams/Pi_ClassDiagram_SessionsExtensions.drawio` (draw.io)

---

# 5. Design Decisions

| Decision in Pi | Pattern (our reading) | Gain | Cost |
|---|---|---|---|
| One interface for all model services | Adapter | New service without touching the loop | Differences between services must be hidden |
| Loop sends events, others listen | Observer | Interface and storage stay out of the loop | Order of listeners matters |
| Tools are objects with a schema and `execute()` | Similar to Command | All tools are checked and run the same way | No undo |
| Hooks before and after each call | Chain of Responsibility | Rules can be added without changing tools | Safety depends on which extensions are loaded |
| Extensions register tools, commands, providers | Registry / Plugin | Small core | Extensions have full access |
| Loop separated from `Agent` state | Separation of concerns | Loop can be tested and reused alone | More pieces to connect |
| History as a tree in an append-only style file | — | Easy to go back and branch | Nothing detects edits made from outside |
| Subagent = new process | — | Clean context, easy to kill | Files and user rights are still shared |

---

# 6. Security

**Pi has no built-in permission system.** It runs with the rights of the user who started it, and its documentation recommends a container or a virtual machine for protection. AgentForge builds this in: every agent runs in its own container, and only the core holds keys and calls models ([ADR-0013](adr/0013-agent-containers.md)).

| Property we must have | In Pi | In AgentForge |
|---|---|---|
| Trust boundaries between agents | Separate context only; text is passed on as it is | Own container per agent; `UntrustedContent` through the mediator |
| Limited rights per agent | List of allowed tools | Capabilities: which files are copied in, which changes are accepted, which core tools are allowed |
| Loop and cost protection | Cost is shown; we found no overall limit like `BudgetGuard` | `BudgetGuard` |
| History protected from edits | No hash chain found | SHA-256 chain + HMAC |
| Protection from injection | Left to isolation from outside | Scanner + capability check |
| Separate keys per agent | Subagents inherit the parent's environment | One key per role, held by the core; no key in any container |

Useful detail: if a hook that checks a tool call **fails with an error, the call is blocked**. When in doubt, Pi refuses.

Pi also asks whether you trust a project before loading its extensions. This controls only what is **loaded**; it does not limit what tools may do.

---

# 7. Change Readiness

| Change | What you add in Pi | Change to the core |
|---|---|---|
| New model service | Provider, through an extension | None |
| New tool | `registerTool(...)` | None |
| New rule for tool calls | `tool_call` handler | None |
| New interface | Program using the SDK or RPC | None |
| Run tools in another place (e.g. over SSH) | Another implementation of the file or shell operations | None |
| New agent role | Markdown file for the subagent extension | None |

---

# 8. Ideas for AgentForge

These are proposals. None of them is decided yet.

## Worth borrowing

| # | Idea | Where in our project | Effort |
|---|---|---|---|
| 1 | **Do not run tools from a cut-off answer.** The arguments may be incomplete | `BaseAgent.handle_tool_calls` | Small |
| 2 | **Failed check = blocked call.** An error in the check must never let the call through | `CommandInvoker` | Small |
| 3 | **Validate arguments before checking rights** | `CommandInvoker` | Small |
| 4 | **Return tool errors to the model** instead of failing the subtask at once | `BaseAgent.handle_tool_calls` | Small |
| 5 | **Limit the size of tool output.** Pi uses 2000 lines or 50 KB | `shell` in the agent runtime (64 KiB), `CommandInvoker` | Small |
| 6 | **Separate two kinds of retry:** a temporary network error, and a worker that did bad work. Pi retries temporary model errors up to 3 times by default | Provider adapter; our `RETRY` state stays for workers | Small |
| 7 | **Pass one cancel signal everywhere:** model, tools, interface | `cancel` message to the agent container (killed after 2 s); the core also drops its pending tool calls | Medium |
| 8 | **Finish with a special tool** (`submit_plan`, `submit_verdict`) whose arguments are the JSON answer. Pi's example also ends the run at that call | Planner and reviewers | Medium |
| 9 | **Let the fake model react to the request,** not only replay a fixed list | `FakeProvider` | Small |

Start with 1–5: they are small and make the agent safer or more stable.

Retries from idea 6 must also count towards `BudgetGuard`.

## Not for us

| In Pi | Why we do it differently |
|---|---|
| The model decides the order of work | Our plan is checked and run by code |
| Files are changed directly | We need review before any change reaches the project |
| Permissions only through extensions | Security is a course requirement and belongs in the core |
| A subagent process has the same rights and keys as the parent | We run each agent in its own Docker container: no keys (the core calls the model with the role's key), no host files, network only through the package proxy; its file changes reach the project only after a scope check and review |
| A queue for writes to the same file | Parallel subtasks never write the same file: the plan check forbids overlapping `scope.write` (validation rule 5) |
| Extensions with full access | A plugin could bypass every check |
| History without protection | Scenario 6 requires detecting edits |

## For the defense

> Pi shows how small an agent loop can be. We keep a similar loop, but put a plan, permissions, a budget and protected history around it, because in our project code makes the decisions and the model only proposes.

---

# 9. Where to Look in the Code

| Topic | File |
|---|---|
| Agent loop | [`packages/agent/src/agent-loop.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/agent/src/agent-loop.ts) |
| Agent state and queues | [`packages/agent/src/agent.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/agent/src/agent.ts) |
| Tool, hook and event types | [`packages/agent/src/types.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/agent/src/types.ts) |
| Joining all parts | [`packages/coding-agent/src/core/agent-session.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/coding-agent/src/core/agent-session.ts) |
| Built-in tools | [`packages/coding-agent/src/core/tools`](https://github.com/earendil-works/pi/tree/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/coding-agent/src/core/tools) |
| History | [`packages/coding-agent/src/core/session-manager.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/coding-agent/src/core/session-manager.ts) |
| Extension API | [`packages/coding-agent/src/core/extensions/types.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/coding-agent/src/core/extensions/types.ts) |
| Providers | [`packages/ai/src/models.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/ai/src/models.ts), [`packages/ai/src/providers`](https://github.com/earendil-works/pi/tree/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/ai/src/providers) |
| Fake model | [`packages/ai/src/providers/faux.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/ai/src/providers/faux.ts) |
| Subagents | [`examples/extensions/subagent`](https://github.com/earendil-works/pi/tree/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/coding-agent/examples/extensions/subagent) |
| JSON answer through a tool | [`examples/extensions/structured-output.ts`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/coding-agent/examples/extensions/structured-output.ts) |
| Pi's own overview | [`docs/how-pi-works.md`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/coding-agent/docs/how-pi-works.md) |
| Pi's security notes | [`docs/security.md`](https://github.com/earendil-works/pi/blob/d5f8a9727909a021e414f64e6030048cbf3b53de/packages/coding-agent/docs/security.md) |

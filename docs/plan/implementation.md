# AgentForge — Implementation plan

From the design in [design.md](../design.md) to the delivery on **21 January 2027**. The whole design is built, all 13 scenarios included. Names of classes, methods, states and tests are the ones used in `design.md`, the ADRs, the class diagrams and the [threat model](../security/threat-model.md).

## 1. Calendar

| Milestone | Date | Phases | What can be shown |
|---|---|---|---|
| M1 Offline core | 2 Jan | 1–8 | Scenarios 1, 2 and 10 pass on `FakeProvider` and `FakeSandbox`, without Docker and keys |
| M2 First real run | 4 Jan | 9–10 | The non-code demo task runs in real containers with a real model |
| M3 Feature freeze | 12 Jan | 11–16 | All 13 scenarios are green in CI, both demo tasks run live |
| M4 Change absorbed | 15 Jan | 17–18 | The instructor's change request is built in, all documents match the code |
| Delivery | 21 Jan | 19 | Rehearsed demo and defence |

| Date | Phase | Date | Phase |
|---|---|---|---|
| 26 Dec | 1, 2 | 6 Jan | 12 |
| 27 Dec | 3 | 7 Jan | 13 |
| 28 Dec | 4 | 8 Jan | 14 |
| 29 Dec | 5 | 9 Jan | 15 |
| 30 Dec | 6 | 10 Jan | 16 |
| 31 Dec | 7 | 11–12 Jan | reserve, freeze |
| 1 Jan | free | 13–15 Jan | 17, 18 |
| 2 Jan | 8 | 16–20 Jan | 19 |
| 3 Jan | 9 | 21 Jan | delivery |
| 4 Jan | 10 | | |
| 5 Jan | 11 | | |

One phase a day is set by reading, not by writing: the team has to understand every phase before the next one starts. After 12 January no feature is added except the change request.

**If a milestone slips by more than two days,** the team decides what to drop. Proposed order: first the package proxy (phase 14; containers then stay without network), then amendments (phase 12; a blocked subtask then goes straight to `ESCALATED`). The six scenarios of the [requirements](../requirements/requirements.md), Docker isolation and the CI security checks are never dropped.

## 2. Who does what

- Code and tests are written phase by phase by one team member with Claude.
- The other members read each finished phase and prepare one pattern each for the defence:

| Pattern | Document | Read these phases first |
|---|---|---|
| Command | [Command.md](../patterns/Command.md) | 5, 15 |
| State | [State.md](../patterns/State.md) | 2, 11 |
| Observer | [Observer.md](../patterns/Observer.md) | 2, 3, 11 |
| Template Method | written in phase 17 | 6, 13 |

## 3. Decisions made for this plan

| # | Gap in the design | Decision |
|---|---|---|
| 1 | "Resume" is mentioned but not described | A stored run can only be opened: the chain is verified, a broken one makes the run `UNTRUSTED` and refuses the export. Continuing a stopped run is out of scope |
| 2 | No source for the price of a model call | `RoleConfig` gets `price_in` and `price_out` (USD per 1M tokens) from the role file; a local model has 0 |
| 3 | Only `build-image` is described | `agentforge run <folder>` opens the TUI, which asks for the task and the budget. `agentforge build-image` builds `agentforge-agent` and `agentforge-proxy`, then the project image if `.agentforge/image/` exists |
| 4 | Class diagrams do not say what is asynchronous | A method that waits for a model, a container, a channel or a human is `async def` (`chat`, `execute`, `invoke`, `on_model_request`, `on_tool_call`, all of `Sandbox`, `AgentChannel` and `AgentSupervisor`, `Mediator.receive`, `decompose`, `amend`, `BaseAgent.run`, `start_run`, `step`). Everything else is a normal method. The adapter uses `httpx.AsyncClient`. `Orchestrator.on_event` only puts the event into its queue |
| 5 | Provider addresses and keys have no variable names | `AGENTFORGE_<PROVIDER>_BASE_URL` and `AGENTFORGE_KEY_<ROLE>`, listed empty in `.env.example` |

Decisions 1–3 were made by the team, 4 and 5 are proposals that count as accepted together with this plan. Phase 1 writes all five into the design documents.

## 4. Rules for every phase

- A phase is done when its tests and all earlier tests are green, its code was reviewed separately from its writing, the team has accepted it, and an entry was added to the development process in `CLAUDE.md`.
- If a phase needs a decision that is not in the design, work stops and the team is asked; the answer goes into the design first.
- Test files name the scenario they prove, e.g. `test_s03_worker_failure`.
- `src/agentforge/agents/` and `src/agentforge/process/protocol.py` run inside the container: they import only the standard library, Pydantic and the shared models (`core/results.py`, `planning/plan.py`, `providers/base.py`), never `httpx`, `textual` or core services.
- **Base check**, run at the end of every phase and in CI: `ruff check . && ruff format --check . && mypy src && pytest`. The default `pytest` run leaves out the markers `sandbox` and `live`.
- Commits and pushes only with the team's consent.

## 5. Phases

### Phase 1 — Skeleton and CI

**Goal:** an empty installable package with green CI.
**Depends on:** —

**Files:**
- `pyproject.toml` (Python 3.12, pinned dependencies, console script `agentforge`), `src/agentforge/` with one empty package per row of the "Modules" table in `design.md`
- `.env.example`, `.github/workflows/ci.yml`

**Steps:**
1. Write the five decisions of section 3 into `design.md`, ADR-0009, ADR-0010, the class diagrams 2.2 and 2.3 and the README; take CI out of "Still to decide".
2. Create the package tree and the test folders `tests/{unit,process,scenarios,security,sandbox,live,fakes}`.
3. CI jobs: base check, `sast` (bandit), `deps` (pip-audit), `secrets` (gitleaks). The jobs for Docker are added in phase 9.

**Tests:** `test_package_has_no_fakes`.
**Verify:** base check green locally; all CI jobs green after the push.
**Not in this phase:** any behaviour.

### Phase 2 — Subtask states, blackboard, event bus

**Goal:** a subtask can be moved through every legal transition, each one publishes an event, and every illegal one raises.
**Depends on:** 1 · **Patterns:** State, Blackboard + Observer

**Files:**
- `planning/plan.py` — `Plan`, `PlanDraft`, `SubtaskSpec`, `Scope`, `OutputSpec` (data only)
- `core/results.py` — `Result`, `Verdict`, `ArtifactRef`, `ArtifactKind`, `UntrustedContent`, `AgentInput`, `DependencyInput`, `PlannerContext`
- `core/subtask_state.py` — `SubtaskState` and its nine subclasses, `EscalationReason`, `HumanDecision`
- `core/blackboard.py` — `SubtaskEntry`, `Blackboard`; `core/events.py` — `Event`, `EventType`, `EventBus`, `Observer`
- `core/run.py` — `Run`, `RunStatus`; `security/errors.py` — the six exceptions of diagram 2.4

**Steps:**
1. States first, straight from the state diagram and the table of allowed human decisions.
2. Counters on the entry: `retries`, `review_rounds`, "one more round" grants +1.
3. `EventBus.publish` calls observers in the order they were subscribed and applies the `critical` rule of ADR-0004.

**Tests:** unit: every arrow of the state diagram, every other pair raises `IllegalTransition`; a hypothesis test with random method sequences never leaves a terminal state and never reaches `DONE` without `approve()`; `ready_subtasks()` with several dependencies; observer order.
**Verify:** base check.
**Not in this phase:** the orchestrator's reaction to events.

### Phase 3 — Security services and run storage

**Goal:** rights, budgets and a tamper-evident transcript work on their own.
**Depends on:** 2 · **Patterns:** Observer, Repository

**Files:**
- `security/capabilities.py` — `CapabilityManager`, `PolicyTable`, `CapabilitySet`, `Capability`, `Action`
- `security/budget.py` — `BudgetGuard`, `Budget`, `Metric`
- `security/transcript.py` — `TranscriptStore`, `TranscriptEntry`, `HashChain`, `VerifyResult`, `TranscriptRecorder`
- `security/scanner.py` — `InjectionScanner`, `SecurityEvent`; `security/keys.py` — `RoleKeys`
- `storage/base.py`, `storage/sqlite.py`, `storage/memory.py` — `RunStorage` and both implementations

**Steps:**
1. `grant()` = role policy ∩ subtask scope + artifacts of direct dependencies; frozen result.
2. `BudgetGuard`: reserve before a call, release after a failed one, separate limits per attempt and per run, a clock passed in so tests need no waiting, `pause_timer()` / `resume_timer()` with a count of open questions.
3. HMAC key and run data in the user data directory; key file mode 0600.

**Tests:** `test_worker_does_not_inherit_planner_caps`, `test_hmac_key_mode_0600`, `test_run_data_and_key_outside_project`; unit: chain broken by edit, delete, reorder and insert, against both storages; reservation, release and timer pause.
**Verify:** base check.
**Not in this phase:** the full tampering scenario (phase 13).

### Phase 4 — Workspace

**Goal:** a folder becomes a snapshot, a change set is checked and accepted, and the result is exported; the folder is never written.
**Depends on:** 2

**Files:**
- `core/config.py` — `RunConfig` (reads `agentforge.toml`), `Limits`
- `workspace/paths.py` — deny-list, `.gitignore` and `write_max` matching, flagged paths
- `workspace/workspace.py` — `Workspace`, `ChangeSet`, `FileOp`, `FileVersion`, `Artifact`
- `workspace/files.py` — reads the tar stream in memory; `workspace/snapshot.py`, `workspace/patch.py`; `workspace/export.py` — `run.patch`, documents, `report.json`

**Steps:**
1. Snapshot with deny-list, limits, symlink and hardlink rules, git metadata without running repository code.
2. `view()`, attempt base, `collect()` with the four outcomes: accepted, rejected, dropped with a warning, ignored.
3. `accept()`, artifact store, `export()` with names made by the core.

**Tests:**
- Input: `test_deny_list_not_in_snapshot`, `test_run_config_not_in_snapshot`, `test_symlink_out_of_folder_skipped`, `test_snapshot_limit_refuses_run`, `test_git_metadata_runs_no_repo_code`
- Submit: `test_change_outside_scope_rejected`, `test_write_outside_write_max_rejected_at_submit`, `test_new_file_outside_scope_dropped_with_warning`, `test_unseen_accepted_file_not_deleted`, `test_rework_keeps_first_round_changes`, `test_parallel_sibling_accept_not_counted`, `test_symlink_in_work_rejected`, `test_hardlink_or_fifo_in_work_rejected`, `test_copy_out_size_limit`
- Output: `test_export_name_cannot_escape`, `test_dependency_change_reported`; `git apply --check` accepts the patch on the original folder

**Verify:** base check.
**Not in this phase:** Docker; the tar streams are made by the tests.

### Phase 5 — Commands and the model gateway

**Goal:** every model call and core tool passes one checked, budgeted and logged path.
**Depends on:** 3, 4 · **Patterns:** Command, Adapter

**Files:**
- `tools/command.py` — `Command`, `CommandContext`, `ToolResult`; `tools/commands.py` — `CallModel`, `ReadArtifact`, `WriteArtifact`, `RunCheck`, `Deploy`
- `tools/invoker.py` — `CommandInvoker`; `tools/approvals.py` — `ApprovalQueue`, `PendingItem`; `tools/toolsets.py` — `Toolset`
- `providers/base.py` — `LLMProvider`, `ChatRequest`, `ChatResponse`, `Usage`, `ToolCall`, `ToolSpec`; `providers/openai_compatible.py`
- `tests/fakes/provider.py` — `FakeProvider`

**Steps:**
1. `invoke()`: capability → budget → log → approval if dangerous → execute → log. Refusals and human decisions are logged too.
2. `CallModel`: system prompt set by the core, `system` messages dropped, key from `RoleKeys`, two retries with backoff.
3. `Deploy` is an example without a real effect; no default role has the right to use it.

**Tests:** `test_system_messages_dropped`, `test_provider_error_retried_then_denied`, `test_adapter_requires_https_for_remote`, `test_dangerous_never_auto_approved`, `test_approval_is_recorded`, `test_write_artifact_size_limit`, `test_check_exit_code_set_by_core`; unit: the order of the steps in `invoke()`; the adapter against recorded responses (`httpx.MockTransport`).
**Verify:** base check.
**Not in this phase:** a real API call; `RunCheck` gets its container from a test double.

### Phase 6 — Agents, channel, supervisor

**Goal:** a worker, a planner and a reviewer run as separate local processes and speak the JSONL protocol with the core.
**Depends on:** 5 · **Patterns:** Template Method, Registry, Adapter (`Sandbox`)

**Files:**
- `process/protocol.py` — `ProtocolMessage`, `MessageType`, one Pydantic model per type; `process/channel.py` — `AgentChannel`, `ContainerChannel`, `InProcessChannel`
- `process/supervisor.py` — `AgentSupervisor`, `AgentContainer`; `sandbox/base.py` — `Sandbox`; `tests/fakes/sandbox.py` — `FakeSandbox`
- `agents/base.py` — `BaseAgent`; `agents/planner.py`, `agents/worker.py`, `agents/reviewer.py` — `PlannerAgent`, `WorkerAgent`, `ReviewerAgent`; `agents/local_tools.py` — `LocalTools`; `agents/registry.py` — `AgentRegistry`, `RoleConfig`; `agents/roles/{planner,worker,reviewer}.md`; `agent.py` — container entry point `agentforge.agent`

**Steps:**
1. Protocol with the 1 MiB line limit and the order check; the channel is bound to one agent and subtask.
2. `BaseAgent.run()` is final; roles override only `build_prompt` and `parse_result`.
3. Supervisor: one start queue (3), a separate one for checks (2), attempt time limit, `cancel`, kill after 2 s.

**Tests:** `test_channel_ignores_foreign_ids`, `test_hung_agent_killed`, `test_reviewer_check_slot_no_deadlock`, `test_reviewer_has_no_shell`, `test_role_file_cannot_widen_policy`, `test_shell_output_truncated`; unit: a too long line, a message before `start`, a rejected submit is corrected and sent again; an import check for the container rule of section 4.
**Verify:** base check.
**Not in this phase:** Docker.

### Phase 7 — Planning and context

**Goal:** a task becomes a validated plan, and every agent input is built by the core.
**Depends on:** 6 · **Pattern:** Strategy

**Files:**
- `planning/validation.py` — `Plan.validate()` rules 1–6 and 8, `PlanError`; `planning/strategy.py` — `DecompositionStrategy`; `planning/llm.py` — `LLMPlannerStrategy`; `planning/template.py` — `FixedTemplateStrategy`
- `core/context.py` — `ContextBuilder`

**Steps:**
1. Validation as plain functions, one per rule, each returning all errors it finds.
2. `decompose()` with one re-plan that gets the errors; a second failure is reported to the caller.
3. Everything written by a model is wrapped as `UntrustedContent` with its source.

**Tests:** `test_invalid_plan_rejected` (one case per rule), `test_planner_spec_and_feedback_wrapped_untrusted`, `test_flagged_paths_in_reviewer_input`, `test_errors_of_a_refused_plan_are_wrapped`, `test_amendment_request_is_wrapped`; a hypothesis test: random graphs, a plan with a cycle or two sinks is never accepted.
**Verify:** base check.
**Not in this phase:** `amend()` (phase 12).

### Phase 8 — Orchestrator and mediator: the happy path (M1)

**Goal:** a run goes from a folder and a task to an exported result, offline.
**Depends on:** 7 · **Patterns:** Mediator, Observer

**Files:**
- `core/mediator.py` — `Mediator`, `Route`, the review round
- `core/orchestrator.py` — `Orchestrator`, `RunRequest`; `core/launcher.py` — `AgentLauncher`; `core/report.py`; `core/assembly.py` — `build_run()`

**Steps:**
1. Mediator: route `PlanDraft`, `Result` and `Verdict`; collect the verdicts of a round and call `approve()` or `reject()`.
2. Orchestrator: `start_run()`, the event queue, `step()`, `launch()`, `run_reviews()`, `finish_run()`; events `SUBTASK_IN_REVIEW`, `SUBTASK_DONE`, `SUBTASK_REJECTED`.
3. The other events of the run-loop table raise `NotImplementedError` until phases 11 and 12.

**Tests:** scenarios S-1, S-2 and S-10; `test_stale_verdict_dropped`, `test_no_key_in_any_prompt`.
**Verify:** base check; `pytest tests/scenarios` needs no network and no Docker.
**Not in this phase:** failures, human decisions, amendments.

### Phase 9 — Docker sandbox

**Goal:** the same agents run in locked-down containers.
**Depends on:** 8 · **Pattern:** Adapter
👤 user: Docker Desktop or Docker Engine ≥ 26 is running.

**Files:**
- `sandbox/docker.py` — `DockerSandbox` (only the `docker` commands listed in ADR-0013); `sandbox/images/agent/Dockerfile`; `cli.py` with `build-image`
- CI jobs `sandbox` (tests on `ubuntu-latest`) and `image` (pip-audit on the image requirements)

**Steps:**
1. Image with pinned requirements, runtime in `/opt/agentforge`, started with `python -I`.
2. `create` with all options of ADR-0013, copy in and out as tar streams, `/work` size polled every 2 s, containers left by a crashed run removed by label.
3. Check containers. In this phase every container has `--network none`.

**Tests** (`tests/sandbox/`): `test_container_runs_as_non_root`, `test_container_env_has_no_keys`, `test_container_has_no_docker_socket`, `test_container_sees_only_view`, `test_container_without_shell_has_no_network`, `test_check_container_has_no_channel`, `test_fork_bomb_stopped`, `test_work_size_limit_kills`, `test_hung_agent_killed`, `test_refuses_docker_below_26`; S-2 once more on `DockerSandbox`.
**Verify:** base check; `agentforge build-image && pytest -m sandbox`; afterwards `docker ps -a` shows no container of ours.
**Not in this phase:** the package proxy (phase 14).

### Phase 10 — Command line, first TUI, first real run (M2)

**Goal:** a user starts a run in the terminal and a real model finishes the non-code demo task.
**Depends on:** 9
👤 user: a model key in the environment, a model and its prices in the role files.

**Files:**
- `cli.py` — `run <folder>`; `tui/app.py`, `tui/board.py` — start form (task, budget), config confirmation, task board, agent messages, budget status; `tui/view.py` — `TuiView`
- `tui/sanitize.py` — removes control characters

**Steps:**
1. Start form, then the confirmation of every security-relevant value that differs from the default, then the run.
2. The TUI and the orchestrator share one asyncio loop; the TUI only reads events and sends decisions.
3. Real run of the meeting summary; prompts in the role files are corrected until it succeeds.

**Tests:** `test_cli_builds_only_docker_sandbox`, `test_unsafe_config_requires_confirmation`, `test_tui_sanitizes_control_chars`; a Textual pilot test of the start form and the board.
**Manual M-1:** the real run; result and cost are written into the development process.
**Verify:** base check; M-1 done.
**Not in this phase:** dialogs for escalations and approvals.

### Phase 11 — Failures, limits and human decisions

**Goal:** every way a run can fail ends in a defined state.
**Depends on:** 8 · **Patterns:** State, Observer

**Files:** `core/orchestrator.py`, `core/mediator.py` — events `SUBTASK_FAILED`, `SUBTASK_ESCALATED`, `SUBTASK_CANCELLED`, `SUBTASK_BUDGET_EXCEEDED`, `HUMAN_DECISION`, `RUN_STOP`; `resolve()`

**Steps:**
1. Retry once, then escalate; the reviewer container is restarted once; two invalid plans wait for a human.
2. `RUN_STOP` with its three reasons: cancel background tasks, kill containers, set the end states.
3. Failing observers and errors in the loop or in a background task, as in ADR-0004.
4. The order of the checks at the end of a run: stopped first, then active, waiting, done.

**Tests:** scenarios S-3, S-5 (both variants), S-11 (without `AMEND`), S-12 (both variants) and S-13; `test_attempt_limit_is_failure`, `test_malformed_line_fails_subtask`, `test_failed_critical_observer_stops_run`, `test_failing_tui_does_not_stop_run`, `test_orchestrator_error_stops_run`; unit: `ABORT` after two invalid plans ends `CANCELLED`.
**Verify:** base check.
**Not in this phase:** `SUBTASK_BLOCKED`.

### Phase 12 — Amendments

**Goal:** a defect in accepted work is repaired by a new subtask.
**Depends on:** 11 · **Pattern:** Strategy

**Files:** `planning/llm.py` — `amend()`; `planning/validation.py` — rule 7; `core/blackboard.py` — `add_fix()`; `core/orchestrator.py` — `SUBTASK_BLOCKED`, `AMENDMENT_READY`, `AMENDMENT_FAILED`, `AMEND`

**Steps:**
1. The mediator checks that `blocked_by` is a direct dependency.
2. The four cases of the `SUBTASK_BLOCKED` row, in the order of the table.
3. Rule 7 is checked again at the moment the fix is added.

**Tests:** scenario S-9 (both variants), S-11 with `AMEND`; `test_amendment_cannot_widen_scope`; unit: two subtasks blocked by the same dependency share one fix.
**Verify:** base check.

### Phase 13 — Security scenarios and the extension

**Goal:** the abuse cases of the requirements are automated, and a new role is added without touching the core.
**Depends on:** 12 · **Patterns:** Registry, Template Method

**Files:** `agents/security_reviewer.py` — `SecurityReviewerAgent`; `agents/roles/security_reviewer.md`; `core/stored.py` — `load_run()`; `tests/security/corpus.py`

**Steps:**
1. Corpus of 20–30 injection strings through results, findings and summaries, with the scanner on and off.
2. Open a stored run: verify the chain, mark it `UNTRUSTED`, refuse the export.
3. Add `SecurityReviewerAgent`; the diff must not contain `core/orchestrator.py`.

**Tests:** scenarios S-4, S-6 and S-7; the corpus: zero capability changes, the scanner's hit rate is only reported.
**Verify:** base check.

### Phase 14 — Package proxy and networks

**Goal:** a worker can install a package from PyPI and reach nothing else.
**Depends on:** 9

**Files:** `sandbox/proxy.py`, `sandbox/images/proxy/Dockerfile`; `sandbox/docker.py` — one internal network per container, joined by the proxy

**Steps:**
1. `CONNECT` only, port 443, by host name, allow-list, private and Docker addresses refused after name resolution.
2. A network for agents with `shell` and for check containers; old networks removed by label.

**Tests** (`tests/sandbox/`): scenario S-8; `test_container_cannot_reach_other_hosts`, `test_containers_cannot_reach_each_other`, `test_proxy_refuses_ip_literal`, `test_proxy_refuses_private_addresses`; `pip install` of one small package works.
**Verify:** base check; `pytest -m sandbox`; `docker network ls` shows no network of ours.

### Phase 15 — Dialogs in the TUI

**Goal:** a human can answer every question the core asks.
**Depends on:** 11, 12, 10

**Files:** `tui/dialogs.py` — escalation, failed plan, approval, cancel; `tui/report.py` — end of the run: flagged paths, chain status, the `git apply` command, a warning if the folder changed

**Steps:**
1. An escalation dialog offers only the decisions allowed for its reason; the core checks them again.
2. While an approval waits, the container is paused and both timers stand still.

**Tests:** pilot tests: allowed decisions per reason, one approval covers one call, cancel stops the run; `docker pause` during an approval (`tests/sandbox/`).
**Verify:** base check; `pytest -m sandbox`.

### Phase 16 — Live tests and demo tasks (M3)

**Goal:** both demo tasks work with real models, more than once.
**Depends on:** 14, 15
👤 user: a key with a spending limit; the inference server, if it is used, behind TLS.

**Files:** `tests/live/` — adapter contract test, scenarios 1 and 9; `demo/pagination/` and `demo/meetings/` — the two small input folders

**Steps:**
1. Contract test: tool calls, usage, a reply that does not match the schema, timeout.
2. Each demo task three times in a row; prompts, models and limits adjusted between series.
3. Record one successful run of each as a fallback for the defence.

**Tests:** `pytest -m live` (developer's own key, never in CI).
**Manual M-2:** results, duration and cost of the six demo runs are written into the development process.
**Verify:** base check; `pytest -m sandbox`; M-2 done; CI green on `main`.

### Phase 17 — Template Method document, documents match the code

**Goal:** the fourth pattern is documented, and no document contradicts the code.
**Depends on:** 16

**Files:** `docs/patterns/TemplateMethod.md` with a class and a sequence diagram, in the form of the other three; README section 2.6; every document that differs from the code

**Steps:**
1. Compare class diagrams, state diagram and event table with the code; correct the wrong side.
2. README: installation, configuration, both demo tasks.

**Verify:** all links work, changed diagrams exported and checked by eye; a person who did not write the code installs and starts it from the README alone.

### Phase 18 — The instructor's change request (M4)

**Goal:** the new requirement is built in with local changes.
**Depends on:** the announcement; can move before phase 17
👤 user: ask the instructor now when the change will be announced.

**Steps:**
1. Find the extension point: provider → new adapter, role → subclass and role file, tool → new command, storage or sandbox → new implementation, reaction to events → new observer.
2. Short ADR: requirement, extension point, files changed.
3. Build it with a test.

**Verify:** base check; the ADR lists the changed files, and a change in `core/` is explained.

### Phase 19 — Defence

**Goal:** every member explains a pattern on our code without help.
**Depends on:** 17, 18

**Steps:**
1. 16–17 Jan: each member walks the others through their pattern: problem, classes in the code, one test, the rejected alternative.
2. 18 Jan: rehearsal of the demo on the machine used on the day, with and without network.
3. 19 Jan: questions across patterns; everyone must be able to explain the run loop and the trust boundaries.
4. 20 Jan: last check of CI, the secret scan and a fresh clone; tag the version.

**Verify:** a fresh clone passes the base check; both recordings from phase 16 play.

## 6. Traceability

| Scenario | Phase | Level |
|---|---|---|
| S-1 Happy path (code) | 8; live in 16 | scenario |
| S-2 Fan-in (non-code) | 8; Docker in 9; real model in 10 | scenario |
| S-3 Worker failure | 11 | scenario |
| S-4 Inter-agent injection | 13 | scenario |
| S-5 Endless loop | 11 | scenario |
| S-6 Transcript tampering | 13 (chain in 3) | scenario |
| S-7 Extension | 13 | scenario |
| S-8 Container boundary | 14 (scope checks in 4) | sandbox |
| S-9 Defect in a dependency | 12; live in 16 | scenario |
| S-10 Rework | 8 | scenario |
| S-11 Human decisions | 11, `AMEND` in 12 | scenario |
| S-12 User cancel | 11 | scenario |
| S-13 Reviewer failure | 11 | scenario |

| Requirement | Phase |
|---|---|
| Mediator | 8 |
| Blackboard / Observer | 2, 3, 8, 11 |
| Command | 5 |
| State | 2, 11 |
| Template Method | 6, 13, 17 |
| Strategy | 7, 12 |
| Trust boundaries, scoped credentials | 5, 6, 9, 14 |
| Capability propagation | 3, 13 |
| Loop and cost protection | 3, 11 |
| Transcript integrity | 3, 13 |
| Injection spreading | 7, 13 |
| SAST, dependency and secret scanning in CI | 1, 9 |
| Hidden change request | 18 |

## 7. Risks

| Risk | Answer |
|---|---|
| Real models return invalid plans or miss the format | First real run on 4 January, not at the end; validation, one re-plan and prompts in role files |
| Docker behaves differently on macOS and Linux | Sandbox tests run on a developer machine and in CI from phase 9 |
| The change request comes late or is large | Its window is 13–15 January, 11–12 January is a reserve |
| The team does not know code written with Claude | One phase a day with reading, a pattern per member, rehearsal from 16 January |
| The demo fails on the day | Recorded runs from phase 16 |

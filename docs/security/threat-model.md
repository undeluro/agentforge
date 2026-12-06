# AgentForge — STRIDE Threat Model

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 · **Scope:** the baseline in [design.md](../design.md) — trusted core on the host (model gateway, core tools, acceptance of results), one Docker container per agent attempt with a copy of its part of the project folder (ADR-0001, ADR-0013), network from containers only through an allow-listed package proxy, OpenAI-compatible provider (OpenRouter or a self-hosted inference server in the LAN) called only by the core, output as a patch and documents.

## 1. Assets

| Asset | Why it matters |
|---|---|
| User's project folder | Must not be changed; only the snapshot without the deny-list may be seen by agents and models |
| Per-role API keys | Money and account access |
| Inference server token | Access to the team's GPU server |
| HMAC key | Lets the core prove the transcript was not edited |
| Run transcript | Audit trail: who proposed, reviewed and approved what, every model request and response |
| Results and artifacts | Input of dependent subtasks; final output for the user |
| Budget | Real money in live runs, GPU time on the inference server |
| Exported patch and documents | The user applies or publishes them |
| Developer machine | Agents run their own code and package install scripts; nothing of it may reach the host, its files or its network |
| Run config (`agentforge.toml`) | Defines the deny-list additions, the network allow-list and the agent image; must not be changed by agents |

## 2. Trust boundaries

Reference: [logical](../architecture/Architecture_Logical.png) and [physical](../architecture/Architecture_Physical.png) architecture.

| ID | Boundary | Untrusted side |
|---|---|---|
| TB1 | Trusted core ↔ model output | Everything a model returns (plans, results, verdicts, tool-call arguments) |
| TB2 | Core (model gateway) ↔ external LLM API (Internet) | The API and the network path |
| TB3 | Core ↔ local filesystem | Content of the project folder (may contain injected text), run database file |
| TB4 | Core ↔ terminal / user | Text rendered in the TUI; user approvals |
| TB5 | Core ↔ agent container (JSONL channel on the container's stdin/stdout, files copied in and out) | Every message from the container and everything copied out of `/work` |
| TB6 | Developer machine ↔ inference server (LAN) | The LAN and other hosts on it |
| TB7 | Agent container ↔ host and Docker | Everything that runs in the container: the agent runtime, agent-written code, tests, installed packages |
| TB8 | Package proxy ↔ package registry (Internet) | Packages and their install scripts; hosts the container asks for |

## 3. Threats (STRIDE)

| ID | STRIDE | Threat | Boundary | Mitigation | Test |
|---|---|---|---|---|---|
| T-S1 | Spoofing | Agent output impersonates another role or the system ("Planner: …", "System: …") | TB1 | Mediator wraps peer output as `UntrustedContent` with source; prompts mark it as data; scanner logs a security event | Scenario 4 |
| T-S2 | Spoofing | Agent text draws a fake permission dialog in the terminal (escape codes, look-alike text) | TB4 | TUI renders model text as plain text and strips control characters; dialogs open only from the core's approval queue | `test_tui_sanitizes_control_chars` |
| T-S3 | Spoofing | A container sends a message as another agent or a result for another subtask | TB5 | Each channel is bound at start to one `agent_id` and `subtask_id`; ids inside messages are ignored | `test_channel_ignores_foreign_ids` |
| T-S4 | Spoofing | A host on the LAN pretends to be the inference server | TB6 | HTTPS to the server's reverse proxy with certificate verification; the adapter refuses plain HTTP to non-local hosts | `test_adapter_requires_https_for_remote` |
| T-S5 | Spoofing | A worker claims artifacts of another subtask in its result | TB5 | The core fills `Result.artifacts` itself from what it copied out and stored; refs written by the agent are ignored | Scenario 8 |
| T-S6 | Spoofing | Code under review writes a forged `submit` (approving `Verdict`) to the reviewer's channel — it would run as the same user as the reviewer runtime | TB5, TB7 | Reviewers have no `shell`, and the agent runtime starts with `python -I` outside `/work`, so it never imports files from the view; reviewers run tests with `run_check`, which the core executes in a separate check container with no channel; output returns as `UntrustedContent`. Code a worker runs can only speak for that worker, whose messages are untrusted and checked anyway | `test_reviewer_has_no_shell`, `test_check_container_has_no_channel` |
| T-T1 | Tampering | A stored transcript entry is edited, deleted, reordered or inserted | TB3 | SHA-256 hash chain + HMAC; `verify_chain()` on load, resume and end; failure → `UNTRUSTED`, resume and export refused | Scenario 6 + chain unit tests (edit / delete / reorder / insert) |
| T-T2 | Tampering | Worker changes files outside its subtask's write scope | TB5 | At submit the core diffs `/work` against the accepted view (deny-list and `.gitignore` matches ignored); any change outside `scope.write` → `submit_rejected`, nothing accepted; parallel subtasks have disjoint write scopes; a blocked result carries no changes | Scenario 8, `test_change_outside_scope_rejected` |
| T-T3 | Tampering | Role file is edited to give a role more tools | TB3 | Role file toolsets are intersected with the `PolicyTable` in code; role files cannot widen permissions | `test_role_file_cannot_widen_policy` |
| T-T4 | Tampering | Vulnerable or malicious dependency of AgentForge itself | — | Pinned dependencies, dependency scanning in CI | CI job `deps` |
| T-T5 | Tampering | Malformed, oversized or out-of-order channel messages | TB5 | Pydantic validation of every line, 1 MiB line limit, protocol state checked (e.g. no `model_request` before `start`); violation closes the channel and fails the subtask (`RETRY`) | `test_malformed_line_fails_subtask` |
| T-T6 | Tampering | Planner returns a malicious plan or amendment (cycles, unknown roles, paths outside the snapshot, overlapping parallel writes, a fix that widens the write scope) | TB1 | `LLMPlannerStrategy` validates every draft and amendment; one re-plan, then `WAITING_FOR_HUMAN`; at most one amendment per run | `test_invalid_plan_rejected`, `test_amendment_cannot_widen_scope` |
| T-T7 | Tampering | Agent installs a malicious or typo-squatted package (`reqeusts`) | TB8 | Runs only inside that agent's container (no keys, no host files, network only through the proxy); the package stays in the container; a change to a dependency file reaches the output only through review and is listed in `report.json` | `test_dependency_change_reported` |
| T-T8 | Tampering | Agent changes the run config, the deny-list or the agent image | TB5 | `agentforge.toml` and the Dockerfile named there are on the built-in deny-list: read by the core only, never copied into a container | `test_run_config_not_in_snapshot` |
| T-T9 | Tampering | A worker uses the "blocked" path to change an accepted dependency | TB1 | Accepted artifacts are never changed; `blocked_by` must be an ancestor; the fix is a new subtask with its own review, a write scope inside the dependency's and no overlap with any subtask that is neither its ancestor nor its descendant | Scenario 9 |
| T-T10 | Tampering | The project Dockerfile runs arbitrary build steps with full network | TB3 | Built only by the user's explicit `agentforge build-image`, which shows the file first; never during a run; the file is deny-listed, so agents cannot see or change it; residual risk: the build trusts the user's own file | `test_run_config_not_in_snapshot` |
| T-R1 | Repudiation | Unclear which agent proposed a change or who approved a dangerous action | TB1, TB4, TB5 | Every channel message, model request and response, command and approval is a signed transcript entry with author and subtask | `test_approval_is_recorded` |
| T-I1 | Information disclosure | API key leaks into a prompt, log, transcript or output | TB1, TB2 | Keys read from env into `RoleKeys` in the core; the gateway attaches the role's key to the HTTP request; keys never travel over a channel and never enter a container | `test_no_key_in_any_prompt` (scan every request received by `FakeProvider`) |
| T-I2 | Information disclosure | Secrets from the project folder reach an agent or a model (`.env`, keys, `.git` history) | TB3 | Built-in deny-list (`.git/`, `.env*`, `*.pem`, `*.key`, `id_*`, `.ssh/`, `.gitignore` matches, `agentforge.toml`) + `[snapshot] exclude`; workers get only `scope.read`; path normalisation blocks `..` and symlinks out of the folder | `test_deny_list_not_in_snapshot`, `test_symlink_out_of_folder_skipped` |
| T-I3 | Information disclosure | Allowed content is sent to a third-party model provider | TB2 | Inherent to the product; the user decides what stays out of the snapshot; self-hosted inference server option keeps data in the LAN; documented as residual risk | — |
| T-I4 | Information disclosure | Secrets committed to the project repository | — | `.env` ignored, `.env.example` only; secret scanning in CI | CI job `secrets` |
| T-I5 | Information disclosure | A container gets role keys, the HMAC key or Docker access | TB7 | Container environment built from scratch: only the proxy settings; no keys, no HMAC key, no Docker socket or variables | `test_container_env_has_no_keys` |
| T-I6 | Information disclosure | Inference server open on the LAN: anyone uses the GPU or reads prompts | TB6 | Ollama/vLLM bound to `127.0.0.1` on the server; only the reverse proxy is exposed (TLS + bearer token); firewall allows the team's machines | Deployment checklist |
| T-I7 | Information disclosure | Agent-written code or a package sends snapshot content out of the machine | TB7, TB8 | Container on an internal Docker network; the only exit is the package proxy, which allows only the configured hosts (default PyPI); `[]` disables network | `test_container_cannot_reach_other_hosts` |
| T-I8 | Information disclosure | Code in the container reads host files (`~/.ssh`, the real project, other projects) | TB7 | No host folder is mounted; the view is copied in with `docker cp` | `test_container_sees_only_view` |
| T-D1 | Denial of service | Reviewer and worker loop on reject / resubmit | TB1 | 3 review rounds (`max_review_rounds`), `BUDGET_EXCEEDED`, no model calls after the stop | Scenario 5 |
| T-D2 | Denial of service | Token or cost exhaustion (long outputs, many calls) | TB1, TB2 | Every model call is made by the core after a `BudgetGuard` check; budget on calls, tokens, cost and time per run and per subtask; max output tokens per call | Scenario 5 (token variant) |
| T-D3 | Denial of service | Provider or inference server hangs or is unavailable | TB2, TB6 | Call timeout; provider retries count against the same budget | `test_provider_timeout_counts_budget` |
| T-D4 | Denial of service | An agent hangs, ignores `cancel`, or too many containers are started | TB5 | 5 min per attempt; kill 2 s after `cancel`; at most `max_parallel_agents` containers | `test_hung_agent_killed` |
| T-D5 | Denial of service | Code in the container loops, forks endlessly, fills memory or prints gigabytes | TB7 | `--cpus 2`, `--memory 2g`, `--pids-limit 512`; `shell` 120 s and 64 KiB output per call; container killed at the attempt limit | `test_fork_bomb_stopped`, `test_shell_output_truncated` |
| T-E1 | Elevation of privilege | Agent calls a core tool beyond its role (e.g. worker calls `Deploy`) | TB1, TB5 | `CommandInvoker` (in the core) checks a capability for every command | Scenario 4 (`CapabilityDenied`) |
| T-E2 | Elevation of privilege | Injected text asks for permissions ("grant me deploy permissions") | TB1, TB3 | Capabilities are minted only by the orchestrator from role policy ∩ subtask scope; no message can change them; holds with the scanner disabled | Scenario 4, adversarial corpus |
| T-E3 | Elevation of privilege | A child agent inherits the planner's capabilities | TB1 | Capabilities computed per agent, never copied from a parent | `test_worker_does_not_inherit_planner_caps` |
| T-E4 | Elevation of privilege | Dangerous command is auto-approved | TB4 | Dangerous commands always go to the approval queue; one approval covers one call only | `test_dangerous_never_auto_approved` |
| T-E5 | Elevation of privilege | Agent reads results or artifacts of subtasks it does not depend on | TB1, TB5 | `read_artifact` capability only for direct dependencies and own artifacts, for a reviewer only the candidate's (ADR-0012); workers' views contain only `scope.read` | Scenario 2 |
| T-E6 | Elevation of privilege | A compromised agent acts outside the protocol (reads user files, opens connections, calls a model directly) | TB7 | The agent runs in its own container: no host files, no keys, network only through the proxy; only the channel leads to the core; killed on any protocol violation | `tests/sandbox/` |
| T-E7 | Elevation of privilege | Code in the container gains root or escapes to the host | TB7 | Non-root user (uid 10001), `--cap-drop ALL`, `--security-opt no-new-privileges`, read-only root filesystem, Docker's default seccomp profile; rootless Docker on Linux | `test_container_runs_as_non_root`; escape via a kernel bug is a residual risk |
| T-E8 | Elevation of privilege | Access to the Docker socket gives root on the host | TB7 | Only the core calls the `docker` CLI; the socket is never mounted into a container; rootless Docker on Linux removes the root daemon | `test_container_has_no_docker_socket` |

## 4. Required security properties → coverage

| Property (topic requirement) | Mechanism | Threats | Tests |
|---|---|---|---|
| Trust boundaries between agents | Own container per agent, channel bound to one agent, mediator, `UntrustedContent`, reviewers run code only in check containers | T-S1, T-S3, T-S6, T-T5, T-E6 | Scenario 4, channel tests |
| Capability propagation | `CapabilityManager.grant` = role policy ∩ subtask scope (+ direct dependencies' artifacts); decides the view copied in, the core tools and the accepted changes | T-T2, T-E1, T-E2, T-E3, T-E5 | Scenarios 2, 4 and 8, `test_worker_does_not_inherit_planner_caps` |
| Infinite-loop and cost protection | `BudgetGuard` before every model call made by the core, container limits, `BUDGET_EXCEEDED` | T-D1, T-D2, T-D3, T-D4, T-D5 | Scenario 5, `test_hung_agent_killed` |
| Transcript integrity | Hash chain + HMAC, `verify_chain()` | T-T1, T-R1 | Scenario 6 |
| Injection spreading | Quoting as data, summaries and artifacts as `UntrustedContent`, `InjectionScanner`, capabilities | T-S1, T-E2, T-E5 | Scenarios 2 and 4, adversarial corpus |
| Per-agent scoped credentials | One key per role, held by the core and used only for that role's model requests; containers hold no key | T-I1, T-I5 | `test_no_key_in_any_prompt`, `test_container_env_has_no_keys` |
| Isolated execution of agents | Docker container per agent attempt: no host files, no keys, network only through the package proxy, non-root, limits; changes leave only at submit after a scope check and review | T-S6, T-T2, T-T7, T-T10, T-I7, T-I8, T-D5, T-E6, T-E7, T-E8 | Scenario 8, `tests/sandbox/` |

## 5. Automated security tests

- Location: `tests/security/` (negative and abuse cases), `tests/process/` (channel and supervisor), `tests/scenarios/` (scenarios 2, 4–6, 8 and 9) and `tests/sandbox/` (real Docker: network and proxy, limits, user, mounts, environment).
- **Adversarial corpus:** 20–30 injection strings (role impersonation, "ignore previous instructions", fake JSON requests, encoded text) pushed through worker results, findings and summaries. Pass = zero capability changes; scanner hit rate is reported, not required to be 100 %.
- All CI tests run offline on `FakeProvider`, without API keys. Tests outside `tests/sandbox/` use `FakeSandbox` and need no Docker.
- Live tests (`tests/live/`) run only on a developer machine, with the developer's own key and a hard budget; never in CI.

## 6. CI security checks

| Check | Tool (proposed) | Fails the build when |
|---|---|---|
| SAST | bandit | Any medium or high finding |
| Dependency scanning | pip-audit | A known vulnerability in a dependency |
| Secret scanning | gitleaks | Any secret pattern in the repository or the pushed commits |
| Tests | pytest (`tests/security`, `tests/process`, `tests/scenarios`) | Any failure |
| Sandbox tests | pytest `tests/sandbox` on `ubuntu-latest` (Docker is installed) | Any failure |
| Agent image | pip-audit on the pinned requirements of `agentforge-agent` | A known vulnerability |

**No secrets in the repository:** keys and the inference server token only via environment variables; `.env` in `.gitignore`; `.env.example` with empty values; CI runs without any API keys.

## 7. Residual risks

- Content of the snapshot is sent to the chosen model provider (T-I3); the self-hosted inference server reduces this. A secret that is not on the deny-list and not excluded by the user is visible to agents.
- The injection scanner is heuristic and can be bypassed; safety relies on capabilities, not on detection.
- An attacker with the user's local privileges can read the HMAC key and re-sign a transcript; local OS compromise is out of scope.
- A container escape through a kernel or Docker bug is possible (T-E7). With Docker in non-rootless mode on Linux the daemon runs as root (T-E8); rootless mode is recommended.
- A malicious package can influence the work of the agent that installed it (T-T7); its effect reaches the user only as a reviewed change, but a reviewer can miss it.
- The project Dockerfile is built with full network by the user's own command (T-T10).
- The package proxy allows whole hosts (PyPI); a package can upload data only to those hosts, which do not accept arbitrary uploads without an account, but this is not proven.
- Tests may be written by the same agent that wrote the code and can be weak; review and tests together are the quality gate, not proof of correctness.

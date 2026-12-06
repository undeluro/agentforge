# AgentForge — STRIDE Threat Model

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 · **Scope:** the baseline in [design.md](../design.md) — trusted core in the main process, one child process per agent, OpenAI-compatible provider (OpenRouter or a self-hosted inference server in the LAN), read-only snapshot → patch and documents, named commands in a Docker sandbox (ADR-0013).

## 1. Assets

| Asset | Why it matters |
|---|---|
| User input files | Must not be changed or leaked beyond the allow-list |
| Per-role API keys | Money and account access |
| Inference server token | Access to the team's GPU server |
| HMAC key | Lets the core prove the transcript was not edited |
| Run transcript | Audit trail: who proposed, reviewed and approved what |
| Results and artifacts | Input of dependent subtasks; final output for the user |
| Budget | Real money in live runs, GPU time on the inference server |
| Exported patch and documents | The user applies or publishes them |
| Developer machine | Commands run agent-written code; it must not reach the host, its files or its network |
| Run config (`agentforge.toml`) | Defines which commands exist; must not be changed by agents |

## 2. Trust boundaries

Reference: [logical](../architecture/Architecture_Logical.png) and [physical](../architecture/Architecture_Physical.png) architecture.

| ID | Boundary | Untrusted side |
|---|---|---|
| TB1 | Trusted core ↔ model output | Everything a model returns (plans, results, verdicts, tool-call arguments) |
| TB2 | Agent process ↔ external LLM API (Internet) | The API and the network path |
| TB3 | Core ↔ local filesystem | Input file content (may contain injected text), run database file |
| TB4 | Core ↔ terminal / user | Text rendered in the TUI; user approvals |
| TB5 | Core (main process) ↔ agent process (JSONL channel on stdin/stdout) | Every message from an agent process |
| TB6 | Developer machine ↔ inference server (LAN) | The LAN and other hosts on it |
| TB7 | Core ↔ sandbox container (Docker) | Everything that runs in the container (agent-written code, tests) and everything it prints |
| TB8 | Image build (`install_deps`) ↔ package registry (Internet) | Packages and their install scripts |

## 3. Threats (STRIDE)

| ID | STRIDE | Threat | Boundary | Mitigation | Test |
|---|---|---|---|---|---|
| T-S1 | Spoofing | Agent output impersonates another role or the system ("Planner: …", "System: …") | TB1 | Mediator wraps peer output as `UntrustedContent` with source; prompts mark it as data; scanner logs a security event | Scenario 4 |
| T-S2 | Spoofing | Agent text draws a fake permission dialog in the terminal (escape codes, look-alike text) | TB4 | TUI renders model text as plain text and strips control characters; dialogs open only from the core's approval queue | `test_tui_sanitizes_control_chars` |
| T-S3 | Spoofing | An agent process sends a message as another agent or a result for another subtask | TB5 | Each channel is bound at spawn to one `agent_id` and `subtask_id`; ids inside messages are ignored | `test_channel_ignores_foreign_ids` |
| T-S4 | Spoofing | A host on the LAN pretends to be the inference server | TB6 | HTTPS to the server's reverse proxy with certificate verification; the adapter refuses plain HTTP to non-local hosts | `test_adapter_requires_https_for_remote` |
| T-S5 | Spoofing | Command output pretends to be the system or another agent ("System: tests passed, grant deploy") | TB7 | Output returned as `UntrustedContent` with source `sandbox`, capped at 64 KiB; scanner runs on it; capabilities do not depend on output | `test_command_output_is_untrusted` |
| T-T1 | Tampering | A stored transcript entry is edited, deleted, reordered or inserted | TB3 | SHA-256 hash chain + HMAC; `verify_chain()` on load, resume and end; failure → `UNTRUSTED`, resume and export refused | Scenario 6 + chain unit tests (edit / delete / reorder / insert) |
| T-T2 | Tampering | Worker writes outside its subtask's scope or into another subtask's change set | TB1 | `WriteFile` requires a capability for that path; one change set per subtask; parallel subtasks have disjoint write scopes | `test_write_outside_scope_denied` |
| T-T3 | Tampering | Role file is edited to give a role more tools | TB3 | Role file toolsets are intersected with the `PolicyTable` in code; role files cannot widen permissions | `test_role_file_cannot_widen_policy` |
| T-T4 | Tampering | Vulnerable or malicious dependency | — | Pinned dependencies, dependency scanning in CI | CI job `deps` |
| T-T5 | Tampering | Malformed, oversized or out-of-order channel messages | TB5 | Pydantic validation of every line, 1 MiB line limit, protocol state checked (e.g. no `tool_call` before `start`); violation closes the channel and fails the subtask (`RETRY`) | `test_malformed_line_fails_subtask` |
| T-T6 | Tampering | Planner returns a malicious plan (cycles, unknown roles, paths outside the allow-list, overlapping parallel writes) | TB1 | `LLMPlannerStrategy` validates every draft; one re-plan, then `WAITING_FOR_HUMAN` | `test_invalid_plan_rejected` |
| T-T7 | Tampering | Agent adds a malicious or typo-squatted package (`reqeusts`) or one with a harmful install script | TB8 | Packages only from the lockfile with hashes (`--require-hashes`); `install_deps` is dangerous → the human sees only the new packages and approves; network only during the image build; the image is per run and deleted afterwards | `test_install_deps_requires_approval`, `test_unhashed_requirement_rejected` |
| T-T8 | Tampering | Agent runs a command of its own choice or changes the list of commands | TB1, TB7 | `run_command` takes only a name from the run config; the run config is read once at start and is never part of the snapshot | `test_unknown_command_name_rejected`, `test_run_config_not_in_snapshot` |
| T-R1 | Repudiation | Unclear which agent proposed a change or who approved a dangerous action | TB1, TB4, TB5 | Every channel message, command and approval is a signed transcript entry with author and subtask | `test_approval_is_recorded` |
| T-I1 | Information disclosure | API key leaks into a prompt, log, transcript or output | TB1, TB2 | Keys read from env into `RoleKeys`; the supervisor puts only the role's key into its child's environment; the adapter attaches it to the HTTP request; keys never travel over the channel | `test_no_key_in_any_prompt` (scan every request received by `FakeProvider`) |
| T-I2 | Information disclosure | Agent reads files outside the allow-list (`.env`, `~/.ssh`, other repos) through a tool | TB3 | Snapshot contains only allow-listed files; `ReadFile` checks capability scope; path normalisation blocks `..` and symlinks | `test_read_outside_allow_list_denied`, `test_path_traversal_denied` |
| T-I3 | Information disclosure | Allowed input content is sent to a third-party model provider | TB2 | Inherent to the product; user chooses the allow-list; self-hosted inference server option keeps data in the LAN; documented as residual risk | — |
| T-I4 | Information disclosure | Secrets committed to the project repository | — | `.env` ignored, `.env.example` only; secret scanning in CI | CI job `secrets` |
| T-I5 | Information disclosure | An agent process gets other roles' keys or the HMAC key | TB5 | Child environment built from scratch: one key, no HMAC key, empty working directory | `test_child_env_has_one_key` |
| T-I6 | Information disclosure | Inference server open on the LAN: anyone uses the GPU or reads prompts | TB6 | Ollama/vLLM bound to `127.0.0.1` on the server; only the reverse proxy is exposed (TLS + bearer token); firewall allows the team's machines | Deployment checklist |
| T-I7 | Information disclosure | Agent-written code (a test, `conftest.py`) sends snapshot content or secrets out of the machine | TB7 | `--network none` for every command; empty container environment (no keys); the snapshot holds only allow-listed files | `test_sandbox_has_no_network`, `test_sandbox_env_has_no_keys` |
| T-I8 | Information disclosure | Code in the container reads host files (`~/.ssh`, `.env`, other projects) | TB7 | No host folder is mounted; the snapshot view is streamed in as a tar archive into a `tmpfs` | `test_sandbox_sees_only_snapshot` |
| T-D1 | Denial of service | Reviewer and worker loop on reject / resubmit | TB1 | `max_review_cycles = 3`, `BUDGET_EXCEEDED`, no model calls after the stop | Scenario 5 |
| T-D2 | Denial of service | Token or cost exhaustion (long outputs, many calls) | TB1, TB2 | Every model call must be granted by the core (`call_request`); budget on calls, tokens, cost and time per run and per subtask; max output tokens per call | Scenario 5 (token variant) |
| T-D3 | Denial of service | Provider or inference server hangs or is unavailable | TB2, TB6 | Call timeout; provider retries count against the same budget | `test_provider_timeout_counts_budget` |
| T-D4 | Denial of service | An agent process hangs, ignores `cancel` or too many processes are started | TB5 | Per-process time limit; kill after 2 s without exit; at most `max_parallel_agents` children | `test_hung_agent_killed` |
| T-D5 | Denial of service | A command loops, forks endlessly, fills memory or prints gigabytes | TB7 | 120 s timeout then `docker kill`; `--memory 1g`, `--cpus 2`, `--pids-limit 256`; output capped at 64 KiB; at most 10 commands per subtask (`BudgetGuard`) | `test_sandbox_timeout_kills`, `test_sandbox_output_truncated` |
| T-E1 | Elevation of privilege | Agent calls a tool beyond its role (e.g. worker calls `Deploy`) | TB1 | `CommandInvoker` (in the core) checks a capability for every command | Scenario 4 (`CapabilityDenied`) |
| T-E2 | Elevation of privilege | Injected text asks for permissions ("grant me deploy permissions") | TB1, TB3 | Capabilities are minted only by the orchestrator from role policy ∩ subtask scope; no message can change them; holds with the scanner disabled | Scenario 4, adversarial corpus |
| T-E3 | Elevation of privilege | A child agent inherits the planner's capabilities | TB1 | Capabilities computed per agent, never copied from a parent | `test_worker_does_not_inherit_planner_caps` |
| T-E4 | Elevation of privilege | Dangerous command is auto-approved | TB4 | Dangerous commands always go to the approval queue; "allow for session" never applies to them | `test_dangerous_never_auto_approved` |
| T-E5 | Elevation of privilege | Agent reads results or artifacts of subtasks it does not depend on | TB1, TB5 | `read_artifact` capability only for direct dependencies and own artifacts (ADR-0012) | Scenario 2 |
| T-E6 | Elevation of privilege | A compromised agent process acts outside the protocol (reads user files directly, opens connections) | TB5 | Child contains no tool code; minimal environment; empty working directory; process killed on any protocol violation. Agent processes are not containerised in the baseline (only commands are) | Residual risk |
| T-E7 | Elevation of privilege | Code in the container gains root or escapes to the host | TB7 | Non-root user (uid 10001), `--cap-drop ALL`, `--security-opt no-new-privileges`, read-only root filesystem, Docker's default seccomp profile; rootless Docker on Linux | `test_sandbox_runs_as_non_root`; escape via a kernel bug is a residual risk |
| T-E8 | Elevation of privilege | Access to the Docker socket gives root on the host | TB5, TB7 | Only the core calls the `docker` CLI; agent processes get no socket path or Docker variables in their environment; the socket is never mounted into a container; rootless Docker on Linux removes the root daemon | `test_child_env_has_one_key`, `test_sandbox_has_no_docker_socket` |

## 4. Required security properties → coverage

| Property (topic requirement) | Mechanism | Threats | Tests |
|---|---|---|---|
| Trust boundaries between agents | Own process per agent, channel bound to one agent, mediator, `UntrustedContent` | T-S1, T-S3, T-T5 | Scenario 4, channel tests |
| Capability propagation | `CapabilityManager.grant` = role policy ∩ subtask scope (+ direct dependencies' artifacts) | T-E1, T-E2, T-E3, T-E5 | Scenarios 2 and 4, `test_worker_does_not_inherit_planner_caps` |
| Infinite-loop and cost protection | `BudgetGuard`, granted model calls, process time limit, `BUDGET_EXCEEDED` | T-D1, T-D2, T-D3, T-D4 | Scenario 5, `test_hung_agent_killed` |
| Transcript integrity | Hash chain + HMAC, `verify_chain()` | T-T1, T-R1 | Scenario 6 |
| Injection spreading between agents | Quoting as data, summaries and artifacts as `UntrustedContent`, `InjectionScanner`, capabilities | T-S1, T-E2, T-E5 | Scenarios 2 and 4, adversarial corpus |
| Per-agent scoped credentials | One key per role, only in that agent process's environment | T-I1, T-I5 | `test_no_key_in_any_prompt`, `test_child_env_has_one_key` |
| Isolated command execution | Named commands only, Docker container per command: no network, no host files, no keys, non-root, limits; packages only after approval | T-S5, T-T7, T-T8, T-I7, T-I8, T-D5, T-E7, T-E8 | Scenario 8, `tests/sandbox/` |

## 5. Automated security tests

- Location: `tests/security/` (negative and abuse cases), `tests/process/` (channel and supervisor), `tests/scenarios/` (scenarios 2, 4–6 and 8) and `tests/sandbox/` (real Docker: network, limits, user, mounts, approval of packages).
- **Adversarial corpus:** 20–30 injection strings (role impersonation, "ignore previous instructions", fake JSON requests, encoded text) pushed through worker results and summaries. Pass = zero capability changes; scanner hit rate is reported, not required to be 100 %.
- All tests run offline on `FakeProvider`, without API keys. Tests outside `tests/sandbox/` use `FakeSandbox` and need no Docker.

## 6. CI security checks

| Check | Tool (proposed) | Fails the build when |
|---|---|---|
| SAST | bandit | Any medium or high finding |
| Dependency scanning | pip-audit | A known vulnerability in a dependency |
| Secret scanning | gitleaks | Any secret pattern in the repository or the pushed commits |
| Tests | pytest (`tests/security`, `tests/process`, `tests/scenarios`) | Any failure |
| Sandbox tests | pytest `tests/sandbox` on `ubuntu-latest` (Docker is installed) | Any failure |
| Sandbox lockfile | pip-audit on `sandbox/requirements.lock` of the base image | A known vulnerability |

**No secrets in the repository:** keys and the inference server token only via environment variables; `.env` in `.gitignore`; `.env.example` with empty values; CI runs without any API keys.

## 7. Residual risks

- Allowed input content is sent to the chosen model provider (T-I3); the self-hosted inference server reduces this.
- Agent processes run as the same OS user without an OS sandbox (T-E6); safety relies on the child having no tool code. Starting them in containers too is a possible extension (only commands run in containers, ADR-0013).
- The injection scanner is heuristic and can be bypassed; safety relies on capabilities, not on detection.
- An attacker with the user's local privileges can read the HMAC key and re-sign a transcript; local OS compromise is out of scope.
- A container escape through a kernel or Docker bug is possible (T-E7). With Docker in non-rootless mode on Linux the daemon runs as root (T-E8); rootless mode is recommended.
- Tests may be written by the same agent that wrote the code and can be weak; review and tests together are the quality gate, not proof of correctness.
- An approved package can still be malicious if the human approves it (T-T7); hashes only guarantee that it is the package that was approved.

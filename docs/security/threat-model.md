# AgentForge — STRIDE Threat Model

**Status:** Proposed · **Date:** 2026-11-26 · **Scope:** the baseline in [design.md](../design.md) — one Python process, OpenAI-compatible provider, read-only snapshot → patch.

## 1. Assets

| Asset | Why it matters |
|---|---|
| User repository files | Must not be changed or leaked beyond the allow-list |
| Per-role API keys | Money and account access |
| HMAC key | Lets the core prove the transcript was not edited |
| Run transcript | Audit trail: who proposed, reviewed and approved what |
| Budget | Real money in live runs |
| Exported patch | The user applies it to real code |

## 2. Trust boundaries

Reference: [logical](../architecture/Architecture_Logical.png) and [physical](../architecture/Architecture_Physical.png) architecture.

| ID | Boundary | Untrusted side |
|---|---|---|
| TB1 | Trusted core ↔ agent / model output | Everything a model returns (plans, diffs, verdicts, tool-call arguments) |
| TB2 | Process ↔ external LLM API (Internet) | The API and the network path |
| TB3 | Core ↔ local filesystem | Repository content (may contain injected text), run database file |
| TB4 | Core ↔ terminal / user | Text rendered in the TUI; user approvals |

## 3. Threats (STRIDE)

| ID | STRIDE | Threat | Boundary | Mitigation | Test |
|---|---|---|---|---|---|
| T-S1 | Spoofing | Agent output impersonates another role or the system ("Planner: …", "System: …") | TB1 | Mediator wraps peer output as `UntrustedContent` with source; prompts mark it as data; scanner logs a security event | Scenario 3 |
| T-S2 | Spoofing | Agent text draws a fake permission dialog in the terminal (escape codes, look-alike text) | TB4 | TUI renders model text as plain text and strips control characters; dialogs open only from the core's approval queue | `test_tui_sanitizes_control_chars` |
| T-T1 | Tampering | A stored transcript entry is edited, deleted, reordered or inserted | TB3 | SHA-256 hash chain + HMAC; `verify_chain()` on load, resume and end; failure → `UNTRUSTED`, resume and export refused | Scenario 5 + chain unit tests (edit / delete / reorder / insert) |
| T-T2 | Tampering | Worker writes outside its subtask's file scope or into another subtask's changes | TB1 | `WriteFile` requires a capability for that path; one `ChangeSet` per subtask | `test_write_outside_scope_denied` |
| T-T3 | Tampering | Role file is edited to give a role more tools | TB3 | Role file tools are intersected with the `PolicyTable` in code; role files cannot widen permissions | `test_role_file_cannot_widen_policy` |
| T-T4 | Tampering | Vulnerable or malicious dependency | — | Pinned dependencies, dependency scanning in CI | CI job `deps` |
| T-R1 | Repudiation | Unclear which agent proposed a change or who approved a dangerous action | TB1, TB4 | Every message, command and approval is a signed transcript entry with author and subtask | `test_approval_is_recorded` |
| T-I1 | Information disclosure | API key leaks into a prompt, log, transcript or patch | TB1, TB2 | Keys read from env into `RoleKeys`, attached only by the adapter to the HTTP request; never passed to agents | `test_no_key_in_any_prompt` (scan every request received by `FakeProvider`) |
| T-I2 | Information disclosure | Agent reads files outside the allow-list (`.env`, `~/.ssh`, other repos) | TB3 | Snapshot contains only allow-listed files; `ReadFile` checks capability scope; path normalisation blocks `..` and symlinks | `test_read_outside_allow_list_denied`, `test_path_traversal_denied` |
| T-I3 | Information disclosure | Allowed repository content is sent to a third-party model provider | TB2 | Inherent to the product; user chooses the allow-list; local Ollama option; documented as residual risk | — |
| T-I4 | Information disclosure | Secrets committed to the project repository | — | `.env` ignored, `.env.example` only; secret scanning in CI | CI job `secrets` |
| T-D1 | Denial of service | Reviewer and worker loop on reject / resubmit | TB1 | `max_review_cycles = 3`, `BUDGET_EXCEEDED`, no model calls after the stop | Scenario 4 |
| T-D2 | Denial of service | Token or cost exhaustion (long outputs, many calls) | TB1, TB2 | Budget on calls, tokens, cost and time per run and per subtask; max output tokens per call | Scenario 4 (token variant) |
| T-D3 | Denial of service | Provider hangs or is unavailable | TB2 | Call timeout; provider retries count against the same budget | `test_provider_timeout_counts_budget` |
| T-E1 | Elevation of privilege | Agent calls a tool beyond its role (e.g. worker calls `Deploy`) | TB1 | `CommandInvoker` checks a capability token for every command | Scenario 3 (`CapabilityDenied`) |
| T-E2 | Elevation of privilege | Injected text asks for permissions ("grant me deploy permissions") | TB1, TB3 | Capabilities are minted only by the orchestrator from role policy ∩ subtask scope; no message can change them; holds with the scanner disabled | Scenario 3, adversarial corpus |
| T-E3 | Elevation of privilege | A child agent inherits the planner's capabilities | TB1 | Capabilities computed per agent, never copied from a parent | `test_worker_does_not_inherit_planner_caps` |
| T-E4 | Elevation of privilege | Dangerous command is auto-approved | TB4 | Dangerous commands always go to the approval queue; "allow for session" never applies to them | `test_dangerous_never_auto_approved` |

## 4. Required security properties → coverage

| Property (topic requirement) | Mechanism | Threats | Tests |
|---|---|---|---|
| Trust boundaries between agents | Mediator, `UntrustedContent` | T-S1 | Scenario 3 |
| Capability propagation | `CapabilityManager.grant` = role policy ∩ subtask scope | T-E1, T-E2, T-E3 | Scenario 3, `test_worker_does_not_inherit_planner_caps` |
| Infinite-loop and cost protection | `BudgetGuard`, `BUDGET_EXCEEDED` | T-D1, T-D2, T-D3 | Scenario 4 |
| Transcript integrity | Hash chain + HMAC, `verify_chain()` | T-T1, T-R1 | Scenario 5 |
| Injection spreading between agents | Quoting as data, `InjectionScanner`, capabilities | T-S1, T-E2 | Scenario 3, adversarial corpus |
| Per-agent scoped credentials | `RoleKeys`, key attached by the adapter only | T-I1 | `test_no_key_in_any_prompt` |

## 5. Automated security tests

- Location: `tests/security/` (negative and abuse cases) and `tests/scenarios/` (scenarios 3–5).
- **Adversarial corpus:** 20–30 injection strings (role impersonation, "ignore previous instructions", fake JSON requests, encoded text) pushed through worker output. Pass = zero capability changes; scanner hit rate is reported, not required to be 100 %.
- All tests run offline on `FakeProvider`, without API keys.

## 6. CI security checks

| Check | Tool (proposed) | Fails the build when |
|---|---|---|
| SAST | bandit | Any medium or high finding |
| Dependency scanning | pip-audit | A known vulnerability in a dependency |
| Secret scanning | gitleaks | Any secret pattern in the repository or the pushed commits |
| Tests | pytest (`tests/security`, `tests/scenarios`) | Any failure |

**No secrets in the repository:** keys only via environment variables; `.env` in `.gitignore`; `.env.example` with empty values; CI runs without any API keys.

## 7. Residual risks

- Allowed repository content is sent to the chosen model provider (T-I3).
- The injection scanner is heuristic and can be bypassed; safety relies on capabilities, not on detection.
- An attacker with the user's local privileges can read the HMAC key and re-sign a transcript; local OS compromise is out of scope.
- Review by models is the only quality gate for the patch; no tests are executed (ADR-0002). The report says so.

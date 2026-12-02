# ADR-0007: Template Method for the agent lifecycle

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-02 · **Pattern:** Template Method · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

All roles do the same steps: prepare scoped context, build a prompt, call the model, run the tool loop through the invoker, parse the result, finish. Budget and security checks must happen in every role. If each role implements the whole loop, one role can forget a check.

## Decision

- `BaseAgent.run()` is the fixed template (not overridden) and runs inside the agent process: `prepare_context → build_prompt → call_model → handle_tool_calls → parse_result → on_finish`.
- The fixed steps talk to the core through the `AgentChannel`: `call_model` first sends `call_request` and waits for `call_granted`; `handle_tool_calls` forwards each call as `tool_call` and waits for `tool_result`; `on_finish` sends `result`. A role cannot skip these steps.
- Roles override only `build_prompt()` and `parse_result()` (and optionally `prepare_context`).

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Each role writes its own loop | Duplicated code, security checks can be skipped |
| Composition: an `AgentLoop` with injected prompt/parse functions (Strategy) | Works too, but roles become bags of functions; the template keeps role classes readable and matches the course pattern list |

## Trade-offs

- ✅ Security and budget hooks are in one place; a new role is two methods.
- ❌ Inheritance couples roles to `BaseAgent`; changing the template affects all roles.

## Verification

Unit test: hooks are called in order; a role cannot call the model without passing the budget check. Scenario 7: `SecurityReviewerAgent` overrides only two methods.

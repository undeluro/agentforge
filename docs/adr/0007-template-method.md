# ADR-0007: Template Method for the agent lifecycle

**Status:** Proposed · **Date:** 2026-11-26, revised 2026-12-06 (runs in the agent container; the model is called by the core) · **Pattern:** Template Method · **Related:** [Class diagram 2.2](../class_diagrams/ClassDiagram_AgentsProviders.png)

## Context / Problem

All roles do the same steps: prepare scoped context, build a prompt, call the model, run the tool calls, parse the result, submit. Budget and security checks must happen in every role. If each role implements the whole loop, one role can forget a check.

## Decision

- `BaseAgent.run()` is the fixed template (not overridden) and runs inside the agent container: `prepare_context → build_prompt → call_model → handle_tool_calls → parse_result → on_finish`. An answer that cannot be parsed goes back to the model with the reason.
- The fixed steps talk to the core through the `AgentChannel`:
  - `call_model` sends `model_request` and waits for `model_response` (or `model_denied`); the container has no key and no route to a model, so there is no other way to call one;
  - `handle_tool_calls` runs local tools (files, shell) in the container and forwards core tools as `tool_call`, waiting for `tool_result`;
  - `on_finish` sends `submit`; on `submit_rejected` the loop continues with the reason as a new message (e.g. revert a file outside the write scope).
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

Unit test: hooks are called in order; a model call over budget ends the loop with `model_denied`; `submit_rejected` leads to another turn. Scenario 7: `SecurityReviewerAgent` inherits from `ReviewerAgent` and changes only the question. Details: [Template Method](../patterns/TemplateMethod.md).

import json

from agentforge.agents.base import BaseAgent, extract_json, section
from agentforge.core.results import AgentInput, PlannerContext
from agentforge.planning.plan import PlanDraft
from agentforge.providers.base import ChatMessage, ChatResponse

EXAMPLE = {
    "goal": "one sentence",
    "subtasks": [
        {
            "id": "s1",
            "title": "short title",
            "description": "what to do, with every detail the worker needs",
            "role": "worker",
            "toolsets": ["files", "shell"],
            "depends_on": [],
            "scope": {"read": ["src/**", "tests/**"], "write": ["src/service.py"]},
            "expected_output": {"kind": "changeset", "description": "what the result is"},
            "acceptance": ["a criterion a reviewer can check"],
        }
    ],
}


class PlannerAgent(BaseAgent):
    kind = "planner"

    def build_prompt(self, inp: AgentInput) -> list[ChatMessage]:
        context = inp.planner
        assert context is not None  # the core always sends it to a planner
        roles = [
            f"- {r.name}: {r.description} Toolsets: {', '.join(r.toolsets)}" for r in context.roles
        ]
        parts = [
            section("Task", inp.task),
            section("Worker roles", *roles),
            section("Files in the folder", context.files),
            self._request(inp, context),
        ]

        if context.errors:
            parts.append(section("Your previous plan was refused", context.errors))

        parts.append(section("Format of your answer, JSON only", json.dumps(EXAMPLE, indent=1)))
        return [ChatMessage(role="user", content="\n\n".join(parts))]

    def parse_result(self, r: ChatResponse) -> PlanDraft:
        return PlanDraft.model_validate(extract_json(r.content))

    def _request(self, inp: AgentInput, context: PlannerContext) -> str:
        amendment = context.amendment

        if amendment is None:
            return section("Request", f"Plan the task in at most {context.max_subtasks} subtasks.")

        assert inp.finding is not None
        return section(
            "Request: one fix subtask",
            f"Subtask {amendment.blocked} found a defect in the finished subtask "
            f"{amendment.blocked_by}. Answer with exactly one new subtask that repairs it. "
            f"It has the role worker and depends_on {json.dumps([amendment.blocked_by])}. "
            "First the scope that it must stay inside, then the defect:",
            amendment.scope,
            inp.finding,
        )

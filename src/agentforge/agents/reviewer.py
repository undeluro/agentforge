from typing import ClassVar

from agentforge.agents.base import BaseAgent, dependencies, extract_json, section
from agentforge.core.results import AgentInput, Verdict
from agentforge.providers.base import ChatMessage, ChatResponse

FORMAT = """Answer with this JSON only:
{"approve": true or false, "feedback": "what is wrong and how to correct it, or why it is good"}"""


class ReviewerAgent(BaseAgent):
    kind = "reviewer"
    question: ClassVar[str] = (
        "Does the candidate meet every acceptance criterion? Judge only this subtask, "
        "not its integration with others."
    )

    def build_prompt(self, inp: AgentInput) -> list[ChatMessage]:
        subtask, summary = inp.subtask, inp.candidate_summary
        assert subtask is not None  # the core always sends both to a reviewer
        assert summary is not None
        refs = [f"- {a.id}: {a.kind}, {a.size} bytes" for a in inp.candidate]
        parts = [
            section("Whole task, for context", inp.task),
            section(f"Subtask {subtask.id}", subtask.text),
            section("Summary of the candidate, written by its author", summary),
            section("Artifacts of the candidate, read them with read_artifact", *refs),
            *dependencies(inp),
        ]

        if inp.flagged_paths:
            warning = "These files can run code or change how tests run. Look at them closely:"
            parts.append(section("Flagged files", warning, inp.flagged_paths))

        parts.append(section("Question", self.question, FORMAT))
        return [ChatMessage(role="user", content="\n\n".join(parts))]

    def parse_result(self, r: ChatResponse) -> Verdict:
        return Verdict.model_validate(extract_json(r.content), strict=True)

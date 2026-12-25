from agentforge.agents.base import BaseAgent, dependencies, extract_json, section
from agentforge.core.results import MAX_SUMMARY, AgentInput, Result
from agentforge.providers.base import ChatMessage, ChatResponse

FORMAT = """When you are finished, answer with this JSON only:
{"outcome": "done", "summary": "what you did and what others need to know, at most 2000 characters"}
If the result of a dependency is wrong and you cannot finish because of it:
{"outcome": "blocked", "summary": "...", "blocked_by": "<dependency id>", "finding": "..."}"""


class WorkerAgent(BaseAgent):
    kind = "worker"

    def prepare_context(self, inp: AgentInput) -> None:
        assert inp.subtask is not None  # the core always sends it to a worker
        self._subtask_id = inp.subtask.id

    def build_prompt(self, inp: AgentInput) -> list[ChatMessage]:
        subtask = inp.subtask
        assert subtask is not None
        parts = [
            section("Whole task, for context", inp.task),
            section(f"Your subtask {subtask.id}", subtask.text),
            section(
                "Rules of this subtask",
                f"Expected result: at least one {subtask.expected_kind} artifact.",
                "Change only the files that the subtask names.",
            ),
            *dependencies(inp),
        ]

        if inp.feedback:
            parts.append(section("Reviewers rejected your last result", *inp.feedback))

        if inp.finding:
            parts.append(section("You reported this defect before; a fix was made", inp.finding))

        parts.append(section("Answer", FORMAT))
        return [ChatMessage(role="user", content="\n\n".join(parts))]

    def parse_result(self, r: ChatResponse) -> Result:
        data = extract_json(r.content)
        summary = str(data.get("summary", ""))[:MAX_SUMMARY]
        fields = {k: data.get(k) for k in ("outcome", "blocked_by", "finding")}
        return Result.model_validate({"subtask_id": self._subtask_id, "summary": summary, **fields})

from agentforge.agents.local_tools import cut
from agentforge.agents.registry import AgentRegistry
from agentforge.core.blackboard import Blackboard, SubtaskEntry
from agentforge.core.results import (
    AgentInput,
    AmendmentRequest,
    DependencyInput,
    PlannerContext,
    RoleInfo,
    SubtaskInput,
    UntrustedContent,
)
from agentforge.planning.plan import SubtaskSpec
from agentforge.security.capabilities import effective_toolsets
from agentforge.workspace.workspace import Workspace

MAX_FILE_LIST = 16 * 1024


class ContextBuilder:
    """Builds every agent input. Text that a model wrote is wrapped here, without exception."""

    def __init__(
        self, task: str, board: Blackboard, workspace: Workspace, registry: AgentRegistry
    ) -> None:
        self._task = task
        self._board = board
        self._workspace = workspace
        self._registry = registry

    def for_planner(
        self,
        max_subtasks: int,
        errors: list[str] | None = None,
        amendment: AmendmentRequest | None = None,
    ) -> AgentInput:
        files = cut("\n".join(self._workspace.paths()), MAX_FILE_LIST)
        context = PlannerContext(
            roles=[
                RoleInfo(name=r.name, description=r.description, toolsets=list(r.toolsets))
                for r in self._registry.worker_roles()
            ],
            files=UntrustedContent.wrap(files, "folder"),
            max_subtasks=max_subtasks,
            errors=UntrustedContent.wrap("\n".join(errors), "planner") if errors else None,
            amendment=amendment,
        )
        return AgentInput(task=self._task, planner=context)

    def for_amendment(self, blocked: SubtaskEntry, target: SubtaskSpec) -> AgentInput:
        scope = UntrustedContent.wrap(target.scope.model_dump_json(), "planner")
        request = AmendmentRequest(blocked=blocked.id, blocked_by=target.id, scope=scope)
        wrapped = UntrustedContent.wrap(blocked.finding or "", "subtask", blocked.id)
        return self.for_planner(1, amendment=request).model_copy(update={"finding": wrapped})

    def for_worker(self, s: SubtaskEntry) -> AgentInput:
        finding = UntrustedContent.wrap(s.finding, "subtask", s.id) if s.finding else None
        return AgentInput(
            task=self._task,
            subtask=self._subtask(s),
            inputs=self._dependencies(s),
            feedback=[UntrustedContent.wrap(f, "reviewer", s.id) for f in s.feedback],
            finding=finding,
        )

    def for_reviewer(self, s: SubtaskEntry) -> AgentInput:
        assert s.result is not None  # there is no review without a result
        flagged = "\n".join(self._workspace.candidate(s.id).flagged())
        return AgentInput(
            task=self._task,
            subtask=self._subtask(s),
            inputs=self._dependencies(s),
            candidate_summary=UntrustedContent.wrap(s.result.summary, "worker", s.id),
            candidate=s.result.artifacts,
            flagged_paths=UntrustedContent.wrap(flagged, "worker", s.id) if flagged else None,
        )

    def _subtask(self, s: SubtaskEntry) -> SubtaskInput:
        lines = [
            f"Goal of the plan: {self._board.goal}",
            f"Title: {s.title}",
            f"Description: {s.description}",
            f"Expected output: {s.expected_output.description}",
            f"Files that may change: {', '.join(s.scope.write) or 'none'}",
            "Acceptance criteria:",
            *(f"- {a}" for a in s.acceptance),
        ]
        return SubtaskInput(
            id=s.id,
            toolsets=effective_toolsets(self._registry.config(s.role), s),
            expected_kind=s.expected_output.kind,
            text=UntrustedContent.wrap("\n".join(lines), "planner"),
        )

    def _dependencies(self, s: SubtaskEntry) -> list[DependencyInput]:
        return [
            DependencyInput(
                from_subtask=r.subtask_id,
                summary=UntrustedContent.wrap(r.summary, "subtask", r.subtask_id),
                artifacts=r.artifacts,
            )
            for r in self._board.results_of(s.depends_on)
        ]

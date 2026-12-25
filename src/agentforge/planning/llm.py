from collections.abc import Callable, Sequence
from typing import Protocol

from agentforge.core.blackboard import SubtaskEntry
from agentforge.core.context import ContextBuilder
from agentforge.core.results import AgentInput
from agentforge.planning.plan import Plan, PlanDraft, SubtaskSpec
from agentforge.planning.strategy import DecompositionStrategy, PlanFailed
from agentforge.planning.validation import PlanError, PlanRules, check_fix, check_plan, read_draft
from agentforge.process.supervisor import AgentFailed


class PlannerRunner(Protocol):
    async def run_planner(self, inp: AgentInput) -> PlanDraft: ...


class LLMPlannerStrategy(DecompositionStrategy):
    """Trusted code around the untrusted PlannerAgent: asks, validates, asks once more."""

    def __init__(
        self,
        runner: PlannerRunner,
        context: ContextBuilder,
        rules: Callable[[], PlanRules],
        max_replans: int = 1,
    ) -> None:
        self._runner = runner
        self._context = context
        self._rules = rules
        self._max_replans = max_replans

    async def decompose(self, task: str) -> Plan:
        errors: Sequence[object] = []

        for _ in range(1 + self._max_replans):
            inp = self._context.for_planner(self._rules().max_subtasks, list(map(str, errors)))

            try:
                draft = await self._runner.run_planner(inp)
            except AgentFailed as error:
                errors = [error]
                continue

            plan, errors = self._check(draft)

            if plan is not None:
                return plan

        raise PlanFailed(errors)

    async def amend(self, plan: Plan, blocked: SubtaskEntry) -> SubtaskSpec:
        assert blocked.result is not None and blocked.result.blocked_by is not None
        blocked_by = blocked.result.blocked_by
        target = next(s for s in plan.subtasks if s.id == blocked_by)
        inp = self._context.for_amendment(blocked, target)

        try:
            draft = await self._runner.run_planner(inp)
        except AgentFailed as error:
            raise PlanFailed([error]) from error

        read, errors = read_draft(draft)

        if read is None or len(read.subtasks) != 1:
            raise PlanFailed(errors or ["an amendment is exactly one subtask"])

        fix = read.subtasks[0]
        rules = self._rules()
        # The orchestrator checks again when it applies the fix; the plan may change until then.
        extra = max(len(plan.subtasks) - rules.max_subtasks, 0)

        if errors := check_fix(plan, fix, [blocked.id], blocked_by, rules, extra):
            raise PlanFailed(errors)

        return fix

    def _check(self, draft: PlanDraft) -> tuple[Plan | None, list[PlanError]]:
        plan, errors = read_draft(draft)

        if plan is not None:
            errors = check_plan(plan, self._rules())

        return (None, errors) if errors else (plan, [])

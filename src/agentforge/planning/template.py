from collections.abc import Callable

from agentforge.core.blackboard import SubtaskEntry
from agentforge.planning.plan import Plan, SubtaskSpec
from agentforge.planning.strategy import DecompositionStrategy, PlanFailed
from agentforge.planning.validation import PlanRules, check_plan


class FixedTemplateStrategy(DecompositionStrategy):
    """Always the same plan, without a model."""

    def __init__(self, template: Plan, rules: Callable[[], PlanRules]) -> None:
        self._template = template
        self._rules = rules

    async def decompose(self, task: str) -> Plan:
        if errors := check_plan(self._template, self._rules()):
            raise PlanFailed(errors)

        return self._template

    async def amend(self, plan: Plan, blocked: SubtaskEntry) -> SubtaskSpec:
        raise PlanFailed(["a fixed template has no amendments"])

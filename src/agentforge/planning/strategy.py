from abc import ABC, abstractmethod
from collections.abc import Sequence

from agentforge.core.blackboard import SubtaskEntry
from agentforge.planning.plan import Plan, SubtaskSpec


class PlanFailed(Exception):
    """There is no valid plan. A human decides what happens next."""

    def __init__(self, errors: Sequence[object]) -> None:
        super().__init__("; ".join(map(str, errors)))


class DecompositionStrategy(ABC):
    """How a task becomes subtasks. Chosen once per run."""

    @abstractmethod
    async def decompose(self, task: str) -> Plan: ...

    @abstractmethod
    async def amend(self, plan: Plan, blocked: SubtaskEntry) -> SubtaskSpec:
        """One fix subtask for a defect that `blocked` found in a finished dependency."""

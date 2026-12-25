"""Short ways to build plan data in tests."""

from typing import Any

from agentforge.core.results import ArtifactKind, Scope
from agentforge.planning.plan import OutputSpec, Plan, SubtaskSpec


def spec(id: str, *deps: str, **changes: Any) -> SubtaskSpec:
    base = SubtaskSpec(
        id=id,
        title=f"title of {id}",
        role="worker",
        toolsets=("files", "artifacts"),
        depends_on=deps,
        scope=Scope(),
        expected_output=OutputSpec(kind=ArtifactKind.DOCUMENT, description="a document"),
        acceptance=("it is good",),
    )
    return base.model_copy(update=changes)


def plan(*specs: SubtaskSpec) -> Plan:
    return Plan(goal="the goal", subtasks=list(specs))

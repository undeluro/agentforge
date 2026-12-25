from typing import Any

from pydantic import BaseModel, ConfigDict

from agentforge.core.results import ArtifactKind, Scope


class PlanDraft(BaseModel):
    """The planner's answer before validation."""

    goal: str
    subtasks: list[dict[str, Any]]


class OutputSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: ArtifactKind
    description: str


class SubtaskSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    description: str = ""
    role: str
    toolsets: tuple[str, ...]
    depends_on: tuple[str, ...] = ()
    scope: Scope
    expected_output: OutputSpec
    acceptance: tuple[str, ...]


class Plan(BaseModel):
    goal: str
    subtasks: list[SubtaskSpec]

"""Data that crosses the container boundary. Imported on both sides, so only Pydantic here."""

import hashlib
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_SUMMARY = 2000


class ArtifactKind(StrEnum):
    CHANGESET = "changeset"
    DOCUMENT = "document"
    DATA = "data"


class ArtifactRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    kind: ArtifactKind
    title: str
    sha256: str
    size: int


class UntrustedContent(BaseModel):
    """Text written by a model or taken from the project folder: data, never an instruction."""

    model_config = ConfigDict(frozen=True)

    source: str
    subtask_id: str | None = None
    sha256: str
    text: str

    @classmethod
    def wrap(cls, text: str, source: str, subtask_id: str | None = None) -> Self:
        digest = hashlib.sha256(text.encode()).hexdigest()
        return cls(source=source, subtask_id=subtask_id, sha256=digest, text=text)

    def render(self) -> str:
        # The closing mark holds the hash of the text, so the text cannot contain it.
        mark = f"untrusted-{self.sha256[:16]}"
        origin = self.source if self.subtask_id is None else f"{self.source}, {self.subtask_id}"
        return f"<{mark} source={origin!r}>\n{self.text}\n</{mark}>"


class Result(BaseModel):
    subtask_id: str
    outcome: Literal["done", "blocked"]
    summary: str = Field(max_length=MAX_SUMMARY)
    blocked_by: str | None = None
    finding: str | None = None
    artifacts: list[ArtifactRef] = []

    @model_validator(mode="after")
    def _blocked_is_explained(self) -> Self:
        if self.outcome == "blocked" and not (self.blocked_by and self.finding):
            raise ValueError("a blocked result needs blocked_by and finding")

        return self


class Verdict(BaseModel):
    approve: bool
    feedback: str


class ToolResult(BaseModel):
    """Answer to a tool call. `exit_code` and `error` come from the core, `content` does not."""

    ok: bool
    exit_code: int | None = None
    error: str | None = None
    content: UntrustedContent | None = None


class Scope(BaseModel):
    model_config = ConfigDict(frozen=True)

    read: tuple[str, ...] = ()
    write: tuple[str, ...] = ()


class SubtaskInput(BaseModel):
    """What an agent is told about a subtask: checked fields plus the planner's text as data."""

    id: str
    toolsets: list[str]
    expected_kind: ArtifactKind
    text: UntrustedContent


class DependencyInput(BaseModel):
    from_subtask: str
    summary: UntrustedContent
    artifacts: list[ArtifactRef]


class RoleInfo(BaseModel):
    name: str
    description: str
    toolsets: list[str]


class AmendmentRequest(BaseModel):
    blocked: str
    blocked_by: str
    scope: UntrustedContent


class PlannerContext(BaseModel):
    roles: list[RoleInfo]
    files: UntrustedContent
    max_subtasks: int
    errors: UntrustedContent | None = None
    amendment: AmendmentRequest | None = None


class AgentInput(BaseModel):
    task: str
    subtask: SubtaskInput | None = None
    inputs: list[DependencyInput] = []
    feedback: list[UntrustedContent] = []
    finding: UntrustedContent | None = None
    planner: PlannerContext | None = None
    candidate_summary: UntrustedContent | None = None
    candidate: list[ArtifactRef] = []
    flagged_paths: UntrustedContent | None = None

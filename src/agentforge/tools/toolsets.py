from collections.abc import Iterable
from dataclasses import dataclass

from agentforge.core.results import ToolResult
from agentforge.providers.base import ToolSpec
from agentforge.tools.command import Command
from agentforge.tools.commands import Deploy, ReadArtifact, RunCheck, WriteArtifact


@dataclass(frozen=True)
class Toolset:
    """A named group of core tools. `files` and `shell` run in the container, not here."""

    name: str
    commands: tuple[type[Command[ToolResult]], ...]


CORE_TOOLSETS: dict[str, Toolset] = {
    t.name: t
    for t in (
        Toolset("artifacts", (ReadArtifact, WriteArtifact)),
        Toolset("checks", (RunCheck,)),
        Toolset("deploy", (Deploy,)),
    )
}


def core_tool_specs(toolsets: Iterable[str], *, can_write: bool) -> list[ToolSpec]:
    commands = [c for t in toolsets if t in CORE_TOOLSETS for c in CORE_TOOLSETS[t].commands]
    return [
        ToolSpec(name=c.name, description=c.description, parameters=c.model_json_schema())
        for c in commands
        if can_write or c is not WriteArtifact
    ]

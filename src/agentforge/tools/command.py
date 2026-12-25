from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Protocol

from pydantic import BaseModel, ConfigDict

from agentforge.core.config import Limits
from agentforge.core.results import ToolResult
from agentforge.security.capabilities import Action, CapabilitySet
from agentforge.security.keys import RoleKeys

if TYPE_CHECKING:
    from agentforge.agents.registry import RoleConfig
    from agentforge.providers.base import LLMProvider
    from agentforge.workspace.workspace import Workspace


class Containers(Protocol):
    """The part of the AgentSupervisor that commands need."""

    async def run_check(self, view: bytes, command: str) -> ToolResult: ...

    async def pause(self, agent: str) -> None: ...

    async def unpause(self, agent: str) -> None: ...


@dataclass(frozen=True)
class Session:
    """Who is on the other end of a channel. Made by the core, never read from a message."""

    agent_id: str
    role: RoleConfig
    subtask_id: str | None
    caps: CapabilitySet


@dataclass(frozen=True)
class CommandContext:
    session: Session
    workspace: Workspace
    containers: Containers
    providers: dict[str, LLMProvider]
    keys: RoleKeys
    limits: Limits


class Command[R](BaseModel):
    """An action that crosses from a container into the core. Fields are its arguments."""

    model_config = ConfigDict(extra="forbid")

    name: ClassVar[str]
    description: ClassVar[str]
    dangerous: ClassVar[bool] = False

    @abstractmethod
    def required_action(self) -> Action: ...

    @abstractmethod
    def target(self) -> str: ...

    @abstractmethod
    async def execute(self, ctx: CommandContext) -> R: ...

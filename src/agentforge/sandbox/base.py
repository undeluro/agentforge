from abc import ABC, abstractmethod
from dataclasses import dataclass

from agentforge.process.channel import AgentChannel


@dataclass(frozen=True)
class CheckOutput:
    """`exit_code` is None if the command was stopped at its time limit."""

    exit_code: int | None
    output: bytes


class SandboxError(Exception):
    pass


class Sandbox(ABC):
    """Where agents and checks run. Only the AgentSupervisor uses it."""

    @abstractmethod
    async def open(self) -> None:
        """Checks that containers can be started and removes what a crashed run left."""

    @abstractmethod
    async def create(self, name: str, *, network: bool, command: str | None = None) -> str:
        """Creates a container for the agent runtime, or for one command."""

    @abstractmethod
    async def copy_in(self, c: str, view: bytes) -> None: ...

    @abstractmethod
    async def attach(self, c: str) -> AgentChannel:
        """Starts the agent runtime and connects to it."""

    @abstractmethod
    async def run(self, c: str, seconds: float, max_output: int) -> CheckOutput:
        """Starts a container that was created with a command and waits for its end."""

    @abstractmethod
    async def copy_out(self, c: str) -> bytes: ...

    @abstractmethod
    async def work_size(self, c: str) -> int: ...

    @abstractmethod
    async def pause(self, c: str) -> None: ...

    @abstractmethod
    async def unpause(self, c: str) -> None: ...

    @abstractmethod
    async def remove(self, c: str) -> None:
        """Kills the container if it runs and removes it with everything that belongs to it."""

    @abstractmethod
    async def close(self) -> None: ...

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Self

from agentforge.process.protocol import MAX_LINE, ProtocolMessage
from agentforge.security.errors import ProtocolViolation


class ChannelClosed(Exception):
    pass


class AgentChannel(ABC):
    @abstractmethod
    async def send(self, m: ProtocolMessage) -> None: ...

    @abstractmethod
    async def receive(self) -> ProtocolMessage: ...

    @abstractmethod
    async def close(self) -> None: ...


class ContainerChannel(AgentChannel):
    """JSON lines over a pair of streams, e.g. the stdin and stdout of `docker start -ai`."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        write: Callable[[bytes], None],
        close: Callable[[], None],
    ) -> None:
        self._reader = reader
        self._write = write
        self._close = close

    async def send(self, m: ProtocolMessage) -> None:
        try:
            self._write(m.to_line())
        except OSError as error:
            raise ChannelClosed("the other side is gone") from error

    async def receive(self) -> ProtocolMessage:
        try:
            line = await self._reader.readline()
        except ValueError as error:
            raise ProtocolViolation(f"line over {MAX_LINE} bytes") from error

        if not line:
            raise ChannelClosed("the other side is gone")

        return ProtocolMessage.parse(line)

    async def close(self) -> None:
        self._close()


class InProcessChannel(AgentChannel):
    """Two queues instead of a container. Messages still pass through their JSON form."""

    def __init__(
        self, inbox: asyncio.Queue[bytes | None], outbox: asyncio.Queue[bytes | None]
    ) -> None:
        self._inbox = inbox
        self._outbox = outbox

    @classmethod
    def pair(cls) -> tuple[Self, Self]:
        to_agent: asyncio.Queue[bytes | None] = asyncio.Queue()
        to_core: asyncio.Queue[bytes | None] = asyncio.Queue()
        return cls(to_core, to_agent), cls(to_agent, to_core)

    async def send(self, m: ProtocolMessage) -> None:
        self._outbox.put_nowait(m.to_line())

    async def receive(self) -> ProtocolMessage:
        line = await self._inbox.get()

        if line is None:
            self._inbox.put_nowait(None)
            raise ChannelClosed("the other side is gone")

        return ProtocolMessage.parse(line)

    async def close(self) -> None:
        self._outbox.put_nowait(None)

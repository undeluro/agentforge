import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from agentforge.core.subtask_state import HumanDecision


@dataclass(frozen=True)
class PendingItem:
    agent_id: str
    subtask_id: str | None
    command: str
    target: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])


class ApprovalQueue:
    """Dangerous commands wait here for a human. One decision covers one call."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[PendingItem, asyncio.Future[HumanDecision]]] = {}
        self._listeners: list[Callable[[], None]] = []

    def listen(self, callback: Callable[[], None]) -> None:
        self._listeners.append(callback)

    def pending(self) -> list[PendingItem]:
        return [item for item, _ in self._items.values()]

    def enqueue(self, item: PendingItem) -> str:
        self._items[item.id] = (item, asyncio.get_running_loop().create_future())
        self._changed()
        return item.id

    async def decision(self, id: str) -> HumanDecision:
        try:
            return await self._items[id][1]
        finally:
            del self._items[id]
            self._changed()

    def resolve(self, id: str, d: HumanDecision) -> None:
        if d not in (HumanDecision.ALLOW, HumanDecision.DENY):
            raise ValueError(f"{d} is not an answer to an approval")

        answer = self._items[id][1]

        if not answer.done():
            answer.set_result(d)

    def _changed(self) -> None:
        for callback in self._listeners:
            callback()

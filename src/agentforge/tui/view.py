from collections.abc import Callable

from agentforge.core.events import Event, Observer


class TuiView(Observer):
    """Hands events to the screen. If the screen breaks, the run goes on."""

    critical = False

    def __init__(self) -> None:
        self._show: Callable[[Event], None] | None = None

    def connect(self, show: Callable[[Event], None]) -> None:
        self._show = show

    def on_event(self, e: Event) -> None:
        if self._show is not None:
            self._show(e)

from agentforge.core.events import Event, EventBus, EventType, Observer


class Spy(Observer):
    def __init__(self, name: str, seen: list[str], *, critical: bool = True, fails: bool = False):
        self.name, self.seen, self.critical, self.fails = name, seen, critical, fails

    def on_event(self, e: Event) -> None:
        if self.fails:
            raise RuntimeError("broken")

        self.seen.append(f"{self.name}:{e.type}")


def test_observers_are_called_in_the_order_of_subscription() -> None:
    seen: list[str] = []
    bus = EventBus()

    for name in ("recorder", "budget", "orchestrator"):
        bus.subscribe(Spy(name, seen))

    bus.publish(Event(EventType.PROGRESS, "run"))

    assert seen == ["recorder:progress", "budget:progress", "orchestrator:progress"]


def test_failing_observer_that_is_not_critical_is_skipped() -> None:
    seen: list[str] = []
    bus = EventBus()
    bus.subscribe(Spy("tui", seen, critical=False, fails=True))
    bus.subscribe(Spy("last", seen))

    bus.publish(Event(EventType.PROGRESS, "run"))

    assert seen == ["last:progress"]


def test_failing_critical_observer_is_dropped_and_stops_the_run() -> None:
    seen: list[str] = []
    bus = EventBus()
    bus.subscribe(Spy("first", seen))
    bus.subscribe(Spy("budget", seen, fails=True))
    bus.subscribe(Spy("last", seen))

    bus.publish(Event(EventType.SUBTASK_DONE, "run", "s1"))

    assert seen == ["first:subtask_done", "first:run_stop", "last:run_stop"]

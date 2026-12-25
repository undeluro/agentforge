import asyncio
from pathlib import Path

from textual.widgets import Button

from agentforge.core.run import RunStatus
from agentforge.tools.approvals import PendingItem
from tests.builders import plan
from tests.scenarios.harness import Script, call, drafted
from tests.scenarios.plans import code
from tests.tui.test_tui import SIZE, Bench, until


async def test_one_approval_covers_one_call(tmp_path: Path) -> None:
    hang = call("shell", command="sleep 60")
    script = Script(planner=[drafted(plan(code("s1", "a.txt")))], worker__s1=[hang])
    bench = Bench(tmp_path, script)

    async with bench.app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await bench.begin(pilot)
        await until(pilot, lambda: bool(script.seen["worker/s1"]))
        assert bench.harness is not None
        approvals = bench.harness.parts.approvals
        answers = []

        for target, button in (("prod", "allow"), ("prod", "deny")):
            id = approvals.enqueue(PendingItem("worker-s1", "s1", "deploy", target))
            waiting = asyncio.create_task(approvals.decision(id))
            assert await bench.dialog(pilot) == {"allow", "deny"}
            focused = bench.app.focused
            assert isinstance(focused, Button) and focused.id == "deny"
            await bench.press(pilot, button)
            answers.append(await waiting)

        assert answers == ["allow", "deny"]
        await pilot.press("ctrl+q")

    assert bench.status is RunStatus.CANCELLED

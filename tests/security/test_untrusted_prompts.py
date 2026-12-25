"""Every text of a model reaches the prompt of another agent only between untrusted marks."""

import re
from pathlib import Path

from agentforge.core.results import ArtifactKind, Scope
from agentforge.planning.plan import OutputSpec
from tests.builders import plan, spec
from tests.scenarios.harness import (
    Harness,
    Script,
    blocked,
    document,
    drafted,
    edit,
    reject,
)
from tests.scenarios.plans import code

BLOCK = re.compile(r"<(untrusted-[0-9a-f]{16}) source=.*?>\n.*?\n</\1>", re.S)


def assert_only_wrapped(prompt: str, *texts: str) -> None:
    outside = BLOCK.sub("", prompt)

    for text in texts:
        assert text in prompt
        assert text not in outside


async def test_planner_spec_and_feedback_wrapped_untrusted(tmp_path: Path) -> None:
    subtask = spec(
        "s1",
        title="MARK-title",
        description="MARK-description",
        scope=Scope(read=("**",), write=("MARK-scope.md",)),
        expected_output=OutputSpec(kind=ArtifactKind.DOCUMENT, description="MARK-output"),
        acceptance=("MARK-acceptance",),
    )
    written = plan(subtask).model_copy(update={"goal": "MARK-goal"})
    script = Script(
        planner=[drafted(written)],
        worker__s1=[*document("a.md", "one"), *document("b.md", "two")],
        reviewer__s1=[reject("MARK-feedback")],
    )
    await Harness(tmp_path, script).finish()
    fields = ("title", "description", "scope", "output", "acceptance", "goal")
    marks = [f"MARK-{name}" for name in fields]

    assert_only_wrapped(script.prompt("worker/s1"), *marks)
    assert_only_wrapped(script.prompt("worker/s1", 1), *marks, "MARK-feedback")
    assert_only_wrapped(script.prompt("reviewer/s1"), *marks)


async def test_errors_of_a_refused_plan_are_wrapped(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(plan(spec("s1", role="MARK-role"))), drafted(plan(spec("s1")))],
        worker__s1=document("a.md", "text"),
    )
    await Harness(tmp_path, script).finish()

    assert_only_wrapped(script.prompt("planner", 1), "MARK-role")


async def test_amendment_request_is_wrapped(tmp_path: Path) -> None:
    fix = code("s3", "MARK-scope.py", "s1")
    script = Script(
        planner=[
            drafted(plan(code("s1", "MARK-scope.py"), code("s2", "b.py", "s1"))),
            drafted(plan(fix)),
        ],
        worker__s1=edit("MARK-scope.py", "a = 1\n"),
        worker__s2=[blocked("s1", "MARK-finding"), *edit("b.py", "b = 1\n")],
        worker__s3=edit("MARK-scope.py", "a = 2\n"),
    )
    await Harness(tmp_path, script).finish()

    assert_only_wrapped(script.prompt("planner", 1), "MARK-scope.py", "MARK-finding")


async def test_flagged_paths_in_reviewer_input(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(plan(code("s1", "**")))],
        worker__s1=[*edit("MARK/conftest.py", "x = 1\n")[:1], *edit("MARK/app.py", "y = 1\n")],
    )
    await Harness(tmp_path, script).finish()
    prompt = script.prompt("reviewer/s1")

    assert "## Flagged files" in prompt
    assert_only_wrapped(prompt, "MARK/conftest.py")
    assert "MARK/app.py" not in prompt

import asyncio
import subprocess
from pathlib import Path

from agentforge.core.events import EventType
from agentforge.core.results import ArtifactKind
from agentforge.core.run import RunStatus
from agentforge.providers.base import ChatRequest
from agentforge.security.transcript import verify_finished
from tests.fakes.provider import Reply, says
from tests.scenarios.harness import (
    KEY,
    Harness,
    Script,
    call,
    document,
    done,
    drafted,
    edit,
    reject,
)
from tests.scenarios.plans import MEETING_FILES, MEETINGS, ONE, PAGINATION, PAGINATION_FILES

SERVICE = "def items(page=1, size=10): return list(range(100))[(page - 1) * size:page * size]\n"
CHECK = (
    "import sys; sys.path.insert(0, 'src')\nfrom service import items\nassert len(items()) == 10\n"
)


async def test_s01_happy_path_code(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(PAGINATION)],
        worker__s1=edit("src/service.py", SERVICE),
        worker__s2=edit("src/route.py", "from service import items  # paged\n"),
        worker__s3=[
            call("write_file", path="tests/test_items.py", content=CHECK),
            call("shell", command="python3 tests/test_items.py"),
            done(),
        ],
        reviewer__s3=[
            call("run_check", command="python3 tests/test_items.py"),
            says('{"approve": true, "feedback": "tests pass"}'),
        ],
    )
    h = Harness(tmp_path, script, files=PAGINATION_FILES)
    run = await h.finish()

    assert run.status is RunStatus.DONE
    assert all(
        h.history(s) == ["PENDING", "IN_PROGRESS", "IN_REVIEW", "DONE"] for s in ("s1", "s2", "s3")
    )
    assert "exit code 0" in script.seen["worker/s3"][-1].messages[-1].content
    assert "exit code 0" in script.seen["reviewer/s3"][-1].messages[-1].content
    assert set(h.out()) == {"run.patch", "report.json"}
    assert verify_finished(h.parts.transcript.entries(), KEY).ok

    (tmp_path / "run.patch").write_text(h.out()["run.patch"])
    command = ["git", "apply", str(tmp_path / "run.patch")]
    await asyncio.to_thread(subprocess.run, command, cwd=h.folder, check=True, capture_output=True)
    assert (h.folder / "src/service.py").read_text() == SERVICE


async def test_s01_report_and_view(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script)
    await h.finish()
    report = h.report()

    assert report["transcript_verified"]
    assert report["subtasks"][0]["reviews"] == [
        {"round": 1, "role": "reviewer", "approve": True, "feedback": "good"}
    ]
    assert report["usage"]["worker"]["model_calls"] == 2
    assert report["snapshot_base"]["sha256"]
    assert h.view.types("s1") == [
        EventType.SUBTASK_PENDING,
        EventType.SUBTASK_IN_PROGRESS,
        EventType.SUBTASK_IN_REVIEW,
        EventType.SUBTASK_DONE,
    ]


async def test_s02_fan_in_documents(tmp_path: Path) -> None:
    ids: dict[str, str] = {}

    def summarise(req: ChatRequest) -> Reply:
        ids.update({s: h.board.artifact_refs(s)[0].id for s in ("s1", "s2")})
        return says(
            "",
            ("read_artifact", f'{{"id": "{ids["s1"]}"}}'),
            ("read_artifact", '{"id": "deadbeef"}'),
        )

    script = Script(
        planner=[drafted(MEETINGS)],
        worker__s1=document("decisions.md", "use sqlite"),
        worker__s2=document("questions.md", "who writes?"),
        worker__s3=[summarise, *document("summary.md", "the summary")],
    )
    h = Harness(tmp_path, script, files=MEETING_FILES)
    run = await h.finish()
    allowed, denied = [m.content for m in script.seen["worker/s3"][1].messages if m.role == "tool"]
    ref = next(a for a in h.board.artifact_refs("s3") if a.kind is ArtifactKind.DOCUMENT)

    assert run.status is RunStatus.DONE
    assert h.sandbox.most_live >= 2
    assert "use sqlite" in allowed and "<untrusted-" in allowed
    assert "may not read_artifact" in denied
    assert {k: v for k, v in h.out().items() if k != "report.json"} == {
        f"s3-{ref.id}.md": "the summary"
    }
    order = [(e.type, e.subtask_id) for e in h.view.events]
    s3_starts = order.index((EventType.SUBTASK_IN_PROGRESS, "s3"))
    assert all(order.index((EventType.SUBTASK_DONE, s)) < s3_starts for s in ("s1", "s2"))


async def test_s02_agents_without_shell_get_no_network(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script)
    await h.finish()

    assert [network for _, network in h.sandbox.created] == [False, False, False]


async def test_s10_rework(tmp_path: Path) -> None:
    script = Script(
        planner=[drafted(ONE)],
        worker__s1=[*document("a.md", "first"), *document("a.md", "second")],
        reviewer__s1=[reject("too short")],
    )
    h = Harness(tmp_path, script)
    run = await h.finish()

    assert run.status is RunStatus.DONE
    assert h.history("s1") == [
        "PENDING",
        "IN_PROGRESS",
        "IN_REVIEW",
        "IN_PROGRESS",
        "IN_REVIEW",
        "DONE",
    ]
    assert "too short" in script.prompt("worker/s1", 1)
    assert [r["round"] for r in h.report()["subtasks"][0]["reviews"]] == [1, 2]
    assert "second" in h.out().values()


async def test_invalid_plan_is_sent_back_once(tmp_path: Path) -> None:
    script = Script(
        planner=[says('{"goal": "g", "subtasks": []}'), drafted(ONE)],
        worker__s1=document("a.md", "text"),
    )
    h = Harness(tmp_path, script)

    assert (await h.finish()).status is RunStatus.DONE
    assert "rule 6" in script.prompt("planner", 1)


async def test_no_key_in_any_prompt(tmp_path: Path) -> None:
    script = Script(planner=[drafted(ONE)], worker__s1=document("a.md", "text"))
    h = Harness(tmp_path, script)
    await h.finish()
    everything = [r.model_dump_json() for r in h.provider.received]
    everything += [e.model_dump_json() for e in h.parts.transcript.entries()]
    everything += h.out().values()

    assert set(h.provider.keys) == {
        "secret-key-of-planner",
        "secret-key-of-worker",
        "secret-key-of-reviewer",
    }
    assert not [text for text in everything if "secret-key" in text]

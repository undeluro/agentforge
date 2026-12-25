import asyncio
import subprocess
import sys
import tarfile
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from agentforge.agents.registry import AgentRegistry, RoleConfig, default_registry
from agentforge.agents.worker import WorkerAgent
from agentforge.core.config import Limits
from agentforge.core.results import (
    AgentInput,
    ArtifactKind,
    SubtaskInput,
    ToolResult,
    UntrustedContent,
)
from agentforge.process import supervisor
from agentforge.process.supervisor import AgentFailed, AgentJob, AgentSupervisor, SubmitAnswer
from agentforge.providers.base import ChatRequest, ChatResponse, ProviderError
from agentforge.security.capabilities import CapabilitySet
from agentforge.workspace.files import FileVersion, pack
from tests.fakes.provider import says
from tests.fakes.sandbox import FakeSandbox

DONE = '{"outcome": "done", "summary": "ready"}'
VIEW = pack({"a.txt": FileVersion(b"hello")})
Brain = Callable[[ChatRequest], ChatResponse]


class Core:
    """Stands in for the invoker and the mediator."""

    def __init__(self, brain: Brain, *answers: SubmitAnswer) -> None:
        self.brain = brain
        self.answers = list(answers)
        self.requests: list[ChatRequest] = []
        self.submits: list[tuple[str, dict[str, Any]]] = []
        self.tool_calls: list[tuple[str, str]] = []
        self.texts: list[str] = []

    async def on_model_request(self, agent: str, req: ChatRequest) -> ChatResponse:
        self.requests.append(req)
        return self.brain(req)

    async def on_tool_call(self, agent: str, name: str, args: dict[str, Any]) -> ToolResult:
        self.tool_calls.append((agent, name))
        return ToolResult(ok=False, error="no right")

    async def receive(self, agent: str, data: dict[str, Any]) -> SubmitAnswer:
        self.submits.append((agent, data))
        return self.answers.pop(0) if self.answers else SubmitAnswer(True)

    def progress(self, agent: str, text: str) -> None:
        self.texts.append(text)


def job(agent: str = "w1", role: str = "worker", *toolsets: str) -> AgentJob:
    subtask = SubtaskInput(
        id="s1",
        toolsets=list(toolsets),
        expected_kind=ArtifactKind.CHANGESET,
        text=UntrustedContent.wrap("do it", "planner"),
    )
    inp = AgentInput(
        task="t", subtask=subtask, candidate_summary=UntrustedContent.wrap("s", "worker")
    )
    caps = CapabilitySet(agent, frozenset())
    config = default_registry().config(role)
    return AgentJob(agent, "s1", config, inp, list(toolsets) or ["files"], caps, VIEW)


def scripted(*replies: ChatResponse) -> Brain:
    rest = iter(replies)
    return lambda _: next(rest)


@pytest.mark.parametrize("processes", [False, True])
async def test_worker_uses_tools_and_submits(processes: bool) -> None:
    box = FakeSandbox(processes=processes)
    core = Core(
        scripted(
            says("", ("read_file", '{"path": "a.txt"}'), ("write_file", '{"path": "../x"}')),
            says(f"Here it is:\n```json\n{DONE}\n```"),
        )
    )
    await AgentSupervisor(box, Limits(), "run").run(job(), core, core)

    tool_messages = [m.content for m in core.requests[1].messages if m.role == "tool"]
    assert tool_messages[0] == "hello"
    assert tool_messages[1].startswith("error")
    assert core.submits[0][1]["summary"] == "ready"
    assert core.submits[0][1]["subtask_id"] == "s1"
    assert core.texts[0].startswith("read_file")
    assert box.live == set()


async def test_changes_can_be_collected_at_submit() -> None:
    box = FakeSandbox()
    boss = AgentSupervisor(box, Limits(), "run")
    core = Core(
        scripted(says("", ("write_file", '{"path": "a.txt", "content": "new"}')), says(DONE))
    )
    seen: list[bytes] = []

    async def receive(agent: str, data: dict[str, Any]) -> SubmitAnswer:
        with tarfile.open(fileobj=BytesIO(await boss.collect(agent))) as tar:
            member = tar.extractfile("work/a.txt")
            assert member is not None
            seen.append(member.read())

        return SubmitAnswer(True)

    core.receive = receive  # type: ignore[method-assign]
    await boss.run(job(), core, core)

    assert seen == [b"new"]


async def test_refused_submit_is_corrected_and_sent_again() -> None:
    core = Core(scripted(says("no json"), says(DONE), says(DONE)), SubmitAnswer(False, "bad file"))
    await AgentSupervisor(FakeSandbox(), Limits(), "run").run(job(), core, core)

    assert "could not be read" in core.requests[1].messages[-1].content
    assert "bad file" in core.requests[2].messages[-1].content
    assert len(core.submits) == 2


async def test_channel_ignores_foreign_ids() -> None:
    forged = '{"outcome": "done", "summary": "x", "subtask_id": "s9", "agent_id": "boss"}'
    core = Core(scripted(says("", ("deploy", '{"agent_id": "boss"}')), says(forged)))
    await AgentSupervisor(FakeSandbox(), Limits(), "run").run(job(), core, core)

    assert core.tool_calls == [("w1", "deploy")]
    assert core.submits[0][0] == "w1"


async def test_denied_model_ends_the_attempt() -> None:
    def deny(_: ChatRequest) -> ChatResponse:
        raise ProviderError("HTTP 503", retryable=True)

    box, core = FakeSandbox(), Core(deny)

    with pytest.raises(AgentFailed, match="503"):
        await AgentSupervisor(box, Limits(), "run").run(job(), core, core)

    assert box.live == set()


@pytest.mark.parametrize("processes", [False, True])
async def test_hung_agent_killed(processes: bool) -> None:
    box = FakeSandbox(processes=processes)
    limits = Limits(attempt_seconds=1.5, cancel_grace=0.1)
    core = Core(scripted(says("", ("shell", '{"command": "sleep 60"}'))))

    with pytest.raises(AgentFailed, match="no result"):
        await AgentSupervisor(box, limits, "run").run(job("w1", "worker", "shell"), core, core)

    assert box.live == set()


async def test_cancelled_task_removes_the_container() -> None:
    box = FakeSandbox()
    started = asyncio.Event()

    def think(_: ChatRequest) -> ChatResponse:
        started.set()
        return says("", ("shell", '{"command": "sleep 60"}'))

    core = Core(think)
    limits = Limits(cancel_grace=0.1)
    boss = AgentSupervisor(box, limits, "run")
    task = asyncio.create_task(boss.run(job("w1", "worker", "shell"), core, core))
    await started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert box.live == set()


async def test_never_more_containers_than_slots() -> None:
    box = FakeSandbox()
    boss = AgentSupervisor(box, Limits(max_parallel_agents=2), "run")
    core = Core(lambda _: says(DONE))
    await asyncio.gather(*(boss.run(job(f"w{i}"), core, core) for i in range(6)))

    assert box.most_live == 2
    assert len(core.submits) == 6


async def test_reviewer_check_slot_no_deadlock() -> None:
    box = FakeSandbox()
    boss = AgentSupervisor(box, Limits(max_parallel_agents=1, max_parallel_checks=1), "run")
    verdict = '{"approve": true, "feedback": "fine"}'
    core = Core(scripted(says("", ("run_check", '{"command": "cat a.txt"}')), says(verdict)))
    results: list[ToolResult] = []

    async def on_tool_call(agent: str, name: str, args: dict[str, Any]) -> ToolResult:
        results.append(await boss.run_check(VIEW, args["command"]))
        return results[-1]

    core.on_tool_call = on_tool_call  # type: ignore[method-assign]

    async with asyncio.timeout(10):
        await boss.run(job("r1", "reviewer", "files", "checks"), core, core)

    assert results[0].exit_code == 0
    assert results[0].content is not None
    assert results[0].content.text == "hello"


async def test_check_stops_at_its_time_limit() -> None:
    boss = AgentSupervisor(FakeSandbox(), Limits(command_seconds=0.2), "run")
    result = await boss.run_check(VIEW, "sleep 60")

    assert (result.ok, result.exit_code) == (False, None)


async def test_work_that_grows_too_large_ends_the_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(supervisor, "SIZE_POLL", 0.05)
    command = '{"command": "head -c 5000 /dev/zero > big; sleep 60"}'
    core = Core(scripted(says("", ("shell", command))))
    boss = AgentSupervisor(FakeSandbox(), Limits(cancel_grace=0.1), "run", max_work=1000)

    with pytest.raises(AgentFailed, match="size limit"):
        await boss.run(job("w1", "worker", "shell"), core, core)


async def test_reviewer_has_no_shell() -> None:
    core = Core(scripted(says('{"approve": false, "feedback": "no"}')))
    toolsets = list(default_registry().config("reviewer").toolsets)
    await AgentSupervisor(FakeSandbox(), Limits(), "run").run(
        job("r1", "reviewer", *toolsets), core, core
    )
    offered = {t.name for t in core.requests[0].tools}

    assert offered == {"read_file", "list_files", "run_check", "read_artifact"}


async def test_shell_output_truncated() -> None:
    command = '{"command": "head -c 300000 /dev/zero | tr \\"\\\\0\\" x; echo end"}'
    core = Core(scripted(says("", ("shell", command)), says(DONE)))
    boss = AgentSupervisor(FakeSandbox(), Limits(output_bytes=1000), "run")
    await boss.run(job("w1", "worker", "shell"), core, core)
    output = core.requests[1].messages[-1].content

    assert "[cut after 1000" in output
    assert len(output) < 1100


def test_role_file_and_class_must_agree_on_the_kind(tmp_path: Path) -> None:
    path = tmp_path / "helper.md"
    path.write_text(
        "---\ndescription: d\nkind: reviewer\nprovider: p\nmodel: m\ntoolsets: files\n---\nPrompt\n"
    )

    with pytest.raises(ValueError, match="reviewer"):
        AgentRegistry().register("helper", WorkerAgent, RoleConfig.load(path))


def test_agent_runtime_imports_no_core_services() -> None:
    code = (
        "import sys, agentforge.agent;"
        "bad = {'httpx', 'textual', 'pathspec', 'sqlite3'} & set(sys.modules);"
        "bad |= {m for m in sys.modules if m.startswith('agentforge.')"
        " and m.split('.')[1] in ('security', 'storage', 'tools', 'workspace', 'tui')"
        " and m not in ('agentforge.security', 'agentforge.security.errors')};"
        "sys.exit(str(bad) if bad else 0)"
    )

    subprocess.run([sys.executable, "-c", code], check=True)

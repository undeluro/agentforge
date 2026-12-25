"""Runs a whole task offline: the real core, a scripted model, a temporary folder as container."""

import asyncio
import json
import re
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from agentforge.agents.base import BaseAgent
from agentforge.agents.registry import BY_KIND, AgentRegistry, default_registry
from agentforge.agents.security_reviewer import SecurityReviewerAgent
from agentforge.core.assembly import RunParts, build_run
from agentforge.core.config import Limits, RunConfig
from agentforge.core.events import Event, EventType, Observer
from agentforge.core.orchestrator import RunRequest
from agentforge.core.run import Run, RunStatus
from agentforge.core.subtask_state import HumanDecision
from agentforge.planning.plan import Plan
from agentforge.providers.base import ChatRequest, ChatResponse
from agentforge.sandbox.base import Sandbox
from agentforge.security.keys import RoleKeys
from agentforge.security.scanner import InjectionScanner
from agentforge.storage.base import RunStorage
from agentforge.storage.memory import InMemoryRunStorage
from tests.fakes.provider import FakeProvider, Reply, says
from tests.fakes.sandbox import FakeSandbox

KEY = b"k" * 32
Turn = Reply | Callable[[ChatRequest], Reply]

APPROVE = says('{"approve": true, "feedback": "good"}')


def reject(why: str) -> ChatResponse:
    return says(json.dumps({"approve": False, "feedback": why}))


def done(summary: str = "ready") -> ChatResponse:
    return says(json.dumps({"outcome": "done", "summary": summary}))


def blocked(by: str, finding: str) -> ChatResponse:
    data = {"outcome": "blocked", "summary": "stuck", "blocked_by": by, "finding": finding}
    return says(json.dumps(data))


def call(name: str, **args: str) -> ChatResponse:
    return says("", (name, json.dumps(args)))


def document(title: str, content: str) -> list[Turn]:
    return [call("write_artifact", kind="document", title=title, content=content), done()]


def edit(path: str, content: str, summary: str = "ready") -> list[Turn]:
    return [call("write_file", path=path, content=content), done(summary)]


def drafted(plan: Plan) -> ChatResponse:
    return says(plan.model_dump_json())


class Script:
    """Replies per role and subtask, used one after another. Reviewers approve by default."""

    def __init__(self, **turns: list[Turn]) -> None:
        self._turns = {k.replace("__", "/"): list(v) for k, v in turns.items()}
        self.seen: dict[str, list[ChatRequest]] = defaultdict(list)

    def __call__(self, req: ChatRequest) -> Reply:
        who = req.model
        found = re.search(r"^## (?:Your subtask|Subtask) (\S+)$", _prompt(req), re.M)
        key = f"{who}/{found[1]}" if found else who
        self.seen[key].append(req)
        turns = self._turns.get(key, [])

        if turns:
            turn = turns.pop(0)
            return turn(req) if callable(turn) else turn

        if "reviewer" in who:
            return APPROVE

        raise AssertionError(f"no reply left for {key}")

    def prompt(self, key: str, attempt: int = 0) -> str:
        """First message of an attempt."""
        starts = [r for r in self.seen[key] if len(r.messages) == 2]
        return _prompt(starts[attempt])


def _prompt(req: ChatRequest) -> str:
    return next(m.content for m in req.messages if m.role == "user")


class View(Observer):
    critical = False

    def __init__(self) -> None:
        self.events: list[Event] = []
        self._waiting: list[tuple[Callable[[Event], bool], asyncio.Event]] = []

    def on_event(self, e: Event) -> None:
        self.events.append(e)

        for matches, seen in self._waiting:
            if matches(e):
                seen.set()

    async def wait_for(self, matches: Callable[[Event], bool], seconds: float) -> None:
        seen = asyncio.Event()

        if any(matches(e) for e in self.events):
            return

        self._waiting.append((matches, seen))

        async with asyncio.timeout(seconds):
            await seen.wait()

    def types(self, subtask: str) -> list[EventType]:
        return [
            e.type for e in self.events if e.subtask_id == subtask and e.type != EventType.PROGRESS
        ]


class Harness:
    def __init__(
        self,
        tmp_path: Path,
        script: Callable[[ChatRequest], Reply],
        *,
        files: dict[str, str] | None = None,
        limits: Limits | None = None,
        config: RunConfig | None = None,
        registry: AgentRegistry | None = None,
        scanner: InjectionScanner | None = None,
        storage: RunStorage | None = None,
        view: Observer | None = None,
        sandbox: Sandbox | None = None,
        patience: float = 30,
    ) -> None:
        self.patience = patience
        self.folder = tmp_path / "project"
        self.folder.mkdir()

        for name, text in (files or {"README.md": "hello\n"}).items():
            (self.folder / name).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / name).write_text(text)

        self.view = View()
        self.sandbox = FakeSandbox()
        self.provider = FakeProvider(script)
        self.storage = storage or InMemoryRunStorage()
        self.registry = registry or test_registry()
        self.run = Run(folder=self.folder, task="the task")
        self.data_dir = tmp_path / "data"
        request = RunRequest(
            self.folder,
            "the task",
            limits or Limits(cancel_grace=0.1),
            config or RunConfig(),
        )
        keys = {r: SecretStr(f"secret-key-of-{r}") for r in self.registry.roles()}
        self.parts: RunParts = build_run(
            request,
            run=self.run,
            sandbox=sandbox or self.sandbox,
            providers={"openrouter": self.provider},
            keys=RoleKeys(keys),
            storage=self.storage,
            hmac_key=KEY,
            data_dir=self.data_dir,
            view=view or self.view,
            registry=self.registry,
            scanner=scanner,
        )
        self.board = self.parts.orchestrator.board

    async def finish(self) -> Run:
        async with asyncio.timeout(self.patience):
            run = await self.parts.orchestrator.start_run()

        assert self.sandbox.live == set()
        return run

    async def until_waiting(self) -> asyncio.Task[Run]:
        """Starts the run and returns when it waits for a human."""
        task = asyncio.create_task(self.finish())
        await self.next_wait()
        return task

    async def next_wait(self) -> None:
        def waits(e: Event) -> bool:
            return e.payload.get("status") is RunStatus.WAITING_FOR_HUMAN

        await self.view.wait_for(waits, self.patience)
        self.view.events = [e for e in self.view.events if not waits(e)]

    def decide(self, subtask: str | None, d: HumanDecision) -> None:
        self.parts.orchestrator.resolve(subtask, d)

    def state(self, subtask: str) -> str:
        return self.board.get(subtask).state.name

    def history(self, subtask: str) -> list[str]:
        return self.board.get(subtask).history

    def out(self) -> dict[str, str]:
        folder = self.data_dir / "runs" / self.run.id / "out"
        return {p.name: p.read_text() for p in folder.iterdir()} if folder.exists() else {}

    def report(self) -> dict[str, Any]:
        report: dict[str, Any] = json.loads(self.out()["report.json"])
        return report

    def log(self, kind: str) -> list[dict[str, Any]]:
        return [e.payload for e in self.parts.transcript.entries() if e.payload.get("kind") == kind]


def test_registry() -> AgentRegistry:
    """The real roles, with the role name as model name, so that a script can tell them apart."""
    registry = AgentRegistry()
    real = default_registry()

    for role in real.roles():
        config = real.config(role)
        registry.register(
            role, type_of(role), config.model_copy(update={"model": role, "provider": "openrouter"})
        )

    return registry


def type_of(role: str) -> type[BaseAgent]:
    return SecurityReviewerAgent if role == "security_reviewer" else BY_KIND[role]


test_registry.__test__ = False  # type: ignore[attr-defined]

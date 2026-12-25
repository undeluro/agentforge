import pytest

from agentforge.agents.registry import RoleConfig
from agentforge.core.blackboard import Blackboard, SubtaskEntry
from agentforge.core.events import EventBus
from agentforge.core.results import Scope
from agentforge.security.capabilities import Action, CapabilityManager, effective_toolsets
from agentforge.security.errors import CapabilityDenied
from tests.builders import plan, spec


def role(kind: str, *toolsets: str) -> RoleConfig:
    return RoleConfig.model_validate(
        {
            "name": kind,
            "description": "",
            "kind": kind,
            "provider": "local",
            "model": "m",
            "system_prompt": "",
            "toolsets": toolsets,
        }
    )


def subtask(*toolsets: str) -> SubtaskEntry:
    board = Blackboard(EventBus(), "run")
    scope = Scope(read=("src/**",), write=("src/a.py",))
    board.add_subtasks(plan(spec("s1", toolsets=toolsets, scope=scope)))
    return board.get("s1")


def test_worker_does_not_inherit_planner_caps() -> None:
    manager = CapabilityManager("run")
    planner = manager.grant(role("planner", "files"), None, "p1")
    worker = manager.grant(role("worker", "files", "artifacts"), subtask("files"), "w1")

    assert planner.allows(Action.READ_VIEW, "secret.txt")
    assert not worker.allows(Action.READ_VIEW, "secret.txt")
    assert {c.agent_id for c in worker.caps} == {"w1"}


def test_artifact_right_covers_only_the_given_artifacts() -> None:
    manager = CapabilityManager("run")
    caps = manager.grant(role("worker", "artifacts"), subtask("artifacts"), "w1", ["art-1"])

    manager.check(caps, Action.READ_ARTIFACT, "art-1")

    with pytest.raises(CapabilityDenied):
        manager.check(caps, Action.READ_ARTIFACT, "art-2")


@pytest.mark.parametrize("kind", ["worker", "planner", "reviewer"])
def test_no_role_may_deploy_even_if_its_file_says_so(kind: str) -> None:
    manager = CapabilityManager("run")
    caps = manager.grant(role(kind, "files", "deploy"), subtask("files", "deploy"), "a1")

    with pytest.raises(CapabilityDenied):
        manager.check(caps, Action.DEPLOY, "production")


def test_role_file_cannot_widen_policy() -> None:
    greedy = role("reviewer", "files", "shell", "checks", "artifacts")

    assert effective_toolsets(greedy, subtask("shell")) == ["files", "checks", "artifacts"]
    caps = CapabilityManager("run").grant(greedy, subtask("files"), "r1", ["art-1"])
    assert Action.WRITE_SCOPE not in caps.actions()
    assert Action.WRITE_ARTIFACT not in caps.actions()

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from agentforge.security.errors import CapabilityDenied

if TYPE_CHECKING:
    from agentforge.agents.registry import RoleConfig
    from agentforge.core.blackboard import SubtaskEntry

ANY = "*"


class Action(StrEnum):
    READ_VIEW = "read_view"
    WRITE_SCOPE = "write_scope"
    CALL_MODEL = "call_model"
    READ_ARTIFACT = "read_artifact"
    WRITE_ARTIFACT = "write_artifact"
    RUN_CHECK = "run_check"
    DEPLOY = "deploy"


DEFAULT_POLICY: Mapping[str, frozenset[Action]] = {
    "planner": frozenset({Action.READ_VIEW, Action.CALL_MODEL}),
    "worker": frozenset(
        {
            Action.READ_VIEW,
            Action.WRITE_SCOPE,
            Action.CALL_MODEL,
            Action.READ_ARTIFACT,
            Action.WRITE_ARTIFACT,
        }
    ),
    "reviewer": frozenset(
        {Action.READ_VIEW, Action.CALL_MODEL, Action.READ_ARTIFACT, Action.RUN_CHECK}
    ),
}

TOOLSETS_OF_KIND: Mapping[str, frozenset[str]] = {
    "planner": frozenset({"files"}),
    "worker": frozenset({"files", "shell", "artifacts"}),
    "reviewer": frozenset({"files", "checks", "artifacts"}),
}

ACTIONS_OF_TOOLSET: Mapping[str, frozenset[Action]] = {
    "files": frozenset({Action.WRITE_SCOPE}),
    "shell": frozenset({Action.WRITE_SCOPE}),
    "artifacts": frozenset({Action.READ_ARTIFACT, Action.WRITE_ARTIFACT}),
    "checks": frozenset({Action.RUN_CHECK}),
    "deploy": frozenset({Action.DEPLOY}),
}

ALWAYS = frozenset({Action.READ_VIEW, Action.CALL_MODEL})


class PolicyTable:
    """What a kind of role may do at most. Role files and plans can only narrow it."""

    def __init__(self, allowed: Mapping[str, frozenset[Action]] = DEFAULT_POLICY) -> None:
        self._allowed = dict(allowed)

    def for_role(self, kind: str) -> frozenset[Action]:
        return self._allowed.get(kind, frozenset())


@dataclass(frozen=True)
class Capability:
    action: Action
    scope: tuple[str, ...]
    run_id: str
    agent_id: str


@dataclass(frozen=True)
class CapabilitySet:
    agent_id: str
    caps: frozenset[Capability]

    def allows(self, a: Action, target: str) -> bool:
        return any(c.action is a and (ANY in c.scope or target in c.scope) for c in self.caps)

    def actions(self) -> frozenset[Action]:
        return frozenset(c.action for c in self.caps)


class CapabilityManager:
    def __init__(self, run_id: str, policy: PolicyTable | None = None) -> None:
        self._run_id = run_id
        self._policy = policy or PolicyTable()

    def grant(
        self,
        role: RoleConfig,
        s: SubtaskEntry | None,
        agent: str,
        artifacts: Iterable[str] = (),
    ) -> CapabilitySet:
        """role policy ∩ toolsets ∩ subtask scope. Nothing is taken from another agent."""
        toolsets = effective_toolsets(role, s)
        wanted = ALWAYS.union(*(ACTIONS_OF_TOOLSET.get(t, frozenset()) for t in toolsets))
        allowed = self._policy.for_role(role.kind) & wanted

        scopes: dict[Action, tuple[str, ...]] = {
            Action.READ_VIEW: s.scope.read if s and role.kind == "worker" else (ANY,),
            Action.WRITE_SCOPE: s.scope.write if s else (),
            Action.CALL_MODEL: (role.model,),
            Action.READ_ARTIFACT: tuple(artifacts),
            Action.WRITE_ARTIFACT: (ANY,),
            Action.RUN_CHECK: (ANY,),
            Action.DEPLOY: (ANY,),
        }
        caps = frozenset(
            Capability(action, scopes[action], self._run_id, agent) for action in allowed
        )
        return CapabilitySet(agent, caps)

    def check(self, t: CapabilitySet, a: Action, target: str) -> None:
        if not t.allows(a, target):
            raise CapabilityDenied(f"{t.agent_id} may not {a} on {target!r}")


def effective_toolsets(role: RoleConfig, s: SubtaskEntry | None) -> list[str]:
    """Toolsets an agent really gets: role file, plan and kind of role must all agree."""
    planned = s.toolsets if s and role.kind == "worker" else role.toolsets
    allowed = TOOLSETS_OF_KIND.get(role.kind, frozenset())
    return [t for t in planned if t in role.toolsets and t in allowed]

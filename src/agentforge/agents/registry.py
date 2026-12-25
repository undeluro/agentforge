from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from agentforge.agents.base import BaseAgent
from agentforge.agents.local_tools import LocalTools
from agentforge.agents.planner import PlannerAgent
from agentforge.agents.reviewer import ReviewerAgent
from agentforge.agents.security_reviewer import SecurityReviewerAgent
from agentforge.agents.worker import WorkerAgent
from agentforge.process.channel import AgentChannel
from agentforge.process.protocol import Start


class RoleConfig(BaseModel):
    """A role file: front matter with settings, body with the system prompt."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str
    kind: Literal["worker", "reviewer", "planner"]
    provider: str
    model: str
    system_prompt: str
    toolsets: tuple[str, ...] = ()
    budget_share: float = Field(default=1.0, gt=0, le=1)
    price_in: float = Field(default=0.0, ge=0)
    price_out: float = Field(default=0.0, ge=0)

    @classmethod
    def load(cls, path: Path) -> Self:
        _, front, body = path.read_text(encoding="utf-8").split("---\n", 2)
        fields: dict[str, object] = {}

        for line in front.splitlines():
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()

        fields["toolsets"] = [t.strip() for t in str(fields.get("toolsets", "")).split(",") if t]
        return cls.model_validate({"name": path.stem, "system_prompt": body.strip(), **fields})


class AgentRegistry:
    """Maps a role name to its class and settings. The core and the agent runtime both use it."""

    def __init__(self) -> None:
        self._factories: dict[str, type[BaseAgent]] = {}
        self._configs: dict[str, RoleConfig] = {}

    def register(self, role: str, factory: type[BaseAgent], config: RoleConfig) -> None:
        """The kind decides the rights, so it comes from the class, not from the role file."""
        if factory.kind != config.kind:
            raise ValueError(f"role {role!r}: the file says {config.kind}, not {factory.kind}")

        self._factories[role] = factory
        self._configs[role] = config

    def config(self, role: str) -> RoleConfig:
        return self._configs[role]

    def roles(self) -> list[str]:
        return list(self._configs)

    def worker_roles(self) -> list[RoleConfig]:
        return [c for c in self._configs.values() if c.kind == "worker"]

    def reviewer_roles(self) -> list[str]:
        return [c.name for c in self._configs.values() if c.kind == "reviewer"]

    def create(self, start: Start, channel: AgentChannel, tools: LocalTools) -> BaseAgent:
        # A role that is only a file is not in the image, so its kind decides the class.
        factory = self._factories.get(start.role) or BY_KIND[start.kind]
        return factory.create(start, channel, tools)


BY_KIND: dict[str, type[BaseAgent]] = {
    c.kind: c for c in (PlannerAgent, WorkerAgent, ReviewerAgent)
}
ROLE_FILES = Path(__file__).parent / "roles"


def default_registry() -> AgentRegistry:
    registry = AgentRegistry()

    for factory in (PlannerAgent, WorkerAgent, ReviewerAgent):
        registry.register(factory.kind, factory, RoleConfig.load(ROLE_FILES / f"{factory.kind}.md"))

    registry.register(
        SecurityReviewerAgent.role,
        SecurityReviewerAgent,
        RoleConfig.load(ROLE_FILES / f"{SecurityReviewerAgent.role}.md"),
    )
    return registry

import tomllib
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

CONFIG_FILE = "agentforge.toml"


class Limits(BaseModel):
    """Starter limits of the design. Only the snapshot limits can be set in agentforge.toml."""

    model_config = ConfigDict(frozen=True)

    max_subtasks: int = 5
    max_amendments: int = 1
    max_parallel_agents: int = 3
    max_parallel_checks: int = 2
    max_review_rounds: int = 3
    max_retries: int = 1
    max_replans: int = 1

    attempt_model_calls: int = 15
    attempt_tokens: int = 40_000
    attempt_seconds: float = 300
    run_model_calls: int = 120
    run_tokens: int = 400_000
    run_seconds: float = 1800
    run_usd: float = 1.0

    max_reply_tokens: int = 4096
    model_timeout: float = 120
    command_seconds: float = 120
    output_bytes: int = 64 * 1024
    cancel_grace: float = 2


class SnapshotConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    exclude: tuple[str, ...] = ()
    max_mib: int = Field(default=200, gt=0)
    max_files: int = Field(default=20_000, gt=0)


class NetworkConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    allow: tuple[str, ...] = ("pypi.org", "files.pythonhosted.org")


class ScopeConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    write_max: tuple[str, ...] = ("**", "!**/.*", "!.github/**", "!.gitlab-ci.yml")


class ReviewConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    roles: tuple[str, ...] = Field(default=("reviewer",), min_length=1)


class RunConfig(BaseModel):
    """agentforge.toml. It comes with the project folder, so it is untrusted until confirmed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot: SnapshotConfig = SnapshotConfig()
    network: NetworkConfig = NetworkConfig()
    scope: ScopeConfig = ScopeConfig()
    review: ReviewConfig = ReviewConfig()

    @classmethod
    def load(cls, folder: Path) -> Self:
        path = folder / CONFIG_FILE

        if not path.is_file() or path.is_symlink():
            return cls()

        return cls.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))

    def unsafe_differences(self) -> list[str]:
        """Every security-relevant value that differs from the safe default."""
        default = RunConfig()
        pairs = {
            "[network] allow": (default.network.allow, self.network.allow),
            "[scope] write_max": (default.scope.write_max, self.scope.write_max),
            "[review] roles": (default.review.roles, self.review.roles),
            "[snapshot] max_mib": (default.snapshot.max_mib, self.snapshot.max_mib),
            "[snapshot] max_files": (default.snapshot.max_files, self.snapshot.max_files),
        }
        return [f"{name}: {old} → {new}" for name, (old, new) in pairs.items() if old != new]

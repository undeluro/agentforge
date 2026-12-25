import os
import secrets
from collections.abc import Mapping
from pathlib import Path

from pydantic import SecretStr


class RoleKeys:
    """One API key per role. Used only by CallModel, never sent to a container."""

    def __init__(self, keys: Mapping[str, SecretStr]) -> None:
        self._keys = dict(keys)

    @classmethod
    def from_env(cls, roles: list[str], env: Mapping[str, str] = os.environ) -> "RoleKeys":
        return cls({r: SecretStr(env.get(f"AGENTFORGE_KEY_{r.upper()}", "")) for r in roles})

    def for_role(self, role: str) -> SecretStr:
        return self._keys.get(role, SecretStr(""))


def load_hmac_key(path: Path) -> bytes:
    """Reads the key that signs transcripts, or creates it readable by the user only."""
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_bytes()

    key = secrets.token_bytes(32)

    with os.fdopen(fd, "wb") as f:
        f.write(key)

    return key

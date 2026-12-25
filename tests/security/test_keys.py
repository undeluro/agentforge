import os
import stat
import sys
from pathlib import Path

import pytest

from agentforge.security.keys import RoleKeys, load_hmac_key
from agentforge.storage.paths import data_dir, run_dir


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_hmac_key_mode_0600(tmp_path: Path) -> None:
    old = os.umask(0)

    try:
        key = load_hmac_key(tmp_path / "data" / "hmac.key")
    finally:
        os.umask(old)

    path = tmp_path / "data" / "hmac.key"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_hmac_key(path) == key
    assert len(key) == 32


def test_run_data_and_key_outside_project() -> None:
    project = Path.cwd().resolve()

    assert not data_dir().resolve().is_relative_to(project)
    assert not run_dir("r1").resolve().is_relative_to(project)


def test_keys_are_masked_and_separate_per_role() -> None:
    keys = RoleKeys.from_env(["worker", "planner"], {"AGENTFORGE_KEY_WORKER": "secret-w"})

    assert keys.for_role("worker").get_secret_value() == "secret-w"
    assert keys.for_role("planner").get_secret_value() == ""
    assert "secret-w" not in repr(keys.for_role("worker"))

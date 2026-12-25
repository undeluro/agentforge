import os
import subprocess
from pathlib import Path

import pytest

from agentforge.core.config import RunConfig, SnapshotConfig
from agentforge.workspace.snapshot import SnapshotTooLarge, git_state, read_folder
from agentforge.workspace.workspace import Workspace


def write(root: Path, **files: str) -> None:
    for name, text in files.items():
        put(root, name, text)


def put(root: Path, name: str, text: str = "x") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def names(root: Path, config: SnapshotConfig | None = None) -> set[str]:
    return set(read_folder(root, config or SnapshotConfig())[0])


def test_deny_list_not_in_snapshot(tmp_path: Path) -> None:
    for name in (
        ".git/config",
        ".env",
        "sub/.ENV.local",
        "certs/server.PEM",
        "deep/er/id_rsa",
        ".ssh/config",
        "private.key",
        "build/out.txt",
        "sub/cache/a.txt",
        "data/raw/big.csv",
    ):
        put(tmp_path, name)

    put(tmp_path, ".gitignore", "build/\n")
    put(tmp_path, "sub/.gitignore", "cache/\n")
    put(tmp_path, "src/app.py")

    config = SnapshotConfig(exclude=("data/raw/**",))
    assert names(tmp_path, config) == {".gitignore", "sub/.gitignore", "src/app.py"}


def test_run_config_not_in_snapshot(tmp_path: Path) -> None:
    put(tmp_path, "agentforge.toml", "")
    put(tmp_path, ".agentforge/image/Dockerfile")
    put(tmp_path, "a.txt")

    assert names(tmp_path) == {"a.txt"}


def test_symlink_out_of_folder_skipped(tmp_path: Path) -> None:
    root = tmp_path / "project"
    outside = put(tmp_path, "secret.txt")
    put(root, "a.txt")
    put(root, ".env")
    (root / "out").symlink_to("../secret.txt")
    (root / "absolute").symlink_to(root / "a.txt")
    (root / "to_env").symlink_to(".env")
    (root / "inside").symlink_to("a.txt")
    os.link(outside, root / "hardlink")

    files, _ = read_folder(root, SnapshotConfig())

    assert set(files) == {"a.txt", "inside"}
    assert files["inside"].link == "a.txt"
    assert files["inside"].content == b""


def test_snapshot_limit_refuses_run(tmp_path: Path) -> None:
    put(tmp_path, "big/a.txt", "x" * 700_000)
    put(tmp_path, "big/b.txt", "x" * 700_000)

    with pytest.raises(SnapshotTooLarge) as size:
        names(tmp_path, SnapshotConfig(max_mib=1))

    with pytest.raises(SnapshotTooLarge):
        names(tmp_path, SnapshotConfig(max_files=1))

    assert size.value.largest[0][0] == "big"


def test_large_files_are_left_out(tmp_path: Path) -> None:
    put(tmp_path, "large.bin", "x" * (10 * 1024 * 1024 + 1))
    put(tmp_path, "a.txt")

    assert names(tmp_path) == {"a.txt"}


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    command = ["git", *identity, *args]
    return subprocess.run(command, cwd=root, capture_output=True, text=True, check=True).stdout


def test_git_metadata_runs_no_repo_code(tmp_path: Path) -> None:
    repo, marker = tmp_path / "repo", tmp_path / "marker"
    put(repo, "a.txt")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "x")
    head = git(repo, "rev-parse", "HEAD").strip()

    assert git_state(repo).head == head
    assert git_state(repo).dirty == "no"

    hook = put(tmp_path, "evil.sh", f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(hook))
    put(repo, "a.txt", "changed")
    assert git_state(repo).dirty == "yes"

    git(repo, "config", "filter.evil.clean", str(hook))
    put(repo, ".gitattributes", "*.txt filter=evil\n")
    assert git_state(repo).dirty == "unknown"
    assert not marker.exists()


def test_snapshot_never_writes_the_folder(tmp_path: Path) -> None:
    put(tmp_path, "a.txt")
    before = sorted((p, p.stat().st_mtime_ns) for p in tmp_path.rglob("*"))

    ws = Workspace(RunConfig())
    ws.snapshot(tmp_path)
    assert not ws.folder_changed()
    assert sorted((p, p.stat().st_mtime_ns) for p in tmp_path.rglob("*")) == before

    put(tmp_path, "a.txt", "new")
    assert ws.folder_changed()

"""Reads the user's folder. This is the only module that touches it, and it never writes."""

import os
import re
import stat
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from agentforge.core.config import SnapshotConfig
from agentforge.workspace.files import MAX_FILE, MIB, FileVersion
from agentforge.workspace.paths import DenyList, is_clean

GIT_TIMEOUT = 20


class SnapshotTooLarge(Exception):
    def __init__(self, reason: str, largest: list[tuple[str, int]]) -> None:
        listing = ", ".join(f"{name} ({size / MIB:.1f} MiB)" for name, size in largest)
        super().__init__(f"{reason}. Largest directories: {listing}")
        self.largest = largest


@dataclass(frozen=True)
class GitState:
    head: str | None = None
    dirty: str = "unknown"


def read_folder(
    folder: Path, config: SnapshotConfig, data_dir: Path | None = None
) -> tuple[dict[str, FileVersion], DenyList]:
    root = folder.resolve(strict=True)
    deny = DenyList(config.exclude)
    files: dict[str, FileVersion] = {}
    sizes: Counter[str] = Counter()

    for current, dirs, names in os.walk(root, followlinks=False):
        here = Path(current)
        prefix = here.relative_to(root).as_posix().removeprefix(".")

        if ".gitignore" in names and not (here / ".gitignore").is_symlink():
            deny.add_gitignore(prefix, (here / ".gitignore").read_text(errors="replace"))

        links = [d for d in dirs if (here / d).is_symlink()]
        dirs[:] = [
            d
            for d in sorted(dirs)
            if d not in links and not deny.denies(_join(prefix, d) + "/") and (here / d) != data_dir
        ]

        for name in sorted([*names, *links]):
            path = _join(prefix, name)

            if (
                not is_clean(path)
                or deny.denies(path)
                or (version := _read(root, here / name, deny)) is None
            ):
                continue

            files[path] = version
            sizes[path.split("/")[0] if "/" in path else "."] += len(version.content)

            if len(files) > config.max_files:
                raise SnapshotTooLarge(f"more than {config.max_files} files", sizes.most_common(5))

            if sizes.total() > config.max_mib * MIB:
                raise SnapshotTooLarge(f"more than {config.max_mib} MiB", sizes.most_common(5))

    return files, deny


def git_state(folder: Path) -> GitState:
    """Reads git metadata without running code that the untrusted repository could configure."""
    git = folder / ".git"

    if not git.is_dir() or git.is_symlink():
        return GitState()

    return GitState(_git_head(git), _git_dirty(folder, git))


def _read(root: Path, path: Path, deny: DenyList) -> FileVersion | None:
    info = path.lstat()

    if stat.S_ISLNK(info.st_mode):
        target = os.readlink(path)
        resolved = path.resolve()

        if os.path.isabs(target) or not resolved.is_relative_to(root):
            return None

        inside = resolved.relative_to(root).as_posix()
        return None if inside != "." and deny.denies(inside) else FileVersion(link=target)

    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 or info.st_size > MAX_FILE:
        return None

    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))

    with os.fdopen(fd, "rb") as f:
        return FileVersion(f.read(), bool(info.st_mode & stat.S_IXUSR))


def _join(prefix: str, name: str) -> str:
    return f"{prefix}/{name}" if prefix else name


def _git_head(git: Path) -> str | None:
    head = _text(git / "HEAD").strip()

    if head.startswith("ref: "):
        ref = head.removeprefix("ref: ")

        if not re.fullmatch(r"refs/[\w./-]+", ref) or ".." in ref:
            return None

        head = _text(git / ref).strip() or _packed(git, ref)

    return head if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) else None


def _packed(git: Path, ref: str) -> str:
    for line in _text(git / "packed-refs").splitlines():
        sha, _, name = line.partition(" ")

        if name == ref:
            return sha

    return ""


def _git_dirty(folder: Path, git: Path) -> str:
    config = _text(git / "config") + _text(git / "config.worktree")

    # A filter driver, or a config included from elsewhere, would run during `git status`.
    if re.search(r"^\s*\[\s*(filter|include|includeif)\b", config, re.I | re.M):
        return "unknown"

    command = ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
    command += ["status", "--porcelain", "--ignore-submodules=all"]

    try:
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            command,
            cwd=folder,
            capture_output=True,
            timeout=GIT_TIMEOUT,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"

    return "unknown" if done.returncode else "yes" if done.stdout else "no"


def _text(path: Path) -> str:
    try:
        return "" if path.is_symlink() else path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""

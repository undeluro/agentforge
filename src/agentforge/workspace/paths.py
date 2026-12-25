"""Which path may go in, come out or needs a second look."""

from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath

from pathspec import GitIgnoreSpec

DENY_LIST = (
    ".git",
    ".env*",
    "*.pem",
    "*.key",
    "id_*",
    ".ssh",
    "agentforge.toml",
    ".agentforge",
)

FLAGGED = (
    ".github/**",
    ".gitlab-ci.yml",
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "noxfile.py",
    "Makefile",
    ".envrc",
    "setup.py",
    "setup.cfg",
    "pyproject.toml",
    "requirements*.txt",
    "package.json",
    ".pre-commit-config.yaml",
)

GLOB_CHARS = "*?["


def _lower(patterns: Iterable[str]) -> GitIgnoreSpec:
    return GitIgnoreSpec.from_lines(p.lower() for p in patterns)


_FLAGGED = _lower(f"**/{p}" for p in FLAGGED)


def is_flagged(path: str) -> bool:
    return _FLAGGED.match_file(path.lower())


def is_clean(path: str) -> bool:
    """A relative path that cannot leave the folder root."""
    try:
        path.encode()
    except UnicodeEncodeError:
        return False

    parts = path.split("/")
    return bool(path) and "\\" not in path and "\0" not in path and not {"", ".", ".."} & {*parts}


class DenyList:
    """The one deny-list, used on input and at submit."""

    def __init__(self, exclude: Iterable[str] = (), gitignores: Mapping[str, str] | None = None):
        self._fixed = _lower(DENY_LIST)
        self._exclude = GitIgnoreSpec.from_lines(exclude)
        self._ignores: dict[str, GitIgnoreSpec] = {}

        for folder, text in (gitignores or {}).items():
            self.add_gitignore(folder, text)

    def add_gitignore(self, folder: str, text: str) -> None:
        self._ignores[folder] = GitIgnoreSpec.from_lines(text.splitlines())

    def denies(self, path: str) -> bool:
        return (
            self._fixed.match_file(path.lower())
            or self._exclude.match_file(path)
            or self._is_ignored(path)
        )

    def _is_ignored(self, path: str) -> bool:
        ignored = False

        # A deeper .gitignore overrides the ones above it.
        for folder in sorted(self._ignores, key=len):
            if folder and not path.startswith(folder + "/"):
                continue

            relative = path[len(folder) + 1 :] if folder else path
            include = self._ignores[folder].check_file(relative).include
            ignored = ignored if include is None else include

        return ignored


class WriteMax:
    """[scope] write_max: like .gitignore, the last match wins; dot-files must be named."""

    def __init__(self, patterns: Iterable[str]) -> None:
        self._rules = [
            (not p.startswith("!"), p.lstrip("!").lower(), _lower([p.lstrip("!")]))
            for p in patterns
        ]

    def allows(self, path: str) -> bool:
        low = path.lower()
        allowed = False

        for positive, pattern, spec in self._rules:
            if not spec.match_file(low):
                continue

            allowed = positive and (not _has_dot_part(low) or _has_dot_part(pattern))

        return allowed


class Globs:
    """scope.read / scope.write: patterns relative to the folder root."""

    def __init__(self, patterns: Iterable[str]) -> None:
        self._spec = GitIgnoreSpec.from_lines("/" + p for p in patterns)

    def match(self, path: str) -> bool:
        return self._spec.match_file(path)


def literal_prefix(pattern: str) -> str:
    """The part of a glob before its first special character."""
    end = min((i for c in GLOB_CHARS if (i := pattern.find(c)) >= 0), default=len(pattern))
    return pattern[:end]


def is_literal(pattern: str) -> bool:
    return not any(c in pattern for c in GLOB_CHARS)


def _has_dot_part(path: str) -> bool:
    return any(part.startswith(".") for part in PurePosixPath(path).parts)

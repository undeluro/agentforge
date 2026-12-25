import hashlib
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from agentforge.core.config import RunConfig
from agentforge.core.results import ArtifactKind, ArtifactRef, Scope
from agentforge.security.errors import ScopeViolation
from agentforge.workspace.files import (
    ChangeSet,
    FileOp,
    Files,
    FileVersion,
    OpKind,
    files_hash,
    pack,
    read_work,
)
from agentforge.workspace.patch import make_patch
from agentforge.workspace.paths import DenyList, Globs, WriteMax
from agentforge.workspace.snapshot import GitState, git_state, read_folder

MAX_ARTIFACT = 512 * 1024
CHANGE_SET_TITLE = "changes.patch"


@dataclass(frozen=True)
class Artifact:
    id: str
    subtask_id: str
    kind: ArtifactKind
    title: str
    content: str

    @property
    def ref(self) -> ArtifactRef:
        data = self.content.encode()
        return ArtifactRef(
            id=self.id,
            kind=self.kind,
            title=self.title,
            sha256=hashlib.sha256(data).hexdigest(),
            size=len(data),
        )


class Workspace:
    """Holds the snapshot, the accepted view and all artifacts in memory."""

    def __init__(self, config: RunConfig) -> None:
        self.git = GitState()
        self.base: Files = {}
        self.accepted: dict[str, FileVersion] = {}
        self.base_hash = files_hash({})
        self._config = config
        self._folder: Path | None = None
        self._deny = DenyList()
        self._write_max = WriteMax(config.scope.write_max)
        self._attempt_base: dict[str, Files] = {}
        self._candidates: dict[str, ChangeSet] = {}
        self._artifacts: dict[str, Artifact] = {}
        self._previous: set[str] = set()
        self._frozen: set[str] = set()

    def snapshot(self, folder: Path, data_dir: Path | None = None) -> None:
        self.base, self._deny = read_folder(folder, self._config.snapshot, data_dir)
        self.accepted = dict(self.base)
        self.base_hash = files_hash(self.base)
        self.git = git_state(folder)
        self._folder = folder

    def folder_changed(self) -> bool:
        """True if the user's folder no longer matches the snapshot."""
        if self._folder is None:
            return False

        return files_hash(read_folder(self._folder, self._config.snapshot)[0]) != self.base_hash

    def is_denied(self, path: str) -> bool:
        return self._deny.denies(path)

    def paths(self) -> list[str]:
        return sorted(self.accepted)

    def full_view(self, candidate: str | None = None) -> bytes:
        """View of the planner, and of a reviewer with the candidate's changes applied."""
        files = dict(self.accepted)

        if candidate in self._candidates:
            _apply(files, self._candidates[candidate])

        return pack(files)

    def start_attempt(self, s: str, scope: Scope) -> bytes:
        """View of a worker. What is copied in becomes the base its changes are compared with."""
        readable = Globs(scope.read)
        files = {p: v for p, v in self.accepted.items() if readable.match(p)}

        if s in self._candidates:
            _apply(files, self._candidates[s])

        self._attempt_base[s] = files
        self._previous.update(a.id for a in self.artifacts_of(s))
        return pack(files)

    def collect(self, s: str, scope: Scope, work: bytes) -> ChangeSet:
        base = self._attempt_base[s]
        writable = Globs(scope.write)
        found, dropped = read_work(
            work,
            base,
            skip=self._deny.denies,
            drop=lambda p: p not in base and not writable.match(p),
        )
        touched = [p for p in {*base, *found} if base.get(p) != found.get(p)]

        if outside := sorted(p for p in touched if not writable.match(p)):
            raise ScopeViolation(f"changed or deleted outside scope.write: {', '.join(outside)}")

        if forbidden := sorted(p for p in touched if not self._write_max.allows(p)):
            raise ScopeViolation(f"not allowed by [scope] write_max: {', '.join(forbidden)}")

        ops = [
            FileOp(OpKind.MODIFY if p in self.accepted else OpKind.ADD, p, v)
            for p, v in found.items()
            if writable.match(p) and self.accepted.get(p) != v
        ]
        ops += [
            FileOp(OpKind.DELETE, p)
            for p in base
            if p not in found and p in self.accepted and writable.match(p)
        ]
        warnings = tuple(f"dropped, outside scope.write: {p}" for p in sorted(dropped))
        return ChangeSet(s, tuple(sorted(ops, key=lambda op: op.path)), warnings)

    def submit(self, s: str, changes: ChangeSet, expected: ArtifactKind) -> list[ArtifactRef]:
        """Fixes the candidate: this attempt's artifacts and its change set."""
        written = [a for a in self.artifacts_of(s) if a.id not in self._previous]

        if changes.ops:
            after = dict(self.accepted)
            _apply(after, changes)
            text = make_patch(self.accepted, after)
            written.append(Artifact(_new_id(), s, ArtifactKind.CHANGESET, CHANGE_SET_TITLE, text))

        if expected not in {a.kind for a in written}:
            raise ScopeViolation(f"the result has no {expected} artifact, which the plan expects")

        self.discard(s)
        self._candidates[s] = changes
        self._artifacts.update({a.id: a for a in written})
        return [a.ref for a in written]

    def discard(self, s: str) -> None:
        """Forgets the candidate and artifacts of a subtask, e.g. of a blocked attempt."""
        for a in self.artifacts_of(s):
            del self._artifacts[a.id]
            self._previous.discard(a.id)

        self._candidates.pop(s, None)

    def candidate(self, s: str) -> ChangeSet:
        return self._candidates[s]

    def accept(self, s: str) -> None:
        self._frozen.add(s)
        _apply(self.accepted, self._candidates[s])

    def put_artifact(self, s: str, kind: ArtifactKind, title: str, content: str) -> ArtifactRef:
        if s in self._frozen:
            raise ScopeViolation(f"the artifacts of {s} are already accepted")

        if len(content.encode()) > MAX_ARTIFACT:
            raise ScopeViolation(f"an artifact may have at most {MAX_ARTIFACT // 1024} KiB")

        same = [a for a in self.artifacts_of(s) if a.title == title and a.id not in self._previous]
        artifact = Artifact(same[0].id if same else _new_id(), s, kind, title, content)
        self._artifacts[artifact.id] = artifact
        return artifact.ref

    def get_artifact(self, id: str) -> Artifact:
        return self._artifacts[id]

    def artifacts_of(self, s: str) -> list[Artifact]:
        return [a for a in self._artifacts.values() if a.subtask_id == s]

    def patch(self) -> str:
        return make_patch(self.base, self.accepted)

    def flagged_changes(self, subtasks: Iterable[str]) -> list[str]:
        return sorted({p for s in subtasks for p in self._candidates[s].flagged()})


def candidate_hash(artifacts: Iterable[ArtifactRef]) -> str:
    """One hash over all artifacts of a candidate. A verdict is bound to it."""
    lines = sorted(f"{a.id} {a.sha256}" for a in artifacts)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _apply(files: dict[str, FileVersion], changes: ChangeSet) -> None:
    for op in changes.ops:
        if op.version is None:
            files.pop(op.path, None)
        else:
            files[op.path] = replace(op.version)


def _new_id() -> str:
    return uuid.uuid4().hex[:8]

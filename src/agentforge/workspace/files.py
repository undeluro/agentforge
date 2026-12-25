import hashlib
import io
import tarfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from agentforge.security.errors import ScopeViolation
from agentforge.workspace.paths import is_clean, is_flagged

MIB = 1024 * 1024
MAX_FILE = 10 * MIB
MAX_CHANGE_SET = 100 * MIB


@dataclass(frozen=True)
class FileVersion:
    content: bytes = b""
    executable: bool = False
    link: str | None = None

    @property
    def sha256(self) -> str:
        kind = b"link" if self.link is not None else b"exec" if self.executable else b"file"
        return hashlib.sha256(kind + b"\0" + (self.link or "").encode() + self.content).hexdigest()


Files = Mapping[str, FileVersion]


class OpKind(StrEnum):
    ADD = "add"
    MODIFY = "modify"
    DELETE = "delete"


@dataclass(frozen=True)
class FileOp:
    kind: OpKind
    path: str
    version: FileVersion | None = None


@dataclass(frozen=True)
class ChangeSet:
    subtask_id: str
    ops: tuple[FileOp, ...]
    warnings: tuple[str, ...] = field(default=(), compare=False)

    def flagged(self) -> list[str]:
        return [op.path for op in self.ops if is_flagged(op.path)]


def files_hash(files: Files) -> str:
    digest = hashlib.sha256()

    for path in sorted(files):
        digest.update(f"{path}\0{files[path].sha256}\n".encode())

    return digest.hexdigest()


def pack(files: Files) -> bytes:
    """A tar stream for `docker cp`, owned by the agent user."""
    buffer = io.BytesIO()

    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for folder in _folders(files):
            info = tarfile.TarInfo(folder)
            info.type, info.mode, info.uid, info.gid = tarfile.DIRTYPE, 0o755, 10001, 10001
            tar.addfile(info)

        for path, version in sorted(files.items()):
            info = tarfile.TarInfo(path)
            info.uid = info.gid = 10001

            if version.link is not None:
                info.type, info.linkname = tarfile.SYMTYPE, version.link
                tar.addfile(info)
                continue

            info.size, info.mode = len(version.content), 0o755 if version.executable else 0o644
            tar.addfile(info, io.BytesIO(version.content))

    return buffer.getvalue()


def read_work(
    stream: bytes, base: Files, skip: Callable[[str], bool], drop: Callable[[str], bool]
) -> tuple[dict[str, FileVersion], list[str]]:
    try:
        return _read_work(stream, base, skip, drop)
    except tarfile.TarError as error:
        raise ScopeViolation(f"/work could not be read: {error}") from error


def _read_work(
    stream: bytes, base: Files, skip: Callable[[str], bool], drop: Callable[[str], bool]
) -> tuple[dict[str, FileVersion], list[str]]:
    """Reads /work from the copy-out stream in memory. Nothing is extracted to disk.

    `skip`: paths that are ignored without a word. `drop`: new paths outside the write scope,
    returned as a list. Everything else must be a plain file, a folder or an unchanged link.
    """
    files: dict[str, FileVersion] = {}
    dropped: list[str] = []
    total = 0

    with tarfile.open(fileobj=io.BytesIO(stream), mode="r|") as tar:
        for member in tar:
            _, _, path = member.name.removeprefix("./").partition("/")
            path = path.rstrip("/")

            if not path or (is_clean(path) and skip(path)):
                continue

            if not is_clean(path):
                raise ScopeViolation(f"illegal path in /work: {path!r}")

            if member.isdir():
                continue

            if drop(path):
                dropped.append(path)
                continue

            if member.issym():
                version = FileVersion(link=member.linkname)

                if base.get(path) != version:
                    raise ScopeViolation(f"{path}: new or changed symlinks are not accepted")

                files[path] = version
                continue

            if not member.isreg():
                raise ScopeViolation(f"{path}: only regular files are accepted")

            total += member.size

            if member.size > MAX_FILE:
                raise ScopeViolation(f"{path}: larger than {MAX_FILE // MIB} MiB")

            if total > MAX_CHANGE_SET + sum(len(v.content) for v in base.values()):
                raise ScopeViolation(f"change set larger than {MAX_CHANGE_SET // MIB} MiB")

            data = tar.extractfile(member)
            assert data is not None  # a regular file always has content
            files[path] = FileVersion(data.read(), bool(member.mode & 0o100))

    return files, dropped


def _folders(files: Files) -> list[str]:
    folders = {
        "/".join(parts[:i])
        for path in files
        for parts in [path.split("/")]
        for i in range(1, len(parts))
    }
    return sorted(folders)

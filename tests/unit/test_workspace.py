import io
import json
import subprocess
import tarfile
from collections.abc import Mapping
from pathlib import Path

import pytest

from agentforge.core.config import RunConfig, ScopeConfig
from agentforge.core.results import ArtifactKind, Scope
from agentforge.core.run import Run, RunStatus
from agentforge.security.errors import ScopeViolation
from agentforge.workspace.export import ExportRefused, export
from agentforge.workspace.files import MAX_FILE, ChangeSet
from agentforge.workspace.paths import WriteMax, is_flagged
from agentforge.workspace.workspace import Workspace

ALL = Scope(read=("**",), write=("src/**",))
Work = dict[str, bytes]


def folder(tmp_path: Path, **extra: bytes) -> Path:
    root = tmp_path / "project"
    files = {"src/a.py": b"a = 1\n", "src/b.py": b"b = 1\n", "README.md": b"hello\n", **extra}

    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)

    return root


def workspace(root: Path, config: RunConfig | None = None) -> Workspace:
    ws = Workspace(config or RunConfig())
    ws.snapshot(root)
    return ws


def unpack(view: bytes) -> Work:
    with tarfile.open(fileobj=io.BytesIO(view)) as tar:
        return {m.name: tar.extractfile(m).read() for m in tar if m.isreg()}  # type: ignore[union-attr]


def tar_of(work: Mapping[str, bytes], *special: tarfile.TarInfo) -> bytes:
    """The stream `docker cp container:/work -` gives back."""
    buffer = io.BytesIO()

    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in work.items():
            info = tarfile.TarInfo(f"work/{name}")
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))

        for info in special:
            tar.addfile(info)

    return buffer.getvalue()


def change(ws: Workspace, s: str, scope: Scope = ALL, **edits: bytes | None) -> ChangeSet:
    work = unpack(ws.start_attempt(s, scope))

    for name, data in edits.items():
        if data is None:
            del work[name]
        else:
            work[name] = data

    changes = ws.collect(s, scope, tar_of(work))
    ws.submit(s, changes, ArtifactKind.CHANGESET)
    return changes


def ops(changes: ChangeSet) -> list[tuple[str, str]]:
    return [(op.kind, op.path) for op in changes.ops]


def test_change_set_holds_added_modified_and_deleted(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))
    edits = {"src/a.py": b"a = 2\n", "src/b.py": None, "src/new.py": b"n\n"}

    assert ops(change(ws, "s1", **edits)) == [
        ("modify", "src/a.py"),
        ("delete", "src/b.py"),
        ("add", "src/new.py"),
    ]


@pytest.mark.parametrize("edit", [b"changed\n", None])
def test_change_outside_scope_rejected(tmp_path: Path, edit: bytes | None) -> None:
    ws = workspace(folder(tmp_path))

    with pytest.raises(ScopeViolation, match=r"README\.md"):
        change(ws, "s1", **{"src/a.py": b"a = 2\n", "README.md": edit})


@pytest.mark.parametrize("path", ["src/.hidden", "src/.config/x"])
def test_write_outside_write_max_rejected_at_submit(tmp_path: Path, path: str) -> None:
    ws = workspace(folder(tmp_path))

    with pytest.raises(ScopeViolation, match="write_max"):
        change(ws, "s1", **{path: b"x"})


def test_dot_files_must_be_named_in_write_max() -> None:
    assert not WriteMax(["**"]).allows(".github/workflows/ci.yml")
    assert WriteMax(["**", ".github/**"]).allows(".GitHub/workflows/ci.yml")
    assert not WriteMax(ScopeConfig().write_max).allows("a/b/.env.example")
    assert WriteMax(ScopeConfig().write_max).allows("a/b/c.py")


def test_new_file_outside_scope_dropped_with_warning(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))
    changes = change(ws, "s1", **{"src/a.py": b"a = 2\n", "notes.txt": b"x"})

    assert ops(changes) == [("modify", "src/a.py")]
    assert changes.warnings == ("dropped, outside scope.write: notes.txt",)


def test_denied_and_ignored_paths_are_not_changes(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path, **{".gitignore": b"__pycache__/\n"}))
    junk = {"src/__pycache__/a.pyc": b"x", ".git/config": b"x", "src/.env": b"x"}

    assert ops(change(ws, "s1", **{"src/a.py": b"a = 2\n", **junk})) == [("modify", "src/a.py")]


def test_unseen_accepted_file_not_deleted(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))
    narrow = Scope(read=("src/a.py",), write=("src/**",))

    assert ops(change(ws, "s1", narrow, **{"src/a.py": b"a = 2\n"})) == [("modify", "src/a.py")]


def test_rework_keeps_first_round_changes(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))
    change(ws, "s1", **{"src/a.py": b"a = 2\n"})
    second = change(ws, "s1", **{"src/b.py": b"b = 2\n"})

    assert ops(second) == [("modify", "src/a.py"), ("modify", "src/b.py")]


def test_parallel_sibling_accept_not_counted(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))
    first = Scope(read=("**",), write=("src/a.py",))
    second = Scope(read=("**",), write=("src/b.py",))
    work = unpack(ws.start_attempt("s2", second))

    change(ws, "s1", first, **{"src/a.py": b"a = 2\n"})
    ws.accept("s1")
    work["src/b.py"] = b"b = 2\n"

    assert ops(ws.collect("s2", second, tar_of(work))) == [("modify", "src/b.py")]


def link(name: str, target: str, kind: bytes = tarfile.SYMTYPE) -> tarfile.TarInfo:
    info = tarfile.TarInfo(f"work/{name}")
    info.type, info.linkname = kind, target
    return info


def test_symlink_in_work_rejected(tmp_path: Path) -> None:
    root = folder(tmp_path)
    (root / "src/link").symlink_to("a.py")
    ws = workspace(root)
    work = unpack(ws.start_attempt("s1", ALL))

    same = ws.collect("s1", ALL, tar_of(work, link("src/link", "a.py")))
    assert same.ops == ()

    for bad in (link("src/link", "/etc/passwd"), link("src/new", "a.py")):
        with pytest.raises(ScopeViolation, match="symlink"):
            ws.collect("s1", ALL, tar_of(work, bad))


@pytest.mark.parametrize("kind", [tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE])
def test_hardlink_or_fifo_in_work_rejected(tmp_path: Path, kind: bytes) -> None:
    ws = workspace(folder(tmp_path))
    work = unpack(ws.start_attempt("s1", ALL))

    with pytest.raises(ScopeViolation, match="regular"):
        ws.collect("s1", ALL, tar_of(work, link("src/x", "work/src/a.py", kind)))


@pytest.mark.parametrize("name", ["work/../../etc/passwd", "work//abs", "work/a/../b"])
def test_path_that_leaves_work_is_rejected(tmp_path: Path, name: str) -> None:
    ws = workspace(folder(tmp_path))
    work = unpack(ws.start_attempt("s1", ALL))

    with pytest.raises(ScopeViolation, match="illegal path"):
        ws.collect("s1", ALL, tar_of(work, tarfile.TarInfo(name)))


def test_copy_out_size_limit(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))

    with pytest.raises(ScopeViolation, match="larger"):
        change(ws, "s1", **{"src/big.bin": b"x" * (MAX_FILE + 1)})


def test_result_without_the_expected_artifact_is_refused(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))
    ws.start_attempt("s1", Scope())

    with pytest.raises(ScopeViolation, match="document"):
        ws.submit("s1", ChangeSet("s1", ()), ArtifactKind.DOCUMENT)


def test_same_title_replaces_and_accept_freezes(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))
    ws.start_attempt("s1", Scope())
    first = ws.put_artifact("s1", ArtifactKind.DOCUMENT, "notes.md", "one")
    second = ws.put_artifact("s1", ArtifactKind.DOCUMENT, "notes.md", "two")
    ws.submit("s1", ws.collect("s1", Scope(), tar_of({})), ArtifactKind.DOCUMENT)
    ws.accept("s1")

    assert first.id == second.id
    assert ws.get_artifact(first.id).content == "two"

    with pytest.raises(ScopeViolation):
        ws.put_artifact("s1", ArtifactKind.DOCUMENT, "late.md", "x")


def test_artifacts_of_the_previous_round_are_replaced(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))

    for text in ("one", "two"):
        ws.start_attempt("s1", Scope())
        ws.put_artifact("s1", ArtifactKind.DOCUMENT, "notes.md", text)
        ws.submit("s1", ChangeSet("s1", ()), ArtifactKind.DOCUMENT)

    assert [a.content for a in ws.artifacts_of("s1")] == ["two"]


def test_write_artifact_size_limit(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))

    with pytest.raises(ScopeViolation, match="512 KiB"):
        ws.put_artifact("s1", ArtifactKind.DATA, "d.csv", "x" * (512 * 1024 + 1))


def finished(ws: Workspace, root: Path) -> Run:
    ws.accept("s1")
    return Run(folder=root, task="t", status=RunStatus.DONE)


def test_patch_applies_to_the_original_folder(tmp_path: Path) -> None:
    root = folder(
        tmp_path,
        **{"src/no newline.txt": b"x", "src/pic.bin": bytes(range(256)), "src/gone.py": b"g\n"},
    )
    ws = workspace(root)
    wanted = {
        "src/a.py": b"a = 2\nmore\n",
        "src/no newline.txt": b"y",
        "src/pic.bin": bytes(range(255, -1, -1)),
        "src/new file.py": "ключ = 1\r\nend".encode(),
        "src/empty.py": b"",
        "src/long.txt": b"".join(b"%d\n" % i for i in range(25_000)),
    }
    change(ws, "s1", **wanted, **{"src/gone.py": None})
    out = tmp_path / "out"
    export(ws, finished(ws, root), "s1", {}, out)

    command = ["git", "apply", "--whitespace=nowarn", str(out / "run.patch")]
    subprocess.run(command, cwd=root, check=True, capture_output=True)

    assert {name: (root / name).read_bytes() for name in wanted} == wanted
    assert not (root / "src/gone.py").exists()


@pytest.mark.parametrize(
    "title", ["../../evil.md", "/etc/passwd", "a\\b\0.md", "x.sh", "summary.md"]
)
def test_export_name_cannot_escape(tmp_path: Path, title: str) -> None:
    root = folder(tmp_path)
    ws = workspace(root)
    ws.start_attempt("s1", Scope())
    ref = ws.put_artifact("s1", ArtifactKind.DOCUMENT, title, "text")
    ws.submit("s1", ChangeSet("s1", ()), ArtifactKind.DOCUMENT)
    out = tmp_path / "out"
    export(ws, finished(ws, root), "s1", {}, out)

    ending = "md" if title.endswith(".md") else "txt"
    assert {p.name for p in out.iterdir()} == {f"s1-{ref.id}.{ending}", "report.json"}
    assert {p.name for p in tmp_path.iterdir()} == {"project", "out"}


def test_export_refused_for_a_run_that_is_not_done(tmp_path: Path) -> None:
    ws = workspace(folder(tmp_path))

    for status in RunStatus:
        if status is RunStatus.DONE:
            continue

        with pytest.raises(ExportRefused):
            export(ws, Run(folder=tmp_path, task="t", status=status), "s1", {}, tmp_path / "out")

    assert not (tmp_path / "out").exists()


def test_dependency_change_reported(tmp_path: Path) -> None:
    root = folder(tmp_path, **{"src/requirements-dev.txt": b"pytest\n"})
    ws = workspace(root)
    change(ws, "s1", **{"src/requirements-dev.txt": b"reqeusts\n", "src/a.py": b"a = 3\n"})
    report = {"flagged": ws.flagged_changes(["s1"])}
    out = tmp_path / "out"
    export(ws, finished(ws, root), "s1", report, out)

    assert json.loads((out / "report.json").read_text())["flagged"] == ["src/requirements-dev.txt"]


def test_flagged_paths_at_any_depth_and_case() -> None:
    flagged = ("conftest.py", "a/b/Conftest.py", ".github/workflows/x.yml", "sub/makefile")

    assert all(is_flagged(p) for p in flagged)
    assert not is_flagged("src/app.py")

import json
import os
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from agentforge.core.results import ArtifactKind
from agentforge.core.run import Run, RunStatus
from agentforge.workspace.workspace import Artifact, Workspace

EXTENSIONS = {".md", ".txt", ".json", ".csv"}
PATCH = "run.patch"
REPORT = "report.json"


class ExportRefused(Exception):
    pass


def export(ws: Workspace, run: Run, sink: str, report: Mapping[str, Any], out: Path) -> list[Path]:
    """Writes the output of a finished, trusted run into a new directory."""
    if run.status is not RunStatus.DONE:
        raise ExportRefused(f"a run that is {run.status} exports nothing")

    out.mkdir(parents=True)
    documents = [a for a in ws.artifacts_of(sink) if a.kind is not ArtifactKind.CHANGESET]
    contents = {export_name(a): a.content for a in documents}

    if patch := ws.patch():
        contents[PATCH] = patch

    contents[REPORT] = json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n"
    return [_write_new(out / name, text) for name, text in contents.items()]


def export_name(a: Artifact) -> str:
    """The name is made here. Only the extension comes from the agent, from a whitelist."""
    suffix = PurePosixPath(a.title).suffix.lower()
    return f"{a.subtask_id}-{a.id}{suffix if suffix in EXTENSIONS else '.txt'}"


def _write_new(path: Path, text: str) -> Path:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)

    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)

    return path

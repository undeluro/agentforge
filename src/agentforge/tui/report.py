import json
import shlex
from pathlib import Path
from typing import Any

from agentforge.core.run import Run, RunStatus
from agentforge.workspace.export import PATCH, REPORT

ENDINGS = {
    RunStatus.DONE: "The run is done.",
    RunStatus.CANCELLED: "The run was cancelled. Nothing was exported.",
    RunStatus.BUDGET_EXCEEDED: "A limit of the run was reached. Nothing was exported.",
    RunStatus.UNTRUSTED: "The transcript was changed from outside. Nothing was exported.",
}


def final_report(run: Run, exported: list[Path], folder_changed: bool) -> str:
    """What the user reads at the end, above all before they apply the patch."""
    lines = [ENDINGS[run.status]]
    files = {p.name: p for p in exported}

    if REPORT not in files:
        return "\n".join(lines)

    report: dict[str, Any] = json.loads(files[REPORT].read_text(encoding="utf-8"))
    cost = sum(u["cost_usd"] for u in report["usage"].values())
    lines += [
        f"Transcript verified: {'yes' if report['transcript_verified'] else 'NO'}",
        f"Cost: USD {cost:.4f}",
        "",
        "Files:",
        *(f"  {p}" for p in exported),
    ]

    if report["flagged_paths"]:
        lines += ["", "Look at these changes first, they can run code on your machine:"]
        lines += [f"  {p}" for p in report["flagged_paths"]]

    if report["injection_findings"]:
        count = len(report["injection_findings"])
        lines += ["", f"The scanner marked {count} suspicious texts, see {REPORT}."]

    if PATCH in files:
        command = f"git -C {shlex.quote(str(run.folder))} apply {shlex.quote(str(files[PATCH]))}"
        lines += ["", "To take over the changes:", f"  {command}"]

        if folder_changed:
            lines.append("Your folder changed since the start of the run, the patch may not fit.")

    return "\n".join(lines)

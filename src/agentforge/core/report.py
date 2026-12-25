from dataclasses import asdict
from typing import Any

from agentforge.core.blackboard import Blackboard
from agentforge.core.mediator import Mediator
from agentforge.core.run import Run
from agentforge.security.budget import BudgetGuard, Metric
from agentforge.security.transcript import VerifyResult
from agentforge.workspace.export import export_name
from agentforge.workspace.workspace import Workspace


def build_report(
    run: Run,
    board: Blackboard,
    workspace: Workspace,
    mediator: Mediator,
    budget: BudgetGuard,
    chain: VerifyResult,
) -> dict[str, Any]:
    """report.json: what was done, checked and spent."""
    entries = board.entries()
    return {
        "run": run.id,
        "task": run.task,
        "status": run.status,
        "goal": board.goal,
        "snapshot_base": {
            "sha256": workspace.base_hash,
            "git_head": workspace.git.head,
            "git_dirty": workspace.git.dirty,
        },
        "subtasks": [
            {
                "id": s.id,
                "title": s.title,
                "state": s.state.name,
                "summary": s.result.summary if s.result else None,
                "reviews": [
                    {"round": r.round, "role": r.role, **r.verdict.model_dump()}
                    for r in mediator.reviews
                    if r.subtask_id == s.id
                ],
                "artifacts": [
                    {
                        "file": export_name(a),
                        "title": a.title,
                        "kind": a.kind,
                        "sha256": a.ref.sha256,
                    }
                    for a in workspace.artifacts_of(s.id)
                ],
            }
            for s in entries
        ],
        "flagged_paths": workspace.flagged_changes(s.id for s in entries),
        "injection_findings": [asdict(f) for f in mediator.findings],
        "usage": {
            role: {
                m: b.used.get(m, 0) for m in (Metric.MODEL_CALLS, Metric.TOKENS, Metric.COST_USD)
            }
            for role, b in budget.per_role.items()
        },
        "transcript_verified": chain.ok,
    }

from dataclasses import dataclass
from pathlib import Path

from agentforge.core.blackboard import BoardView
from agentforge.core.run import Run, RunStatus
from agentforge.security.transcript import VerifyResult, verify_finished
from agentforge.storage.base import RunStorage


@dataclass(frozen=True)
class StoredRun:
    run: Run
    board: BoardView
    chain: VerifyResult


def load_run(storage: RunStorage, run_id: str, hmac_key: bytes) -> StoredRun:
    """Opens an old run to look at it. A run whose transcript does not verify is UNTRUSTED."""
    entries = storage.load_entries(run_id)
    chain = verify_finished(entries, hmac_key)

    if not entries:
        raise KeyError(f"there is no run {run_id}")

    if not chain.ok:
        run = Run.model_construct(id=run_id, folder=Path(), task="", status=RunStatus.UNTRUSTED)
        return StoredRun(run, storage.load_board(run_id), chain)

    # Both come from the signed transcript, not from the table a user could have edited.
    run = Run.model_validate(entries[0].payload["run"])
    run.status = RunStatus(entries[-1].payload["status"])
    return StoredRun(run, BoardView.model_validate(entries[-1].payload["board"]), chain)

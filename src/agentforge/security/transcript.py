import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from agentforge.core.events import Event, Observer
from agentforge.storage.base import RunStorage, TranscriptEntry

GENESIS = "0" * 64
RUN_END = "run_end"


class VerifyResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    first_broken: int | None = None


class HashChain:
    @staticmethod
    def link(prev: str, payload: Mapping[str, Any]) -> str:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256((prev + text).encode()).hexdigest()

    @staticmethod
    def sign(key: bytes, h: str) -> str:
        return hmac.new(key, h.encode(), hashlib.sha256).hexdigest()


class TranscriptStore:
    def __init__(self, storage: RunStorage, run_id: str, hmac_key: bytes) -> None:
        self._storage = storage
        self._run_id = run_id
        self._key = hmac_key
        self._count = 0
        self._head = GENESIS

    def append(self, payload: Mapping[str, Any]) -> TranscriptEntry:
        body: dict[str, Any] = json.loads(json.dumps(payload, default=str))
        ts = datetime.now(UTC).isoformat()
        digest = HashChain.link(self._head, _signed_part(self._count, ts, body))
        entry = TranscriptEntry(
            index=self._count,
            prev_hash=self._head,
            payload=body,
            hash=digest,
            mac=HashChain.sign(self._key, digest),
            ts=ts,
        )
        self._storage.append_entry(self._run_id, entry)
        self._count += 1
        self._head = digest
        return entry

    def entries(self) -> list[TranscriptEntry]:
        return self._storage.load_entries(self._run_id)

    def verify_chain(self) -> VerifyResult:
        """Check of the running process: it also knows how many entries there must be."""
        result = verify_entries(self.entries(), self._key)

        if result.ok and len(self.entries()) != self._count:
            return VerifyResult(ok=False, first_broken=len(self.entries()))

        return result


class TranscriptRecorder(Observer):
    critical = True

    def __init__(self, store: TranscriptStore) -> None:
        self._store = store

    def on_event(self, e: Event) -> None:
        self._store.append(
            {"kind": "event", "type": e.type, "subtask": e.subtask_id, "data": dict(e.payload)}
        )


def verify_entries(entries: list[TranscriptEntry], key: bytes) -> VerifyResult:
    prev = GENESIS

    for position, e in enumerate(entries):
        digest = HashChain.link(prev, _signed_part(e.index, e.ts, e.payload))
        signed = hmac.compare_digest(HashChain.sign(key, digest), e.mac)

        if e.index != position or e.prev_hash != prev or e.hash != digest or not signed:
            return VerifyResult(ok=False, first_broken=position)

        prev = digest

    return VerifyResult(ok=True)


def verify_finished(entries: list[TranscriptEntry], key: bytes) -> VerifyResult:
    """Check of a stored run: a finished run ends with RUN_END, so a cut-off tail is found."""
    result = verify_entries(entries, key)

    if result.ok and (not entries or entries[-1].payload.get("kind") != RUN_END):
        return VerifyResult(ok=False, first_broken=len(entries))

    return result


def _signed_part(index: int, ts: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    return {"index": index, "ts": ts, "payload": payload}

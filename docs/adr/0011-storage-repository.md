# ADR-0011: Storage behind a repository interface

**Status:** Proposed · **Date:** 2026-11-26 · **Pattern:** Repository (supporting) · **Related:** [Class diagram 2.4](../class_diagrams/ClassDiagram_Security.png)

## Context / Problem

Transcript entries and board snapshots must be persisted. The first design let `TranscriptStore` use SQLite directly, so a "new backend" hidden change (e.g. PostgreSQL, JSON files) would touch security code. Tests also benefit from an in-memory store.

## Decision

- `RunStorage` interface: `append_entry`, `load_entries`, `save_board`, `load_board`.
- Implementations: `SqliteRunStorage` (one file per run, in `runs/<id>/` of the user data directory, outside the project folder) and `InMemoryRunStorage` (tests).
- Hashing and HMAC stay in `TranscriptStore` / `HashChain`, so integrity does not depend on the backend.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| SQLite used directly in `TranscriptStore` | Backend change is not local |
| ORM (SQLModel / SQLAlchemy) | Heavier dependency for two tables; still needs an interface to swap backends |

## Trade-offs

- ✅ New backend = one class; integrity checks unchanged.
- ❌ One more interface to keep in sync.

## Verification

The same transcript tests run against both implementations; scenario 6 edits the SQLite file directly.

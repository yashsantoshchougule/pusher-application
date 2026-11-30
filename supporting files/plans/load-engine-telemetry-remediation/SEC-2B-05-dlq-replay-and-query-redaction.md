# SEC-2B-05 — DLQ Is Write-Only & Leaks Query String (`load_engine.py:810-833`)

**Priority:** Must Fix (#5 in [Master Report](./00-master-report.md))  
**Governing Rules & Specs:** [`architecture_and_standards.md`](../../rules/architecture_and_standards.md) (`Clause C: Privacy-First Credential Handling`), [`production_readiness_103_clauses.md`](../../rules/production_readiness_103_clauses.md) (`#25`), [`00-master-report.md`](./00-master-report.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **DLQ Payload Leaks Raw Target Query Strings (`backend/core/load_engine.py:810-833`, `backend/core/database.py`):**
   - `LoadEngine._finish_run()` sets `run_payload["target_url"] = self.target_url` (which may hold sensitive runtime `target_query` parameters). Normal persistence via `save_run()` strips queries inside `prepare_run_record()` via `target_template(...)`.
   - **Root Cause:** When `save_run()` raises and the fallback `except Exception` block writes `run_payload` to `failed_persistence_dlq` (`db_record_dlq` / `repo.record_dlq`), neither `load_engine.py` nor `database.py` sanitizes `"target_url"`, persisting raw query strings into the database.
2. **DLQ Lacks SQLite Replay Parity & Automated Runtime Replay Worker (`backend/core/database.py`, `backend/main.py`):**
   - `failed_persistence_dlq` defines `retry_count`, `status`, `created_at`, `last_retry_at`, and `idx_dlq_pending`, and `PostgresRepository` implements `list_dlq` / `replay`, whereas SQLite lacks `db_replay_dlq`, `database.py` lacks a unified `replay_pending_dlq` helper, and `main.py` lifespan never runs startup/periodic DLQ draining.

---

## 2. Expected Behavior & Acceptance Criteria

1. **Zero Query-String Leaks in `failed_persistence_dlq`:**
   - `LoadEngine._finish_run()` strips query strings (`target_template`) from `run_payload` before enqueueing DLQ entries.
   - `database.py` adds a shared `_sanitize_dlq_payload(entity_type, payload)` helper used by both `PostgresRepository.record_dlq` and `db_record_dlq` so any caller passing `target_url` (or nested step/part URLs) has query strings stripped before serialization.
2. **Complete DLQ Replay Support:**
   - Add `db_replay_dlq(limit=50, entity_id=None)` in `backend/core/database.py` mirroring `PostgresRepository.replay` (idempotently saving pending `"test_run"` rows via `db_save_run`, updating `status='replayed'` / `retry_count` / `last_retry_at`, and promoting exhausted entries at `retry_count + 1 >= 5` to `'dead'`).
   - Add `async def replay_pending_dlq(*, limit=50, entity_id=None)` dispatching cleanly to `PostgresRepository.replay` or `run_db_write(db_replay_dlq, ...)`.
   - Wire `main.py` lifespan to run a non-blocking startup DLQ drain and a cancellable periodic background replay loop (`60s` interval, stopped cleanly on shutdown).
3. **Tests:**
   - Assert failed persistence in `LoadEngine._finish_run()` against a URL like `https://example.invalid/hook?token=secret_query_tok` writes to `failed_persistence_dlq` WITHOUT `secret_query_tok` anywhere in `payload_json`.
   - Assert `db_replay_dlq` / `replay_pending_dlq` replays persisted pending `test_run` DLQ entries into `test_runs`, transitions status to `'replayed'`, and advances failing entries to `'dead'` after `5` attempts.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Update [`backend/core/database.py`](../../../backend/core/database.py):
   - Add `_sanitize_dlq_payload(payload)` and apply it inside `PostgresRepository.record_dlq` and `db_record_dlq`.
   - Add `db_replay_dlq(limit=50, entity_id=None)` and `async def replay_pending_dlq(*, limit=50, entity_id=None)`.
2. Update [`backend/core/load_engine.py`](../../../backend/core/load_engine.py#L810-L833) to pass sanitized `dlq_payload` (`target_template` applied to `target_url`) when recording DLQ failures.
3. Update [`backend/main.py`](../../../backend/main.py) `lifespan` to run startup replay and a guarded background replay task cancelled cleanly on shutdown.
4. Add regression tests in [`test_part1_database_and_migrations.py`](../../testing/unit/test_part1_database_and_migrations.py) and [`test_part4_load_engine_and_breakers.py`](../../testing/unit/test_part4_load_engine_and_breakers.py), run `pytest` and `verify_docs_integrity.py`, then record verification in `SEC-2B-05-result.md` and [`00-master-report.md`](./00-master-report.md).

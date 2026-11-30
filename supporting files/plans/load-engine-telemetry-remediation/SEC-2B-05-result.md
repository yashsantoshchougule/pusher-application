# SEC-2B-05 - DLQ Is Write-Only & Leaks Query String (`load_engine.py:810-833`)

## Issue
- **ID:** `SEC-2B-05` (`Must Fix`, #5 in [Master Report](./00-master-report.md))
- **Symptom:**
  - `LoadEngine._finish_run` (`backend/core/load_engine.py:810-833`) wrote unsanitized `run_payload` (including raw `self.target_url` containing query string tokens/secrets) to `failed_persistence_dlq` when `save_run()` failed, and `database.py` DLQ writers lacked query-stripping sanitization.
  - `failed_persistence_dlq` schema columns (`retry_count`, `status`, `last_retry_at`, `idx_dlq_pending`) had no SQLite `db_replay_dlq` helper, no shared async `replay_pending_dlq` orchestrator, and no automatic replay pass during server lifecycle or persistence recovery.
- **Impact:** Persistence failures leaked runtime `target_query` parameters into SQLite/PostgreSQL DLQ storage, and queued failed run reports stayed stuck in `'pending'` forever instead of replaying automatically.

## How it occurred
- `prepare_run_record()` sanitized `target_url` inside `save_run`, leaving `run_payload` unmodified when the `except Exception` fallback path wrote to DLQ.
- Only `PostgresRepository` implemented `list_dlq` / `replay`, without SQLite replay parity or FastAPI lifespan / recovery replay execution.

## How it was solved
- **Plan:** [`SEC-2B-05-dlq-replay-and-query-redaction.md`](./SEC-2B-05-dlq-replay-and-query-redaction.md)
- **Defense-in-Depth DLQ Redaction (`backend/core/load_engine.py`, `backend/core/database.py`):**
  - Sanitized `dlq_payload` (`target_template`) before calling `db_record_dlq` / `repo.record_dlq`.
  - Added `_sanitize_dlq_payload(payload)` inside `database.py` (used by both `PostgresRepository.record_dlq` and `db_record_dlq`) stripping query strings from `target_url` as well as nested `step_metrics` and `failure_breakdown` paths.
- **Complete DLQ Replay Lifecycle (`backend/core/database.py`, `backend/core/load_engine.py`, `backend/main.py`):**
  - Added `db_replay_dlq` (SQLite parity with `'replayed'` / `'dead'` progression at 5 retries) and `replay_pending_dlq`.
  - Triggered best-effort bounded DLQ draining on persistence recovery in `LoadEngine._finish_run`, on FastAPI `lifespan` startup, and on a cleanly cancellable `60s` background loop during `lifespan`.

## Testing
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part1_database_and_migrations.py" "supporting files/testing/unit/test_part4_load_engine_and_breakers.py" -q` → **exit `0`**: `46 passed, 1 warning in 23.11s` (including `test_dlq_sanitizes_query_strings_and_replays_pending_to_dead_cap` and `test_load_engine_dlq_strips_target_query_and_recovers_on_next_save`).

## Result
- **Status:** `Resolved` across local SQLite, `LoadEngine` loopback persistence failure/recovery, and PostgreSQL mock repository tests.

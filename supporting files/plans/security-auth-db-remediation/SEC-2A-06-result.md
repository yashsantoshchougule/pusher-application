# SEC-2A-06 - `PostgresRepository` Parity & `target_service` Sync Holdovers

## Issue
- **ID:** `SEC-2A-06` (`Should Fix`, #6 in [Master Report](./00-master-report.md))
- **Symptom:**
  - `PostgresRepository` implemented `record_dlq` without `list_dlq` or `replay`.
  - `PostgresRepository.save_sandbox_target` omitted `project_name = EXCLUDED.project_name` on conflict update, returned `guard_id` instead of `user_id`, and lacked a general `save_active_target(sandbox_only=False)` method matching `db_save_active_target`.
  - `soft_delete_profile` and `db_soft_delete_profile` remained unused dead code in `backend/core/database.py`.
  - `async_burn_guard_id` in `backend/core/target_service.py` called synchronous `active_target()`, `PersistentGenerationsList._get_items()` omitted a Postgres short-circuit guard, and `async_generate_pusher_guard_file` raised `409 Conflict` when an already-expired (`> 48h`) Guard remained stored before `/api/target/status` or `/api/target/verify` cleared it (and `async_get_remaining_seconds()` returned early on unverified expired Guards).
- **Impact:** PostgreSQL parity gaps (`project_name` drift, missing DLQ inspection/replay), unnecessary sync SQLite holdovers inside async target revocation paths, and operators blocked with `409 Conflict` after a 48h Guard expired until they first triggered `/status` or `/kill`.

## How it occurred
- Incremental PostgreSQL migration (`Part 1`) left sandbox-only SQL and dead soft-delete helpers beside the newer tombstone/purge flow (`operator_deletions` + `purge_operator_data`).
- `target_service.py` retained a synchronous `active_target()` lookup inside `async_burn_guard_id` and did not expire stale `> 48h` Guards (`expires_at <= now`) at the start of `async_generate_pusher_guard_file` or unverified `async_get_remaining_seconds`.

## How it was solved
- **Plan:** [`SEC-2A-06-postgres-parity-and-target-sync-holdovers.md`](./SEC-2A-06-postgres-parity-and-target-sync-holdovers.md)
- **`PostgresRepository` Parity & Dead Code Cleanup (`backend/core/database.py`):**
  - Removed unused `PostgresRepository.soft_delete_profile` and `db_soft_delete_profile`.
  - Added `PostgresRepository.save_active_target(state, user_id, *, sandbox_only: bool = False)` updating `project_name = EXCLUDED.project_name`, guarding with `WHERE NOT $16::boolean OR active_target_state.guard_id IS NULL OR active_target_state.is_sandbox`, and returning `user_id`, with `save_sandbox_target` delegating with `sandbox_only=True`.
  - Added `PostgresRepository.list_dlq(status="pending", limit=100)` and `PostgresRepository.replay(limit=50, entity_id=None)` (replaying `"test_run"` entries idempotently via `save_run`, updating succeeded entries to `'replayed'`, and incrementing failures toward a `'dead'` cap at 5 retries).
- **Async Target Service & Auto-Expiry (`backend/core/target_service.py`):**
  - Updated `async_burn_guard_id` to await `async_active_target()`.
  - Guarded `PersistentGenerationsList._get_items()` with `if get_postgres_repository() is not None: return []` matching `PersistentRevokedSet` and `PersistentIssuedSet`.
  - Updated `async_get_remaining_seconds()` and `async_generate_pusher_guard_file()` to burn expired (`int(time.time()) >= expires_at`) verified or unverified Guards cleanly with `"EXPIRED_48H"` rather than leaving stale active state or returning `409 Conflict`.
- **Offline Test Fixture Isolation (`supporting files/testing/unit/test_part5_reports.py`):**
  - Isolated `supabase_url`, `supabase_publishable_key`, and cleared auth lookup cache inside `test_part5_reports.py` `client` fixture so mocked `TestClient` runs do not dispatch synthetic tokens to `.env` Supabase hosts.

## Testing
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit" -q` → **exit `0`**: `76 passed, 1 warning in 21.08s` (all Part 0–Part 5 tests including `test_postgres_repository_target_project_name_dlq_replay_and_dead_code_removed`, `test_expired_48h_guard_auto_burns_on_generate_instead_of_409`, and `test_async_burn_guard_id_uses_async_active_target_without_sqlite`).
- `node --test "supporting files/testing/unit/test_console.mjs"` → **exit `0`**: `17 passed, 0 failed`.
- `npm --prefix frontend run build` → **exit `0`**: `1542 modules transformed`, built cleanly in `3.73s` (`supabase-DNRf-bvf.js` `230.49 kB`, `index-DD0aolbX.js` `153.10 kB`, all chunks `< 500 kB`).
- `.venv\Scripts\python.exe "supporting files/testing/unit/verify_docs_integrity.py"` → **exit `0`**: `VERIFIED OK: 24 files, 103 production clauses, 5 palette tokens, all links valid.`

## Result
- **Status:** `Resolved` across local SQLite, async target lifecycle tests, and `PostgresRepository` SQL/mock test coverage (live Supabase Postgres DLQ/target round-trips still require hosted database credentials per [`deployment-and-recovery.md`](../../verification/deployment-and-recovery.md)).

# SEC-2A-06 — `PostgresRepository` Parity & `target_service` Sync Holdovers

**Priority:** Should Fix (#6 in [Master Report](./00-master-report.md))  
**Governing Clauses:** `103` Clauses `#25` (DLQ Persistence & Recovery), `#41` (Data Integrity), [`00-master-report.md`](./00-master-report.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **`PostgresRepository` Lacks `list_dlq` / `replay` & General `save_active_target(sandbox_only=False)` (`backend/core/database.py`):**
   - `PostgresRepository` implements `record_dlq(...)`, whereas only the local SQLite helper provides `db_list_dlq()`, leaving PostgreSQL without `list_dlq(...)` or `replay(...)` methods to inspect or drain `failed_persistence_dlq`.
   - `PostgresRepository.save_sandbox_target(...)` omits `project_name = EXCLUDED.project_name` in its `ON CONFLICT (user_id) DO UPDATE SET` clause (leaving stale `project_name` values on subsequent sandbox saves), uses `RETURNING guard_id` (which returns `None` when `guard_id` is unset), and lacks a unified `save_active_target(state, user_id, *, sandbox_only: bool = False)` method matching `db_save_active_target`.
2. **Unused `soft_delete_profile` / `db_soft_delete_profile` Dead Code (`backend/core/database.py`):**
   - `PostgresRepository.soft_delete_profile` and `db_soft_delete_profile` have zero callers anywhere in the codebase (`operator_deletions` + `purge_operator_data` / `soft_delete_runs` handle account deletion).
3. **Sync Holdovers & Expired `> 48h` Guard `409 Conflict` (`backend/core/target_service.py`):**
   - `async_burn_guard_id(...)` calls synchronous `active_target()` instead of `await async_active_target()`, which synchronously instantiates/loads SQLite when `target_scope` is unset and misses `PostgresRepository` state loading.
   - `PersistentGenerationsList._get_items()` lacks the `if get_postgres_repository() is not None: return []` guard present on `PersistentRevokedSet` and `PersistentIssuedSet`, causing accidental SQLite queries if accessed in PostgreSQL mode.
   - `async_generate_pusher_guard_file(...)` checks `if store.guard_id is not None:` and immediately raises `GuardActiveConflictError` (`409 Conflict`) even when that Guard's `expires_at` (`> 48h`) has already passed, unless `/api/target/status` or `/api/target/verify` happened to expire it first; additionally, `ActiveTargetStore.async_get_remaining_seconds()` returns early before expiring an unverified `> 48h` Guard.

---

## 2. Expected Behavior & Acceptance Criteria

1. `PostgresRepository` provides:
   - `list_dlq(status: str = "pending", limit: int = 100) -> list[dict[str, Any]]` ordered by `id ASC` with bounded `limit`.
   - `replay(*, limit: int = 50, entity_id: str | None = None) -> dict[str, int]` that loads pending `failed_persistence_dlq` rows, replays `"test_run"` payloads idempotently via `save_run(...)`, marks succeeded rows `'replayed'`, increments `retry_count` and promotes exhausted entries (`>= 5` retries) to `'dead'`, and returns `{"replayed": <int>, "failed": <int>}`.
   - `save_active_target(state: dict[str, Any], user_id: str, *, sandbox_only: bool = False) -> bool` updating `project_name = EXCLUDED.project_name`, guarding overwrites with `WHERE NOT $16::boolean OR active_target_state.guard_id IS NULL OR active_target_state.is_sandbox`, and returning `user_id` (`bool`), with `save_sandbox_target(...)` delegating to `save_active_target(..., sandbox_only=True)`.
2. Unused `soft_delete_profile` and `db_soft_delete_profile` are removed from `backend/core/database.py`.
3. `target_service.async_burn_guard_id(...)` awaits `async_active_target()`, and `PersistentGenerationsList._get_items()` short-circuits cleanly when `get_postgres_repository()` is active.
4. Expired Guards (`store.guard_id` set and `store.expires_at > 0` with `int(time.time()) >= store.expires_at`) auto-burn cleanly with reason `"EXPIRED_48H"` inside both `async_get_remaining_seconds()` and `async_generate_pusher_guard_file(...)`, unblocking fresh Guard generation without returning `409 Conflict`.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Update [`backend/core/database.py`](../../../backend/core/database.py):
   - Delete dead `PostgresRepository.soft_delete_profile` and `db_soft_delete_profile`.
   - Replace `PostgresRepository.save_sandbox_target` with `save_active_target(self, state, user_id, *, sandbox_only: bool = False) -> bool` (including `project_name = EXCLUDED.project_name`, `$16::boolean` guard, and `RETURNING user_id`), and have `save_sandbox_target` delegate with `sandbox_only=True`.
   - Add `PostgresRepository.list_dlq` and `PostgresRepository.replay` right alongside `record_dlq`.
2. Update [`backend/core/target_service.py`](../../../backend/core/target_service.py):
   - Switch `async_burn_guard_id` to `store = await async_active_target()`.
   - Add `if get_postgres_repository() is not None: return []` in `PersistentGenerationsList._get_items()`.
   - Ensure `async_get_remaining_seconds()` and `async_generate_pusher_guard_file()` auto-revoke expired (`int(time.time()) >= expires_at`) verified or unverified Guards with `"EXPIRED_48H"` instead of leaving stale active state or raising `409 Conflict`.
3. Add regression tests in:
   - [`test_part1_database_and_migrations.py`](../../testing/unit/test_part1_database_and_migrations.py): verify `save_active_target(sandbox_only=False / True)` includes `project_name = EXCLUDED.project_name`, `list_dlq`, `replay` (success + dead-letter exhaustion), and removal of dead `soft_delete_profile` helpers.
   - [`test_part3_target_verification_and_guard.py`](../../testing/unit/test_part3_target_verification_and_guard.py): verify expired `> 48h` Guards (both verified and unverified) auto-burn with `EXPIRED_48H` when generating a new Guard instead of returning `409 Conflict`, and `async_burn_guard_id` uses `await async_active_target()` without touching SQLite when `PostgresRepository` is active.
4. Run full verification (`verify_docs_integrity.py`, `node --test`, `pytest`, `npm --prefix frontend run build`) and record results in `SEC-2A-06-result.md` and `00-master-report.md`.

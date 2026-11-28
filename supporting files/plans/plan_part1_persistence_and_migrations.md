# Implementation Plan — Part 1: Multi-Tenant PostgreSQL Schema, Migrations & Persistence Layer

> Governed by [`operational_directive_research_and_verification.md`](../rules/operational_directive_research_and_verification.md), [`architecture_and_standards.md`](../rules/architecture_and_standards.md), [`team_collaboration.md`](../rules/team_collaboration.md), and [`production_readiness_103_clauses.md`](../rules/production_readiness_103_clauses.md) (`#1–#15`, `#22`, `#25`, `#49`, `#54`, `#84`).

---

## 1. Goal & Architectural Upgrades Over Prototype
Replace the prototype's single-node local SQLite file (`C:\yash\projects\pusher\backend\core\database.py`) with a **multi-tenant, pooled Supabase PostgreSQL persistence layer** (`asyncpg` + PgBouncer transaction-pooler safe) backed by reversible `up`/`down` SQL migrations:
1. **No `users.password_hash` Table (`#54`):** Authentication delegates exclusively to Supabase Auth; `user_profiles` serves as the multi-tenant operator root (`user_id`).
2. **Versioned Forward & Rollback SQL Migrations (`#4–#5`):** `migrations/versions/001_initial_schema.up.sql` & `.down.sql` tracked in `schema_migrations`.
3. **Concurrency, Atomicity & Row Locking (`#8–#10`):** `guard_generation_log` (`3/24h` quota), `issued_guards`, `revoked_guard_ids` (global permanent tombstone), and `active_target_state` updates run inside atomic transactions with `SELECT ... FOR UPDATE` row locks.
4. **Performance, Integrity & Soft Deletes (`#1–#3`, `#11–#15`, `#22`, `#25`):**
   - Composite index `(user_id, created_at DESC, run_id DESC) WHERE deleted_at IS NULL` on `test_runs`.
   - `UNIQUE` constraints, `FOREIGN KEY ... ON DELETE CASCADE` relations, UTC `TIMESTAMPTZ` columns, `deleted_at` soft deletes, `ON CONFLICT(run_id) DO NOTHING` idempotent `save_run`, and `failed_persistence_dlq` (`#25`).
   - Supabase-compatible RLS policies (`auth.uid()`) guarded safely so standard PostgreSQL containers also run the migration cleanly.
5. **Production Safety Guard:** Startup/pool initialization refuses SQLite or missing PostgreSQL `DATABASE_URL` when `PUSHER_MODE=production`, while keeping an isolated `tmp_path` SQLite adapter strictly for `PUSHER_MODE=local_dev` unit testing.

---

## 2. Planned Files
* `migrations/versions/001_initial_schema.up.sql` & `001_initial_schema.down.sql`
* `backend/core/config.py` (mode, PostgreSQL pool, and fail-fast DB config validation)
* `backend/core/request_owner.py` (`ContextVar` operator isolation)
* `backend/core/db_pool.py` (bounded `asyncpg` pool with `statement_cache_size=0` for PgBouncer transaction mode & `command_timeout=10.0`)
* `backend/core/migrations.py` (transactional up/down SQL runner with `schema_migrations` ledger)
* `backend/core/db_async.py` (non-blocking thread offload preserving `request_owner` ContextVar for local fallback)
* `backend/core/database.py` (unified multi-tenant async repository supporting PostgreSQL primary + `local_dev` SQLite fallback, shared URL/journey sanitization, DLQ recording, and transactional guard quota locking)
* `supporting files/testing/unit/test_part1_database_and_migrations.py` (migrations parity, prod SQLite refusal, `asyncpg` pool/PgBouncer config, `FOR UPDATE` transactional guard race tests, multi-tenant isolation, soft deletes, cursor pagination, DLQ, and clause `#54` compliance)

---

## 3. Verification Gates
1. `py "supporting files/testing/unit/verify_docs_integrity.py"` → exit `0`
2. `uv run python -m pytest "supporting files/testing/unit" -q` → all Part 0 + Part 1 tests pass (`0` failures)
3. `uv run python -m pip_audit -r backend/requirements.txt` → `0` CVEs

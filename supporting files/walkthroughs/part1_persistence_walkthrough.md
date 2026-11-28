# Walkthrough — Part 1: Multi-Tenant PostgreSQL Schema, Migrations & Persistence

## 1. Deliverables Created
* **Blueprint:** [`plan_part1_persistence_and_migrations.md`](../plans/plan_part1_persistence_and_migrations.md).
* **Reversible SQL Migrations:**
  - [`001_initial_schema.up.sql`](../../migrations/versions/001_initial_schema.up.sql) — 10 tables (`user_profiles`, `active_target_state`, `guard_generation_log`, `issued_guards`, `revoked_guard_ids`, `traffic_config`, `journey_configs`, `journey_steps`, `test_runs`, `failed_persistence_dlq`) with `ON DELETE CASCADE` FKs, `CHECK (ram >= 51)`, partial composite index `idx_test_runs_owner_order`, `deleted_at TIMESTAMPTZ` soft deletes, Supabase RLS policies, and zero local `password_hash` storage.
  - [`001_initial_schema.down.sql`](../../migrations/versions/001_initial_schema.down.sql) — Reverse FK-safe rollback.
* **Pool, Config & Multi-Tenant Repository:**
  - [`config.py`](../../backend/core/config.py) — Cgroup v1/v2 + `psutil` container RAM bounds (`min * 0.75 <= 4096 MB`) and fail-fast production DB/mode guards.
  - [`db_pool.py`](../../backend/core/db_pool.py) & [`migrations.py`](../../backend/core/migrations.py) — Bounded `asyncpg` pool (`statement_cache_size=0` for Supabase PgBouncer transaction mode) and transactional `schema_migrations` runner.
  - [`request_owner.py`](../../backend/core/request_owner.py), [`db_async.py`](../../backend/core/db_async.py), [`db_shared.py`](../../backend/core/db_shared.py), and [`database.py`](../../backend/core/database.py) — `PostgresRepository` (`SELECT ... FOR UPDATE` + `pg_advisory_xact_lock` atomic `3/24h` guard issuance, permanent `revoked_guard_ids` tombstone, `< 25 KB` cursor pagination, soft deletes, cascade purge, DLQ) + `local_dev` SQLite unit-test adapter.
* **Test Suite:** [`test_part1_database_and_migrations.py`](../testing/unit/test_part1_database_and_migrations.py).

## 2. Verification Summary
* `verify_docs_integrity.py` passed (`exit 0`).
* `uv run python -m pytest "supporting files/testing/unit" -q` → `14 passed` (`5` Part 0 + `9` Part 1 tests).
* `uv run python -m pip_audit -r backend/requirements.txt` → `No known vulnerabilities found`.

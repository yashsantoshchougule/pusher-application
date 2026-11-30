# SEC-2A-05 — Asyncpg + `?sslmode=verify-full` Pool Trap

**Priority:** Must Fix (#5 in [Master Report](./00-master-report.md))  
**Governing Clauses:** `103` Clauses `#3` (Connection Pooling), `#75` (TLS/SSL Enforcement), [`00-master-report.md`](./00-master-report.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **`.env.example` Prescribes `?sslmode=verify-full`, Which Fails on Clean Linux/Windows Containers:**
   - `.env.example` recommends `DATABASE_URL=...?sslmode=verify-full` for Supabase PgBouncer connections.
   - **Root Cause:** `asyncpg 0.32.0` (`asyncpg/connect_utils.py`) does **not** fall back to OS CA bundles or `certifi` when `sslmode=verify-full` or `verify-ca` is specified in `dsn`. When `sslrootcert`, `PGSSLROOTCERT`, and `~/.postgresql/root.crt` are all absent (e.g. Docker `python:3.12-slim-bookworm` containers or fresh Windows dev environments), `asyncpg.create_pool(dsn=...)` raises `ClientConfigurationError: root certificate file "~/.postgresql/root.crt" does not exist or cannot be accessed`.
   - `Dockerfile` (`python:3.12-slim-bookworm`) also omits the `ca-certificates` package for OS trust store readiness.

---

## 2. Expected Behavior & Acceptance Criteria

1. When `DATABASE_URL` specifies `sslmode=verify-full` or `verify-ca` (or `PGSSLMODE`) **and** no explicit `sslrootcert` / `PGSSLROOTCERT` / `~/.postgresql/root.crt` exists, `db_pool.init_pg_pool` supplies a strict `ssl.SSLContext` (`verify_mode = CERT_REQUIRED`, `check_hostname = (sslmode == "verify-full")`) backed by OS CAs and `certifi`.
2. When `sslrootcert`, `PGSSLROOTCERT`, or `~/.postgresql/root.crt` *is* present, `db_pool` preserves `asyncpg`'s native certificate handling (`ssl=None`) so custom pinned CAs (`sslcert`/`sslkey`/`sslcrl`) still apply verbatim.
3. Never downgrades `verify-full` or `verify-ca` to `CERT_NONE` or `check_hostname=False` for `verify-full`.
4. `Dockerfile` installs `ca-certificates` cleanly in the `backend` image stage.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Add `_resolve_pg_ssl(dsn: str) -> ssl.SSLContext | None` to `backend/core/db_pool.py` and pass `ssl=ssl_ctx` into `asyncpg.create_pool(...)` when non-None.
2. Install `ca-certificates` inside the `backend` image stage in `Dockerfile` (minimal `--no-install-recommends` with apt list cleanup).
3. Add tests in `supporting files/testing/unit/test_part1_database_and_migrations.py` proving:
   - Missing `~/.postgresql/root.crt` + `?sslmode=verify-full` produces a strict `CERT_REQUIRED` / `check_hostname=True` `SSLContext` (`check_hostname=False` for `verify-ca`).
   - `asyncpg.connect_utils._parse_connect_dsn_and_args(dsn=..., ssl=ssl_ctx)` accepts the pool arguments cleanly without raising `ClientConfigurationError`.
   - Explicit `sslrootcert` / `PGSSLROOTCERT` leaves `ssl` unset (`None`) so native custom CA files remain respected.
4. Run `verify_docs_integrity.py`, `pytest`, and `node --test`.

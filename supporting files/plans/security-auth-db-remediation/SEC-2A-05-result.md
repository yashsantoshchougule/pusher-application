# SEC-2A-05 - Asyncpg + `?sslmode=verify-full` Pool Trap

## Issue
- **ID:** `SEC-2A-05` (`Must Fix`, #5 in [Master Report](./00-master-report.md))
- **Symptom:** `.env.example` instructs operators to configure Supabase PgBouncer with `?sslmode=verify-full`, yet `db_pool.init_pg_pool` passed `dsn` verbatim to `asyncpg.create_pool`, which fails with `ClientConfigurationError: root certificate file "~/.postgresql/root.crt" does not exist or cannot be accessed` whenever `sslrootcert`, `PGSSLROOTCERT`, and `~/.postgresql/root.crt` are absent.
- **Impact:** Clean containers (`Dockerfile` `python:3.12-slim-bookworm`) and fresh environments following `.env.example` could not boot against `?sslmode=verify-full` / `verify-ca` PostgreSQL URLs.

## How it occurred
- `asyncpg 0.32.0` (`asyncpg/connect_utils.py`) does not load the system or `certifi` trust stores on `sslmode=verify-full` unless an explicit `ssl.SSLContext` is passed or `~/.postgresql/root.crt` / `PGSSLROOTCERT` / `sslrootcert` exists on disk. `Dockerfile` also omitted the OS `ca-certificates` package.

## How it was solved
- **Plan:** [`SEC-2A-05-asyncpg-ssl-verify-full.md`](./SEC-2A-05-asyncpg-ssl-verify-full.md)
- **Strict TLS Fallback (`backend/core/db_pool.py`):** Added `_resolve_pg_ssl(dsn)` which checks `sslmode` (DSN query or `PGSSLMODE`); when `verify-full` or `verify-ca` is requested without explicit `sslrootcert` / `PGSSLROOTCERT` / `~/.postgresql/root.crt`, it builds a strict `ssl.SSLContext` (`TLSv1_2+`, `CERT_REQUIRED`, `check_hostname = (sslmode == "verify-full")`) backed by OS CAs and `certifi.where()`. Custom `sslrootcert` / `~/.postgresql/root.crt` environments retain native `asyncpg` handling (`ssl=None`).
- **Container Image (`Dockerfile`):** Installed `ca-certificates` (`--no-install-recommends`, apt lists cleaned) in the `backend` stage.

## Testing
- `.venv\Scripts\python.exe "supporting files/testing/unit/verify_docs_integrity.py"` → **exit `0`**: `VERIFIED OK: 24 files, 103 production clauses, 5 palette tokens, all links valid.`
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part1_database_and_migrations.py"` → **exit `0`**: `17 passed in 0.83s` (`test_asyncpg_verify_full_builds_strict_ssl_context_without_root_crt` directly confirms baseline `asyncpg` `ClientConfigurationError` without `~/.postgresql/root.crt` and clean `_parse_connect_arguments` resolution with `_resolve_pg_ssl`).

## Result
- **Status:** `Resolved` in local verification (live Supabase `?sslmode=verify-full` pool handshake requires hosted credentials per [`deployment-and-recovery.md`](../../verification/deployment-and-recovery.md)).

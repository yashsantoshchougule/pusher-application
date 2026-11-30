"""Part 1 automated verification: migrations, PostgreSQL pool, concurrency locks, isolation, and DLQ."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import time

import pytest

from backend.core import config as cfg_mod
from backend.core import database as db_mod
from backend.core import db_pool
from backend.core.db_async import run_db_read, run_db_write
from backend.core.db_shared import GuardActiveConflictError, GuardIdentifierConflictError, GuardQuotaExceededError, LoadTestQuotaExceededError
from backend.core.migrations import apply_pg_migrations, list_migration_pairs, rollback_pg_migration
from backend.core.request_owner import request_owner

ROOT = Path(__file__).resolve().parents[3]


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakePgConnection:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple]] = []
        self.applied_versions: set[str] = set()
        self.fetchrow_results: list[dict | None] = []
        self.fetchval_results: list[object] = []
        self.fetch_results: list[list[dict]] = []

    def transaction(self) -> _FakeTx:
        return _FakeTx()

    async def execute(self, query: str, *args):
        self.executed.append((query, args))
        if "INSERT INTO schema_migrations" in query and args:
            self.applied_versions.add(str(args[0]))
        elif "DELETE FROM schema_migrations" in query and args:
            self.applied_versions.discard(str(args[0]))
        return "UPDATE 1"

    async def fetch(self, query: str, *args):
        self.executed.append((query, args))
        if "SELECT version FROM schema_migrations" in query:
            return [{"version": v} for v in sorted(self.applied_versions)]
        if self.fetch_results:
            return self.fetch_results.pop(0)
        return []

    async def fetchrow(self, query: str, *args):
        self.executed.append((query, args))
        if self.fetchrow_results:
            return self.fetchrow_results.pop(0)
        return None

    async def fetchval(self, query: str, *args):
        self.executed.append((query, args))
        if "SELECT 1 FROM schema_migrations" in query and args:
            return 1 if str(args[0]) in self.applied_versions else None
        if self.fetchval_results:
            return self.fetchval_results.pop(0)
        return 0


class _AcquireCtx:
    def __init__(self, conn: _FakePgConnection) -> None:
        self.conn = conn

    async def __aenter__(self) -> _FakePgConnection:
        return self.conn

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


class _FakePgPool:
    def __init__(self, conn: _FakePgConnection | None = None) -> None:
        self.conn = conn or _FakePgConnection()
        self.closed = False

    def acquire(self, timeout: float | None = None) -> _AcquireCtx:
        return _AcquireCtx(self.conn)

    async def close(self) -> None:
        self.closed = True


@pytest.fixture()
def isolated_local_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_pusher.db"
    monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "local_dev")
    monkeypatch.setattr(cfg_mod.settings, "database_url", "")
    monkeypatch.setattr(cfg_mod.settings, "database_path", db_file)
    db_mod.init_local_sqlite_tables()
    return db_file


def test_contact_email_migration_up_down_and_upgrade_existing_profile(isolated_local_db) -> None:
    migration = next(pair for pair in list_migration_pairs() if pair.version == "005_profile_contact_email")
    db_mod.db_save_profile("existing-owner", {"email": "existing@example.com", "full_name": "Existing profile"})
    conn = db_mod.get_sqlite_connection()
    try:
        conn.execute(migration.down_path.read_text(encoding="utf-8"))
        conn.execute(migration.up_path.read_text(encoding="utf-8"))
        assert conn.execute("SELECT contact_email FROM user_profiles").fetchone()[0] == ""
        conn.execute(migration.down_path.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    db_mod.init_local_sqlite_tables()
    profile = db_mod.db_get_profile("existing-owner")
    assert profile["contact_email"] == "" and profile["full_name"] == "Existing profile"

    default_cfg = db_mod.db_get_traffic_config("existing-owner")
    assert default_cfg["p95_warn_only"] == 1
    cfg = db_mod.db_save_traffic_config({"ram_limit_mb": 500, "virtual_users": 200, "browser_simulation": True, "p95_warn_only": False}, "existing-owner")
    assert cfg["browser_simulation"] == 1 and cfg["p95_warn_only"] == 0
    db_mod.db_save_run(
        {
            "run_id": "browser-sim-run-1",
            "target_url": "https://example.invalid/app",
            "mode": "steady_crowd",
            "target_vus": 200,
            "peak_vus": 200,
            "duration_sec": 30,
            "elapsed_sec": 30,
            "peak_rps": 100,
            "avg_rps": 90,
            "p95_ms": 42.0,
            "error_pct": 0.0,
            "total_requests": 2700,
            "status_2xx": 2700,
            "status_429": 0,
            "status_5xx": 0,
            "bytes_discarded_mb": 12.5,
            "ram_mb": 120.0,
            "verdict": "PASSED",
            "status_label": "PASSED (Completed)",
            "knee_vus": 200,
            "knee_rps": 100,
            "knee_p95_ms": 42.0,
            "browser_simulation": True,
        },
        "existing-owner",
    )
    saved_run = db_mod.db_get_run("browser-sim-run-1", "existing-owner")
    assert saved_run is not None and bool(saved_run["browser_simulation"]) is True


def test_migration_001_up_down_parity_and_clauses() -> None:
    pairs = list_migration_pairs()
    assert len(pairs) >= 1
    first = pairs[0]
    assert first.version == "001_initial_schema"

    up_sql = first.up_path.read_text(encoding="utf-8")
    down_sql = first.down_path.read_text(encoding="utf-8")

    created_tables = re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+)", up_sql, flags=re.IGNORECASE)
    dropped_tables = re.findall(r"DROP TABLE IF EXISTS\s+([a-z_]+)", down_sql, flags=re.IGNORECASE)

    assert set(created_tables) == {
        "user_profiles",
        "active_target_state",
        "guard_generation_log",
        "issued_guards",
        "revoked_guard_ids",
        "traffic_config",
        "journey_configs",
        "journey_steps",
        "test_runs",
        "failed_persistence_dlq",
    }
    assert dropped_tables == list(reversed(created_tables))
    # Clause #54: Never store home-rolled password hashes or local users table in DDL
    up_ddl = re.sub(r"--[^\n]*", "", up_sql).lower()
    assert "password_hash" not in up_ddl
    assert "users" not in created_tables
    # Clause #1, #13, #15, RLS
    assert "idx_test_runs_owner_order" in up_sql
    assert "deleted_at TIMESTAMPTZ" in up_sql
    assert "ENABLE ROW LEVEL SECURITY" in up_sql
    assert "default_ram_ceiling_mb >= 51" in up_sql


@pytest.mark.asyncio
async def test_migration_runner_applies_and_rolls_back_idempotently() -> None:
    conn = _FakePgConnection()
    applied = await apply_pg_migrations(conn)
    assert applied == [pair.version for pair in list_migration_pairs()]
    assert "pg_advisory_xact_lock" in conn.executed[0][0]
    # Second run skips already applied version
    assert await apply_pg_migrations(conn) == []
    if len(applied) > 1:
        with pytest.raises(ValueError, match="newer migrations"):
            await rollback_pg_migration(conn, applied[0])

    for version in reversed(applied):
        assert await rollback_pg_migration(conn, version) is True
        assert await rollback_pg_migration(conn, version) is False


def test_production_mode_rejects_sqlite_and_missing_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    bad_empty = cfg_mod.Settings(PUSHER_MODE="production", DATABASE_URL="")
    with pytest.raises(RuntimeError, match="PostgreSQL DATABASE_URL"):
        cfg_mod.validate_database_settings(bad_empty)

    bad_sqlite = cfg_mod.Settings(PUSHER_MODE="production", DATABASE_URL="sqlite:///local.db")
    with pytest.raises(RuntimeError, match="PostgreSQL DATABASE_URL"):
        cfg_mod.validate_database_settings(bad_sqlite)

    bad_offline = cfg_mod.Settings(
        PUSHER_MODE="production",
        DATABASE_URL="postgresql://postgres:pw@db.example.com:6543/postgres",
        PUSHER_OFFLINE_DEV=True,
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_JWKS_URL="https://example.supabase.co/auth/v1/.well-known/jwks.json",
    )
    with pytest.raises(RuntimeError, match="PUSHER_OFFLINE_DEV=true"):
        cfg_mod.validate_runtime_settings(bad_offline)

    monkeypatch.setattr(cfg_mod.settings, "pusher_mode", "production")
    with pytest.raises(RuntimeError, match="SQLite persistence is strictly prohibited"):
        db_mod.get_sqlite_connection()


@pytest.mark.parametrize("database_url", ("", "sqlite:///local.db"))
def test_hosted_local_launch_requires_postgres(database_url: str) -> None:
    cfg = cfg_mod.Settings(PUSHER_MODE="local_dev", PUSHER_REQUIRE_POSTGRES=True, DATABASE_URL=database_url)
    with pytest.raises(RuntimeError, match="Set DATABASE_URL"):
        cfg_mod.validate_database_settings(cfg)


@pytest.mark.parametrize("placeholder", ("[YOUR-DATABASE-PASSWORD]", "%5BYOUR-PASSWORD%5D", "your-db-password"))
def test_database_url_rejects_placeholder_before_connecting(placeholder: str) -> None:
    cfg = cfg_mod.Settings(PUSHER_MODE="local_dev", DATABASE_URL=f"postgresql://postgres:{placeholder}@db.example.test/postgres")
    with pytest.raises(RuntimeError, match="database password placeholder"):
        cfg_mod.validate_database_settings(cfg)


@pytest.mark.asyncio
async def test_asyncpg_pool_pgbouncer_configuration_and_ping(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_kwargs: dict[str, object] = {}
    fake_pool = _FakePgPool()
    fake_pool.conn.fetchval_results.append(1)

    async def fake_create_pool(**kwargs):
        captured_kwargs.update(kwargs)
        return fake_pool

    monkeypatch.setattr(db_pool.asyncpg, "create_pool", fake_create_pool)
    cfg = cfg_mod.Settings(
        PUSHER_MODE="production",
        DATABASE_URL="postgresql://postgres.ref:pw@aws-0-ap.pooler.supabase.com:6543/postgres",
        DB_POOL_MIN_SIZE=3,
        DB_POOL_MAX_SIZE=18,
    )
    await db_pool.close_pg_pool()
    pool = await db_pool.init_pg_pool(cfg)
    assert pool is fake_pool
    assert captured_kwargs["statement_cache_size"] == 0
    assert captured_kwargs["min_size"] == 3
    assert captured_kwargs["max_size"] == 18
    assert captured_kwargs["command_timeout"] == 10.0
    assert "ssl" not in captured_kwargs
    assert await db_pool.ping_pg_pool(pool) is True
    await db_pool.close_pg_pool()
    assert fake_pool.closed is True


@pytest.mark.asyncio
async def test_asyncpg_verify_full_builds_strict_ssl_context_without_root_crt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ssl
    from asyncpg import connect_utils

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("PGSSLROOTCERT", raising=False)
    monkeypatch.setattr(db_pool.Path, "home", classmethod(lambda cls: tmp_path))

    dsn_full = "postgresql://postgres.ref:pw@aws-0-ap.pooler.supabase.com:6543/postgres?sslmode=verify-full"
    dsn_ca = "postgresql://postgres.ref:pw@aws-0-ap.pooler.supabase.com:6543/postgres?sslmode=verify-ca"

    parse_defaults = dict(
        host=None, port=None, user=None, password=None, passfile=None, database=None,
        command_timeout=10.0, statement_cache_size=0, max_cached_statement_lifetime=300,
        max_cacheable_statement_size=1024 * 15, direct_tls=None, server_settings=None,
        target_session_attrs=None, krbsrvname=None, gsslib=None, service=None, servicefile=None,
    )

    # Without fallback, asyncpg rejects ?sslmode=verify-full when ~/.postgresql/root.crt is missing
    with pytest.raises(db_pool.asyncpg.ClientConfigurationError, match="root.crt"):
        connect_utils._parse_connect_arguments(dsn=dsn_full, ssl=None, **parse_defaults)

    captured_kwargs: dict[str, object] = {}
    fake_pool = _FakePgPool()

    async def fake_create_pool(**kwargs):
        captured_kwargs.update(kwargs)
        return fake_pool

    monkeypatch.setattr(db_pool.asyncpg, "create_pool", fake_create_pool)
    cfg = cfg_mod.Settings(PUSHER_MODE="production", DATABASE_URL=dsn_full)
    await db_pool.close_pg_pool()
    await db_pool.init_pg_pool(cfg)
    ssl_ctx = captured_kwargs.get("ssl")
    assert isinstance(ssl_ctx, ssl.SSLContext)
    assert ssl_ctx.verify_mode == ssl.CERT_REQUIRED
    assert ssl_ctx.check_hostname is True
    await db_pool.close_pg_pool()

    # Parsed cleanly by asyncpg without ClientConfigurationError
    _addrs, params, _ = connect_utils._parse_connect_arguments(dsn=dsn_full, ssl=ssl_ctx, **parse_defaults)
    assert params.ssl is ssl_ctx

    ca_ctx = db_pool._resolve_pg_ssl(dsn_ca)
    assert isinstance(ca_ctx, ssl.SSLContext)
    assert ca_ctx.verify_mode == ssl.CERT_REQUIRED
    assert ca_ctx.check_hostname is False

    # Explicit sslrootcert delegates cleanly back to asyncpg
    assert db_pool._resolve_pg_ssl(dsn_full + "&sslrootcert=/etc/ssl/supabase.crt") is None


@pytest.mark.asyncio
async def test_postgres_repository_uses_row_locking_and_atomic_guard_burn() -> None:
    conn = _FakePgConnection()
    conn.fetchval_results.append(1)  # 1 existing generation -> second succeeds
    conn.fetchval_results.extend(["PG-NEW-1", "PG-NEW-1"])
    repo = db_mod.PostgresRepository(_FakePgPool(conn))

    used = await repo.issue_guard_atomically(
        user_id="supabase:alice",
        guard_id="PG-NEW-1",
        creator_device_hash="devhash1",
        generated_at=1000.0,
        expires_at=173800.0,
        target_state={"target_url": "https://api.example.com/health?token=secret", "project_name": "Alpha"},
        previous_guard_id="PG-OLD-0",
    )
    assert used == 2
    sql_joined = "\n".join(q for q, _ in conn.executed)
    assert "FOR UPDATE" in sql_joined
    assert "pg_advisory_xact_lock" in sql_joined
    assert "INSERT INTO revoked_guard_ids" in sql_joined
    # Query string stripped from persisted target_url
    active_args = [args for q, args in conn.executed if "INSERT INTO active_target_state" in q][0]
    assert active_args[1] == "https://api.example.com/health"
    assert active_args[3] is True


@pytest.mark.asyncio
async def test_postgres_repository_save_run_pagination_dlq_and_purge() -> None:
    conn = _FakePgConnection()
    conn.fetchrow_results.append({"run_id": "RUN-PG-1", "user_id": "supabase:alice"})
    conn.fetch_results.append([
        {"run_id": "RUN-PG-2", "created_at": 200.0},
        {"run_id": "RUN-PG-1", "created_at": 100.0},
    ])
    conn.fetchval_results.append(42)
    repo = db_mod.PostgresRepository(_FakePgPool(conn))

    saved = await repo.save_run(
        {"run_id": "RUN-PG-1", "target_url": "https://api.example.com?token=abc", "guard_id": "PG-1"},
        "supabase:alice",
    )
    assert saved["run_id"] == "RUN-PG-1"

    page = await repo.list_runs_page("supabase:alice", limit=1)
    assert len(page["runs"]) == 1
    assert page["next_cursor"] == json.dumps([200.0, "RUN-PG-2"])

    dlq_id = await repo.record_dlq("test_run", "RUN-ERR", "supabase:alice", {"a": 1}, "db timeout")
    assert dlq_id == 42

    purged = await repo.purge_operator_data("supabase:alice")
    assert purged is True
    assert any("DELETE FROM user_profiles WHERE user_id = $1" in q for q, _ in conn.executed)


def test_local_db_concurrent_guard_quota_and_burn_registry(isolated_local_db: Path) -> None:
    def attempt(idx: int) -> str:
        try:
            db_mod.db_issue_guard_atomically(
                user_id=f"supabase:alice-{idx}",
                guard_id=f"PG-ALICE-{idx}",
                creator_device_hash="dev-alice",
                generated_at=time.time(),
                expires_at=time.time() + 172800,
                target_state={"target_url": "https://example.com", "project_name": "Demo"},
            )
            return "ok"
        except GuardQuotaExceededError:
            return "quota"

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(attempt, range(6)))

    assert outcomes.count("ok") == 3
    assert outcomes.count("quota") == 3
    assert db_mod.db_get_daily_generations_count("dev-alice", time.time() - 86400, "supabase:alice") == 3


def test_local_load_start_quota_serializes_and_expires(isolated_local_db, monkeypatch):
    now = time.time()
    monkeypatch.setattr(db_mod.time, "time", lambda: now)
    owner = "supabase:quota-owner"

    def attempt(i):
        try:
            return db_mod.db_reserve_load_start(owner, f"test-{i}", "quota-guard")
        except LoadTestQuotaExceededError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(8))) == 5
    assert db_mod.db_reserve_load_start("supabase:other", "other-test", "quota-guard")

    db_mod.init_local_sqlite_tables()
    with pytest.raises(LoadTestQuotaExceededError) as blocked:
        db_mod.db_reserve_load_start(owner, "blocked", "quota-guard")
    assert blocked.value.retry_after == 86_400
    now += 86_400
    db_mod.db_burn_guard("quota-guard", "MANUAL_USER_KILL")
    assert not db_mod.db_reserve_load_start(owner, "revoked-before-start", "quota-guard")
    assert db_mod.db_reserve_load_start(owner, "after-window", "new-guard")


def test_local_load_start_quota_backfills_archived_reports(isolated_local_db):
    owner = "supabase:legacy-quota"
    for i in range(5):
        db_mod.db_save_run({"run_id": f"legacy-run-{i}", "target_url": "https://example.invalid"}, owner)
    db_mod.db_save_run({"run_id": "old-run", "created_at": time.time() - 90_000}, owner)
    assert db_mod.db_soft_delete_runs(owner) == 6
    conn = db_mod.get_sqlite_connection()
    try:
        with conn:
            conn.execute("DROP TABLE load_test_starts;")
    finally:
        conn.close()
    db_mod.init_local_sqlite_tables()
    conn = db_mod.get_sqlite_connection()
    try:
        assert conn.execute("SELECT COUNT(*) FROM load_test_starts WHERE user_id = ?;", (owner,)).fetchone()[0] == 5
    finally:
        conn.close()
    with pytest.raises(LoadTestQuotaExceededError):
        db_mod.db_reserve_load_start(owner, "blocked-after-upgrade", "quota-guard")


def test_current_guard_changes_are_conditional(isolated_local_db: Path) -> None:
    owner = "supabase:alice"

    def issue(guard_id: str) -> None:
        now = time.time()
        db_mod.db_issue_guard_atomically(
            user_id=owner,
            guard_id=guard_id,
            creator_device_hash="device",
            generated_at=now,
            expires_at=now + 172800,
            target_state={"target_url": "https://example.com"},
        )

    def attempt(guard_id: str) -> str | None:
        try:
            issue(guard_id)
        except GuardActiveConflictError:
            return None
        return guard_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [result for result in pool.map(attempt, ["PG-A", "PG-B"]) if result]
    assert len(winners) == 1
    first = winners[0]
    db_mod.db_update_active_project_name("Current name", owner)
    assert db_mod.db_verify_current_guard(owner, first, "https://example.com/new?query=short", "host-a")
    assert not db_mod.db_verify_current_guard(owner, first, "https://example.com/old", "host-b")
    db_mod.db_burn_guard(first, "MANUAL_USER_KILL")
    assert not db_mod.db_verify_current_guard(owner, first, "https://example.com", "host-a")
    db_mod.db_clear_current_guard(owner, first, "MANUAL_USER_KILL")
    with pytest.raises(GuardIdentifierConflictError):
        issue(first)
    issue("PG-REPLACEMENT")
    db_mod.db_clear_current_guard(owner, first, "MANUAL_USER_KILL")
    current = db_mod.db_get_active_target(owner)
    assert current["guard_id"] == "PG-REPLACEMENT"
    assert current["project_name"] == "Current name"


def test_multi_tenant_isolation_journeys_pagination_soft_delete_and_dlq(isolated_local_db: Path) -> None:
    # 1. Profile floor & tenant separation
    alice_prof = db_mod.db_save_profile("supabase:alice", {"email": "alice@example.com", "default_ram_ceiling_mb": 10})
    bob_prof = db_mod.db_save_profile("supabase:bob", {"email": "bob@example.com", "default_ram_ceiling_mb": 900})
    assert alice_prof["default_ram_ceiling_mb"] == 51
    assert bob_prof["default_ram_ceiling_mb"] == 900

    # 2. Journey privacy: raw secret headers/body stripped, safe template kept
    saved_j = db_mod.db_save_journey(
        True,
        [{
            "name": "Login",
            "method": "POST",
            "path": "/api/login?secret=123#frag",
            "headers": {"Authorization": "Bearer secret_raw_token", "Content-Type": "application/json"},
            "body": {"password": "hunter2"},
            "expected_status": 200,
        }],
        "supabase:alice",
    )
    assert saved_j["steps"][0]["path"] == "/api/login"
    assert saved_j["steps"][0]["headers"] == {"Content-Type": "application/json"}
    assert saved_j["steps"][0]["required_headers"] == ["Authorization"]
    assert saved_j["steps"][0]["requires_body"] is True
    assert saved_j["steps"][0]["requires_query"] is True
    assert db_mod.db_get_journey("supabase:bob")["steps"] == []

    # 3. Cursor pagination (< 25 KB), idempotent save_run, cross-tenant protection, and soft delete
    base_ts = 1_700_000_000.0
    for i in range(15):
        db_mod.db_save_run(
            {
                "run_id": f"RUN-{i:02d}",
                "target_url": "https://api.example.com/items?secret=1",
                "guard_id": "PG-1",
                "mode": "step_ramp",
                "created_at": base_ts + i,
                "timeseries": [{"t": 1, "vus": 10, "rps": 50, "p95_ms": 12.0, "error_pct": 0.0}] * 200,
            },
            "supabase:alice",
        )
    # Cross-tenant collision rejected
    with pytest.raises(ValueError, match="different operator"):
        db_mod.db_save_run({"run_id": "RUN-00", "guard_id": "PG-1"}, "supabase:bob")

    page1 = db_mod.db_list_runs_page("supabase:alice", limit=10)
    assert len(page1["runs"]) == 10
    assert page1["next_cursor"] is not None
    assert len(json.dumps(page1).encode("utf-8")) < 25 * 1024
    assert "timeseries_json" not in page1["runs"][0]

    page2 = db_mod.db_list_runs_page("supabase:alice", limit=10, cursor=page1["next_cursor"])
    assert len(page2["runs"]) == 5
    assert page2["next_cursor"] is None

    with pytest.raises(ValueError, match="Invalid history cursor"):
        db_mod.db_list_runs_page("supabase:alice", cursor="not-valid-json")

    # 4. Soft delete hides runs, account purge cascades child tables while retaining global guard burn tombstone
    db_mod.db_burn_guard("PG-TOMB-1", "MANUAL_KILL", creator_device_hash="dev-alice")
    assert db_mod.db_soft_delete_runs("supabase:alice") == 15
    assert db_mod.db_list_runs_page("supabase:alice")["runs"] == []
    assert db_mod.db_purge_operator_data("supabase:alice") is True
    assert db_mod.db_is_guard_burned("PG-TOMB-1") is not None

    # 5. DLQ recording
    dlq_id = db_mod.db_record_dlq("test_run", "RUN-ERR", "supabase:bob", {"k": "v"}, "timeout")
    assert dlq_id >= 1
    assert len(db_mod.db_list_dlq()) == 1


@pytest.mark.asyncio
async def test_db_async_preserves_request_owner_contextvar(isolated_local_db: Path) -> None:
    token = request_owner.set("supabase:ctx-user")
    try:
        saved = await run_db_write(
            db_mod.db_save_traffic_config,
            {"mode": "sudden_rush", "ram_limit_mb": 256, "virtual_users": 50, "request_timeout_sec": 7.5},
            request_owner.get(),
        )
        assert saved["request_timeout_sec"] == 7.5
        fetched = await run_db_read(db_mod.db_get_traffic_config, request_owner.get())
        assert fetched["mode"] == "sudden_rush"
        assert fetched["ram_limit_mb"] == 256
    finally:
        request_owner.reset(token)


@pytest.mark.asyncio
async def test_postgres_repository_target_project_name_dlq_replay_and_dead_code_removed() -> None:
    assert not hasattr(db_mod.PostgresRepository, "soft_delete_profile")
    assert not hasattr(db_mod, "db_soft_delete_profile")

    conn = _FakePgConnection()
    conn.fetchval_results.extend(["supabase:alice", None])
    conn.fetch_results.extend([
        [{"id": 7, "entity_type": "test_run", "entity_id": "RUN-7", "status": "pending"}],
        [
            {
                "id": 7,
                "entity_type": "test_run",
                "entity_id": "RUN-7",
                "user_id": "supabase:alice",
                "payload_json": {"run_id": "RUN-7", "target_url": "https://api.example.com", "guard_id": "PG-1"},
            },
            {
                "id": 8,
                "entity_type": "unknown_kind",
                "entity_id": "BAD-8",
                "user_id": "supabase:alice",
                "payload_json": "{}",
            },
        ],
    ])
    conn.fetchrow_results.append({"run_id": "RUN-7", "user_id": "supabase:alice"})
    repo = db_mod.PostgresRepository(_FakePgPool(conn))

    # save_active_target persists project_name on conflict update and works without guard_id
    saved_general = await repo.save_active_target(
        {"target_url": "https://api.example.com/health?token=secret", "project_name": "Pusher API"},
        "supabase:alice",
    )
    assert saved_general is True
    saved_sandbox_blocked = await repo.save_sandbox_target(
        {"target_url": "http://127.0.0.1:8000", "project_name": "Sandbox"},
        "supabase:alice",
    )
    assert saved_sandbox_blocked is False

    target_sqls = [(q, args) for q, args in conn.executed if "INSERT INTO active_target_state" in q]
    assert len(target_sqls) == 2
    assert "project_name = EXCLUDED.project_name" in target_sqls[0][0]
    assert "RETURNING user_id" in target_sqls[0][0]
    assert target_sqls[0][1][-1] is False
    assert target_sqls[1][1][-1] is True

    # list_dlq + replay idempotently re-saves test_run and flags unsupported entries toward dead-letter cap
    listed = await repo.list_dlq("pending", limit=25)
    assert len(listed) == 1
    assert listed[0]["entity_id"] == "RUN-7"

    outcome = await repo.replay(limit=10)
    assert outcome == {"replayed": 1, "failed": 1}
    assert any("SET status = 'replayed'" in q and args == (7,) for q, args in conn.executed)
    assert any("CASE WHEN retry_count + 1 >= 5 THEN 'dead' ELSE 'pending' END" in q and args[0] == 8 for q, args in conn.executed)


@pytest.mark.asyncio
async def test_dlq_sanitizes_query_strings_and_replays_pending_to_dead_cap(isolated_local_db: Path) -> None:
    db_mod.db_record_dlq(
        "test_run",
        "RUN-DLQ-1",
        "supabase:alice",
        {
            "run_id": "RUN-DLQ-1",
            "target_url": "https://api.example.invalid/hook?token=secret_dlq_fixture",
            "guard_id": "PG-1",
            "step_metrics": [{"name": "Step", "path": "/step?secret=nested"}],
        },
        "RuntimeError",
    )
    db_mod.db_record_dlq("unknown_entity", "BAD-DLQ-1", "supabase:alice", {}, "unsupported")

    pending = db_mod.db_list_dlq("pending")
    assert len(pending) == 2
    assert "secret_dlq_fixture" not in pending[0]["payload_json"]
    assert "nested" not in pending[0]["payload_json"]

    first_pass = await db_mod.replay_pending_dlq()
    assert first_pass == {"replayed": 1, "failed": 1}
    recovered = db_mod.db_get_run("RUN-DLQ-1", "supabase:alice")
    assert recovered is not None and recovered["target_url"] == "https://api.example.invalid/hook"
    assert len(db_mod.db_list_dlq("replayed")) == 1

    # Four additional failed attempts promote unsupported entry from pending to dead (5 total tries)
    for _ in range(4):
        db_mod.db_replay_dlq()
    assert not db_mod.db_list_dlq("pending")
    dead = db_mod.db_list_dlq("dead")
    assert len(dead) == 1 and dead[0]["retry_count"] == 5

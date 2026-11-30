"""Multi-tenant database layer: pooled asyncpg (Supabase PostgreSQL) + local_dev SQLite test adapter."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any
import zlib

import asyncpg

from backend.core.config import settings
from backend.core.db_pool import get_pg_pool
from backend.core.db_shared import (
    GuardActiveConflictError,
    GuardIdentifierConflictError,
    GuardQuotaExceededError,
    LOAD_TEST_WINDOW_SECONDS,
    MAX_LOAD_TEST_STARTS,
    LoadTestQuotaExceededError,
    TEST_RUN_INSERT_COLUMNS,
    TEST_RUN_JSONB_COLUMNS,
    clamp_ram_limit,
    clean_project_name,
    decode_json_field,
    encode_json_field,
    extract_journey_inputs,
    format_journey_rows,
    journey_step_metadata,
    normalize_active_target_row,
    normalize_profile_row,
    normalize_traffic_config_row,
    parse_history_cursor,
    prepare_run_record,
    sanitize_dry_run_history,
    target_template,
    test_run_insert_values,
    utc_now_iso,
)

_LOCAL_TX_LOCK = threading.RLock()

_VERIFY_CURRENT_GUARD = """
    UPDATE active_target_state SET target_url = $1, requires_target_query = $2,
        bound_host_hash = $3, is_verified = TRUE, updated_at = CURRENT_TIMESTAMP
    WHERE user_id = $4 AND guard_id = $5 AND active_guard_active = TRUE
      AND expires_at > $6 AND (bound_host_hash IS NULL OR bound_host_hash = $3)
      AND NOT EXISTS (SELECT 1 FROM revoked_guard_ids WHERE guard_id = $5)
    RETURNING guard_id;
"""

_CLEAR_CURRENT_GUARD = """
    UPDATE active_target_state SET guard_id = NULL, handshake_secret = NULL,
        expected_file_sha256 = NULL, bound_host_hash = NULL, is_verified = FALSE,
        is_sandbox = FALSE, active_guard_active = FALSE, expires_at = 0,
        last_burn_reason = $1, last_revoked_guard_id = $3, updated_at = CURRENT_TIMESTAMP
    WHERE user_id = $2 AND guard_id = $3;
"""

SUMMARY_RUN_COLUMNS = (
    "run_id, user_id, timestamp, target_url, project_name, guard_id, mode, "
    "target_vus, peak_vus, duration_sec, elapsed_sec, peak_rps, avg_rps, "
    "p95_ms, error_pct, total_requests, status_2xx, status_429, status_5xx, "
    "status_other, timeout_count, network_error_count, p95_ceiling_ms, "
    "max_error_pct, effective_p95_ceiling_ms, p95_warn_only, p95_sla_exceeded, "
    "metrics_scope, verdict, status_label, knee_vus, knee_rps, knee_p95_ms, "
    "bottleneck_summary, capacity_reason, capacity_checked, created_at"
)

_OWNED_REVOKED_GUARDS_QUERY = """
    SELECT COUNT(*) FROM issued_guards AS issued
    JOIN revoked_guard_ids AS revoked ON revoked.guard_id = issued.guard_id
    WHERE issued.user_id = {parameter};
"""


def _history_query(
    owner_id: str, limit: int, cursor: str | None, mode: str | None, verdict: str | None,
    search: str | None, *, postgres: bool,
) -> tuple[str, list[Any]]:
    if not 1 <= limit <= 100:
        raise ValueError("History limit must be between 1 and 100.")
    params: list[Any] = []

    def bind(value: Any) -> str:
        params.append(value)
        # Numbered placeholders permit multiple uses of the same search term.
        return f"{'$' if postgres else '?'}{len(params)}"

    clauses = [f"user_id = {bind(owner_id)}", "deleted_at IS NULL"]
    if cursor:
        stamp, run_id = parse_history_cursor(cursor)
        clauses.append(f"(created_at, run_id) < ({bind(stamp)}, {bind(run_id)})")
    if mode:
        clauses.append(f"LOWER(REPLACE(mode, ' ', '_')) = {bind(mode.strip().lower().replace(' ', '_'))}")
    if verdict:
        clauses.append(f"UPPER(verdict) = {bind(verdict.strip().upper())}")
    if search and search.strip():
        escaped = search.strip().lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        term = bind(f"%{escaped}%")
        clauses.append(f"LOWER(run_id || ' ' || project_name || ' ' || target_url) LIKE {term} ESCAPE '!'")
    sql = (
        f"SELECT {SUMMARY_RUN_COLUMNS} FROM test_runs WHERE {' AND '.join(clauses)} "
        f"ORDER BY created_at DESC, run_id DESC LIMIT {bind(limit + 1)};"
    )
    return sql, params


def _history_page(rows: list[Any], limit: int) -> dict[str, Any]:
    page = [dict(row) for row in rows[:limit]]
    cursor = json.dumps([page[-1]["created_at"], page[-1]["run_id"]]) if len(rows) > limit else None
    return {"runs": page, "next_cursor": cursor}


def _dashboard_runs_query(parameter: str) -> str:
    select = f"SELECT {SUMMARY_RUN_COLUMNS} FROM test_runs WHERE user_id = {parameter} AND deleted_at IS NULL"
    order = "ORDER BY created_at DESC, run_id DESC LIMIT 1"
    return f"""
        WITH latest AS ({select} {order}),
             passing AS ({select} AND verdict = 'PASSED' {order})
        SELECT 'latest' AS slot, latest.* FROM latest
        UNION ALL
        SELECT 'passing' AS slot, passing.* FROM passing
    """


def _require_local_sqlite_allowed() -> Path:
    if settings.is_production:
        raise RuntimeError("SQLite persistence is strictly prohibited when PUSHER_MODE=production.")
    db_path = settings.resolved_sqlite_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return db_path


def get_sqlite_connection() -> sqlite3.Connection:
    """Return a local_dev/unit-test SQLite connection aligned with PostgreSQL schema."""
    db_path = _require_local_sqlite_allowed()
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=10000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_local_sqlite_tables() -> None:
    """Initialize schema-aligned tables for local_dev / isolated tmp_path unit testing."""
    conn = get_sqlite_connection()
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_profiles (
                    user_key TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL UNIQUE,
                    email TEXT NOT NULL,
                    contact_email TEXT NOT NULL DEFAULT '',
                    full_name TEXT NOT NULL DEFAULT '',
                    username TEXT NOT NULL DEFAULT '',
                    role_title TEXT NOT NULL DEFAULT '',
                    organization TEXT NOT NULL DEFAULT '',
                    github_username TEXT NOT NULL DEFAULT '',
                    avatar_url TEXT NOT NULL DEFAULT '',
                    bio_notes TEXT NOT NULL DEFAULT '',
                    default_ram_ceiling_mb INTEGER NOT NULL DEFAULT 500 CHECK (default_ram_ceiling_mb >= 51 AND default_ram_ceiling_mb <= 4096),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted_at TEXT DEFAULT NULL
                );
                CREATE TABLE IF NOT EXISTS active_target_state (
                    user_id TEXT PRIMARY KEY REFERENCES user_profiles(user_id) ON DELETE CASCADE,
                    target_url TEXT NOT NULL DEFAULT '',
                    project_name TEXT NOT NULL DEFAULT '',
                    requires_target_query INTEGER NOT NULL DEFAULT 0,
                    is_sandbox INTEGER NOT NULL DEFAULT 0,
                    guard_id TEXT DEFAULT NULL,
                    handshake_secret TEXT DEFAULT NULL,
                    expected_file_sha256 TEXT DEFAULT NULL,
                    creator_device_hash TEXT DEFAULT NULL,
                    bound_host_hash TEXT DEFAULT NULL,
                    issued_at REAL DEFAULT NULL,
                    expires_at REAL DEFAULT NULL,
                    active_guard_active INTEGER NOT NULL DEFAULT 0,
                    is_verified INTEGER NOT NULL DEFAULT 0,
                    last_burn_reason TEXT DEFAULT NULL,
                    last_revoked_guard_id TEXT DEFAULT NULL,
                    updated_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_active_target_expires ON active_target_state(user_id, expires_at);
                CREATE TABLE IF NOT EXISTS guard_generation_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guard_id TEXT NOT NULL UNIQUE,
                    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
                    creator_device_hash TEXT NOT NULL,
                    generated_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    deleted_at TEXT DEFAULT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_guard_gen_user_time ON guard_generation_log(user_id, generated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_guard_gen_device_time ON guard_generation_log(creator_device_hash, generated_at DESC);
                CREATE TABLE IF NOT EXISTS issued_guards (
                    guard_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
                    issued_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS revoked_guard_ids (
                    guard_id TEXT PRIMARY KEY,
                    burn_reason TEXT NOT NULL,
                    burned_at REAL NOT NULL,
                    burned_at_utc TEXT NOT NULL,
                    creator_device_hash TEXT DEFAULT NULL,
                    offending_device_hash TEXT DEFAULT NULL,
                    bound_host_hash TEXT DEFAULT NULL,
                    deleted_at TEXT DEFAULT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_revoked_guards_burned_at ON revoked_guard_ids(burned_at DESC);
                CREATE TABLE IF NOT EXISTS traffic_config (
                    user_id TEXT PRIMARY KEY REFERENCES user_profiles(user_id) ON DELETE CASCADE,
                    mode TEXT NOT NULL DEFAULT 'step_ramp',
                    ram_limit_mb INTEGER NOT NULL DEFAULT 500 CHECK (ram_limit_mb >= 51 AND ram_limit_mb <= 4096),
                    virtual_users INTEGER NOT NULL DEFAULT 100 CHECK (virtual_users >= 1),
                    duration_sec INTEGER NOT NULL DEFAULT 30 CHECK (duration_sec >= 1 AND duration_sec <= 86400),
                    max_error_pct REAL NOT NULL DEFAULT 5.0,
                    p95_ceiling_ms REAL NOT NULL DEFAULT 1500.0,
                    request_timeout_sec REAL NOT NULL DEFAULT 5.0 CHECK (request_timeout_sec >= 2.0 AND request_timeout_sec <= 10.0),
                    cache_bust INTEGER NOT NULL DEFAULT 1,
                    browser_simulation INTEGER NOT NULL DEFAULT 0,
                    p95_warn_only INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS journey_configs (
                    user_id TEXT PRIMARY KEY REFERENCES user_profiles(user_id) ON DELETE CASCADE,
                    use_journey INTEGER NOT NULL DEFAULT 0,
                    last_dry_run_json TEXT DEFAULT NULL,
                    updated_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS journey_steps (
                    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
                    step_id TEXT NOT NULL,
                    step_order INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    method TEXT NOT NULL,
                    path TEXT NOT NULL,
                    headers_json TEXT NOT NULL DEFAULT '{}',
                    expected_status INTEGER NOT NULL DEFAULT 200,
                    extract_json_key TEXT NOT NULL DEFAULT '',
                    runtime_fields_json TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY (user_id, step_id)
                );
                CREATE INDEX IF NOT EXISTS idx_journey_steps_order ON journey_steps(user_id, step_order ASC);
                CREATE TABLE IF NOT EXISTS test_runs (
                    run_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
                    timestamp TEXT NOT NULL,
                    target_url TEXT NOT NULL,
                    project_name TEXT NOT NULL DEFAULT '',
                    guard_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    target_vus INTEGER NOT NULL,
                    peak_vus INTEGER NOT NULL,
                    duration_sec INTEGER NOT NULL,
                    elapsed_sec INTEGER NOT NULL,
                    peak_rps INTEGER NOT NULL,
                    avg_rps INTEGER NOT NULL,
                    p95_ms REAL NOT NULL,
                    error_pct REAL NOT NULL,
                    total_requests INTEGER NOT NULL,
                    status_2xx INTEGER NOT NULL,
                    status_3xx INTEGER NOT NULL DEFAULT 0,
                    status_4xx INTEGER NOT NULL DEFAULT 0,
                    status_429 INTEGER NOT NULL,
                    status_5xx INTEGER NOT NULL,
                    status_other INTEGER NOT NULL DEFAULT 0,
                    timeout_count INTEGER NOT NULL DEFAULT 0,
                    network_error_count INTEGER NOT NULL DEFAULT 0,
                    failed_requests INTEGER NOT NULL DEFAULT 0,
                    p95_ceiling_ms REAL DEFAULT NULL,
                    max_error_pct REAL DEFAULT NULL,
                    effective_p95_ceiling_ms REAL DEFAULT NULL,
                    effective_max_error_pct REAL DEFAULT NULL,
                    ram_limit_mb INTEGER DEFAULT NULL,
                    request_timeout_sec REAL DEFAULT NULL,
                    cache_bust INTEGER DEFAULT NULL,
                    browser_simulation INTEGER DEFAULT NULL,
                    p95_warn_only INTEGER DEFAULT NULL,
                    p95_sla_exceeded INTEGER DEFAULT NULL,
                    use_journey INTEGER DEFAULT NULL,
                    is_sandbox INTEGER DEFAULT NULL,
                    bytes_discarded_mb REAL NOT NULL,
                    cache_hit_count INTEGER NOT NULL DEFAULT 0,
                    cache_hit_pct REAL NOT NULL DEFAULT 0.0,
                    cdn_cache_warning INTEGER NOT NULL DEFAULT 0,
                    ram_mb REAL NOT NULL,
                    verdict TEXT NOT NULL,
                    status_label TEXT NOT NULL,
                    knee_vus INTEGER NOT NULL,
                    knee_rps INTEGER NOT NULL,
                    knee_p95_ms REAL NOT NULL,
                    bottleneck_summary TEXT NOT NULL,
                    capacity_reason TEXT NOT NULL DEFAULT '',
                    linear_range TEXT NOT NULL DEFAULT '',
                    optimal_point TEXT NOT NULL DEFAULT '',
                    cliff_point TEXT NOT NULL DEFAULT '',
                    latency_breakdown_json TEXT DEFAULT NULL,
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    started_at TEXT DEFAULT NULL,
                    ended_at_iso TEXT DEFAULT NULL,
                    metrics_scope TEXT NOT NULL DEFAULT 'legacy_window',
                    capacity_checked INTEGER NOT NULL DEFAULT 0,
                    timeseries_json TEXT NOT NULL DEFAULT '[]',
                    step_metrics_json TEXT NOT NULL DEFAULT '[]',
                    failure_breakdown_json TEXT NOT NULL DEFAULT '[]',
                    crash_summary_json TEXT DEFAULT NULL,
                    timeline_points_json TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL,
                    created_at_utc TEXT NOT NULL,
                    deleted_at TEXT DEFAULT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_test_runs_owner_order
                    ON test_runs(user_id, created_at DESC, run_id DESC)
                    WHERE deleted_at IS NULL;
                CREATE TABLE IF NOT EXISTS failed_persistence_dlq (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    user_id TEXT DEFAULT NULL,
                    payload_json TEXT NOT NULL,
                    error_message TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    last_retry_at TEXT DEFAULT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_dlq_pending ON failed_persistence_dlq(status, created_at ASC);
                CREATE TABLE IF NOT EXISTS operator_deletions (
                    owner_digest TEXT PRIMARY KEY,
                    completed INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            conn.execute("BEGIN IMMEDIATE;")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(active_target_state);")}
            if "last_revoked_guard_id" not in columns:
                conn.execute("ALTER TABLE active_target_state ADD COLUMN last_revoked_guard_id TEXT;")
            profile_columns = {row["name"] for row in conn.execute("PRAGMA table_info(user_profiles);")}
            if "contact_email" not in profile_columns:
                conn.execute("ALTER TABLE user_profiles ADD COLUMN contact_email TEXT NOT NULL DEFAULT '';")
            traffic_columns = {row["name"] for row in conn.execute("PRAGMA table_info(traffic_config);")}
            if "browser_simulation" not in traffic_columns:
                conn.execute("ALTER TABLE traffic_config ADD COLUMN browser_simulation INTEGER NOT NULL DEFAULT 0;")
            if "p95_warn_only" not in traffic_columns:
                conn.execute("ALTER TABLE traffic_config ADD COLUMN p95_warn_only INTEGER NOT NULL DEFAULT 1;")
            run_columns = {row["name"] for row in conn.execute("PRAGMA table_info(test_runs);")}
            if "browser_simulation" not in run_columns:
                conn.execute("ALTER TABLE test_runs ADD COLUMN browser_simulation INTEGER DEFAULT NULL;")
            if "p95_warn_only" not in run_columns:
                conn.execute("ALTER TABLE test_runs ADD COLUMN p95_warn_only INTEGER DEFAULT NULL;")
            if "p95_sla_exceeded" not in run_columns:
                conn.execute("ALTER TABLE test_runs ADD COLUMN p95_sla_exceeded INTEGER DEFAULT NULL;")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'load_test_starts';").fetchone() is None:
                conn.execute("""
                    CREATE TABLE load_test_starts (
                        run_id TEXT PRIMARY KEY NOT NULL,
                        user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
                        started_at REAL NOT NULL
                    );
                """)
                conn.execute("CREATE INDEX idx_load_test_starts_user_at ON load_test_starts(user_id, started_at DESC);")
                conn.execute("""
                    INSERT INTO load_test_starts (run_id, user_id, started_at)
                    SELECT run_id, user_id, COALESCE(CAST(strftime('%s', started_at) AS REAL), created_at)
                    FROM test_runs
                    WHERE COALESCE(CAST(strftime('%s', started_at) AS REAL), created_at) > ?;
                """, (time.time() - LOAD_TEST_WINDOW_SECONDS,))
    finally:
        conn.close()


def _ensure_sqlite_profile(conn: sqlite3.Connection, user_id: str, email: str = "operator@pusher.local") -> None:
    now_iso = utc_now_iso()
    conn.execute(
        """
        INSERT OR IGNORE INTO user_profiles (
            user_key, user_id, email, full_name, username, default_ram_ceiling_mb, created_at, updated_at
        ) VALUES (?, ?, ?, '', '', 500, ?, ?);
        """,
        (user_id, user_id, email or "operator@pusher.local", now_iso, now_iso),
    )


def db_reserve_load_start(user_id: str, run_id: str, guard_id: str) -> bool:
    """Serialize load-test admissions across processes sharing the PC database."""
    conn = get_sqlite_connection()
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE;")
            digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()
            if conn.execute("SELECT 1 FROM operator_deletions WHERE owner_digest = ?;", (digest,)).fetchone():
                return False
            if conn.execute("SELECT 1 FROM revoked_guard_ids WHERE guard_id = ?;", (guard_id,)).fetchone():
                return False
            now = time.time()
            cutoff = now - LOAD_TEST_WINDOW_SECONDS
            starts = conn.execute("""
                SELECT started_at FROM load_test_starts
                WHERE user_id = ? AND started_at > ? ORDER BY started_at DESC LIMIT ?;
            """, (user_id, cutoff, MAX_LOAD_TEST_STARTS)).fetchall()
            if len(starts) == MAX_LOAD_TEST_STARTS:
                raise LoadTestQuotaExceededError(starts[-1]["started_at"] + LOAD_TEST_WINDOW_SECONDS, now)
            _ensure_sqlite_profile(conn, user_id)
            conn.execute("DELETE FROM load_test_starts WHERE user_id = ? AND started_at <= ?;", (user_id, cutoff))
            conn.execute(
                "INSERT INTO load_test_starts (run_id, user_id, started_at) VALUES (?, ?, ?);",
                (run_id, user_id, now),
            )
            return True
    finally:
        conn.close()


class PostgresRepository:
    """Async PostgreSQL repository backed by asyncpg and Supabase PgBouncer pools."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def _ensure_profile(self, conn: Any, user_id: str, email: str = "operator@pusher.local") -> None:
        await conn.execute(
            """
            INSERT INTO user_profiles (user_key, user_id, email, default_ram_ceiling_mb, created_at, updated_at)
            VALUES ($1, $1, $2, 500, NOW(), NOW())
            ON CONFLICT (user_key) DO NOTHING;
            """,
            user_id,
            email or "operator@pusher.local",
        )

    async def record_load_start(self, conn: Any, user_id: str, run_id: str) -> None:
        """Record a start inside a transaction that already holds the account lock."""
        now = await conn.fetchval("SELECT EXTRACT(EPOCH FROM CLOCK_TIMESTAMP())::double precision;")
        cutoff = now - LOAD_TEST_WINDOW_SECONDS
        starts = await conn.fetch("""
            SELECT started_at FROM load_test_starts
            WHERE user_id = $1 AND started_at > $2 ORDER BY started_at DESC LIMIT $3;
        """, user_id, cutoff, MAX_LOAD_TEST_STARTS)
        if len(starts) == MAX_LOAD_TEST_STARTS:
            raise LoadTestQuotaExceededError(starts[-1]["started_at"] + LOAD_TEST_WINDOW_SECONDS, now)
        await self._ensure_profile(conn, user_id)
        await conn.execute("DELETE FROM load_test_starts WHERE user_id = $1 AND started_at <= $2;", user_id, cutoff)
        await conn.execute(
            "INSERT INTO load_test_starts (run_id, user_id, started_at) VALUES ($1, $2, $3);",
            run_id, user_id, now,
        )

    async def reserve_load_start(self, user_id: str, run_id: str, guard_id: str) -> bool:
        digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1::text, 530147));", digest)
                if await conn.fetchval("SELECT 1 FROM operator_deletions WHERE owner_digest = $1;", digest):
                    return False
                if await conn.fetchval("SELECT 1 FROM revoked_guard_ids WHERE guard_id = $1;", guard_id):
                    return False
                await self.record_load_start(conn, user_id, run_id)
                return True

    async def get_profile(self, user_key: str) -> dict[str, Any] | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM user_profiles WHERE (user_key = $1 OR user_id = $1) AND deleted_at IS NULL;",
                user_key,
            )
            return normalize_profile_row(dict(row) if row else None)

    async def save_profile(self, user_key: str, data: dict[str, Any]) -> dict[str, Any]:
        ram_limit = clamp_ram_limit(data.get("default_ram_ceiling_mb"), 500)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO user_profiles (
                    user_key, user_id, email, full_name, username, role_title, organization,
                    github_username, avatar_url, bio_notes, default_ram_ceiling_mb, created_at, updated_at, deleted_at, contact_email
                ) VALUES ($1, $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, NOW(), NOW(), NULL, COALESCE($11, ''))
                ON CONFLICT (user_key) DO UPDATE SET
                    email = EXCLUDED.email,
                    contact_email = COALESCE($11, user_profiles.contact_email),
                    full_name = EXCLUDED.full_name,
                    username = EXCLUDED.username,
                    role_title = EXCLUDED.role_title,
                    organization = EXCLUDED.organization,
                    github_username = EXCLUDED.github_username,
                    avatar_url = EXCLUDED.avatar_url,
                    bio_notes = EXCLUDED.bio_notes,
                    default_ram_ceiling_mb = EXCLUDED.default_ram_ceiling_mb,
                    updated_at = NOW(),
                    deleted_at = NULL
                RETURNING *;
                """,
                user_key,
                data.get("email", "operator@pusher.local"),
                data.get("full_name", ""),
                data.get("username", ""),
                data.get("role_title", ""),
                data.get("organization", ""),
                data.get("github_username", ""),
                data.get("avatar_url", ""),
                data.get("bio_notes", ""),
                ram_limit,
                data.get("contact_email"),
            )
            return normalize_profile_row(dict(row)) or {}

    async def operator_deletion(self, owner_digest: str) -> bool | None:
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT completed FROM operator_deletions WHERE owner_digest = $1;", owner_digest)

    async def set_operator_deletion(self, owner_digest: str, *, pending: bool) -> None:
        async with self.pool.acquire() as conn:
            if pending:
                async with conn.transaction():
                    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1::text, 530147));", owner_digest)
                    await conn.execute(
                        "INSERT INTO operator_deletions (owner_digest) VALUES ($1) ON CONFLICT DO NOTHING;", owner_digest,
                    )
            else:
                await conn.execute(
                    "DELETE FROM operator_deletions WHERE owner_digest = $1 AND NOT completed;", owner_digest,
                )

    async def purge_operator_data(self, user_id: str, *, owner_digest: str | None = None) -> bool:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                res = await conn.execute("DELETE FROM user_profiles WHERE user_id = $1;", user_id)
                await conn.execute("DELETE FROM failed_persistence_dlq WHERE user_id = $1;", user_id)
                if owner_digest:
                    await conn.execute(
                        """INSERT INTO operator_deletions (owner_digest, completed) VALUES ($1, TRUE)
                           ON CONFLICT (owner_digest) DO UPDATE SET completed = TRUE;""",
                        owner_digest,
                    )
                return not res.endswith("0")

    async def get_active_target(self, user_id: str) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM active_target_state WHERE user_id = $1;",
                user_id,
            )
            return normalize_active_target_row(dict(row) if row else None)

    async def save_active_target(
        self,
        state: dict[str, Any],
        user_id: str,
        *,
        sandbox_only: bool = False,
    ) -> bool:
        url = state.get("target_url") or ""
        requires_query = bool(state.get("requires_target_query") or url.split("#", 1)[0].partition("?")[2])
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await self._ensure_profile(conn, user_id)
                saved = await conn.fetchval(
                    """
                    INSERT INTO active_target_state (
                        user_id, target_url, project_name, requires_target_query, is_sandbox,
                        guard_id, handshake_secret, expected_file_sha256, creator_device_hash,
                        bound_host_hash, issued_at, expires_at, active_guard_active, is_verified,
                        last_burn_reason, updated_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, NOW())
                    ON CONFLICT (user_id) DO UPDATE SET
                        target_url = EXCLUDED.target_url,
                        project_name = EXCLUDED.project_name,
                        requires_target_query = EXCLUDED.requires_target_query,
                        is_sandbox = EXCLUDED.is_sandbox,
                        guard_id = EXCLUDED.guard_id,
                        handshake_secret = EXCLUDED.handshake_secret,
                        expected_file_sha256 = EXCLUDED.expected_file_sha256,
                        creator_device_hash = EXCLUDED.creator_device_hash,
                        bound_host_hash = EXCLUDED.bound_host_hash,
                        issued_at = EXCLUDED.issued_at,
                        expires_at = EXCLUDED.expires_at,
                        active_guard_active = EXCLUDED.active_guard_active,
                        is_verified = EXCLUDED.is_verified,
                        last_burn_reason = EXCLUDED.last_burn_reason,
                        updated_at = NOW()
                    WHERE NOT $16::boolean OR active_target_state.guard_id IS NULL OR active_target_state.is_sandbox
                    RETURNING user_id;
                    """,
                    user_id,
                    target_template(url),
                    clean_project_name(state.get("project_name")),
                    requires_query,
                    bool(state.get("is_sandbox")),
                    state.get("guard_id"),
                    state.get("handshake_secret"),
                    state.get("expected_file_sha256"),
                    state.get("creator_device_hash"),
                    state.get("bound_host_hash"),
                    state.get("issued_at"),
                    state.get("expires_at"),
                    bool(state.get("active_guard_active")),
                    bool(state.get("is_verified")),
                    state.get("last_burn_reason"),
                    bool(sandbox_only),
                )
                return saved is not None

    async def save_sandbox_target(self, state: dict[str, Any], user_id: str) -> bool:
        return await self.save_active_target(state, user_id, sandbox_only=True)

    async def verify_current_guard(self, user_id: str, guard_id: str, url: str, host_hash: str) -> bool:
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                _VERIFY_CURRENT_GUARD, target_template(url), bool(url.partition("?")[2]),
                host_hash, user_id, guard_id, time.time(),
            ) is not None

    async def clear_current_guard(self, user_id: str, guard_id: str, reason: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(_CLEAR_CURRENT_GUARD, reason, user_id, guard_id)

    async def update_active_project_name(self, project_name: str, user_id: str) -> str:
        clean_name = clean_project_name(project_name)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await self._ensure_profile(conn, user_id)
                await conn.execute(
                    """
                    INSERT INTO active_target_state (user_id, project_name, updated_at)
                    VALUES ($1, $2, NOW())
                    ON CONFLICT (user_id) DO UPDATE SET project_name = EXCLUDED.project_name, updated_at = NOW();
                    """,
                    user_id,
                    clean_name,
                )
        return clean_name

    async def issue_guard_atomically(
        self,
        *,
        user_id: str,
        guard_id: str,
        creator_device_hash: str,
        generated_at: float,
        expires_at: float,
        target_state: dict[str, Any],
        previous_guard_id: str | None = None,
        burn_reason: str = "SUPERSEDED",
        max_per_day: int = 3,
        window_seconds: float = 86400.0,
    ) -> int:
        """Atomically lock user+device quota, burn prior active guard, log generation, and update active target."""
        cutoff = generated_at - window_seconds
        url = target_state.get("target_url") or ""
        requires_query = bool(target_state.get("requires_target_query") or url.split("#", 1)[0].partition("?")[2])
        lock_key = zlib.crc32(creator_device_hash.encode("utf-8")) & 0x7FFFFFFF

        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await self._ensure_profile(conn, user_id)
                await conn.fetchrow(
                    "SELECT user_id FROM user_profiles WHERE user_id = $1 FOR UPDATE;",
                    user_id,
                )
                await conn.execute("SELECT pg_advisory_xact_lock($1);", lock_key)

                used = await conn.fetchval(
                    """
                    SELECT COUNT(*) FROM guard_generation_log
                    WHERE (creator_device_hash = $1 OR user_id = $2)
                      AND generated_at >= $3
                      AND deleted_at IS NULL;
                    """,
                    creator_device_hash,
                    user_id,
                    cutoff,
                )
                if int(used or 0) >= max_per_day:
                    raise GuardQuotaExceededError(
                        "Daily Guard generation limit reached (3 per 24 hours)."
                    )

                if previous_guard_id and previous_guard_id != guard_id:
                    await conn.execute(
                        """
                        INSERT INTO revoked_guard_ids (guard_id, burn_reason, burned_at, burned_at_utc, creator_device_hash)
                        VALUES ($1, $2, $3, NOW(), $4)
                        ON CONFLICT (guard_id) DO NOTHING;
                        """,
                        previous_guard_id,
                        burn_reason,
                        generated_at,
                        creator_device_hash,
                    )

                claimed = await conn.fetchval(
                    """
                    INSERT INTO issued_guards (guard_id, user_id, issued_at, expires_at)
                    SELECT $1, $2, $3, $4
                    WHERE NOT EXISTS (SELECT 1 FROM revoked_guard_ids WHERE guard_id = $1)
                    ON CONFLICT (guard_id) DO NOTHING
                    RETURNING guard_id;
                    """,
                    guard_id,
                    user_id,
                    generated_at,
                    expires_at,
                )
                if claimed is None:
                    raise GuardIdentifierConflictError("Guard ID reservation conflicted. Retry generation.")
                await conn.execute(
                    """
                    INSERT INTO guard_generation_log (guard_id, user_id, creator_device_hash, generated_at, expires_at)
                    VALUES ($1, $2, $3, $4, $5);
                    """,
                    guard_id,
                    user_id,
                    creator_device_hash,
                    generated_at,
                    expires_at,
                )
                saved = await conn.fetchval(
                    """
                    INSERT INTO active_target_state (
                        user_id, target_url, project_name, requires_target_query, is_sandbox,
                        guard_id, handshake_secret, expected_file_sha256, creator_device_hash,
                        bound_host_hash, issued_at, expires_at, active_guard_active, is_verified,
                        last_burn_reason, updated_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, NOW())
                    ON CONFLICT (user_id) DO UPDATE SET
                        target_url = EXCLUDED.target_url,
                        requires_target_query = EXCLUDED.requires_target_query,
                        is_sandbox = EXCLUDED.is_sandbox,
                        guard_id = EXCLUDED.guard_id,
                        handshake_secret = EXCLUDED.handshake_secret,
                        expected_file_sha256 = EXCLUDED.expected_file_sha256,
                        creator_device_hash = EXCLUDED.creator_device_hash,
                        bound_host_hash = EXCLUDED.bound_host_hash,
                        issued_at = EXCLUDED.issued_at,
                        expires_at = EXCLUDED.expires_at,
                        active_guard_active = EXCLUDED.active_guard_active,
                        is_verified = EXCLUDED.is_verified,
                        last_burn_reason = EXCLUDED.last_burn_reason,
                        updated_at = NOW()
                    WHERE active_target_state.guard_id IS NULL OR active_target_state.guard_id = $16
                    RETURNING guard_id;
                    """,
                    user_id,
                    target_template(url),
                    clean_project_name(target_state.get("project_name")),
                    requires_query,
                    bool(target_state.get("is_sandbox")),
                    guard_id,
                    target_state.get("handshake_secret"),
                    target_state.get("expected_file_sha256"),
                    creator_device_hash,
                    target_state.get("bound_host_hash"),
                    generated_at,
                    expires_at,
                    bool(target_state.get("active_guard_active", True)),
                    bool(target_state.get("is_verified", False)),
                    target_state.get("last_burn_reason"),
                    previous_guard_id,
                )
                if saved is None:
                    raise GuardActiveConflictError("Revoke the current Guard before generating a new one.")
                return int(used or 0) + 1

    async def get_daily_generations_count(self, creator_device_hash: str, cutoff: float, user_id: str) -> int:
        async with self.pool.acquire() as conn:
            cnt = await conn.fetchval(
                """
                SELECT COUNT(*) FROM guard_generation_log
                WHERE (creator_device_hash = $1 OR user_id = $2)
                  AND generated_at >= $3
                  AND deleted_at IS NULL;
                """,
                creator_device_hash,
                user_id,
                cutoff,
            )
            return int(cnt or 0)

    async def burn_guard(
        self,
        guard_id: str,
        burn_reason: str,
        creator_device_hash: str | None = None,
        offending_device_hash: str | None = None,
        bound_host_hash: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO revoked_guard_ids (
                    guard_id, burn_reason, burned_at, burned_at_utc,
                    creator_device_hash, offending_device_hash, bound_host_hash
                ) VALUES ($1, $2, $3, NOW(), $4, $5, $6)
                ON CONFLICT (guard_id) DO NOTHING
                RETURNING *;
                """,
                guard_id,
                burn_reason,
                now,
                creator_device_hash,
                offending_device_hash,
                bound_host_hash,
            )
            if row is None:
                row = await conn.fetchrow("SELECT * FROM revoked_guard_ids WHERE guard_id = $1;", guard_id)
            return dict(row) if row else {
                "guard_id": guard_id,
                "burn_reason": burn_reason,
                "burned_at": now,
            }

    async def is_guard_burned(self, guard_id: str | None) -> dict[str, Any] | None:
        if not guard_id:
            return None
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM revoked_guard_ids WHERE guard_id = $1;", guard_id)
            return dict(row) if row else None

    async def burned_guard_ids(self, guard_ids: set[str]) -> set[str]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT guard_id FROM revoked_guard_ids WHERE guard_id = ANY($1::text[]);",
                sorted(guard_ids),
            )
        return {row["guard_id"] for row in rows}

    async def get_traffic_config(self, user_id: str) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM traffic_config WHERE user_id = $1;", user_id)
            if row:
                return normalize_traffic_config_row(dict(row))
            ram_mb = await conn.fetchval("SELECT default_ram_ceiling_mb FROM user_profiles WHERE user_key = $1 AND deleted_at IS NULL;", user_id)
            return normalize_traffic_config_row(None, ram_mb)

    async def count_owned_revoked_guards(self, user_id: str) -> int:
        async with self.pool.acquire() as conn:
            return await conn.fetchval(_OWNED_REVOKED_GUARDS_QUERY.format(parameter="$1"), user_id)

    async def save_traffic_config(self, config: dict[str, Any], user_id: str) -> dict[str, Any]:
        ram_limit = clamp_ram_limit(config.get("ram_limit_mb"), 500)
        timeout_sec = max(2.0, min(10.0, float(config.get("request_timeout_sec", 5.0))))
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await self._ensure_profile(conn, user_id)
                row = await conn.fetchrow(
                    """
                    INSERT INTO traffic_config (
                        user_id, mode, ram_limit_mb, virtual_users, duration_sec,
                        max_error_pct, p95_ceiling_ms, request_timeout_sec, cache_bust, browser_simulation,
                        p95_warn_only, updated_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, NOW())
                    ON CONFLICT (user_id) DO UPDATE SET
                        mode = EXCLUDED.mode,
                        ram_limit_mb = EXCLUDED.ram_limit_mb,
                        virtual_users = EXCLUDED.virtual_users,
                        duration_sec = EXCLUDED.duration_sec,
                        max_error_pct = EXCLUDED.max_error_pct,
                        p95_ceiling_ms = EXCLUDED.p95_ceiling_ms,
                        request_timeout_sec = EXCLUDED.request_timeout_sec,
                        cache_bust = EXCLUDED.cache_bust,
                        browser_simulation = EXCLUDED.browser_simulation,
                        p95_warn_only = EXCLUDED.p95_warn_only,
                        updated_at = NOW()
                    RETURNING *;
                    """,
                    user_id,
                    config.get("mode", "step_ramp"),
                    ram_limit,
                    int(config.get("virtual_users", 100)),
                    int(config.get("duration_sec", 30)),
                    float(config.get("max_error_pct", 5.0)),
                    float(config.get("p95_ceiling_ms", 1500.0)),
                    timeout_sec,
                    bool(config.get("cache_bust", True)),
                    bool(config.get("browser_simulation", False)),
                    bool(config.get("p95_warn_only", True)),
                )
                return normalize_traffic_config_row(dict(row))

    async def get_journey(self, user_id: str) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            cfg_row = await conn.fetchrow("SELECT * FROM journey_configs WHERE user_id = $1;", user_id)
            step_rows = await conn.fetch(
                "SELECT * FROM journey_steps WHERE user_id = $1 ORDER BY step_order ASC;",
                user_id,
            )
        use_journey = bool(cfg_row["use_journey"]) if cfg_row else False
        dry_run = None
        if cfg_row and cfg_row["last_dry_run_json"] is not None:
            dry_run = sanitize_dry_run_history(decode_json_field(cfg_row["last_dry_run_json"], None))
        return {"use_journey": use_journey, "steps": format_journey_rows(step_rows), "last_dry_run": dry_run}

    async def save_journey(self, use_journey: bool, steps: list[dict[str, Any]], user_id: str) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await self._ensure_profile(conn, user_id)
                await conn.execute(
                    """
                    INSERT INTO journey_configs (user_id, use_journey, last_dry_run_json, updated_at)
                    VALUES ($1, $2, NULL, NOW())
                    ON CONFLICT (user_id) DO UPDATE SET use_journey = EXCLUDED.use_journey, updated_at = NOW();
                    """,
                    user_id,
                    bool(use_journey),
                )
                await conn.execute("DELETE FROM journey_steps WHERE user_id = $1;", user_id)
                for idx, step in enumerate(steps[:10], start=1):
                    headers, runtime_fields = extract_journey_inputs(step)
                    step_id = str(step.get("step_id") or f"step_{idx}_{int(time.time() * 1000)}")
                    await conn.execute(
                        """
                        INSERT INTO journey_steps (
                            user_id, step_id, step_order, name, method, path,
                            headers_json, expected_status, extract_json_key, runtime_fields_json
                        ) VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9, $10::jsonb);
                        """,
                        user_id,
                        step_id,
                        idx,
                        str(step.get("name") or f"Step {idx}"),
                        str(step.get("method") or "GET").upper(),
                        target_template(step.get("path", "/")),
                        json.dumps(headers),
                        int(step.get("expected_status", 200)),
                        str(step.get("extract_json_key") or ""),
                        json.dumps(runtime_fields),
                    )
        return await self.get_journey(user_id)

    async def save_journey_dry_run(self, dry_run_data: list[dict[str, Any]] | None, user_id: str) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()
                await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1::text, 530147));", digest)
                if await conn.fetchval("SELECT 1 FROM operator_deletions WHERE owner_digest = $1;", digest):
                    return
                await self._ensure_profile(conn, user_id)
                await conn.execute(
                    """
                    INSERT INTO journey_configs (user_id, use_journey, last_dry_run_json, updated_at)
                    VALUES ($1, FALSE, $2::jsonb, NOW())
                    ON CONFLICT (user_id) DO UPDATE SET last_dry_run_json = EXCLUDED.last_dry_run_json, updated_at = NOW();
                    """,
                    user_id,
                    json.dumps(sanitize_dry_run_history(dry_run_data)),
                )

    async def _require_run_lease(self, conn: Any, owner: str, run: str) -> None:
        lease = await conn.fetchval("""
            SELECT run_id FROM load_run_leases
            WHERE user_id = $1 AND run_id = $2 AND expires_at > CLOCK_TIMESTAMP() FOR UPDATE;
        """, owner, run)
        if lease is None:
            raise ValueError("The run no longer owns its coordination lease.")

    async def save_run(self, data: dict[str, Any], owner_id: str, *, require_lease: bool = False) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                if require_lease:
                    await self._require_run_lease(conn, owner_id, data["run_id"])
                await self._ensure_profile(conn, owner_id)
                return await self._insert_run(conn, data, owner_id)

    async def _insert_run(self, conn: Any, data: dict[str, Any], owner_id: str) -> dict[str, Any]:
        rec = prepare_run_record(data, owner_id)
        cols_sql = ", ".join(TEST_RUN_INSERT_COLUMNS)
        placeholders_sql = ", ".join(
            f"${idx}::jsonb" if col in TEST_RUN_JSONB_COLUMNS else f"${idx}"
            for idx, col in enumerate(TEST_RUN_INSERT_COLUMNS, start=1)
        )
        values = test_run_insert_values(rec, sqlite_mode=False)
        await conn.execute(
            f"INSERT INTO test_runs ({cols_sql}) VALUES ({placeholders_sql}) ON CONFLICT (run_id) DO NOTHING;",
            *values,
        )
        existing = await conn.fetchrow(
            "SELECT * FROM test_runs WHERE run_id = $1 AND user_id = $2 AND deleted_at IS NULL;",
            rec["run_id"], owner_id,
        )
        if existing is None:
            raise ValueError("A different operator already owns this run ID.")
        return dict(existing)

    async def get_run(self, run_id: str, owner_id: str) -> dict[str, Any] | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM test_runs WHERE run_id = $1 AND user_id = $2 AND deleted_at IS NULL;",
                run_id,
                owner_id,
            )
            return dict(row) if row else None

    async def compare_run_rows(self, owner_id: str, base: str, candidate: str) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {SUMMARY_RUN_COLUMNS} FROM test_runs "
                "WHERE user_id = $1 AND run_id IN ($2, $3) AND deleted_at IS NULL;",
                owner_id, base, candidate,
            )
        return [dict(row) for row in rows]

    async def list_runs_page(
        self,
        owner_id: str,
        *,
        limit: int = 25,
        cursor: str | None = None,
        mode: str | None = None,
        verdict: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        sql, params = _history_query(owner_id, limit, cursor, mode, verdict, search, postgres=True)
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        return _history_page(rows, limit)

    async def dashboard_runs(self, owner_id: str) -> dict[str, dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(_dashboard_runs_query("$1"), owner_id)
        return {row["slot"]: dict(row) for row in rows}

    async def soft_delete_runs(self, owner_id: str) -> int:
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                "UPDATE test_runs SET deleted_at = NOW() WHERE user_id = $1 AND deleted_at IS NULL;",
                owner_id,
            )
            return int(res.split()[-1]) if res.split()[-1].isdigit() else 0

    async def record_dlq(
        self,
        entity_type: str,
        entity_id: str,
        user_id: str | None,
        payload: dict[str, Any],
        error_message: str,
        *,
        require_lease: bool = False,
    ) -> int:
        sanitized = _sanitize_dlq_payload(payload)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                if require_lease:
                    await self._require_run_lease(conn, user_id, entity_id)
                row_id = await conn.fetchval(
                    """
                    INSERT INTO failed_persistence_dlq (entity_type, entity_id, user_id, payload_json, error_message)
                    VALUES ($1, $2, $3, $4::jsonb, $5)
                    RETURNING id;
                    """,
                    entity_type,
                    entity_id,
                    user_id,
                    json.dumps(sanitized, default=str),
                    error_message[:1000],
                )
                return int(row_id)

    async def list_dlq(self, status: str = "pending", limit: int = 100) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, entity_type, entity_id, status, retry_count, created_at, last_retry_at "
                "FROM failed_persistence_dlq WHERE status = $1 ORDER BY id ASC LIMIT $2;",
                status,
                safe_limit,
            )
        return [dict(r) for r in rows]

    async def _retry_dlq_locked(self, conn: Any, row: Any) -> str:
        try:
            async with conn.transaction():
                owner = row["user_id"]
                payload = decode_json_field(row["payload_json"], {})
                if row["entity_type"] != "test_run" or not owner or not isinstance(payload, dict):
                    raise ValueError("Unsupported DLQ entry.")
                if payload.get("run_id") != row["entity_id"]:
                    raise ValueError("DLQ record has inconsistent run identifiers.")
                digest = hashlib.sha256(owner.encode("utf-8")).hexdigest()
                profile = await conn.fetchval(
                    """
                    SELECT user_id FROM user_profiles
                    WHERE user_id = $1 AND deleted_at IS NULL
                      AND NOT EXISTS (SELECT 1 FROM operator_deletions WHERE owner_digest = $2)
                    FOR KEY SHARE NOWAIT;
                    """, owner, digest,
                )
                if profile is None:
                    raise ValueError("The run owner is unavailable.")
                await self._insert_run(conn, payload, owner)
        except asyncpg.LockNotAvailableError:
            return "busy"
        except Exception as exc:
            status = await conn.fetchval(
                """
                UPDATE failed_persistence_dlq SET retry_count = retry_count + 1,
                    last_retry_at = NOW(), error_message = $2,
                    status = CASE WHEN retry_count + 1 >= 5 THEN 'dead' ELSE 'pending' END
                WHERE id = $1 RETURNING status;
                """, row["id"], type(exc).__name__,
            )
            return status or "pending"
        await conn.execute(
            "UPDATE failed_persistence_dlq SET status = 'replayed', retry_count = retry_count + 1, last_retry_at = NOW() WHERE id = $1;",
            row["id"],
        )
        return "replayed"

    async def retry_dlq(self, entry_id: int) -> str | None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    "SELECT * FROM failed_persistence_dlq WHERE id = $1 AND status IN ('pending', 'dead') FOR UPDATE SKIP LOCKED;",
                    entry_id,
                )
                return await self._retry_dlq_locked(conn, row) if row else None

    async def replay(self, *, limit: int = 50, entity_id: str | None = None) -> dict[str, int]:
        safe_limit = max(1, min(int(limit), 100))
        replayed, failed = 0, 0
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                rows = await conn.fetch(
                    """
                    SELECT * FROM failed_persistence_dlq
                    WHERE status = 'pending' AND ($1::text IS NULL OR entity_id = $1)
                      AND (last_retry_at IS NULL OR last_retry_at <= NOW() - INTERVAL '1 minute')
                    ORDER BY id LIMIT $2 FOR UPDATE SKIP LOCKED;
                    """, entity_id, safe_limit,
                )
                for row in rows:
                    outcome = await self._retry_dlq_locked(conn, row)
                    replayed += outcome == "replayed"
                    failed += outcome in {"pending", "dead"}
        return {"replayed": replayed, "failed": failed}


# ---------------------------------------------------------------------------
# Synchronous local_dev SQLite fallback operations (unit tests & offline dev)
# ---------------------------------------------------------------------------

def db_get_profile(user_key: str) -> dict[str, Any] | None:
    conn = get_sqlite_connection()
    try:
        row = conn.execute(
            "SELECT * FROM user_profiles WHERE (user_key = ? OR user_id = ?) AND deleted_at IS NULL;",
            (user_key, user_key),
        ).fetchone()
        return normalize_profile_row(dict(row) if row else None)
    finally:
        conn.close()


def db_save_profile(user_key: str, data: dict[str, Any]) -> dict[str, Any]:
    now_iso = utc_now_iso()
    ram_limit = clamp_ram_limit(data.get("default_ram_ceiling_mb"), 500)
    conn = get_sqlite_connection()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO user_profiles (
                    user_key, user_id, email, full_name, username, role_title, organization,
                    github_username, avatar_url, bio_notes, default_ram_ceiling_mb, created_at, updated_at, deleted_at, contact_email
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, COALESCE(?14, ''))
                ON CONFLICT(user_key) DO UPDATE SET
                    email = excluded.email,
                    contact_email = COALESCE(?14, user_profiles.contact_email),
                    full_name = excluded.full_name,
                    username = excluded.username,
                    role_title = excluded.role_title,
                    organization = excluded.organization,
                    github_username = excluded.github_username,
                    avatar_url = excluded.avatar_url,
                    bio_notes = excluded.bio_notes,
                    default_ram_ceiling_mb = excluded.default_ram_ceiling_mb,
                    updated_at = excluded.updated_at,
                    deleted_at = NULL;
                """,
                (
                    user_key,
                    user_key,
                    data.get("email", "operator@pusher.local"),
                    data.get("full_name", ""),
                    data.get("username", ""),
                    data.get("role_title", ""),
                    data.get("organization", ""),
                    data.get("github_username", ""),
                    data.get("avatar_url", ""),
                    data.get("bio_notes", ""),
                    ram_limit,
                    now_iso,
                    now_iso,
                    data.get("contact_email"),
                ),
            )
        return db_get_profile(user_key) or {}
    finally:
        conn.close()


def db_operator_deletion(owner_digest: str) -> bool | None:
    conn = get_sqlite_connection()
    try:
        row = conn.execute("SELECT completed FROM operator_deletions WHERE owner_digest = ?;", (owner_digest,)).fetchone()
        return bool(row["completed"]) if row else None
    finally:
        conn.close()


def db_set_operator_deletion(owner_digest: str, *, pending: bool) -> None:
    conn = get_sqlite_connection()
    try:
        with conn:
            if pending:
                conn.execute(
                    "INSERT INTO operator_deletions (owner_digest) VALUES (?) ON CONFLICT DO NOTHING;", (owner_digest,),
                )
            else:
                conn.execute(
                    "DELETE FROM operator_deletions WHERE owner_digest = ? AND NOT completed;", (owner_digest,),
                )
    finally:
        conn.close()


def db_purge_operator_data(user_id: str, *, owner_digest: str | None = None) -> bool:
    conn = get_sqlite_connection()
    try:
        with conn:
            cur = conn.execute("DELETE FROM user_profiles WHERE user_id = ?;", (user_id,))
            conn.execute("DELETE FROM failed_persistence_dlq WHERE user_id = ?;", (user_id,))
            if owner_digest:
                conn.execute(
                    """INSERT INTO operator_deletions (owner_digest, completed) VALUES (?, 1)
                       ON CONFLICT (owner_digest) DO UPDATE SET completed = 1;""",
                    (owner_digest,),
                )
            return cur.rowcount > 0
    finally:
        conn.close()


def db_get_active_target(user_id: str) -> dict[str, Any]:
    conn = get_sqlite_connection()
    try:
        row = conn.execute("SELECT * FROM active_target_state WHERE user_id = ?;", (user_id,)).fetchone()
        return normalize_active_target_row(dict(row) if row else None)
    finally:
        conn.close()


def db_save_active_target(state: dict[str, Any], user_id: str, *, sandbox_only: bool = False) -> bool:
    url = state.get("target_url") or ""
    requires_query = int(bool(state.get("requires_target_query") or url.split("#", 1)[0].partition("?")[2]))
    now_iso = utc_now_iso()
    conn = get_sqlite_connection()
    try:
        with conn:
            _ensure_sqlite_profile(conn, user_id)
            result = conn.execute(
                """
                INSERT INTO active_target_state (
                    user_id, target_url, project_name, requires_target_query, is_sandbox,
                    guard_id, handshake_secret, expected_file_sha256, creator_device_hash,
                    bound_host_hash, issued_at, expires_at, active_guard_active, is_verified,
                    last_burn_reason, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    target_url = excluded.target_url,
                    project_name = excluded.project_name,
                    requires_target_query = excluded.requires_target_query,
                    is_sandbox = excluded.is_sandbox,
                    guard_id = excluded.guard_id,
                    handshake_secret = excluded.handshake_secret,
                    expected_file_sha256 = excluded.expected_file_sha256,
                    creator_device_hash = excluded.creator_device_hash,
                    bound_host_hash = excluded.bound_host_hash,
                    issued_at = excluded.issued_at,
                    expires_at = excluded.expires_at,
                    active_guard_active = excluded.active_guard_active,
                    is_verified = excluded.is_verified,
                    last_burn_reason = excluded.last_burn_reason,
                    updated_at = excluded.updated_at
                WHERE NOT ? OR active_target_state.guard_id IS NULL OR active_target_state.is_sandbox;
                """,
                (
                    user_id,
                    target_template(url),
                    clean_project_name(state.get("project_name")),
                    requires_query,
                    1 if state.get("is_sandbox") else 0,
                    state.get("guard_id"),
                    state.get("handshake_secret"),
                    state.get("expected_file_sha256"),
                    state.get("creator_device_hash"),
                    state.get("bound_host_hash"),
                    state.get("issued_at"),
                    state.get("expires_at"),
                    1 if state.get("active_guard_active") else 0,
                    1 if state.get("is_verified") else 0,
                    state.get("last_burn_reason"),
                    now_iso,
                    sandbox_only,
                ),
            )
            return result.rowcount == 1
    finally:
        conn.close()


def db_verify_current_guard(user_id: str, guard_id: str, url: str, host_hash: str) -> bool:
    conn = get_sqlite_connection()
    try:
        with conn:
            return conn.execute(
                _VERIFY_CURRENT_GUARD,
                {"1": target_template(url), "2": bool(url.partition("?")[2]), "3": host_hash,
                 "4": user_id, "5": guard_id, "6": time.time()},
            ).fetchone() is not None
    finally:
        conn.close()


def db_clear_current_guard(user_id: str, guard_id: str, reason: str) -> None:
    conn = get_sqlite_connection()
    try:
        with conn:
            conn.execute(_CLEAR_CURRENT_GUARD, {"1": reason, "2": user_id, "3": guard_id})
    finally:
        conn.close()


def db_update_active_project_name(project_name: str, user_id: str) -> str:
    clean_name = clean_project_name(project_name)
    now_iso = utc_now_iso()
    conn = get_sqlite_connection()
    try:
        with conn:
            _ensure_sqlite_profile(conn, user_id)
            conn.execute(
                """
                INSERT INTO active_target_state (user_id, project_name, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET project_name = excluded.project_name, updated_at = excluded.updated_at;
                """,
                (user_id, clean_name, now_iso),
            )
    finally:
        conn.close()
    return clean_name


def db_issue_guard_atomically(
    *,
    user_id: str,
    guard_id: str,
    creator_device_hash: str,
    generated_at: float,
    expires_at: float,
    target_state: dict[str, Any],
    previous_guard_id: str | None = None,
    burn_reason: str = "SUPERSEDED",
    max_per_day: int = 3,
    window_seconds: float = 86400.0,
) -> int:
    cutoff = generated_at - window_seconds
    now_iso = utc_now_iso()
    url = target_state.get("target_url") or ""
    requires_query = int(bool(target_state.get("requires_target_query") or url.split("#", 1)[0].partition("?")[2]))
    with _LOCAL_TX_LOCK:
        conn = get_sqlite_connection()
        try:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE;")
            try:
                _ensure_sqlite_profile(conn, user_id)
                row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM guard_generation_log
                    WHERE (creator_device_hash = ? OR user_id = ?)
                      AND generated_at >= ?
                      AND deleted_at IS NULL;
                    """,
                    (creator_device_hash, user_id, cutoff),
                ).fetchone()
                used = int(row["cnt"] if row else 0)
                if used >= max_per_day:
                    raise GuardQuotaExceededError(
                        "Daily Guard generation limit reached (3 per 24 hours)."
                    )
                if previous_guard_id and previous_guard_id != guard_id:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO revoked_guard_ids (
                            guard_id, burn_reason, burned_at, burned_at_utc, creator_device_hash
                        ) VALUES (?, ?, ?, ?, ?);
                        """,
                        (previous_guard_id, burn_reason, generated_at, now_iso, creator_device_hash),
                    )
                claimed = conn.execute(
                    """
                    INSERT INTO issued_guards (guard_id, user_id, issued_at, expires_at, created_at)
                    SELECT ?1, ?2, ?3, ?4, ?5
                    WHERE NOT EXISTS (SELECT 1 FROM revoked_guard_ids WHERE guard_id = ?1)
                    ON CONFLICT (guard_id) DO NOTHING;
                    """,
                    (guard_id, user_id, generated_at, expires_at, now_iso),
                )
                if claimed.rowcount == 0:
                    raise GuardIdentifierConflictError("Guard ID reservation conflicted. Retry generation.")
                conn.execute(
                    """
                    INSERT INTO guard_generation_log (
                        guard_id, user_id, creator_device_hash, generated_at, expires_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (guard_id, user_id, creator_device_hash, generated_at, expires_at, now_iso),
                )
                saved = conn.execute(
                    """
                    INSERT INTO active_target_state (
                        user_id, target_url, project_name, requires_target_query, is_sandbox,
                        guard_id, handshake_secret, expected_file_sha256, creator_device_hash,
                        bound_host_hash, issued_at, expires_at, active_guard_active, is_verified,
                        last_burn_reason, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        target_url = excluded.target_url,
                        requires_target_query = excluded.requires_target_query,
                        is_sandbox = excluded.is_sandbox,
                        guard_id = excluded.guard_id,
                        handshake_secret = excluded.handshake_secret,
                        expected_file_sha256 = excluded.expected_file_sha256,
                        creator_device_hash = excluded.creator_device_hash,
                        bound_host_hash = excluded.bound_host_hash,
                        issued_at = excluded.issued_at,
                        expires_at = excluded.expires_at,
                        active_guard_active = excluded.active_guard_active,
                        is_verified = excluded.is_verified,
                        last_burn_reason = excluded.last_burn_reason,
                        updated_at = excluded.updated_at
                    WHERE active_target_state.guard_id IS NULL OR active_target_state.guard_id = ?;
                    """,
                    (
                        user_id,
                        target_template(url),
                        clean_project_name(target_state.get("project_name")),
                        requires_query,
                        1 if target_state.get("is_sandbox") else 0,
                        guard_id,
                        target_state.get("handshake_secret"),
                        target_state.get("expected_file_sha256"),
                        creator_device_hash,
                        target_state.get("bound_host_hash"),
                        generated_at,
                        expires_at,
                        1 if target_state.get("active_guard_active", True) else 0,
                        1 if target_state.get("is_verified", False) else 0,
                        target_state.get("last_burn_reason"),
                        now_iso,
                        previous_guard_id,
                    ),
                )
                if saved.rowcount == 0:
                    raise GuardActiveConflictError("Revoke the current Guard before generating a new one.")
                conn.execute("COMMIT;")
                return used + 1
            except Exception:
                conn.execute("ROLLBACK;")
                raise
        finally:
            conn.close()


def db_get_daily_generations_count(creator_device_hash: str, cutoff: float, user_id: str) -> int:
    conn = get_sqlite_connection()
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM guard_generation_log
            WHERE (creator_device_hash = ? OR user_id = ?) AND generated_at >= ? AND deleted_at IS NULL;
            """,
            (creator_device_hash, user_id, cutoff),
        ).fetchone()
        return int(row["cnt"] if row else 0)
    finally:
        conn.close()


def db_burn_guard(
    guard_id: str,
    burn_reason: str,
    creator_device_hash: str | None = None,
    offending_device_hash: str | None = None,
    bound_host_hash: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    now_iso = utc_now_iso()
    conn = get_sqlite_connection()
    try:
        with conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO revoked_guard_ids (
                    guard_id, burn_reason, burned_at, burned_at_utc,
                    creator_device_hash, offending_device_hash, bound_host_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (guard_id, burn_reason, now, now_iso, creator_device_hash, offending_device_hash, bound_host_hash),
            )
            row = conn.execute("SELECT * FROM revoked_guard_ids WHERE guard_id = ?;", (guard_id,)).fetchone()
            return dict(row) if row else {}
    finally:
        conn.close()


def db_is_guard_burned(guard_id: str | None) -> dict[str, Any] | None:
    if not guard_id:
        return None
    conn = get_sqlite_connection()
    try:
        row = conn.execute("SELECT * FROM revoked_guard_ids WHERE guard_id = ?;", (guard_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def db_get_traffic_config(user_id: str) -> dict[str, Any]:
    conn = get_sqlite_connection()
    try:
        row = conn.execute("SELECT * FROM traffic_config WHERE user_id = ?;", (user_id,)).fetchone()
        if row:
            return normalize_traffic_config_row(dict(row))
        profile = conn.execute("SELECT default_ram_ceiling_mb FROM user_profiles WHERE user_key = ? AND deleted_at IS NULL;", (user_id,)).fetchone()
        return normalize_traffic_config_row(None, profile[0] if profile else None)
    finally:
        conn.close()


def db_count_owned_revoked_guards(user_id: str) -> int:
    conn = get_sqlite_connection()
    try:
        return conn.execute(_OWNED_REVOKED_GUARDS_QUERY.format(parameter="?"), (user_id,)).fetchone()[0]
    finally:
        conn.close()


def db_save_traffic_config(config: dict[str, Any], user_id: str) -> dict[str, Any]:
    now_iso = utc_now_iso()
    ram_limit = clamp_ram_limit(config.get("ram_limit_mb"), 500)
    timeout_sec = max(2.0, min(10.0, float(config.get("request_timeout_sec", 5.0))))
    conn = get_sqlite_connection()
    try:
        with conn:
            _ensure_sqlite_profile(conn, user_id)
            conn.execute(
                """
                INSERT INTO traffic_config (
                    user_id, mode, ram_limit_mb, virtual_users, duration_sec,
                    max_error_pct, p95_ceiling_ms, request_timeout_sec, cache_bust, browser_simulation,
                    p95_warn_only, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    mode = excluded.mode,
                    ram_limit_mb = excluded.ram_limit_mb,
                    virtual_users = excluded.virtual_users,
                    duration_sec = excluded.duration_sec,
                    max_error_pct = excluded.max_error_pct,
                    p95_ceiling_ms = excluded.p95_ceiling_ms,
                    request_timeout_sec = excluded.request_timeout_sec,
                    cache_bust = excluded.cache_bust,
                    browser_simulation = excluded.browser_simulation,
                    p95_warn_only = excluded.p95_warn_only,
                    updated_at = excluded.updated_at;
                """,
                (
                    user_id,
                    config.get("mode", "step_ramp"),
                    ram_limit,
                    int(config.get("virtual_users", 100)),
                    int(config.get("duration_sec", 30)),
                    float(config.get("max_error_pct", 5.0)),
                    float(config.get("p95_ceiling_ms", 1500.0)),
                    timeout_sec,
                    1 if config.get("cache_bust", True) else 0,
                    1 if config.get("browser_simulation", False) else 0,
                    1 if config.get("p95_warn_only", True) else 0,
                    now_iso,
                ),
            )
        return db_get_traffic_config(user_id)
    finally:
        conn.close()


def db_get_journey(user_id: str) -> dict[str, Any]:
    conn = get_sqlite_connection()
    try:
        cfg_row = conn.execute("SELECT * FROM journey_configs WHERE user_id = ?;", (user_id,)).fetchone()
        step_rows = conn.execute(
            "SELECT * FROM journey_steps WHERE user_id = ? ORDER BY step_order ASC;",
            (user_id,),
        ).fetchall()
    finally:
        conn.close()
    use_journey = bool(cfg_row["use_journey"]) if cfg_row else False
    dry_run = (
        sanitize_dry_run_history(decode_json_field(cfg_row["last_dry_run_json"], None))
        if cfg_row and cfg_row["last_dry_run_json"]
        else None
    )
    return {"use_journey": use_journey, "steps": format_journey_rows(step_rows), "last_dry_run": dry_run}


def db_save_journey(use_journey: bool, steps: list[dict[str, Any]], user_id: str) -> dict[str, Any]:
    now_iso = utc_now_iso()
    conn = get_sqlite_connection()
    try:
        with conn:
            _ensure_sqlite_profile(conn, user_id)
            conn.execute(
                """
                INSERT INTO journey_configs (user_id, use_journey, last_dry_run_json, updated_at)
                VALUES (?, ?, NULL, ?)
                ON CONFLICT(user_id) DO UPDATE SET use_journey = excluded.use_journey, updated_at = excluded.updated_at;
                """,
                (user_id, 1 if use_journey else 0, now_iso),
            )
            conn.execute("DELETE FROM journey_steps WHERE user_id = ?;", (user_id,))
            for idx, step in enumerate(steps[:10], start=1):
                headers, runtime_fields = extract_journey_inputs(step)
                step_id = str(step.get("step_id") or f"step_{idx}_{int(time.time() * 1000)}")
                conn.execute(
                    """
                    INSERT INTO journey_steps (
                        user_id, step_id, step_order, name, method, path,
                        headers_json, expected_status, extract_json_key, runtime_fields_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        user_id,
                        step_id,
                        idx,
                        str(step.get("name") or f"Step {idx}"),
                        str(step.get("method") or "GET").upper(),
                        target_template(step.get("path", "/")),
                        json.dumps(headers),
                        int(step.get("expected_status", 200)),
                        str(step.get("extract_json_key") or ""),
                        json.dumps(runtime_fields),
                    ),
                )
        return db_get_journey(user_id)
    finally:
        conn.close()


def db_save_journey_dry_run(dry_run_data: list[dict[str, Any]] | None, user_id: str) -> None:
    now_iso = utc_now_iso()
    conn = get_sqlite_connection()
    try:
        with conn:
            _ensure_sqlite_profile(conn, user_id)
            conn.execute(
                """
                INSERT INTO journey_configs (user_id, use_journey, last_dry_run_json, updated_at)
                VALUES (?, 0, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET last_dry_run_json = excluded.last_dry_run_json, updated_at = excluded.updated_at;
                """,
                (user_id, json.dumps(sanitize_dry_run_history(dry_run_data)), now_iso),
            )
    finally:
        conn.close()


def db_save_run(data: dict[str, Any], owner_id: str) -> dict[str, Any]:
    rec = prepare_run_record(data, owner_id)
    now_iso = utc_now_iso()
    cols_sql = ", ".join((*TEST_RUN_INSERT_COLUMNS, "created_at_utc"))
    placeholders_sql = ", ".join(["?"] * (len(TEST_RUN_INSERT_COLUMNS) + 1))
    values = [*test_run_insert_values(rec, sqlite_mode=True), now_iso]
    conn = get_sqlite_connection()
    try:
        with conn:
            _ensure_sqlite_profile(conn, owner_id)
            conn.execute(
                f"INSERT INTO test_runs ({cols_sql}) VALUES ({placeholders_sql}) ON CONFLICT(run_id) DO NOTHING;",
                values,
            )
    finally:
        conn.close()

    existing = db_get_run(rec["run_id"], owner_id)
    if existing is None:
        raise ValueError("A different operator already owns this run ID.")
    return existing


def db_get_run(run_id: str, owner_id: str) -> dict[str, Any] | None:
    conn = get_sqlite_connection()
    try:
        row = conn.execute(
            "SELECT * FROM test_runs WHERE run_id = ? AND user_id = ? AND deleted_at IS NULL;",
            (run_id, owner_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def db_compare_run_rows(owner_id: str, base: str, candidate: str) -> list[dict[str, Any]]:
    conn = get_sqlite_connection()
    try:
        rows = conn.execute(
            f"SELECT {SUMMARY_RUN_COLUMNS} FROM test_runs "
            "WHERE user_id = ? AND run_id IN (?, ?) AND deleted_at IS NULL;",
            (owner_id, base, candidate),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def db_list_runs_page(
    owner_id: str, *, limit: int = 25, cursor: str | None = None, mode: str | None = None,
    verdict: str | None = None, search: str | None = None,
) -> dict[str, Any]:
    sql, params = _history_query(owner_id, limit, cursor, mode, verdict, search, postgres=False)
    conn = get_sqlite_connection()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return _history_page(rows, limit)


def db_dashboard_runs(owner_id: str) -> dict[str, dict[str, Any]]:
    conn = get_sqlite_connection()
    try:
        rows = conn.execute(_dashboard_runs_query("?1"), (owner_id,))
        return {row["slot"]: dict(row) for row in rows}
    finally:
        conn.close()


def db_soft_delete_runs(owner_id: str) -> int:
    now_iso = utc_now_iso()
    conn = get_sqlite_connection()
    try:
        with conn:
            cur = conn.execute(
                "UPDATE test_runs SET deleted_at = ? WHERE user_id = ? AND deleted_at IS NULL;",
                (now_iso, owner_id),
            )
            return cur.rowcount
    finally:
        conn.close()


def _sanitize_dlq_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip sensitive query strings from persisted DLQ payloads before storage."""
    cleaned = dict(payload or {})
    if cleaned.get("target_url"):
        cleaned["target_url"] = target_template(cleaned["target_url"])
    for list_key in ("step_metrics", "failure_breakdown"):
        items = cleaned.get(list_key)
        if isinstance(items, list):
            sanitized_items = []
            for item in items:
                if isinstance(item, dict) and item.get("path"):
                    path_val = str(item["path"])
                    sanitized_path = (
                        target_template(path_val)
                        if "://" in path_val
                        else path_val.split("#", 1)[0].split("?", 1)[0]
                    )
                    sanitized_items.append({**item, "path": sanitized_path})
                else:
                    sanitized_items.append(item)
            cleaned[list_key] = sanitized_items
    return cleaned


def db_record_dlq(
    entity_type: str,
    entity_id: str,
    user_id: str | None,
    payload: dict[str, Any],
    error_message: str,
) -> int:
    sanitized = _sanitize_dlq_payload(payload)
    now_iso = utc_now_iso()
    conn = get_sqlite_connection()
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO failed_persistence_dlq (entity_type, entity_id, user_id, payload_json, error_message, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (entity_type, entity_id, user_id, encode_json_field(sanitized, "{}"), error_message[:1000], now_iso),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def db_list_dlq(status: str = "pending") -> list[dict[str, Any]]:
    conn = get_sqlite_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM failed_persistence_dlq WHERE status = ? ORDER BY id ASC;",
            (status,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def db_replay_dlq(limit: int = 50, entity_id: str | None = None) -> dict[str, int]:
    """Replay pending local_dev SQLite DLQ items idempotently and mark exhausted rows dead after 5 tries."""
    safe_limit = max(1, min(int(limit), 500))
    conn = get_sqlite_connection()
    try:
        if entity_id:
            rows = conn.execute(
                "SELECT * FROM failed_persistence_dlq WHERE status = 'pending' AND entity_id = ? ORDER BY id ASC LIMIT ?;",
                (entity_id, safe_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM failed_persistence_dlq WHERE status = 'pending' ORDER BY id ASC LIMIT ?;",
                (safe_limit,),
            ).fetchall()
    finally:
        conn.close()

    replayed = 0
    failed = 0
    for raw_row in rows:
        row = dict(raw_row)
        dlq_id = int(row["id"])
        entity_type = row.get("entity_type")
        owner_id = row.get("user_id")
        try:
            payload = decode_json_field(row.get("payload_json"), {})
            if not isinstance(payload, dict):
                raise ValueError("Invalid DLQ payload JSON.")
            if entity_type == "test_run" and owner_id:
                db_save_run(payload, str(owner_id))
            else:
                raise ValueError(f"Unsupported DLQ entry: {entity_type}")
        except Exception as exc:
            now_iso = utc_now_iso()
            err_msg = str(exc)[:1000]
            conn = get_sqlite_connection()
            try:
                with conn:
                    conn.execute(
                        """
                        UPDATE failed_persistence_dlq
                        SET retry_count = retry_count + 1,
                            last_retry_at = ?,
                            error_message = ?,
                            status = CASE WHEN retry_count + 1 >= 5 THEN 'dead' ELSE 'pending' END
                        WHERE id = ?;
                        """,
                        (now_iso, err_msg, dlq_id),
                    )
            finally:
                conn.close()
            failed += 1
            continue
        now_iso = utc_now_iso()
        conn = get_sqlite_connection()
        try:
            with conn:
                conn.execute(
                    "UPDATE failed_persistence_dlq SET status = 'replayed', retry_count = retry_count + 1, last_retry_at = ? WHERE id = ?;",
                    (now_iso, dlq_id),
                )
        finally:
            conn.close()
        replayed += 1
    return {"replayed": replayed, "failed": failed}


def get_postgres_repository() -> PostgresRepository | None:
    pool = get_pg_pool()
    return PostgresRepository(pool) if pool is not None else None


async def replay_pending_dlq(*, limit: int = 50, entity_id: str | None = None) -> dict[str, int]:
    """Drain pending DLQ rows via PostgresRepository or local_dev SQLite fallback."""
    repo = get_postgres_repository()
    if repo is not None:
        if not hasattr(repo, "replay"):
            return {"replayed": 0, "failed": 0}
        return await repo.replay(limit=limit, entity_id=entity_id)
    from backend.core.db_async import run_db_write

    return await run_db_write(db_replay_dlq, limit=limit, entity_id=entity_id)

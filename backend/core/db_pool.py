"""Bounded asyncpg connection pool configured for Supabase PgBouncer Transaction Pooling."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import ssl
from typing import Any
from urllib.parse import parse_qs, urlsplit

import asyncpg
try:
    import certifi
except ImportError:  # pragma: no cover - optional fallback if certifi absent
    certifi = None

from backend.core.config import Settings, settings, validate_database_settings

_POOL: asyncpg.Pool | None = None
_POOL_LOCK = asyncio.Lock()


def _resolve_pg_ssl(dsn: str) -> ssl.SSLContext | None:
    """Build strict OS/certifi SSLContext when sslmode requires verification without root.crt."""
    query = {k.lower(): v for k, v in parse_qs(urlsplit(dsn).query).items()}
    raw_mode = (query.get("sslmode") or [os.getenv("PGSSLMODE", "")])[-1]
    sslmode = raw_mode.strip().lower().replace("_", "-")
    if sslmode not in {"verify-full", "verify-ca"}:
        return None

    explicit_ca = (query.get("sslrootcert") or [os.getenv("PGSSLROOTCERT", "")])[-1].strip()
    if explicit_ca:
        return None
    try:
        if (Path.home() / ".postgresql" / "root.crt").is_file():
            return None
    except RuntimeError:
        pass

    ctx = ssl.create_default_context()
    if certifi is not None:
        cafile = certifi.where()
        if cafile and Path(cafile).is_file():
            ctx.load_verify_locations(cafile=cafile)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = sslmode == "verify-full"
    return ctx


async def init_pg_pool(cfg: Settings | None = None) -> asyncpg.Pool:
    """Initialize and return the bounded PostgreSQL connection pool."""
    global _POOL
    active_cfg = cfg or settings
    validate_database_settings(active_cfg)
    if not active_cfg.uses_postgres:
        raise RuntimeError("Cannot initialize PostgreSQL pool without a postgresql:// DATABASE_URL.")

    ssl_ctx = _resolve_pg_ssl(active_cfg.database_url)
    pool_kwargs: dict[str, Any] = {
        "dsn": active_cfg.database_url,
        "min_size": active_cfg.db_pool_min_size,
        "max_size": active_cfg.db_pool_max_size,
        # Required for Supabase PgBouncer Transaction Pooler (port 6543)
        "statement_cache_size": 0,
        "command_timeout": 10.0,
        "timeout": 10.0,
    }
    if ssl_ctx is not None:
        pool_kwargs["ssl"] = ssl_ctx

    async with _POOL_LOCK:
        if _POOL is not None:
            return _POOL
        _POOL = await asyncpg.create_pool(**pool_kwargs)
        return _POOL


def get_pg_pool() -> asyncpg.Pool | None:
    """Return the active asyncpg pool if initialized."""
    return _POOL


async def close_pg_pool() -> None:
    """Drain and close the active asyncpg pool cleanly on shutdown."""
    global _POOL
    async with _POOL_LOCK:
        if _POOL is not None:
            await _POOL.close()
            _POOL = None


async def ping_pg_pool(pool: Any | None = None) -> bool:
    """Verify PostgreSQL connectivity for /readyz probes."""
    target_pool = pool or _POOL
    if target_pool is None:
        return False
    async with target_pool.acquire(timeout=3.0) as conn:
        result = await conn.fetchval("SELECT 1;")
        return result == 1

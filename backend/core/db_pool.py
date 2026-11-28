"""Bounded asyncpg connection pool configured for Supabase PgBouncer Transaction Pooling."""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg

from backend.core.config import Settings, settings, validate_database_settings

_POOL: asyncpg.Pool | None = None
_POOL_LOCK = asyncio.Lock()


async def init_pg_pool(cfg: Settings | None = None) -> asyncpg.Pool:
    """Initialize and return the bounded PostgreSQL connection pool."""
    global _POOL
    active_cfg = cfg or settings
    validate_database_settings(active_cfg)
    if not active_cfg.uses_postgres:
        raise RuntimeError("Cannot initialize PostgreSQL pool without a postgresql:// DATABASE_URL.")

    async with _POOL_LOCK:
        if _POOL is not None:
            return _POOL
        _POOL = await asyncpg.create_pool(
            dsn=active_cfg.database_url,
            min_size=active_cfg.db_pool_min_size,
            max_size=active_cfg.db_pool_max_size,
            # Required for Supabase PgBouncer Transaction Pooler (port 6543)
            statement_cache_size=0,
            command_timeout=10.0,
            timeout=10.0,
        )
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

"""PostgreSQL ownership and cancellation for production load runs."""

import asyncio
from dataclasses import dataclass
import time

from backend.core.config import settings
from backend.core.database import PostgresRepository
from backend.core.db_pool import get_pg_pool
from backend.core.operator_lifecycle import operator_digest

# Workers stop locally before another coordinator can acquire an expired lease.
LEASE_SECONDS = 12
WORKER_SECONDS = 8
COMMAND_TIMEOUT = 0.75


@dataclass
class RunLeases:
    pool: object

    async def claim(self, owner: str, run: str, guard: str) -> float | None:
        start = time.monotonic()
        async with asyncio.timeout(COMMAND_TIMEOUT), self.pool.acquire() as conn:
            digest = operator_digest(owner)
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1::text, 530147));", digest)
                row = await conn.fetchval("""
                    INSERT INTO load_run_leases (user_id, run_id, guard_id, owner_digest, expires_at)
                    SELECT $1, $2, $3, $4, CLOCK_TIMESTAMP() + $5 * INTERVAL '1 second'
                    WHERE NOT EXISTS (SELECT 1 FROM operator_deletions WHERE owner_digest = $4)
                      AND NOT EXISTS (SELECT 1 FROM revoked_guard_ids WHERE guard_id = $3)
                    ON CONFLICT (user_id) DO UPDATE SET run_id = EXCLUDED.run_id,
                        guard_id = EXCLUDED.guard_id, expires_at = EXCLUDED.expires_at, cancel_requested = FALSE
                    WHERE load_run_leases.expires_at <= CLOCK_TIMESTAMP()
                    RETURNING run_id;
                """, owner, run, guard, digest, float(LEASE_SECONDS))
                if row:
                    await PostgresRepository(self.pool).record_load_start(conn, owner, run)
        return start + WORKER_SECONDS if row else None

    async def renew(self, runs: list[str]) -> tuple[float, dict[str, bool]]:
        start = time.monotonic()
        async with asyncio.timeout(COMMAND_TIMEOUT), self.pool.acquire() as conn:
            rows = await conn.fetch("""
                UPDATE load_run_leases SET expires_at = CLOCK_TIMESTAMP() + $2 * INTERVAL '1 second'
                WHERE run_id = ANY($1::text[]) AND expires_at > CLOCK_TIMESTAMP()
                RETURNING run_id, cancel_requested OR EXISTS (
                    SELECT 1 FROM operator_deletions WHERE owner_digest = load_run_leases.owner_digest
                ) AS cancel_requested;
            """, runs, float(LEASE_SECONDS))
        return start + WORKER_SECONDS, {row["run_id"]: row["cancel_requested"] for row in rows}

    async def cancel(self, owner: str) -> bool:
        async with asyncio.timeout(COMMAND_TIMEOUT), self.pool.acquire() as conn:
            return bool(await conn.fetchval("""
                UPDATE load_run_leases SET cancel_requested = TRUE
                WHERE user_id = $1 AND expires_at > CLOCK_TIMESTAMP() RETURNING run_id;
            """, owner))

    async def is_active(self, owner: str) -> bool:
        async with asyncio.timeout(COMMAND_TIMEOUT), self.pool.acquire() as conn:
            return bool(await conn.fetchval("""
                SELECT EXISTS (
                    SELECT 1 FROM load_run_leases WHERE user_id = $1 AND expires_at > CLOCK_TIMESTAMP()
                );
            """, owner))

    async def release(self, owner: str, run: str) -> None:
        async with asyncio.timeout(COMMAND_TIMEOUT), self.pool.acquire() as conn:
            await conn.execute("DELETE FROM load_run_leases WHERE user_id = $1 AND run_id = $2;", owner, run)


def production_leases() -> RunLeases | None:
    if not settings.is_production:
        return None
    pool = get_pg_pool()
    if pool is None:
        raise RuntimeError("Run coordination requires PostgreSQL.")
    return RunLeases(pool)

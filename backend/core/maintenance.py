"""Bounded, replica-safe retention for PostgreSQL deployments."""

from backend.core.db_shared import LOAD_TEST_WINDOW_SECONDS

MAINTENANCE_BATCH = 200


async def maintain_postgres(pool) -> dict[str, int]:
    async with pool.acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval("SELECT pg_try_advisory_xact_lock(1347769160, 2);"):
                return {}
            cleared = await conn.fetchval("""
                WITH expired AS (
                    SELECT user_id, guard_id, creator_device_hash, bound_host_hash
                    FROM active_target_state
                    WHERE active_guard_active AND guard_id IS NOT NULL
                        AND expires_at <= EXTRACT(EPOCH FROM NOW())
                    ORDER BY expires_at, user_id LIMIT $1 FOR UPDATE SKIP LOCKED
                ), burned AS (
                    INSERT INTO revoked_guard_ids (
                        guard_id, burn_reason, burned_at, creator_device_hash, bound_host_hash
                    )
                    SELECT guard_id, 'EXPIRED_48H', EXTRACT(EPOCH FROM NOW()), creator_device_hash, bound_host_hash
                    FROM expired ON CONFLICT (guard_id) DO NOTHING
                ), cleared AS (
                    UPDATE active_target_state AS target
                    SET guard_id = NULL, handshake_secret = NULL, expected_file_sha256 = NULL,
                        is_verified = FALSE, active_guard_active = FALSE, expires_at = 0,
                        creator_device_hash = NULL, bound_host_hash = NULL, is_sandbox = FALSE,
                        last_burn_reason = 'EXPIRED_48H', last_revoked_guard_id = expired.guard_id, updated_at = NOW()
                    FROM expired WHERE target.user_id = expired.user_id AND target.guard_id = expired.guard_id
                    RETURNING target.user_id
                ) SELECT COUNT(*) FROM cleared;
            """, MAINTENANCE_BATCH)
            counts = {"expired_guards": cleared}
            for label, table, key, where, order in (
                ("archived_runs", "test_runs", "run_id", "deleted_at <= NOW() - INTERVAL '30 days'", "deleted_at"),
                ("generation_logs", "guard_generation_log", "id", "created_at <= NOW() - INTERVAL '30 days' AND expires_at <= EXTRACT(EPOCH FROM NOW())", "created_at"),
                ("finished_dlq", "failed_persistence_dlq", "id",
                 "(status = 'replayed' AND COALESCE(last_retry_at, created_at) <= NOW() - INTERVAL '30 days') OR "
                 "(status = 'dead' AND COALESCE(last_retry_at, created_at) <= NOW() - INTERVAL '90 days')", "id"),
                ("expired_run_leases", "load_run_leases", "user_id", "expires_at <= NOW() - INTERVAL '1 day'", "expires_at"),
                ("expired_load_test_starts", "load_test_starts", "run_id",
                 f"started_at <= EXTRACT(EPOCH FROM NOW()) - {LOAD_TEST_WINDOW_SECONDS}", "started_at"),
            ):
                status = await conn.execute(
                    f"DELETE FROM {table} WHERE {key} IN (SELECT {key} FROM {table} WHERE {where} "
                    f"ORDER BY {order}, {key} LIMIT $1 FOR UPDATE SKIP LOCKED);",
                    MAINTENANCE_BATCH,
                )
                counts[label] = int(status.split()[-1])
            return counts

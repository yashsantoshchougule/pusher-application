"""Run the real migration and repository paths in a fresh CI PostgreSQL database."""

import asyncio
import importlib.util
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit

import asyncpg
import pytest

from backend.core.config import Settings
from backend.core.database import PostgresRepository
from backend.core.db_pool import close_pg_pool, init_pg_pool
from backend.core.db_shared import LoadTestQuotaExceededError
from backend.core.maintenance import maintain_postgres
from backend.core.migrations import apply_pg_migrations, list_migration_pairs, rollback_pg_migration
from backend.core.run_leases import RunLeases


schema_spec = importlib.util.spec_from_file_location(
    "check_staging_database", Path(__file__).resolve().parents[1] / "verification" / "check_staging_database.py"
)
schema_check = importlib.util.module_from_spec(schema_spec)
schema_spec.loader.exec_module(schema_check)


@pytest.mark.asyncio
async def test_native_postgres_upgrade_permissions_and_rollback(tmp_path: Path):
    dsn = os.environ.get("PUSHER_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("PUSHER_TEST_POSTGRES_DSN is supplied by the disposable PostgreSQL CI service.")
    url = urlsplit(dsn)
    if (url.scheme, url.hostname, url.path, url.username) != ("postgresql", "127.0.0.1", "/pusher_ci", "pusher_ci") or url.query:
        pytest.fail("Native database verification requires the dedicated loopback pusher_ci instance.")

    versions = list_migration_pairs()
    pool = await init_pg_pool(Settings(DATABASE_URL=dsn, PUSHER_MODE="local_dev"))
    try:
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT to_regclass('public.test_runs')") is None, "Use a fresh CI database."
            await conn.execute("""
                CREATE ROLE anon;
                CREATE ROLE authenticated;
                CREATE ROLE service_role BYPASSRLS;
                CREATE SCHEMA auth;
                CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE SQL AS $$ SELECT NULL::uuid $$;
                ALTER DEFAULT PRIVILEGES GRANT ALL ON TABLES TO anon, authenticated, service_role;
                ALTER DEFAULT PRIVILEGES GRANT ALL ON SEQUENCES TO anon, authenticated, service_role;
            """)
            for pair in versions[:4]:
                for source in (pair.up_path, pair.down_path):
                    shutil.copyfile(source, tmp_path / source.name)
            assert await apply_pg_migrations(conn, tmp_path) == [pair.version for pair in versions[:4]]
            await conn.execute("""
                INSERT INTO user_profiles (user_key, user_id, email)
                VALUES ('fixture', 'fixture', 'fixture@example.invalid');
            """)

        async def upgrade():
            async with pool.acquire() as conn:
                return await apply_pg_migrations(conn)

        applied = await asyncio.gather(upgrade(), upgrade())
        assert sorted(applied, key=len) == [[], [pair.version for pair in versions[4:]]]

        async with pool.acquire() as conn:
            expected = {pair.version for pair in versions}
            assert await schema_check.inspect_staging_schema(conn, expected) == []
            await conn.execute("""
                ALTER TABLE public.test_runs DISABLE ROW LEVEL SECURITY;
                GRANT SELECT (run_id) ON public.test_runs TO authenticated;
                GRANT SELECT ON public.traffic_config TO PUBLIC;
            """)
            errors = await schema_check.inspect_staging_schema(conn, expected | {"fixture_extra_migration"})
            assert set(errors) == {
                "Row-level security is disabled on test_runs.",
                "Client-role or public privileges exist on test_runs.",
                "Client-role or public privileges exist on traffic_config.",
                "The migration ledger differs from this checkout.",
            }
            await conn.execute("""
                ALTER TABLE public.test_runs ENABLE ROW LEVEL SECURITY;
                REVOKE SELECT (run_id) ON public.test_runs FROM authenticated;
                REVOKE SELECT ON public.traffic_config FROM PUBLIC;
            """)
            assert await schema_check.inspect_staging_schema(conn, expected) == []

        repo = PostgresRepository(pool)
        assert (await repo.get_profile("fixture"))["contact_email"] == ""
        assert await repo.get_profile("another-owner") is None
        leases = RunLeases(pool)
        winners = await asyncio.gather(
            leases.claim("fixture", "lease-a", "guard-a"),
            leases.claim("fixture", "lease-b", "guard-b"),
        )
        assert sum(result is not None for result in winners) == 1
        winner = "lease-a" if winners[0] is not None else "lease-b"
        loser = "lease-b" if winner == "lease-a" else "lease-a"
        await leases.release("fixture", loser)
        assert not await leases.cancel("another-owner")
        assert await leases.cancel("fixture")
        assert (await leases.renew([winner, loser]))[1] == {winner: True}
        with pytest.raises(ValueError, match="no longer owns"):
            await repo.save_run({"run_id": loser, "target_url": "https://example.invalid"}, "fixture", require_lease=True)
        await leases.release("fixture", winner)
        assert await leases.claim("fixture", "lease-c", "guard-c") is not None
        await leases.release("fixture", "lease-c")
        async def start_attempt(i):
            try:
                return await repo.reserve_load_start("fixture", f"quota-{i}", "guard-c")
            except LoadTestQuotaExceededError:
                return False

        assert sum(await asyncio.gather(*(start_attempt(i) for i in range(5)))) == 3
        with pytest.raises(LoadTestQuotaExceededError):
            await leases.claim("fixture", "over-quota", "guard-c")
        assert not await leases.is_active("fixture")
        assert await repo.reserve_load_start("other-fixture", "other-start", "guard-c")
        async with pool.acquire() as conn:
            await conn.execute("""
                UPDATE load_test_starts SET started_at = EXTRACT(EPOCH FROM NOW()) - 86401
                WHERE run_id = $1;
            """, winner)
        assert await leases.claim("fixture", "after-window", "guard-c") is not None
        await leases.release("fixture", "after-window")
        entry = await repo.record_dlq("test_run", "run-fixture", "fixture", {
            "run_id": "run-fixture", "target_url": "https://example.invalid",
        }, "fixture")
        results = await asyncio.gather(repo.retry_dlq(entry), repo.retry_dlq(entry))
        assert results.count("replayed") == 1 and results.count(None) == 1
        assert (await repo.get_run("run-fixture", "fixture"))["run_id"] == "run-fixture"
        assert await repo.get_run("run-fixture", "another-owner") is None
        async with pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO active_target_state (user_id, guard_id, handshake_secret, expires_at, active_guard_active)
                VALUES ('fixture', 'expired-fixture', 'fixture-secret', 1, TRUE);
                UPDATE test_runs SET deleted_at = NOW() - INTERVAL '31 days' WHERE run_id = 'run-fixture';
            """)
        cleaned = await maintain_postgres(pool)
        assert cleaned["expired_guards"] == 1 and cleaned["archived_runs"] == 1
        assert await repo.burned_guard_ids({"expired-fixture", "other"}) == {"expired-fixture"}
        assert (await repo.get_active_target("fixture"))["guard_id"] is None
        assert await repo.get_run("run-fixture", "fixture") is None
        async with pool.acquire() as conn:
            tables = await conn.fetch("""
                SELECT relname, relrowsecurity FROM pg_class
                JOIN pg_namespace ON pg_namespace.oid = relnamespace
                WHERE nspname = 'public' AND relkind = 'r'
            """)
            assert tables and all(row["relrowsecurity"] for row in tables)
            for role in ("anon", "authenticated", "service_role"):
                for table in tables:
                    assert not await conn.fetchval(
                        "SELECT has_table_privilege($1, $2, 'SELECT,INSERT,UPDATE,DELETE')",
                        role, table["relname"],
                    )
                async with conn.transaction():
                    await conn.execute(f"SET LOCAL ROLE {role}")
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        async with conn.transaction():
                            await conn.fetch("SELECT * FROM user_profiles")
            latest = versions[-1].version
            assert await rollback_pg_migration(conn, latest)
            assert await apply_pg_migrations(conn) == [latest]
    finally:
        await close_pg_pool()

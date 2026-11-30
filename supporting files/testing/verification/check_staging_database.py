"""Read-only schema verification for a preflight-validated staging connection."""

import asyncio
import sys

import asyncpg

from backend.core.db_pool import _resolve_pg_ssl
from backend.core.migrations import list_migration_pairs


APP_TABLES = {
    "active_target_state", "failed_persistence_dlq", "guard_generation_log", "issued_guards",
    "journey_configs", "journey_steps", "load_run_leases", "load_test_starts", "operator_deletions", "revoked_guard_ids",
    "schema_migrations", "test_runs", "traffic_config", "user_profiles",
}
CLIENT_ROLES = {"anon", "authenticated", "service_role"}


async def inspect_staging_schema(conn, expected_versions):
    async with conn.transaction(readonly=True):
        rows = await conn.fetch("""
            SELECT c.relname, c.relrowsecurity,
                EXISTS (
                    SELECT 1 FROM pg_roles r WHERE r.rolname = ANY($2::text[])
                    AND (
                        has_table_privilege(r.oid, c.oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
                        OR has_any_column_privilege(r.oid, c.oid, 'SELECT, INSERT, UPDATE, REFERENCES')
                    )
                ) OR EXISTS (
                    SELECT 1 FROM aclexplode(c.relacl) grants WHERE grants.grantee = 0
                ) AS client_access
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relname = ANY($1::text[])
        """, sorted(APP_TABLES), sorted(CLIENT_ROLES))
        missing = APP_TABLES.difference(row["relname"] for row in rows)
        roles = await conn.fetch("SELECT rolname FROM pg_roles WHERE rolname = ANY($1::text[])", sorted(CLIENT_ROLES))
        errors = [f"Missing application table: {name}." for name in sorted(missing)]
        errors.extend(f"Missing hosted role: {role}." for role in sorted(CLIENT_ROLES.difference(row["rolname"] for row in roles)))
        for row in sorted(rows, key=lambda row: row["relname"]):
            if not row["relrowsecurity"]:
                errors.append(f"Row-level security is disabled on {row['relname']}.")
            if row["client_access"]:
                errors.append(f"Client-role or public privileges exist on {row['relname']}.")
        if "schema_migrations" not in missing:
            ledger = await conn.fetch("SELECT version FROM public.schema_migrations")
            if {row["version"] for row in ledger} != expected_versions:
                errors.append("The migration ledger differs from this checkout.")
        return errors


def check_database(dsn):
    async def run():
        conn = await asyncpg.connect(dsn, ssl=_resolve_pg_ssl(dsn), timeout=10, command_timeout=10,
                                     statement_cache_size=0)
        try:
            expected = {pair.version for pair in list_migration_pairs()}
            return await inspect_staging_schema(conn, expected)
        finally:
            await conn.close(timeout=5)

    try:
        errors = asyncio.run(run())
    except (asyncpg.PostgresError, OSError, ValueError):
        print("Could not verify staging PostgreSQL over TLS or read its schema metadata.", file=sys.stderr)
        return 1
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print("Verified staging pooler TLS, migration ledger, row-level security and client privileges.")
    return 0

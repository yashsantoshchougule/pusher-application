"""Versioned up/down SQL migration discovery and transactional PostgreSQL runner."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core.config import ROOT_DIR

MIGRATIONS_DIR = ROOT_DIR / "migrations" / "versions"
# Two-int namespace stays separate from single-int Guard quota locks.
_MIGRATION_LOCK_SQL = "SELECT pg_advisory_xact_lock(1347769160, 1);"


@dataclass(frozen=True, slots=True)
class MigrationPair:
    version: str
    up_path: Path
    down_path: Path


def list_migration_pairs(migrations_dir: Path = MIGRATIONS_DIR) -> list[MigrationPair]:
    """Discover sorted versioned migrations and enforce paired up/down rollback files."""
    if not migrations_dir.is_dir():
        raise FileNotFoundError(f"Migrations directory does not exist: {migrations_dir}")

    up_files = sorted(migrations_dir.glob("*.up.sql"))
    pairs: list[MigrationPair] = []
    for up_path in up_files:
        version = up_path.name[: -len(".up.sql")]
        down_path = migrations_dir / f"{version}.down.sql"
        if not down_path.is_file():
            raise FileNotFoundError(
                f"Migration '{up_path.name}' is missing its required rollback file '{down_path.name}'."
            )
        pairs.append(MigrationPair(version=version, up_path=up_path, down_path=down_path))
    return pairs


async def ensure_migrations_table(conn: Any) -> None:
    """Ensure the PostgreSQL migration ledger table exists."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )


async def apply_pg_migrations(conn: Any, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Serialize migration decisions and atomically apply pending SQL."""
    pairs = list_migration_pairs(migrations_dir)
    executed: list[str] = []
    async with conn.transaction():
        await conn.execute(_MIGRATION_LOCK_SQL)
        await ensure_migrations_table(conn)
        applied_rows = await conn.fetch("SELECT version FROM schema_migrations;")
        already_applied = {row["version"] for row in applied_rows}
        for pair in pairs:
            if pair.version in already_applied:
                continue
            sql_text = pair.up_path.read_text(encoding="utf-8")
            await conn.execute(sql_text)
            await conn.execute(
                "INSERT INTO schema_migrations (version) VALUES ($1);",
                pair.version,
            )
            executed.append(pair.version)
    return executed


async def rollback_pg_migration(conn: Any, version: str, migrations_dir: Path = MIGRATIONS_DIR) -> bool:
    """Rollback a specific applied migration using its paired *.down.sql script."""
    pairs = {pair.version: pair for pair in list_migration_pairs(migrations_dir)}
    if version not in pairs:
        raise ValueError(f"Unknown migration version '{version}'.")

    async with conn.transaction():
        await conn.execute(_MIGRATION_LOCK_SQL)
        await ensure_migrations_table(conn)
        rows = await conn.fetch("SELECT version FROM schema_migrations;")
        applied = {row["version"] for row in rows}
        if version not in applied:
            return False
        if version != max(applied):
            raise ValueError("Roll back newer migrations first.")

        down_sql = pairs[version].down_path.read_text(encoding="utf-8")
        await conn.execute(down_sql)
        await conn.execute(
            "DELETE FROM schema_migrations WHERE version = $1;",
            version,
        )
    return True

"""Operator request tracking and durable account deletion status."""

from __future__ import annotations

import asyncio
from collections import defaultdict
import hashlib

from backend.core.database import db_operator_deletion, db_set_operator_deletion, get_postgres_repository
from backend.core.db_async import run_db_read, run_db_write

active_requests: dict[str, set[asyncio.Event]] = defaultdict(set)
deleting_operators: set[str] = set()


def operator_digest(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()


async def operator_deletion(user_id: str) -> bool | None:
    if not user_id.startswith("supabase:"):
        return None
    digest = operator_digest(user_id)
    repo = get_postgres_repository()
    if repo is None:
        return await run_db_read(db_operator_deletion, digest)
    return await repo.operator_deletion(digest)


async def set_operator_deletion(user_id: str, *, pending: bool) -> None:
    if not user_id.startswith("supabase:"):
        return
    digest = operator_digest(user_id)
    repo = get_postgres_repository()
    if repo is None:
        await run_db_write(db_set_operator_deletion, digest, pending=pending)
    else:
        await repo.set_operator_deletion(digest, pending=pending)

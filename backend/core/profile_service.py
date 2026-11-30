"""Multi-tenant operator profile, data export, and account deletion service (Clauses #84, #85)."""

from __future__ import annotations

import asyncio
from typing import Any

from backend.core.config import MAX_RAM_BUDGET_MB
from backend.core.database import (
    db_get_journey,
    db_get_profile,
    db_get_traffic_config,
    db_list_runs_page,
    db_purge_operator_data,
    db_save_profile,
    get_postgres_repository,
)
from backend.core.db_async import run_db_read, run_db_write
from backend.core.db_shared import clamp_ram_limit, utc_now_iso
from backend.core.dry_run_control import active_dry_runs
from backend.core.load_engine import broadcast_ws_telemetry
from backend.core.operator_lifecycle import active_requests, deleting_operators, operator_deletion, operator_digest, set_operator_deletion
from backend.core.run_manager import run_manager
from backend.core.run_leases import production_leases
from backend.core.supabase_admin import supabase_admin


def sanitize_profile_data(data: dict[str, Any]) -> dict[str, Any]:
    """Validate and clamp operator profile fields (51 MB to 4,096 MB parity)."""
    ram_mb = clamp_ram_limit(data.get("default_ram_ceiling_mb"), 500)
    ram_mb = min(ram_mb, MAX_RAM_BUDGET_MB)

    return {
        "email": str(data.get("email", "")).strip()[:150],
        "contact_email": str(data.get("contact_email", "")).strip()[:254],
        "full_name": str(data.get("full_name", "")).strip()[:100],
        "username": str(data.get("username", "")).strip()[:50],
        "role_title": str(data.get("role_title", "")).strip()[:80],
        "organization": str(data.get("organization", "")).strip()[:100],
        "github_username": str(data.get("github_username", "")).strip()[:60],
        "avatar_url": str(data.get("avatar_url", "")).strip()[:300],
        "bio_notes": str(data.get("bio_notes", "")).strip()[:1000],
        "default_ram_ceiling_mb": ram_mb,
    }


def _default_profile_payload(email: str, full_name: str = "") -> dict[str, Any]:
    return {
        "email": email or "operator@pusher.local",
        "full_name": full_name.strip()[:100] or "Pusher Operator",
        "username": (email.split("@", 1)[0] if "@" in email else "operator")[:50],
        "role_title": "",
        "organization": "",
        "github_username": "",
        "avatar_url": "",
        "bio_notes": "",
        "default_ram_ceiling_mb": 500,
    }


def get_or_create_profile(user_key: str, email: str = "operator@pusher.local", full_name: str = "") -> dict[str, Any]:
    """Synchronous local_dev profile retrieval or default seed."""
    profile = db_get_profile(user_key)
    if profile:
        return profile
    return db_save_profile(user_key, _default_profile_payload(email, full_name))


def update_user_profile(user_key: str, data: dict[str, Any]) -> dict[str, Any]:
    """Synchronous local_dev profile update preserving omitted fields."""
    existing = get_or_create_profile(user_key, str(data.get("email") or ""))
    sanitized = {field: value for field, value in sanitize_profile_data(data).items() if field in data}
    if "email" in sanitized and not sanitized["email"] and existing.get("email"):
        sanitized["email"] = existing["email"]
    existing.pop("contact_email", None)
    return db_save_profile(user_key, {**existing, **sanitized})


async def async_get_or_create_profile(user_key: str, email: str = "operator@pusher.local", full_name: str = "") -> dict[str, Any]:
    """Retrieve or seed the operator profile using Postgres when active, else local_dev fallback."""
    repo = get_postgres_repository()
    if repo is None:
        return await run_db_write(get_or_create_profile, user_key=user_key, email=email, full_name=full_name)

    profile = await repo.get_profile(user_key)
    if profile:
        return profile
    return await repo.save_profile(user_key, _default_profile_payload(email, full_name))


async def async_update_user_profile(user_key: str, data: dict[str, Any]) -> dict[str, Any]:
    """Update operator profile cleanly on Postgres or local_dev fallback."""
    repo = get_postgres_repository()
    if repo is None:
        return await run_db_write(update_user_profile, user_key=user_key, data=data)

    existing = await async_get_or_create_profile(user_key, str(data.get("email") or ""))
    sanitized = {field: value for field, value in sanitize_profile_data(data).items() if field in data}
    if "email" in sanitized and not sanitized["email"] and existing.get("email"):
        sanitized["email"] = existing["email"]
    existing.pop("contact_email", None)
    return await repo.save_profile(user_key, {**existing, **sanitized})


async def async_export_operator_data(user_key: str, email: str = "") -> dict[str, Any]:
    """Export operator profile, traffic config, sanitized journeys, and runs (Clause #85)."""
    repo = get_postgres_repository()
    if repo is None:
        profile = await run_db_write(get_or_create_profile, user_key=user_key, email=email)
        traffic = await run_db_read(db_get_traffic_config, user_key)
        journey = await run_db_read(db_get_journey, user_key)
    else:
        profile = await async_get_or_create_profile(user_key, email)
        traffic = await repo.get_traffic_config(user_key)
        journey = await repo.get_journey(user_key)

    runs: list[dict[str, Any]] = []
    cursor = None
    while True:
        if repo is None:
            history = await run_db_read(db_list_runs_page, user_key, limit=100, cursor=cursor)
        else:
            history = await repo.list_runs_page(user_key, limit=100, cursor=cursor)
        runs.extend(history["runs"])
        cursor = history["next_cursor"]
        if cursor is None:
            break

    return {
        "exported_at": utc_now_iso(),
        "operator_id": user_key,
        "profile": profile,
        "traffic_config": traffic,
        "journey": journey,
        "test_runs": runs,
    }


class AccountDeletionError(Exception):
    """The requested deletion could not complete."""


async def async_delete_operator_account(user_key: str) -> dict[str, Any]:
    """Quiesce operator work, remove the cloud identity, and then purge application data."""
    cloud_account = user_key.startswith("supabase:")
    outcome = {"deleted": True, "supabase_auth_deleted": cloud_account, "tombstones_retained": True}
    if user_key in deleting_operators:
        raise AccountDeletionError("Account deletion is already in progress.")
    deleting_operators.add(user_key)
    try:
        if await operator_deletion(user_key) is True:
            return outcome
        await set_operator_deletion(user_key, pending=True)
        broadcast_ws_telemetry(user_key, {"type": "account_deletion"})
        controls = [control for control in active_dry_runs if control.owner_id == user_key]
        for control in controls:
            control.cancel("account_deletion")
        engine = run_manager.get_owner_run(user_key)
        try:
            async with asyncio.timeout(15.0):
                leases = production_leases()
                if leases is not None:
                    await leases.cancel(user_key)
                if engine is not None:
                    await engine.emergency_stop("STOPPED (Account deletion)")
                    await engine.wait_until_done()
                events = [*active_requests.get(user_key, ()), *(control.done for control in controls)]
                await asyncio.gather(*(event.wait() for event in events))
                while leases is not None and await leases.is_active(user_key):
                    await asyncio.sleep(0.25)
        except TimeoutError as exc:
            await set_operator_deletion(user_key, pending=False)
            raise AccountDeletionError("Active operator work could not stop. Retry deletion shortly.") from exc
        if cloud_account:
            identity_deleted = await supabase_admin.delete_user(user_key)
            if identity_deleted is not True:
                if identity_deleted is False:
                    await set_operator_deletion(user_key, pending=False)
                raise AccountDeletionError("The identity service could not confirm deletion. Retry shortly.")

        repo = get_postgres_repository()
        digest = operator_digest(user_key) if cloud_account else None
        if repo is None:
            await run_db_write(db_purge_operator_data, user_key, owner_digest=digest)
        else:
            await repo.purge_operator_data(user_key, owner_digest=digest)
        run_manager.forget_telemetry(user_key)
        return outcome
    finally:
        deleting_operators.discard(user_key)

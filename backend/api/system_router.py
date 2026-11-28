"""System hardware, cgroup container RAM, and OS FD limits API router."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.core.system_limits import host_ram_snapshot

router = APIRouter(prefix="/api/system", tags=["System"])


@router.get("/limits")
async def get_system_limits() -> dict[str, Any]:
    """Return container-clamped physical limits and per-tenant quota bounds."""
    return host_ram_snapshot()

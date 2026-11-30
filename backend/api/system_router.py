"""System hardware, cgroup container RAM, and OS FD limits API router."""

from __future__ import annotations

import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict

from backend.api.auth_deps import require_operator
from backend.core.config import settings
from backend.core.ops_monitor import ops_monitor
from backend.core.system_limits import host_ram_snapshot, server_memory_snapshot

router = APIRouter(prefix="/api/system", tags=["System"])


@router.get("/limits")
async def get_system_limits() -> dict[str, Any]:
    """Return container-clamped physical limits and per-tenant quota bounds."""
    return host_ram_snapshot()


@router.get("/memory", dependencies=[Depends(require_operator)])
async def get_server_memory() -> dict[str, Any]:
    snap = dict(server_memory_snapshot())
    scope = "pc" if not settings.is_production and snap.get("scope") == "server" else snap.get("scope", "server")
    snap["scope"] = scope
    snap["execution_location"] = settings.execution_location
    snap["source_label"] = "This PC" if scope == "pc" else ("Container" if scope == "container" else "Server")
    if not settings.is_production:
        snap["coordinator_pid"] = os.getpid()
    return snap


class FrontendFailure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: Literal["dashboard", "target", "traffic", "journey", "history", "reports", "profile", "edge-diagnostics"]


@router.post("/frontend-failure", status_code=204, dependencies=[Depends(require_operator)])
async def report_frontend_failure(failure: FrontendFailure) -> Response:
    ops_monitor.observe_frontend_failure(failure.view)
    return Response(status_code=204)

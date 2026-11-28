"""Multi-step API journey configuration, dry-run validation, and local_dev-only sandbox API router."""

from __future__ import annotations

import math
import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field, ValidationError

from backend.api.auth_deps import require_operator
from backend.core.config import settings
from backend.core.dry_run_control import DryRunCapacityError, active_dry_runs
from backend.core.journey_service import (
    JourneyStepModel,
    JourneyStore,
    execute_dry_run,
    merge_transient_step_inputs,
    sandbox_default_journey_steps,
    validate_journey_steps,
)
from backend.core.operator_lifecycle import deleting_operators
from backend.core.target_policy import DestinationError, bound_target, parse_target, sandbox_target
from backend.core.target_service import async_is_guard_burned, async_verified_destination

router = APIRouter(tags=["API Journeys"])
_journey_store = JourneyStore()


class JourneySaveRequest(BaseModel):
    use_journey: bool = False
    steps: list[JourneyStepModel] = Field(default_factory=list, max_length=10)


class JourneyDryRunRequest(BaseModel):
    target_url: str | None = None
    target_query: str | None = Field(default=None, max_length=1024)
    is_sandbox: bool = False
    timeout_sec: float = Field(default=5.0, ge=2.0, le=10.0)
    steps: list[JourneyStepModel] | None = Field(default=None, max_length=10)
    runtime_inputs: dict[str, dict[str, Any]] | None = None


def _require_sandbox_mode() -> None:
    if settings.is_production or settings.pusher_mode != "local_dev":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sandbox endpoints are disabled in production.",
        )


@router.get("/api/journey")
async def get_journey(actor=Depends(require_operator)) -> dict[str, Any]:
    """Return owner's saved journey metadata with secret headers and bodies scrubbed."""
    return await _journey_store.async_get_journey(actor.user_id)


@router.post("/api/journey/save")
async def save_journey(req: JourneySaveRequest, actor=Depends(require_operator)) -> dict[str, Any]:
    """Validate up to 10 API journey steps and persist ONLY non-secret templates."""
    try:
        validated = validate_journey_steps(req.steps)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if req.use_journey and not validated:
        raise HTTPException(status_code=400, detail="Add at least one step before enabling journey mode.")
    return await _journey_store.async_save_journey(req.use_journey, [s.model_dump() for s in validated], actor.user_id)


@router.post("/api/journey/sandbox-defaults")
async def apply_sandbox_defaults(actor=Depends(require_operator)) -> dict[str, Any]:
    """Load local_dev sandbox demo journey steps (strictly disabled in production)."""
    _require_sandbox_mode()
    defaults = sandbox_default_journey_steps()
    saved = await _journey_store.async_save_journey(True, defaults, actor.user_id)
    return {
        **saved,
        "steps": [
            {**step, "body": fixture["body"], "path": fixture["path"]}
            for step, fixture in zip(saved["steps"], defaults, strict=True)
        ],
    }


@router.post("/api/journey/dry-run")
async def run_journey_dry_run(
    req: JourneyDryRunRequest,
    actor=Depends(require_operator),
    x_device_id: str | None = Header(None, alias="X-Pusher-Device-ID"),
) -> dict[str, Any]:
    """Execute one 1-VU journey dry-run against verified target without logging or storing secrets."""
    if req.is_sandbox:
        _require_sandbox_mode()

    try:
        dest_url, store = await async_verified_destination(req.target_url or "", req.is_sandbox, x_device_id)
    except DestinationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    if req.target_query:
        clean_q = req.target_query.lstrip("?")
        rebuilt = str(dest_url.copy_with(query=clean_q.encode("ascii", errors="ignore")))
        try:
            base = sandbox_target(store.target_url) if req.is_sandbox else parse_target(store.target_url)
            dest_url = bound_target(rebuilt, base, req.is_sandbox)
        except DestinationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    stored = await _journey_store.async_get_journey(actor.user_id)
    try:
        merged_steps = merge_transient_step_inputs(stored.get("steps") or [], req.steps, req.runtime_inputs)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail="Invalid journey request fields.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not merged_steps:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Add at least one journey step before running a dry-run.",
        )

    if await async_is_guard_burned(store.guard_id) or store.expires_at <= time.time():
        raise HTTPException(status_code=403, detail="The Guard expired or was revoked before the dry run.")
    if actor.user_id in deleting_operators:
        raise HTTPException(status_code=403, detail="This operator account is being deleted.")
    try:
        result = await execute_dry_run(
            str(dest_url),
            req.is_sandbox,
            merged_steps,
            owner_id=actor.user_id,
            guard_id=store.guard_id,
            guard_expires_at=float(store.expires_at or math.inf),
            timeout_sec=req.timeout_sec,
        )
    except DryRunCapacityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await _journey_store.async_save_dry_run(result["steps"], actor.user_id)
    return result


@router.post("/api/journey/dry-run/stop")
async def stop_journey_dry_run(actor=Depends(require_operator)) -> dict[str, Any]:
    """Cancel any in-flight journey dry-run owned by the current operator."""
    stopped = 0
    for ctrl in list(active_dry_runs):
        if ctrl.owner_id == actor.user_id:
            ctrl.cancel("operator_stopped")
            stopped += 1
    return {"stopped": stopped}


@router.post("/api/sandbox/login")
async def sandbox_login() -> dict[str, Any]:
    """Simulated auth endpoint for local_dev API journey demos (404 in production)."""
    _require_sandbox_mode()
    return {"token": f"sbx_{secrets.token_hex(12)}", "expires_in": 300}


@router.get("/api/sandbox/items")
async def sandbox_items(
    page: int = 1,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Simulated catalog endpoint validating bearer token in local_dev (404 in production)."""
    _require_sandbox_mode()
    if not authorization or not authorization.lower().startswith("bearer sbx_"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid sandbox bearer token.")
    return {
        "page": page,
        "items": [{"id": f"sku_{page}_{i}", "price_cents": 1999 + i * 100} for i in range(1, 6)],
    }


@router.post("/api/sandbox/checkout")
async def sandbox_checkout(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Simulated checkout endpoint for local_dev multi-step journeys (404 in production)."""
    _require_sandbox_mode()
    if not authorization or not authorization.lower().startswith("bearer sbx_"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid sandbox bearer token.")
    return {"status": "confirmed", "order_id": f"ord_{secrets.token_hex(6)}"}

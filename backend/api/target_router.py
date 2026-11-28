"""Target verification, SSRF validation, project name detection, and 48h Guard API router."""

from __future__ import annotations

import asyncio
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.auth_deps import require_operator
from backend.core.config import settings
from backend.core.db_shared import target_template
from backend.core.request_owner import request_owner
from backend.core.security import SlidingWindowRateLimiter
from backend.core.target_policy import DestinationError
from backend.core.target_service import (
    GuardActiveConflictError,
    GuardRateLimitError,
    async_active_target,
    async_generate_pusher_guard_file,
    async_is_guard_burned,
    async_verified_destination,
    count_owned_revoked_guards,
    detect_hostname_fallback,
    detect_project_name,
    normalize_guard_device,
    probe_edge,
    validate_target_url,
    verify_target_handshake,
)

router = APIRouter(prefix="/api/target", tags=["Target Verification"], dependencies=[Depends(require_operator)])
_owner_probe_limit = SlidingWindowRateLimiter(max_requests=24)
_host_probe_limit = SlidingWindowRateLimiter(max_requests=120, max_tracked_keys=1)
_active_probes: set[str] = set()
_METADATA_PROBE_TIMEOUT = 3.0
_VERIFY_PROBE_TIMEOUT = 10.0
_EDGE_PROBE_TIMEOUT = 8.0


async def _admit_target_probe():
    owner = request_owner.get()
    if owner in _active_probes or len(_active_probes) >= 8:
        raise HTTPException(status_code=429, detail="Target verification is busy. Try again shortly.")
    if not _owner_probe_limit.is_allowed(owner) or not _host_probe_limit.is_allowed("target"):
        raise HTTPException(status_code=429, detail="Target verification rate limit reached.")
    _active_probes.add(owner)
    try:
        yield
    finally:
        _active_probes.discard(owner)


class ValidateSsrfRequest(BaseModel):
    target_url: str = Field(..., description="Target website or API endpoint")
    is_sandbox: bool = Field(default=False, description="Enable local_dev sandbox demo mode")


class ValidateTargetRequest(ValidateSsrfRequest):
    include_metadata: bool = True


class GenerateGuardRequest(BaseModel):
    target_url: str = Field(..., description="Target origin to generate pusher_guard.py for")
    is_sandbox: bool = Field(default=False, description="Enable local_dev sandbox demo mode")
    device_id: str | None = Field(default=None, description="Hardware-bound creator device identifier")


class VerifyTargetRequest(BaseModel):
    target_url: str = Field(..., description="Target origin to verify")
    guard_id: str | None = Field(default=None, description="Unique issued Guard ID")
    is_sandbox: bool = Field(default=False, description="local_dev sandbox verification")
    device_id: str | None = Field(default=None, description="Hardware-bound device identifier")


class KillTargetRequest(BaseModel):
    device_id: str | None = Field(default=None, description="Device identifier executing kill")


class WafProbeRequest(BaseModel):
    target_url: str = Field(..., description="Verified origin endpoint to probe with HEAD")
    is_sandbox: bool = Field(default=False, description="Simulate sandbox response in local_dev")


class ProjectNameRequest(BaseModel):
    project_name: str = Field(..., max_length=80, description="Display name for project under test")


def _guard_device(header: str | None, legacy_body: str | None) -> str | None:
    try:
        return normalize_guard_device(header if header is not None else legacy_body)
    except DestinationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


async def _project_name(payload: ValidateSsrfRequest, device_id: str | None) -> dict[str, str]:
    if payload.is_sandbox and not settings.is_production:
        return {"project_name": "Pusher Sandbox", "source": "sandbox"}
    try:
        target, _ = await async_verified_destination(payload.target_url, False, device_id)
        return await asyncio.wait_for(
            detect_project_name(str(target.copy_with(query=None)), allow_https_upgrade=False),
            timeout=_METADATA_PROBE_TIMEOUT,
        )
    except (DestinationError, TimeoutError):
        return {"project_name": detect_hostname_fallback(payload.target_url), "source": "hostname"}


@router.post("/validate-url", dependencies=[Depends(_admit_target_probe)])
async def validate_url_endpoint(
    payload: ValidateTargetRequest, x_device_id: str | None = Header(None, alias="X-Pusher-Device-ID"),
):
    result = await validate_target_url(payload.target_url, payload.is_sandbox)
    data = dict(result)
    if data.get("ready"):
        if not payload.include_metadata and not payload.is_sandbox:
            detected = {"project_name": detect_hostname_fallback(payload.target_url), "source": "hostname"}
        else:
            detected = await _project_name(payload, x_device_id)
        data["detected_project_name"] = detected["project_name"]
        data["detected_project_source"] = detected["source"]
    else:
        data["detected_project_name"] = ""
        data["detected_project_source"] = ""
    return data


@router.post("/detect-name", dependencies=[Depends(_admit_target_probe)])
async def detect_project_name_endpoint(
    payload: ValidateSsrfRequest, x_device_id: str | None = Header(None, alias="X-Pusher-Device-ID"),
):
    return await _project_name(payload, x_device_id)


@router.put("/project-name")
async def update_project_name_endpoint(payload: ProjectNameRequest):
    store = await async_active_target()
    saved_name = await store.async_set_project_name(payload.project_name)
    return {"project_name": saved_name}


@router.post("/validate-ssrf", dependencies=[Depends(_admit_target_probe)])
async def validate_ssrf_endpoint(payload: ValidateSsrfRequest):
    result = await validate_target_url(payload.target_url, payload.is_sandbox)
    if not result["valid"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "valid": False,
                "detail": result["message"],
                "target_url": target_template(payload.target_url),
                "status": result["status"],
                "suggestions": result.get("suggestions", []),
            },
        )
    return {
        "valid": True,
        "detail": result["message"],
        "resolved_ip": result.get("resolved_ip"),
        "target_url": target_template(payload.target_url),
        "status": result["status"],
        "suggestions": result.get("suggestions", []),
    }


@router.post("/generate-guard", dependencies=[Depends(_admit_target_probe)])
async def generate_guard_endpoint(
    payload: GenerateGuardRequest,
    x_device_id: str | None = Header(None, alias="X-Pusher-Device-ID"),
):
    if not payload.target_url or not payload.target_url.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Target URL cannot be empty.")

    effective_device_id = _guard_device(x_device_id, payload.device_id)
    validation = await validate_target_url(payload.target_url.strip(), is_sandbox=payload.is_sandbox)
    if not validation.get("ready", False):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=validation["message"])

    try:
        return await async_generate_pusher_guard_file(
            payload.target_url.strip(),
            is_sandbox=payload.is_sandbox,
            device_id=effective_device_id,
        )
    except GuardActiveConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except GuardRateLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc


@router.post("/verify", dependencies=[Depends(_admit_target_probe)])
async def verify_target_endpoint(
    payload: VerifyTargetRequest,
    x_device_id: str | None = Header(None, alias="X-Pusher-Device-ID"),
):
    effective_device_id = _guard_device(x_device_id, payload.device_id)
    try:
        async with asyncio.timeout(_VERIFY_PROBE_TIMEOUT):
            verified, message, remaining_seconds = await verify_target_handshake(
                target_url=payload.target_url,
                guard_id=payload.guard_id,
                is_sandbox=payload.is_sandbox,
                device_id=effective_device_id,
            )
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="The ownership check timed out.") from exc
    if not verified:
        is_forbidden = any(
            token in message.lower() for token in ("403", "violation", "security", "revoked", "burned", "expired")
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN if is_forbidden else status.HTTP_400_BAD_REQUEST,
            detail={"is_verified": False, "detail": message, "guard_id": payload.guard_id},
        )
    store = await async_active_target()
    return {
        "is_verified": True,
        "detail": message,
        "guard_id": store.guard_id,
        "target_url": store.target_url,
        "requires_target_query": store.requires_target_query,
        "remaining_seconds": remaining_seconds,
    }


@router.post("/kill")
async def kill_target_endpoint(
    payload: KillTargetRequest | None = None,
    x_device_id: str | None = Header(None, alias="X-Pusher-Device-ID"),
):
    store = await async_active_target()
    effective_device_id = _guard_device(x_device_id, payload.device_id if payload else None)
    success, msg = await store.async_kill(device_id=effective_device_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"is_verified": False, "detail": msg, "last_burn_reason": store.last_burn_reason},
        )

    return {
        "is_verified": False,
        "detail": msg,
        "remaining_seconds": 0,
        "revoked_guard_id": store.last_revoked_guard_id,
        "last_burn_reason": store.last_burn_reason,
        "revoked_count": await count_owned_revoked_guards(store.owner_id),
    }


@router.get("/status")
async def get_target_status():
    store = await async_active_target()
    burned_info = await async_is_guard_burned(store.guard_id)
    remaining = 0
    if not burned_info:
        remaining = await store.async_get_remaining_seconds()
        burned_info = await async_is_guard_burned(store.guard_id)
    needs_guard_replacement = bool(
        not burned_info and store.guard_id and not store.is_sandbox and not store.expected_file_sha256
    )
    used = await store.async_get_daily_generations_used()
    return {
        "target_url": store.target_url,
        "project_name": getattr(store, "project_name", "") or "",
        "requires_target_query": store.requires_target_query,
        "is_sandbox": bool(store.is_sandbox),
        "sandbox_url": (
            f"http://127.0.0.1:{settings.port}/api/sandbox/target"
            if settings.pusher_mode == "local_dev" and not settings.is_production
            else None
        ),
        "guard_id": store.guard_id,
        "is_verified": bool(store.is_verified and not burned_info and remaining > 0 and not needs_guard_replacement),
        "needs_guard_replacement": needs_guard_replacement,
        "checksum_sha256": store.expected_file_sha256,
        "active_guard_active": bool(store.active_guard_active and not burned_info),
        "remaining_seconds": 0 if burned_info else remaining,
        "last_burn_reason": burned_info["burn_reason"] if burned_info else store.last_burn_reason,
        "is_burned": bool(burned_info),
        "daily_generations_used": used,
        "daily_generations_max": store.MAX_DAILY_GUARD_GENERATIONS,
        "daily_generations_remaining": max(0, store.MAX_DAILY_GUARD_GENERATIONS - used),
        "revoked_count": await count_owned_revoked_guards(store.owner_id),
        "last_revoked_guard_id": store.guard_id if burned_info else store.last_revoked_guard_id,
    }


@router.post("/waf-probe", dependencies=[Depends(_admit_target_probe)])
async def waf_probe_endpoint(
    payload: WafProbeRequest,
    x_device_id: str | None = Header(None, alias="X-Pusher-Device-ID"),
):
    if not payload.target_url or not payload.target_url.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Target URL cannot be empty.")
    try:
        async with asyncio.timeout(_EDGE_PROBE_TIMEOUT):
            return await probe_edge(payload.target_url.strip(), payload.is_sandbox, x_device_id)
    except DestinationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="The edge probe timed out.") from exc

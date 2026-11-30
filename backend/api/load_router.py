"""Traffic configuration, multi-process LoadEngine control, sandbox target, and WebSocket telemetry router."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import math
import time
from typing import Any
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field, ValidationError

from backend.api.auth_deps import require_operator, resolve_operator
from backend.core.config import MAX_RAM_BUDGET_MB, MIN_RAM_FLOOR_MB, settings
from backend.core.database import (
    db_get_traffic_config,
    db_save_traffic_config,
    get_postgres_repository,
)
from backend.core.db_async import run_db_read, run_db_write
from backend.core.db_shared import LoadTestQuotaExceededError
from backend.core.journey_service import JourneyStepModel, JourneyStore, merge_transient_step_inputs
from backend.core.load_engine import (
    WS_QUEUE_MAXSIZE,
    LoadEngine,
    register_ws_watcher,
    unregister_ws_watcher,
)
from backend.core.operator_lifecycle import deleting_operators, operator_deletion
from backend.core.request_owner import request_owner
from backend.core.run_manager import (
    HostCapacityExceededError,
    TenantQuotaExceededError,
    run_manager,
)
from backend.core.system_limits import (
    MAX_ERROR_PCT_CAP,
    MAX_P95_CEILING_MS,
    calculate_max_allowed_vus,
)
from backend.core.target_policy import DestinationError
from backend.core.target_service import async_is_guard_burned, async_verified_destination
from backend.core.worker_process import normalize_traffic_mode

router = APIRouter(tags=["Load Engine"])
_journey_store = JourneyStore()
_WS_SEND_TIMEOUT_SECONDS = 0.05


class TrafficConfigRequest(BaseModel):
    mode: str = Field(default="step_ramp")
    ram_limit_mb: int = Field(default=500, ge=MIN_RAM_FLOOR_MB, le=MAX_RAM_BUDGET_MB)
    virtual_users: int = Field(default=100, ge=1, le=100_000)
    duration_sec: int = Field(default=30, ge=5, le=3600)
    max_error_pct: float = Field(default=5.0, ge=0.1, le=100.0)
    p95_ceiling_ms: float = Field(default=1500.0, ge=50.0, le=60_000.0)
    request_timeout_sec: float = Field(default=5.0, ge=2.0, le=10.0)
    cache_bust: bool = True
    browser_simulation: bool = False
    p95_warn_only: bool = True


class LoadStartRequest(BaseModel):
    target_url: str | None = Field(default=None)
    target_query: str | None = Field(default=None, max_length=1024)
    guard_id: str | None = Field(default=None)
    is_sandbox: bool = False
    mode: str = Field(default="step_ramp")
    ram_limit_mb: int = Field(default=500, ge=MIN_RAM_FLOOR_MB, le=MAX_RAM_BUDGET_MB)
    virtual_users: int = Field(default=100, ge=1, le=100_000)
    duration_sec: int = Field(default=30, ge=5, le=3600)
    max_error_pct: float = Field(default=5.0, ge=0.1, le=100.0)
    p95_ceiling_ms: float = Field(default=1500.0, ge=50.0, le=60_000.0)
    request_timeout_sec: float = Field(default=5.0, ge=2.0, le=10.0)
    cache_bust: bool = True
    browser_simulation: bool = False
    p95_warn_only: bool = True
    use_journey: bool = False
    steps: list[JourneyStepModel] | None = Field(default=None, max_length=10)
    runtime_inputs: dict[str, dict[str, Any]] | None = None
    use_multiprocess: bool | None = None


def _is_allowed_ws_origin(origin_header: str | None) -> bool:
    if not origin_header:
        return not settings.is_production and settings.pusher_mode in {"local_dev", "local_app"}
    return origin_header in settings.allowed_origins


def _enrich_traffic_config(cfg: dict[str, Any], capacity: dict[str, Any]) -> dict[str, Any]:
    ram_limit = int(cfg.get("ram_limit_mb") or 500)
    browser_mode = bool(cfg.get("browser_simulation", False))
    if not cfg.get("is_staged"):
        ram_limit = min(ram_limit, max(MIN_RAM_FLOOR_MB, capacity["per_tenant_max_ram_mb"]))
        cfg = {**cfg, "ram_limit_mb": ram_limit, "virtual_users": min(
            cfg["virtual_users"],
            calculate_max_allowed_vus(ram_limit, browser_simulation=browser_mode),
            capacity["per_tenant_max_vus"],
        )}
    return {
        **cfg,
        "mode": normalize_traffic_mode(cfg.get("mode")),
        "cache_bust": bool(cfg.get("cache_bust", True)),
        "browser_simulation": browser_mode,
        "p95_warn_only": bool(cfg.get("p95_warn_only", True)),
        "effective_max_error_pct": min(float(cfg.get("max_error_pct", 5.0)), MAX_ERROR_PCT_CAP),
        "effective_p95_ceiling_ms": min(float(cfg.get("p95_ceiling_ms", 1500.0)), float(MAX_P95_CEILING_MS)),
        "ram_vu_cap": calculate_max_allowed_vus(ram_limit, browser_simulation=browser_mode),
        "capacity": capacity,
    }


@router.get("/api/traffic/config")
async def get_traffic_config(actor=Depends(require_operator)) -> dict[str, Any]:
    """Fetch operator's persisted traffic shaping config alongside live host capacity."""
    repo = get_postgres_repository()
    if repo is None:
        cfg = await run_db_read(db_get_traffic_config, actor.user_id)
    else:
        cfg = await repo.get_traffic_config(actor.user_id)
    capacity = await run_manager.capacity_snapshot()
    return _enrich_traffic_config(cfg, capacity)


@router.post("/api/traffic/config")
async def save_traffic_config(req: TrafficConfigRequest, actor=Depends(require_operator)) -> dict[str, Any]:
    """Validate and persist operator's traffic shaping configuration."""
    payload = {
        "mode": normalize_traffic_mode(req.mode),
        "ram_limit_mb": req.ram_limit_mb,
        "virtual_users": req.virtual_users,
        "duration_sec": req.duration_sec,
        "max_error_pct": req.max_error_pct,
        "p95_ceiling_ms": req.p95_ceiling_ms,
        "request_timeout_sec": req.request_timeout_sec,
        "cache_bust": req.cache_bust,
        "browser_simulation": req.browser_simulation,
        "p95_warn_only": req.p95_warn_only,
    }
    repo = get_postgres_repository()
    if repo is None:
        saved = await run_db_write(db_save_traffic_config, payload, actor.user_id)
    else:
        saved = await repo.save_traffic_config(payload, actor.user_id)
    capacity = await run_manager.capacity_snapshot()
    return _enrich_traffic_config(saved, capacity)


@router.post("/api/load/start")
async def start_load_test(
    req: LoadStartRequest,
    actor=Depends(require_operator),
    x_device_id: str | None = Header(None, alias="X-Pusher-Device-ID"),
) -> dict[str, Any]:
    """Verify active Guard, reserve dual VU + RAM quotas, and launch LoadEngine."""
    if req.is_sandbox and settings.is_production:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sandbox mode is disabled in production.",
        )

    try:
        dest_url, store = await async_verified_destination(req.target_url or "", req.is_sandbox, x_device_id)
    except DestinationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    if req.guard_id and store.guard_id and req.guard_id != store.guard_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Submitted Guard ID does not match the active verified target Guard.",
        )

    if req.target_query:
        clean_q = quote(req.target_query.lstrip("?"), safe="!$&'()*+,-./:;=?@_%~[]")
        dest_url = dest_url.copy_with(query=clean_q.encode("ascii"))
    if not req.use_journey and store.requires_target_query and not dest_url.query:
        raise HTTPException(status_code=400, detail="Enter the query string required by the verified target.")

    journey_steps_payload: list[dict[str, Any]] = []
    if req.use_journey:
        stored_journey = await _journey_store.async_get_journey(actor.user_id)
        raw_steps = stored_journey.get("steps") or []
        try:
            merged_steps = merge_transient_step_inputs(raw_steps, req.steps, req.runtime_inputs)
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail="Invalid journey request fields.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if not merged_steps:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Journey mode enabled but no journey steps are configured.",
            )
        journey_steps_payload = [s.model_dump() for s in merged_steps]

    engine = LoadEngine(
        owner_id=actor.user_id,
        target_url=str(dest_url),
        project_name=store.project_name,
        guard_id=store.guard_id or "PG-ACTIVE",
        guard_expires_at=float(store.expires_at or math.inf),
        is_sandbox=req.is_sandbox,
        traffic_mode=normalize_traffic_mode(req.mode),
        target_vus=req.virtual_users,
        duration_sec=req.duration_sec,
        ram_limit_mb=req.ram_limit_mb,
        max_error_pct=req.max_error_pct,
        p95_ceiling_ms=req.p95_ceiling_ms,
        request_timeout_sec=req.request_timeout_sec,
        cache_bust=req.cache_bust,
        browser_simulation=req.browser_simulation,
        p95_warn_only=req.p95_warn_only,
        use_journey=req.use_journey,
        journey_steps=journey_steps_payload,
        use_multiprocess=req.use_multiprocess,
    )

    try:
        if await async_is_guard_burned(store.guard_id) or store.expires_at <= time.time():
            raise HTTPException(status_code=403, detail="The Guard expired or was revoked before the run started.")
        if actor.user_id in deleting_operators:
            raise HTTPException(status_code=403, detail="This operator account is being deleted.")
        await run_manager.reserve_and_start(
            actor.user_id,
            engine,
            target_vus=req.virtual_users,
            ram_limit_mb=req.ram_limit_mb,
        )
    except LoadTestQuotaExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"detail": str(exc), "retry_at": exc.retry_at, "code": "load_test_quota_exceeded"},
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except TenantQuotaExceededError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except HostCapacityExceededError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return {
        "started": True,
        "run_id": engine.run_id,
        "status": engine.status,
        "telemetry": engine.snapshot(),
        "capacity": await run_manager.capacity_snapshot(),
    }


@router.post("/api/load/stop")
async def stop_load_test(actor=Depends(require_operator)) -> dict[str, Any]:
    """Trigger immediate (< 200 ms) emergency stop on the caller's active LoadEngine."""
    return await run_manager.stop_owner_run(actor.user_id)


@router.get("/api/load/status")
async def get_load_status(include_timeline: bool = False, actor=Depends(require_operator)) -> dict[str, Any]:
    """Return owner-isolated live load engine telemetry and host capacity state."""
    engine = run_manager.get_owner_run(actor.user_id)
    if engine is not None:
        engine.note_client_contact()
    capacity = await run_manager.capacity_snapshot()
    return {
        "active": engine is not None and engine.status in ("RUNNING", "STOPPING"),
        "telemetry": (
            engine.snapshot(include_timeline=include_timeline)
            if engine is not None
            else run_manager.recent_telemetry(actor.user_id, include_timeline=include_timeline)
        ),
        "capacity": capacity,
    }


@router.post("/api/load/simulate-spike")
async def simulate_load_spike(actor=Depends(require_operator)) -> dict[str, Any]:
    """Trigger simulated stress spike during local sandbox validation."""
    if settings.is_production:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sandbox spike simulation is disabled in production.")
    engine = run_manager.get_owner_run(actor.user_id)
    if engine is None or engine.status != "RUNNING":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No active run found to inject simulated spike.")
    if not engine.is_sandbox:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Spike simulation is restricted to sandbox runs.")
    result = await engine.emergency_stop("TRIPPED (Sandbox spike simulation)")
    return {"ok": True, "spike_active": True, **result}


@router.api_route("/api/sandbox/target", methods=["GET", "POST", "HEAD"])
async def sandbox_target_endpoint(request: Request) -> Response:
    """Built-in local sandbox target simulating realistic application responses (disabled in production)."""
    if settings.is_production:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sandbox disabled in production.")
    accept = request.headers.get("accept", "")
    headers = {"X-Pusher-Project": "Pusher Sandbox", "Cache-Control": "no-store"}
    if "application/json" in accept:
        return Response(content='{"status":"ok","service":"pusher-sandbox"}', media_type="application/json", headers=headers)
    html_doc = (
        "<!doctype html><html><head><title>Pusher Sandbox</title>"
        '<meta property="og:site_name" content="Pusher Sandbox" /></head>'
        "<body><h1>Pusher Local Sandbox Target</h1></body></html>"
    )
    return Response(content=html_doc, media_type="text/html", headers=headers)


@router.websocket("/api/load/ws")
async def load_telemetry_websocket(websocket: WebSocket) -> None:
    """Stream real-time operator telemetry over WebSocket with Origin + JWT expiration enforcement."""
    if "token" in websocket.query_params or not _is_allowed_ws_origin(websocket.headers.get("origin")):
        await websocket.close(code=1008)
        return

    parts = websocket.scope.get("subprotocols", [])
    bearer_protocol = len(parts) == 2 and parts[0] == "bearer"
    ws_token = parts[1] if bearer_protocol else None

    try:
        actor = await resolve_operator(websocket, token=ws_token)
        if await operator_deletion(actor.user_id) is not None or actor.user_id in deleting_operators:
            await websocket.close(code=1008)
            return
        expires_at = math.inf if actor.user_id == "offline:operator" else int(actor.claims["exp"])
    except (HTTPException, KeyError, ValueError, TypeError, OverflowError):
        await websocket.close(code=1008)
        return
    if time.time() >= expires_at:
        await websocket.close(code=1008)
        return

    async def send(payload: dict[str, Any]) -> None:
        await asyncio.wait_for(websocket.send_json(payload), timeout=_WS_SEND_TIMEOUT_SECONDS)

    await websocket.accept(subprotocol="bearer" if bearer_protocol else None)
    owner_token = request_owner.set(actor.user_id)
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=WS_QUEUE_MAXSIZE)
    register_ws_watcher(actor.user_id, queue)
    incoming = asyncio.create_task(websocket.receive())
    telemetry = asyncio.create_task(queue.get())

    try:
        engine = run_manager.get_owner_run(actor.user_id)
        if engine is not None:
            engine.note_client_attached()
        snapshot = engine.snapshot(include_timeline=True) if engine is not None else run_manager.recent_telemetry(actor.user_id)
        await send(snapshot or {"type": "idle", "status": "IDLE"})

        while True:
            remaining = expires_at - time.time()
            if remaining <= 0:
                await send({"type": "auth_expired", "detail": "Session token expired."})
                await asyncio.wait_for(websocket.close(code=4001), timeout=_WS_SEND_TIMEOUT_SECONDS)
                return
            done, _ = await asyncio.wait(
                {incoming, telemetry}, timeout=min(1.0, remaining), return_when=asyncio.FIRST_COMPLETED,
            )
            if incoming in done:
                if incoming.result()["type"] != "websocket.disconnect":
                    await asyncio.wait_for(websocket.close(code=1008), timeout=_WS_SEND_TIMEOUT_SECONDS)
                return
            if time.time() >= expires_at:
                continue
            if telemetry in done:
                frame = telemetry.result()
                await send(frame)
                if frame.get("type") == "account_deletion":
                    await asyncio.wait_for(websocket.close(code=1008), timeout=_WS_SEND_TIMEOUT_SECONDS)
                    return
                telemetry = asyncio.create_task(queue.get())
            else:
                await send({"type": "heartbeat", "ts": round(time.time(), 1)})
    except TimeoutError:
        with suppress(TimeoutError, WebSocketDisconnect, RuntimeError):
            await asyncio.wait_for(websocket.close(code=1011), timeout=_WS_SEND_TIMEOUT_SECONDS)
    except (asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
        return
    finally:
        unregister_ws_watcher(actor.user_id, queue)
        engine = run_manager.get_owner_run(actor.user_id)
        if engine is not None:
            engine.note_client_contact()
        request_owner.reset(owner_token)
        incoming.cancel()
        telemetry.cancel()
        with suppress(asyncio.CancelledError):
            await asyncio.gather(incoming, telemetry, return_exceptions=True)

"""Pusher Web Application FastAPI control-plane entrypoint."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import re
import time
from traceback import extract_tb
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.api.auth_deps import require_operator
from backend.api.admin_router import can_manage_dlq, router as admin_router
from backend.api.auth_router import router as auth_router
from backend.api.desktop_oauth_router import DesktopOAuth, GoogleSignInWindows, router as desktop_oauth_router
from backend.api.desktop_update_router import router as desktop_update_router
from backend.api.journey_router import router as journey_router
from backend.api.load_router import router as load_router
from backend.api.profile_router import router as profile_router
from backend.api.report_router import router as report_router
from backend.api.system_router import router as system_router
from backend.api.target_router import router as target_router
from backend.core.run_manager import run_manager
from backend.core.run_leases import RunLeases
from backend.core.config import ROOT_DIR, settings, validate_runtime_settings
from backend.core.database import PostgresRepository, get_sqlite_connection, init_local_sqlite_tables, replay_pending_dlq
from backend.core.db_pool import close_pg_pool, init_pg_pool, ping_pg_pool
from backend.core.jwks_verifier import AuthError
from backend.core.logging_utils import configure_structured_logging, redact_user_id
from backend.core.migrations import apply_pg_migrations
from backend.core.maintenance import maintain_postgres
from backend.core.ops_monitor import ops_monitor

logger = configure_structured_logging()
MAX_API_BODY_BYTES = 1024 * 1024
_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_UI_DOCUMENT_ROUTES = frozenset({"/", "/auth/forgot", "/auth/recovery", "/terms"})
_UI_STATIC_MEDIA = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".js": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".webmanifest": "application/manifest+json",
}


def _ui_dist_dir() -> Path:
    override = os.environ.get("PUSHER_UI_DIST_DIR", "").strip()
    return Path(override).resolve() if override else (ROOT_DIR / "frontend" / "dist").resolve()


def _bundled_ui_enabled() -> bool:
    return not settings.is_production and (settings.is_local_app or settings.serve_ui)


def _safe_ui_file(relative_path: str) -> Path | None:
    dist_dir = _ui_dist_dir()
    candidate = (dist_dir / relative_path.lstrip("/")).resolve()
    if not candidate.is_relative_to(dist_dir) or not candidate.is_file():
        return None
    return candidate


def _ui_document_csp() -> str:
    ws_scheme = "wss" if settings.is_production else "ws"
    ws_sources = [f"{ws_scheme}://127.0.0.1:{settings.port}", f"{ws_scheme}://localhost:{settings.port}"]
    if settings.host.strip().strip("[]") == "::1":
        ws_sources.append(f"{ws_scheme}://[::1]:{settings.port}")
    supabase_origin = settings.supabase_url.strip().rstrip("/")
    connect_sources = ["'self'", *ws_sources]
    if supabase_origin:
        connect_sources.append(supabase_origin)
    return (
        f"default-src 'self'; connect-src {' '.join(connect_sources)}; "
        "img-src 'self' data: https:; object-src 'none'; frame-ancestors 'none'; "
        "base-uri 'self'; form-action 'self'"
    )


def _ui_file_response(relative_path: str, *, cache_control: str = "no-store") -> Response:
    resolved = _safe_ui_file(relative_path)
    if resolved is None:
        return Response("UI asset unavailable.", status_code=404, media_type="text/plain")
    media_type = _UI_STATIC_MEDIA.get(resolved.suffix.lower())
    return FileResponse(resolved, media_type=media_type, headers={"Cache-Control": cache_control})


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isascii() and declared.isdecimal() and (
            len(declared) > 12 or int(declared) > MAX_API_BODY_BYTES
        ):
            await JSONResponse({"detail": "Request body is too large."}, status_code=413)(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_API_BODY_BYTES:
                    raise HTTPException(status_code=413, detail="Request body is too large.")
            return message

        await self.app(scope, limited_receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_runtime_settings(settings)
    dlq_stop = asyncio.Event()
    dlq_task: asyncio.Task[None] | None = None
    guard_task: asyncio.Task[None] | None = None
    maintenance_task: asyncio.Task[None] | None = None
    monitor_task: asyncio.Task[None] | None = None
    lease_task: asyncio.Task[None] | None = None

    async def maintenance_worker(pool):
        while True:
            try:
                await maintain_postgres(pool)
            except Exception as exc:
                logger.error("retention_maintenance_failed", extra={"error_type": type(exc).__name__})
            await asyncio.sleep(3600)

    async def _dlq_replay_worker() -> None:
        while not dlq_stop.is_set():
            try:
                await asyncio.wait_for(dlq_stop.wait(), timeout=60.0)
                return
            except TimeoutError:
                try:
                    await replay_pending_dlq()
                except Exception as exc:
                    logger.error("dlq_replay_failed", extra={"error_type": type(exc).__name__})

    try:
        if settings.uses_postgres:
            pool = await init_pg_pool(settings)
            async with pool.acquire() as conn:
                await apply_pg_migrations(conn)
            if settings.is_production:
                guard_task = asyncio.create_task(run_manager.watch_guard_revocations(PostgresRepository(pool)))
                maintenance_task = asyncio.create_task(maintenance_worker(pool))
                lease_task = asyncio.create_task(run_manager.watch_run_leases(RunLeases(pool)))
                app.state.safety_watchers = (guard_task, lease_task)
        else:
            init_local_sqlite_tables()
        try:
            await replay_pending_dlq()
        except Exception as exc:
            logger.error("dlq_startup_replay_failed", extra={"error_type": type(exc).__name__})
        dlq_task = asyncio.create_task(_dlq_replay_worker())
        if settings.is_production:
            monitor_task = asyncio.create_task(ops_monitor.run())
        yield
    finally:
        app.state.safety_watchers = ()
        for task in (guard_task, maintenance_task, monitor_task):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        dlq_stop.set()
        if dlq_task is not None:
            await asyncio.gather(dlq_task, return_exceptions=True)
        try:
            await run_manager.stop_all()
        finally:
            if lease_task is not None:
                lease_task.cancel()
                await asyncio.gather(lease_task, return_exceptions=True)
            await close_pg_pool()


app = FastAPI(
    title="Pusher Web Application API",
    description="Authenticated multi-tenant cloud load-testing and capacity diagnostics control plane.",
    version="0.1.0",
    lifespan=lifespan,
)

if (os.name == "nt" and settings.is_local_app and settings.host == "127.0.0.1"
        and os.environ.get("PUSHER_DESKTOP_OAUTH") == "1" and settings.supabase_url):
    app.state.desktop_oauth = DesktopOAuth(
        f"http://127.0.0.1:{settings.port}", settings.supabase_url.strip(), google_launch=GoogleSignInWindows,
    )

app.add_middleware(RequestBodyLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "apikey",
        "X-Requested-With",
        "X-Pusher-Device-ID",
        "X-Request-ID",
    ],
)


@app.middleware("http")
async def security_and_logging_middleware(request: Request, call_next):
    supplied_id = request.headers.get("X-Request-ID", "")
    request_id = supplied_id if _REQUEST_ID.fullmatch(supplied_id) else uuid4().hex[:16]
    request.state.request_id = request_id
    start = time.monotonic()

    try:
        response = await call_next(request)
    except Exception as exc:
        response = await generic_exception_handler(request, exc)
    elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
    if settings.is_production:
        ops_monitor.observe_response(response.status_code)

    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Cache-Control", "no-store")
    if _bundled_ui_enabled() and request.url.path in _UI_DOCUMENT_ROUTES:
        response.headers["Content-Security-Policy"] = _ui_document_csp()
    elif _bundled_ui_enabled() and request.url.path.startswith(("/assets/", "/auth-art/", "/pusher.")):
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
    else:
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")

    actor = getattr(request.state, "actor", None)
    logger.info(
        "http_request",
        extra={
            "request_id": request_id,
            "user_id": redact_user_id(getattr(actor, "user_id", None)),
            "method": request.method,
            "path": getattr(request.scope.get("route"), "path", "(unmatched)"),
            "status": response.status_code,
            "latency_ms": elapsed_ms,
        },
    )
    return response


@app.exception_handler(AuthError)
async def auth_error_handler(request: Request, exc: AuthError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.error_code, "detail": exc.detail},
        headers={"WWW-Authenticate": f'Bearer error="{exc.error_code}"'},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    detail = exc.detail
    content = detail if isinstance(detail, dict) else {"detail": str(detail)}
    return JSONResponse(status_code=exc.status_code, content=content, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError):
    detail = [
        {"type": error["type"], "loc": error["loc"][:2], "msg": "Invalid request field."}
        for error in exc.errors()[:20]
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    if settings.is_production:
        ops_monitor.observe_exception(exc)
    req_id = getattr(request.state, "request_id", None)
    frames = extract_tb(exc.__traceback__, limit=-1)
    logger.error(
        "unhandled_exception",
        extra={
            "request_id": req_id, "method": request.method,
            "path": getattr(request.scope.get("route"), "path", "(unmatched)"),
            "status": 500, "error_type": type(exc).__name__,
            "error_function": frames[0].name if frames else None,
        },
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": "internal_error",
            "detail": "An internal server error occurred.",
            "request_id": req_id,
        },
    )


app.include_router(auth_router, prefix="/api/auth")
app.include_router(auth_router, prefix="/api/v1/auth")
app.include_router(system_router)
app.include_router(profile_router)
app.include_router(target_router)
app.include_router(load_router)
app.include_router(journey_router)
app.include_router(report_router)
app.include_router(admin_router)
app.include_router(desktop_oauth_router)
app.include_router(desktop_update_router)


@app.get("/healthz")
async def healthz():
    """Lightweight unauthenticated process liveness probe (Clause #36, #38)."""
    return {
        "status": "alive",
        "mode": settings.pusher_mode,
        "runtime": settings.runtime_profile,
        "execution_location": settings.execution_location,
    }


@app.get("/readyz")
async def readyz():
    """Check database and production worker readiness (Clauses #19 and #38)."""
    if settings.uses_postgres:
        try:
            ready = await ping_pg_pool()
        except Exception:
            ready = False
        if not ready:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "not_ready", "database": "unavailable"},
            )
        if settings.is_production:
            watchers = getattr(app.state, "safety_watchers", ())
            if not watchers or any(task.done() for task in watchers) or not run_manager.workers_healthy():
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={"status": "not_ready", "database": "postgresql", "workers": "unavailable"},
                )
        return {"status": "ready", "database": "postgresql", "execution_location": settings.execution_location}

    if settings.is_production:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready", "database": "misconfigured"},
        )
    try:
        conn = get_sqlite_connection()
        try:
            conn.execute("SELECT 1;").fetchone()
        finally:
            conn.close()
        return {
            "status": "ready",
            "database": "local_app_fixture" if settings.is_local_app else "local_dev_sqlite",
            "execution_location": settings.execution_location,
        }
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready", "database": "unavailable"},
        )


@app.get("/api/session")
async def operator_session(actor=Depends(require_operator)):
    terms = actor.metadata.get("terms_version")
    return {
        "offline": actor.user_id == "offline:operator",
        "email": actor.email,
        "user_id": actor.user_id,
        "aal": actor.aal,
        "mfa_verified": actor.mfa_verified,
        "can_manage_dlq": settings.uses_postgres and can_manage_dlq(actor),
        "terms_version": str(terms) if terms is not None else None,
        "execution_location": settings.execution_location,
    }


@app.get("/assets/{file_path:path}")
async def bundled_asset(file_path: str):
    if not _bundled_ui_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return _ui_file_response(f"assets/{file_path}", cache_control="public, max-age=31536000, immutable")


@app.get("/auth-art/{file_path:path}")
async def bundled_auth_art(file_path: str):
    if not _bundled_ui_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return _ui_file_response(f"auth-art/{file_path}", cache_control="public, max-age=3600")


@app.get("/pusher.webmanifest")
@app.get("/pusher-192.png")
@app.get("/pusher-512.png")
@app.get("/pusher.ico")
async def bundled_metadata(request: Request):
    if not _bundled_ui_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return _ui_file_response(request.url.path.lstrip("/"), cache_control="no-store")


@app.get("/")
async def root():
    if _bundled_ui_enabled():
        resolved = _safe_ui_file("index.html")
        if resolved is None:
            return Response(
                "Bundled RampPilot UI is missing. Run `npm --prefix frontend run build` and restart.",
                status_code=503,
                media_type="text/plain",
            )
        return FileResponse(resolved, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})
    return {
        "service": "Pusher Web Application Control Plane",
        "status": "online",
        "mode": settings.pusher_mode,
        "execution_location": settings.execution_location,
        "auth": "Supabase JWT / JWKS (PyJWT)",
    }


@app.get("/auth/forgot")
@app.get("/auth/recovery")
@app.get("/terms")
async def bundled_app_route():
    if not _bundled_ui_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return await root()


@app.get("/{unknown_path:path}")
async def bundled_fallback(unknown_path: str):
    if unknown_path.startswith(("api/", "healthz", "readyz")) or unknown_path == "api" or not _bundled_ui_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return Response("Page unavailable", status_code=404, media_type="text/plain")


if __name__ == "__main__":
    import uvicorn

    dev_reload = (
        not settings.is_production
        and os.environ.get("PUSHER_DEV_RELOAD", "").lower() in {"1", "true", "yes"}
    )
    uvicorn.run(
        "backend.main:app", host=settings.host, port=settings.port, reload=dev_reload,
        workers=1, access_log=False,
    )

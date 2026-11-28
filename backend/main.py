"""Pusher Web Application FastAPI control-plane entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
import re
import time
from traceback import extract_tb
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.api.auth_deps import require_operator
from backend.api.auth_router import router as auth_router
from backend.api.journey_router import router as journey_router
from backend.api.load_router import router as load_router
from backend.api.profile_router import router as profile_router
from backend.api.report_router import router as report_router
from backend.api.system_router import router as system_router
from backend.api.target_router import router as target_router
from backend.core.run_manager import run_manager
from backend.core.config import settings, validate_runtime_settings
from backend.core.database import get_sqlite_connection, init_local_sqlite_tables
from backend.core.db_pool import close_pg_pool, init_pg_pool, ping_pg_pool
from backend.core.jwks_verifier import AuthError
from backend.core.logging_utils import configure_structured_logging, redact_user_id
from backend.core.migrations import apply_pg_migrations

logger = configure_structured_logging()
MAX_API_BODY_BYTES = 1024 * 1024
_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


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
    try:
        if settings.uses_postgres:
            pool = await init_pg_pool(settings)
            async with pool.acquire() as conn:
                await apply_pg_migrations(conn)
        else:
            init_local_sqlite_tables()
        yield
    finally:
        try:
            await run_manager.stop_all()
        finally:
            await close_pg_pool()


app = FastAPI(
    title="Pusher Web Application API",
    description="Authenticated multi-tenant cloud load-testing and capacity diagnostics control plane.",
    version="0.1.0",
    lifespan=lifespan,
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

    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"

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


@app.get("/healthz")
async def healthz():
    """Lightweight unauthenticated process liveness probe (Clause #36, #38)."""
    return {"status": "alive", "mode": settings.pusher_mode}


@app.get("/readyz")
async def readyz():
    """Database connectivity readiness probe (Clause #19, #38)."""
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
        return {"status": "ready", "database": "postgresql"}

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
        return {"status": "ready", "database": "local_dev_sqlite"}
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready", "database": "unavailable"},
        )


@app.get("/api/session")
async def operator_session(actor=Depends(require_operator)):
    return {
        "offline": actor.user_id == "offline:operator",
        "email": actor.email,
        "user_id": actor.user_id,
        "aal": actor.aal,
        "mfa_verified": actor.mfa_verified,
    }


@app.get("/")
async def root():
    return {
        "service": "Pusher Web Application Control Plane",
        "status": "online",
        "mode": settings.pusher_mode,
        "auth": "Supabase JWT / JWKS (PyJWT)",
    }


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

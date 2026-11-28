"""FastAPI authentication dependencies enforcing Supabase JWT/JWKS verification and tenant isolation."""

from __future__ import annotations

import asyncio
import ipaddress
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, status
import httpx
from starlette.requests import HTTPConnection

from backend.core.config import settings
from backend.core.jwks_verifier import AuthError, AuthenticatedUser, jwks_verifier
from backend.core.operator_lifecycle import active_requests, deleting_operators, operator_deletion
from backend.core.request_owner import request_owner
from backend.core.security import api_rate_limiter, auth_rate_limiter, extract_bearer_token
from backend.core.target_service import target_scope

_email_confirmation_slots = asyncio.Semaphore(8)


def check_auth_rate_limit(request: Request) -> None:
    client_ip = request.client.host if request.client else "unknown"
    if not auth_rate_limiter.is_allowed(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait a minute before making more requests.",
        )


async def verify_active_auth_token(token: str) -> AuthenticatedUser:
    user = await jwks_verifier.verify_token(token)
    owner = f"supabase:{user.user_id}"
    if await operator_deletion(owner) is not None or owner in deleting_operators:
        raise AuthError("This operator account is being deleted or has been deleted.", 403, "account_deleted")
    return user


async def get_current_user(request: Request) -> AuthenticatedUser:
    """Validate Bearer token against Supabase JWKS keys with IP rate limiting."""
    check_auth_rate_limit(request)
    try:
        token = extract_bearer_token(request)
        return await verify_active_auth_token(token)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers={"WWW-Authenticate": f'Bearer error="{exc.error_code}"'},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed. Invalid or expired credentials.",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        ) from exc


async def get_verified_user(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
    """Reject accounts whose email address is not yet confirmed."""
    if not user.email_confirmed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your email address has not been confirmed yet. Please verify your email before accessing testing features.",
        )
    return user


async def get_admin_user(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
    """Require administrative role or claims."""
    is_admin = (
        user.role in ("service_role", "supabase_admin")
        or user.app_metadata.get("role") == "admin"
        or user.app_metadata.get("is_admin") is True
    )
    if not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrative privileges required to access this resource.",
        )
    return user


def offline_connection(connection: HTTPConnection) -> bool:
    """Permit unauthenticated offline operator ONLY on loopback in local_dev mode."""
    if settings.is_production or not settings.offline_dev or settings.pusher_mode != "local_dev" or not connection.client:
        return False
    try:
        if not ipaddress.ip_address(connection.client.host).is_loopback:
            return False
        origin_header = connection.headers.get("origin")
        allowed_hosts = {"localhost", "127.0.0.1", "::1"}
        if settings.host not in allowed_hosts or connection.url.hostname not in allowed_hosts:
            return False
        return not origin_header or (
            urlsplit(origin_header).hostname in allowed_hosts and origin_header in settings.allowed_origins
        )
    except ValueError:
        return False


async def resolve_operator(connection: HTTPConnection, token: str | None = None) -> AuthenticatedUser:
    """Resolve authenticated operator identity from Bearer JWT or explicit local_dev offline session."""
    if not token and not connection.headers.get("authorization") and offline_connection(connection):
        return AuthenticatedUser(user_id="offline:operator", email="local@pusher.internal", email_confirmed=True)

    client_ip = connection.client.host if connection.client else "unknown"
    if not api_rate_limiter.is_allowed(client_ip):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many requests. Try again shortly.")

    if token is None:
        auth = connection.headers.get("authorization", "").split()
        if len(auth) != 2 or auth[0].lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="A verified session is required.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        token = auth[1]

    try:
        user = await jwks_verifier.verify_token(token)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers={"WWW-Authenticate": f'Bearer error="{exc.error_code}"'},
        ) from exc

    if not user.email_confirmed and settings.supabase_url and settings.supabase_publishable_key:
        if _email_confirmation_slots.locked():
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Email confirmation is busy. Try again shortly.")
        try:
            async with _email_confirmation_slots, httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(
                    settings.supabase_url.rstrip("/") + "/auth/v1/user",
                    headers={"Authorization": f"Bearer {token}", "apikey": settings.supabase_publishable_key},
                )
                response.raise_for_status()
                details = response.json()
                user.email_confirmed = (
                    isinstance(details, dict) and details.get("id") == user.user_id
                    and bool(details.get("email_confirmed_at"))
                )
        except (httpx.HTTPError, ValueError):
            pass

    if not user.email_confirmed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verify your email before accessing Pusher.")

    return user.model_copy(update={"user_id": f"supabase:{user.user_id}"})


async def require_operator(request: Request):
    """FastAPI dependency setting isolated request_owner and target_scope ContextVars."""
    actor = await resolve_operator(request)
    owner = actor.user_id
    deletion_request = request.method == "DELETE" and request.url.path.rstrip("/") == "/api/profile"
    done: asyncio.Event | None = None
    if not deletion_request:
        deletion = await operator_deletion(owner)
        if deletion is not None or owner in deleting_operators:
            raise HTTPException(status_code=403, detail="This operator account is being deleted or has been deleted.")
        done = asyncio.Event()
        active_requests[owner].add(done)
    request.state.actor = actor
    owner_token = request_owner.set(owner)
    target_token = target_scope.set(None)
    try:
        yield actor
    finally:
        if done is not None:
            done.set()
            active_requests[owner].discard(done)
            if not active_requests[owner]:
                active_requests.pop(owner, None)
        target_scope.reset(target_token)
        request_owner.reset(owner_token)

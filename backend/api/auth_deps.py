"""FastAPI authentication dependencies enforcing Supabase JWT/JWKS verification and tenant isolation."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import ipaddress
import time
from typing import Any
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
_SUPABASE_USER_CACHE: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
_SUPABASE_USER_CACHE_TTL_SEC = 30.0
_SUPABASE_USER_CACHE_MAX = 2048


def clear_auth_lookup_cache() -> None:
    """Clear short-lived Supabase Auth user/MFA assurance cache."""
    _SUPABASE_USER_CACHE.clear()


def _has_verified_mfa_factor(factors: Any) -> bool:
    if not isinstance(factors, list):
        return False
    return any(
        isinstance(factor, dict) and str(factor.get("status", "")).lower() == "verified"
        for factor in factors
    )


def _token_claims_require_mfa(user: AuthenticatedUser) -> bool:
    if user.mfa_verified or user.aal == "aal2":
        return False
    return (
        _has_verified_mfa_factor(user.claims.get("factors"))
        or user.app_metadata.get("mfa_required") is True
        or user.app_metadata.get("mfa_enabled") is True
    )


def check_auth_rate_limit(request: Request) -> None:
    client_ip = request.client.host if request.client else "unknown"
    if not auth_rate_limiter.is_allowed(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait a minute before making more requests.",
        )


async def verify_active_auth_token(token: str, *, allow_pending_deletion: bool = False) -> AuthenticatedUser:
    user = await jwks_verifier.verify_token(token)
    if _token_claims_require_mfa(user):
        raise AuthError("Multi-factor authentication verification is required.", 403, "mfa_required")

    if not user.email_confirmed or not user.mfa_verified:
        flags = await _fetch_supabase_user_flags(token, user.user_id)
        if flags is not None:
            if not user.email_confirmed:
                user.email_confirmed = bool(flags.get("email_confirmed"))
            if flags.get("mfa_enrolled") and not user.mfa_verified:
                raise AuthError("Multi-factor authentication verification is required.", 403, "mfa_required")

    owner = f"supabase:{user.user_id}"
    deletion = await operator_deletion(owner)
    blocked = deletion is True or (
        not allow_pending_deletion and (deletion is not None or owner in deleting_operators)
    )
    if blocked:
        raise AuthError("This operator account is being deleted or has been deleted.", 403, "account_deleted")
    return user


async def get_current_user(request: Request) -> AuthenticatedUser:
    """Validate Bearer token against Supabase JWKS keys with IP rate limiting."""
    check_auth_rate_limit(request)
    try:
        token = extract_bearer_token(request)
        return await verify_active_auth_token(token)
    except HTTPException:
        raise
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


async def get_admin_user(user: AuthenticatedUser = Depends(get_verified_user)) -> AuthenticatedUser:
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


async def _fetch_supabase_user_flags(token: str, user_id: str) -> dict[str, bool] | None:
    """Query GoTrue /auth/v1/user (cached 30s by token SHA-256) for email confirmation and MFA factors."""
    if not settings.supabase_url or not settings.supabase_publishable_key:
        return None
    cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = time.monotonic()
    cached = _SUPABASE_USER_CACHE.get(cache_key)
    if cached and cached[0] > now:
        _SUPABASE_USER_CACHE.move_to_end(cache_key)
        return cached[1]
    _SUPABASE_USER_CACHE.pop(cache_key, None)

    if _email_confirmation_slots.locked():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication verification is busy. Try again shortly.",
        )

    url = settings.supabase_url.rstrip("/") + "/auth/v1/user"
    headers = {"Authorization": f"Bearer {token}", "apikey": settings.supabase_publishable_key}
    try:
        async with _email_confirmation_slots, httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        if settings.is_production:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication verification service is temporarily unavailable.",
            ) from exc
        return None

    if response.status_code in (401, 403):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication session is no longer valid.",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )
    if response.status_code >= 500:
        if settings.is_production:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication verification service is temporarily unavailable.",
            )
        return None

    try:
        response.raise_for_status()
        details = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        if settings.is_production:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication verification service is temporarily unavailable.",
            ) from exc
        return None

    if not isinstance(details, dict) or details.get("id") != user_id:
        return None
    flags = {
        "email_confirmed": bool(details.get("email_confirmed_at")),
        "mfa_enrolled": _has_verified_mfa_factor(details.get("factors")),
    }
    _SUPABASE_USER_CACHE[cache_key] = (now + _SUPABASE_USER_CACHE_TTL_SEC, flags)
    while len(_SUPABASE_USER_CACHE) > _SUPABASE_USER_CACHE_MAX:
        _SUPABASE_USER_CACHE.popitem(last=False)
    return flags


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

    deletion_request = (
        connection.scope.get("type") == "http"
        and getattr(connection, "method", None) == "DELETE"
        and connection.url.path.rstrip("/") == "/api/profile"
    )
    try:
        user = await verify_active_auth_token(token, allow_pending_deletion=deletion_request)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers={"WWW-Authenticate": f'Bearer error="{exc.error_code}"'},
        ) from exc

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

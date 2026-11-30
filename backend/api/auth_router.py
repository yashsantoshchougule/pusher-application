"""FastAPI authentication router mounted at /api/auth (with /api/v1/auth parity)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.api.auth_deps import (
    check_auth_rate_limit, get_admin_user, get_current_user, get_verified_user, verify_active_auth_token,
)
from backend.core.config import settings
from backend.core.jwks_verifier import AuthenticatedUser, jwks_verifier
from backend.core.supabase_admin import supabase_admin

router = APIRouter(tags=["Authentication"])


OAUTH_MINIMAL_SCOPES: dict[str, str] = {
    "google": "openid email profile",
    "github": "read:user user:email",
}
TERMS_VERSION = "1"


class TokenVerifyRequest(BaseModel):
    token: str = Field(min_length=1, max_length=16384)


class UserProfileResponse(BaseModel):
    user_id: str
    email: str | None
    role: str
    email_confirmed: bool
    aal: str = "aal1"
    mfa_verified: bool = False
    first_name: str | None = None
    last_name: str | None = None
    terms_version: str | None = None


@router.get("/health")
async def auth_health() -> dict[str, Any]:
    """Check Supabase GoTrue Auth health and JWKS key cache readiness."""
    health_status = await supabase_admin.check_health()
    return {
        "status": "healthy" if health_status.get("status") == "healthy" else "degraded",
        "supabase_connection": health_status,
        "jwks_cache_loaded": len(jwks_verifier._keys_by_kid) > 0,
    }


@router.get("/me", response_model=UserProfileResponse)
async def get_my_profile(user: AuthenticatedUser = Depends(get_current_user)) -> UserProfileResponse:
    """Return verified claims and metadata for the active bearer token."""
    return UserProfileResponse(
        user_id=user.user_id,
        email=user.email,
        role=user.role,
        email_confirmed=user.email_confirmed,
        aal=user.aal,
        mfa_verified=user.mfa_verified,
        first_name=user.metadata.get("first_name"),
        last_name=user.metadata.get("last_name"),
        terms_version=str(user.metadata["terms_version"]) if user.metadata.get("terms_version") is not None else None,
    )


@router.post("/verify-token")
async def verify_token_explicit(req: TokenVerifyRequest, request: Request) -> dict[str, Any]:
    """Programmatically validate a Supabase JWT token."""
    check_auth_rate_limit(request)
    user = await verify_active_auth_token(req.token)
    return {
        "valid": True,
        "user_id": user.user_id,
        "email": user.email,
        "email_confirmed": user.email_confirmed,
        "role": user.role,
        "aal": user.aal,
        "mfa_verified": user.mfa_verified,
    }


@router.get("/verified-only")
async def verified_only_check(user: AuthenticatedUser = Depends(get_verified_user)) -> dict[str, Any]:
    return {
        "status": "authorized",
        "message": f"Welcome verified user {user.email}!",
        "email_confirmed": user.email_confirmed,
    }


@router.get("/admin-only")
async def admin_only_check(user: AuthenticatedUser = Depends(get_admin_user)) -> dict[str, Any]:
    return {
        "status": "authorized",
        "message": "Administrative access granted.",
        "user_id": user.user_id,
    }


@router.get("/oauth/config")
async def get_oauth_config(request: Request) -> dict[str, Any]:
    """Return client-safe OAuth identifiers and minimal scopes (zero client secrets exposed)."""
    desktop = getattr(request.app.state, "desktop_oauth", None)
    return {
        "google_client_id": settings.google_client_id,
        "github_client_id": settings.github_client_id,
        "has_google_secret": bool(settings.google_client_secret),
        "has_github_secret": bool(settings.github_client_secret),
        "scopes": OAUTH_MINIMAL_SCOPES,
        "terms_version": TERMS_VERSION,
        "desktop_browser": desktop is not None and request.headers.get("host") == desktop.address.removeprefix("http://"),
    }

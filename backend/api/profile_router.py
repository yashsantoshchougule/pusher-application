"""Operator profile, account deletion, and data export API router (Clauses #84, #85)."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, HttpUrl, TypeAdapter, field_validator

from backend.api.auth_deps import require_operator
from backend.core.config import MAX_RAM_BUDGET_MB, MIN_RAM_FLOOR_MB
from backend.core.jwks_verifier import AuthenticatedUser
from backend.core.profile_service import (
    AccountDeletionError,
    async_delete_operator_account,
    async_export_operator_data,
    async_get_or_create_profile,
    async_update_user_profile,
)

router = APIRouter(prefix="/api/profile", tags=["User Profile"])
_avatar_url = TypeAdapter(HttpUrl)


class ProfileUpdateRequest(BaseModel):
    email: Optional[str] = None
    full_name: Optional[str] = None
    username: Optional[str] = None
    role_title: Optional[str] = None
    organization: Optional[str] = None
    github_username: Optional[str] = None
    avatar_url: Optional[str] = Field(default=None, max_length=300)
    bio_notes: Optional[str] = None
    default_ram_ceiling_mb: Optional[int] = Field(default=None, ge=MIN_RAM_FLOOR_MB, le=MAX_RAM_BUDGET_MB)

    @field_validator("avatar_url")
    @classmethod
    def validate_avatar_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return value
        url = _avatar_url.validate_python(value.strip())
        if url.scheme != "https" or url.username is not None or url.password is not None:
            raise ValueError("Use an HTTPS image URL without credentials.")
        return value.strip()


@router.get("")
@router.get("/")
async def get_profile(actor: AuthenticatedUser = Depends(require_operator)) -> dict[str, Any]:
    return await async_get_or_create_profile(user_key=actor.user_id, email=actor.email or "")


@router.put("")
@router.put("/")
async def update_profile(
    payload: ProfileUpdateRequest,
    actor: AuthenticatedUser = Depends(require_operator),
) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True, exclude={"email"})
    updates["email"] = actor.email or ""
    return await async_update_user_profile(user_key=actor.user_id, data=updates)


@router.get("/export")
async def export_profile_data(actor: AuthenticatedUser = Depends(require_operator)) -> dict[str, Any]:
    """Export operator profile, traffic defaults, journey metadata, and run history (Clause #85)."""
    return await async_export_operator_data(user_key=actor.user_id, email=actor.email or "")


@router.delete("")
@router.delete("/")
async def delete_profile_account(actor: AuthenticatedUser = Depends(require_operator)) -> dict[str, Any]:
    """Delete operator account data across backend DB and Supabase Auth (Clause #84)."""
    try:
        return await async_delete_operator_account(user_key=actor.user_id)
    except AccountDeletionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

"""Metadata and one-entry replay for the persistence dead-letter queue."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from backend.api.auth_deps import get_verified_user
from backend.core.database import get_postgres_repository
from backend.core.jwks_verifier import AuthenticatedUser
from backend.core.logging_utils import redact_user_id

router = APIRouter(prefix="/api/admin/dlq", tags=["Operations"])
logger = logging.getLogger("pusher.api")


def can_manage_dlq(user: AuthenticatedUser):
    admin = user.app_metadata.get("is_admin") is True or user.app_metadata.get("role") == "admin"
    return bool(admin and user.email_confirmed and user.aal == "aal2")


def require_dlq_admin(user: AuthenticatedUser = Depends(get_verified_user)) -> AuthenticatedUser:
    if not can_manage_dlq(user):
        raise HTTPException(403, "An administrator session with MFA is required.")
    return user


def require_repository():
    repo = get_postgres_repository()
    if repo is None:
        raise HTTPException(503, "Database operations are unavailable.")
    return repo


@router.get("")
async def list_entries(
    _admin: Annotated[AuthenticatedUser, Depends(require_dlq_admin)],
    state: Literal["pending", "dead", "replayed"] = "pending",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    rows = await require_repository().list_dlq(state, limit)
    fields = ("id", "entity_type", "status", "retry_count", "created_at", "last_retry_at")
    return {"entries": [{field: row[field] for field in fields} for row in rows]}


@router.post("/{entry_id}/retry")
async def retry_entry(
    admin: Annotated[AuthenticatedUser, Depends(require_dlq_admin)],
    entry_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
):
    result = await require_repository().retry_dlq(entry_id)
    if result is None or result == "busy":
        raise HTTPException(409, "The entry is unavailable for retry. Refresh the list.")
    logger.info("dlq_retry", extra={"user_id": redact_user_id(admin.user_id), "entry_id": entry_id, "outcome": result})
    return {"id": entry_id, "status": result}

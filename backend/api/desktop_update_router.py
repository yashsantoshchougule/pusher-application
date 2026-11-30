"""Loopback-only update controls for the installed Windows application."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/desktop/update", tags=["Desktop update"])


def installed_updater(request: Request):
    updater = getattr(request.app.state, "desktop_updater", None)
    if updater is None or request.headers.get("host") != f"127.0.0.1:{request.url.port}":
        raise HTTPException(status_code=404, detail="Desktop updates are unavailable.")
    return updater


class InstallUpdate(BaseModel):
    version: str = Field(max_length=40)


@router.get("")
async def update_status(request: Request):
    return installed_updater(request).snapshot()


@router.post("", status_code=202)
async def request_update(payload: InstallUpdate, request: Request):
    updater = installed_updater(request)
    if request.headers.get("origin") != f"http://127.0.0.1:{request.url.port}":
        raise HTTPException(status_code=403, detail="Open RampPilot on this PC to install an update.")
    if not updater.begin(payload.version):
        raise HTTPException(status_code=409, detail="The selected update is no longer available.")
    return updater.snapshot()

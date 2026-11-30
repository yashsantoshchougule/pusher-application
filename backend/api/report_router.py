"""Authenticated run history, comparison, and report exports."""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.api.auth_deps import require_operator
from backend.core.db_shared import utc_now_iso
from backend.core.jwks_verifier import AuthenticatedUser
from backend.core.pdf_report_service import render_run_pdf, safe_pdf_slug
from backend.core.report_service import archive_history, clone_config, compare_reports, dashboard_scorecard, list_history, read_report

router = APIRouter(prefix="/api", tags=["Run reports"])
Actor = Annotated[AuthenticatedUser, Depends(require_operator)]
RunId = Annotated[str, Path(max_length=160)]
_pdf_slots = asyncio.Semaphore(2)


class CompareRequest(BaseModel):
    base_run_id: str = Field(min_length=1, max_length=160)
    candidate_run_id: str = Field(min_length=1, max_length=160)


def _found(report):
    if report is None:
        raise HTTPException(status_code=404, detail="The run was not found.")
    return report


@router.get("/dashboard/scorecard")
async def scorecard(actor: Actor):
    return await dashboard_scorecard(actor.user_id)


@router.get("/history")
async def history(
    actor: Actor, limit: int = Query(25, ge=1, le=100), cursor: str | None = Query(None, max_length=500),
    mode: str | None = Query(None, max_length=40), verdict: str | None = Query(None, max_length=24),
    q: str | None = Query(None, max_length=120),
):
    try:
        return await list_history(actor.user_id, limit=limit, cursor=cursor, mode=mode, verdict=verdict, search=q)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The history cursor is invalid.") from exc


@router.delete("/history")
async def archive(actor: Actor):
    return {"archived": await archive_history(actor.user_id)}


@router.post("/reports/compare")
async def compare(request: CompareRequest, actor: Actor):
    if request.base_run_id == request.candidate_run_id:
        raise HTTPException(status_code=422, detail="Choose two different runs.")
    return _found(await compare_reports(actor.user_id, request.base_run_id, request.candidate_run_id))


@router.get("/reports/{run_id}")
async def report(run_id: RunId, actor: Actor):
    return _found(await read_report(actor.user_id, run_id))


@router.get("/reports/{run_id}/clone")
async def clone(run_id: RunId, actor: Actor):
    return _found(await clone_config(actor.user_id, run_id))


@router.get("/reports/{run_id}/export")
async def export(run_id: RunId, actor: Actor):
    payload = _found(await read_report(actor.user_id, run_id))
    filename = f"pusher-{safe_pdf_slug(run_id)}.json"
    return JSONResponse(
        {**payload, "exported_at": utc_now_iso()},
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.get("/reports/{run_id}/pdf")
async def pdf(run_id: RunId, actor: Actor):
    if _pdf_slots.locked():
        raise HTTPException(status_code=503, detail="PDF export is busy. Try again shortly.")
    async with _pdf_slots:
        payload = _found(await read_report(actor.user_id, run_id))
        document = await asyncio.to_thread(render_run_pdf, payload)
    name = safe_pdf_slug(payload["project_name"], "project")
    filename = f"pusher-{name}-{safe_pdf_slug(run_id)}.pdf"
    return Response(
        document, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )

"""The Reports section: the board's Recent Reports page as a directory, and the two reports
whose numbers Skipjack reads."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from skipjack.web import reports
from skipjack.web.db import get_db

router = APIRouter(prefix="/reports")


@router.get("/")
async def index(request: Request):
    with get_db() as conn:
        if not reports.available(conn):
            raise HTTPException(status_code=404)
        page = reports.index(conn)
    return request.app.state.templates.TemplateResponse(
        request, "reports_index.html", {"page": page}
    )


@router.get("/precincts/")
async def precincts(request: Request):
    with get_db() as conn:
        page = reports.precincts(conn)
    if page is None:
        raise HTTPException(status_code=404)
    return request.app.state.templates.TemplateResponse(
        request, "reports_precincts.html", {"page": page}
    )


@router.get("/wait-times/")
async def wait_times(request: Request):
    with get_db() as conn:
        page = reports.wait_times(conn)
    if page is None:
        raise HTTPException(status_code=404)
    return request.app.state.templates.TemplateResponse(
        request, "reports_wait_times.html", {"page": page}
    )

import csv
import io
import re
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse

from app import auth, repository
from app.db import get_connection

router = APIRouter(prefix="/api")

DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _code_or_404(conn, slug: str):
    code = repository.get_code_by_slug(conn, slug)
    if code is None:
        raise HTTPException(status_code=404, detail="code not found")
    return code


def _validate_day(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    if not DAY_RE.match(value):
        raise HTTPException(status_code=422, detail=f"{name} must be YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{name} must be a valid YYYY-MM-DD date")
    return value


@router.get("/codes/{slug}/stats")
def code_stats(
    slug: str,
    from_day: str | None = Query(default=None, alias="from"),
    to_day: str | None = Query(default=None, alias="to"),
    exclude_bots: bool = True,
    admin_user: str = Depends(auth.require_admin),
):
    _validate_day(from_day, "from")
    _validate_day(to_day, "to")
    conn = get_connection()
    try:
        code = _code_or_404(conn, slug)
        return repository.stats_for_code(
            conn, code["id"], from_day=from_day, to_day=to_day, exclude_bots=exclude_bots
        )
    finally:
        conn.close()


@router.get("/campaigns/{campaign}/stats")
def campaign_stats(
    campaign: str,
    from_day: str | None = Query(default=None, alias="from"),
    to_day: str | None = Query(default=None, alias="to"),
    exclude_bots: bool = True,
    admin_user: str = Depends(auth.require_admin),
):
    _validate_day(from_day, "from")
    _validate_day(to_day, "to")
    conn = get_connection()
    try:
        return repository.stats_for_campaign(
            conn, campaign, from_day=from_day, to_day=to_day, exclude_bots=exclude_bots
        )
    finally:
        conn.close()


def _stream_csv(rows: list[dict]):
    fieldnames = ["ts", "country", "device_class", "outcome"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    yield buf.getvalue()
    buf.seek(0)
    buf.truncate(0)
    for row in rows:
        writer.writerow(row)
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)


@router.get("/codes/{slug}/export")
def code_export(slug: str, format: str = "json", admin_user: str = Depends(auth.require_admin)):
    if format not in ("json", "csv"):
        raise HTTPException(status_code=422, detail="format must be json or csv")
    conn = get_connection()
    try:
        code = _code_or_404(conn, slug)
        rows = repository.export_scans(conn, code["id"])
    finally:
        conn.close()
    if format == "json":
        return JSONResponse({"slug": slug, "scans": rows})
    return StreamingResponse(
        _stream_csv(rows),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{slug}-scans.csv"'},
    )

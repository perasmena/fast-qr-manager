import csv
import io
import json
import re
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse

from app import auth, repository
from app.config import get_settings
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


def _stream_csv_from_db(code_id: int):
    conn = get_connection()
    try:
        fieldnames = ["ts", "country", "device_class", "outcome"]
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)
        for row in repository.iter_export_scans(conn, code_id):
            writer.writerow(row)
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)
    finally:
        conn.close()


@router.get("/codes/{slug}/export")
def code_export(slug: str, format: str = "json", admin_user: str = Depends(auth.require_admin)):
    if format not in ("json", "csv"):
        raise HTTPException(status_code=422, detail="format must be json or csv")
    conn = get_connection()
    try:
        code = _code_or_404(conn, slug)
        code_id = code["id"]
        repository.log_audit(conn, admin_user, "export", slug, json.dumps({"format": format}))
        if format == "json":
            rows = repository.export_scans(conn, code_id)
            daily = repository.export_daily(conn, code_id)
            return JSONResponse({"slug": slug, "scans": rows, "daily": daily})
    finally:
        conn.close()
    return StreamingResponse(
        _stream_csv_from_db(code_id),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{slug}-scans.csv"'},
    )


@router.get("/monitoring/anomalies")
def monitoring_anomalies(
    window_hours: int = Query(default=24, ge=1, le=168),
    min_scans: int = Query(default=10, ge=1),
    fallback_threshold: float = Query(default=0.3, gt=0.0, le=1.0),
    foreign_threshold: float = Query(default=0.5, gt=0.0, le=1.0),
    bot_min_scans: int = Query(default=50, ge=1),
    expected_countries: str | None = None,
    caller: str = Depends(auth.require_monitoring_or_admin),
):
    if expected_countries is not None:
        countries = tuple(c.strip().upper() for c in expected_countries.split(",") if c.strip())
    else:
        countries = get_settings().expected_countries
    conn = get_connection()
    try:
        alerts = repository.detect_anomalies(
            conn,
            window_hours=window_hours,
            min_scans=min_scans,
            fallback_threshold=fallback_threshold,
            expected_countries=countries,
            foreign_threshold=foreign_threshold,
            bot_min_scans=bot_min_scans,
        )
    finally:
        conn.close()
    return {
        "status": "alert" if alerts else "ok",
        "window_hours": window_hours,
        "alerts": alerts,
    }

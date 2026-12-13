import json
import sqlite3
from datetime import UTC, datetime
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app import auth, csv_import, redirect, repository
from app.config import get_settings
from app.db import get_connection
from app.util import is_valid_slug

api_router = APIRouter(prefix="/api")
web_router = APIRouter(prefix="/admin")


class CodeCreate(BaseModel):
    destination: str
    slug: str | None = None
    fallback_url: str | None = None
    title: str | None = None
    page: str | None = None
    campaign: str | None = None
    notes: str | None = None
    active: bool = True
    valid_from: str | None = None
    valid_until: str | None = None
    scan_cap: int | None = Field(default=None, ge=1)
    one_time: bool = False


class CodeUpdate(BaseModel):
    destination: str | None = None
    fallback_url: str | None = None
    title: str | None = None
    page: str | None = None
    campaign: str | None = None
    notes: str | None = None
    active: bool | None = None
    valid_from: str | None = None
    valid_until: str | None = None
    scan_cap: int | None = Field(default=None, ge=1)
    one_time: bool | None = None


def validate_url(value: str | None, field: str) -> None:
    if value is None:
        return
    if any(ch.isspace() for ch in value):
        raise HTTPException(status_code=422, detail=f"{field} must not contain whitespace")
    parsed = urlparse(value)
    if not parsed.hostname:
        raise HTTPException(status_code=422, detail=f"{field} must be an absolute https URL")
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"):
        return
    raise HTTPException(status_code=422, detail=f"{field} must be an absolute https URL")


def validate_dt(value: str | None, field: str) -> datetime | None:
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{field} must be ISO-8601")
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def validate_time_window(valid_from: str | None, valid_until: str | None) -> None:
    start = validate_dt(valid_from, "valid_from")
    end = validate_dt(valid_until, "valid_until")
    if start is not None and end is not None and start > end:
        raise HTTPException(status_code=422, detail="valid_from must be <= valid_until")


def _code_fields(model: BaseModel, *, is_update: bool = False) -> dict:
    data = model.model_dump(exclude_unset=True)
    if is_update and "destination" in data and data["destination"] is None:
        raise HTTPException(status_code=422, detail="destination cannot be null")
    for field in ("destination", "fallback_url"):
        validate_url(data.get(field), field)
    validate_time_window(data.get("valid_from"), data.get("valid_until"))
    return {k: v for k, v in data.items() if k in repository.CODE_FIELDS}


def _origin_of(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def _check_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    allowed = {
        _origin_of(get_settings().base_url),
        _origin_of(str(request.base_url)),
    }
    if origin.rstrip("/").lower() not in allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="cross-origin request")
@web_router.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...)):
    settings = get_settings()
    ip = redirect._client_ip(request, settings.trusted_proxies)
    if auth.is_login_rate_limited(ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="too many attempts"
        )
    if not auth.verify_credentials(username, password):
        if "text/html" in request.headers.get("accept", ""):
            from app.admin_ui import templates

            return templates.TemplateResponse(
                request,
                "login.html",
                {"error": "Invalid username or password"},
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    auth.clear_login_rate_limit(ip)
    response = RedirectResponse("/admin/codes", status_code=302)
    response.set_cookie(
        auth.SESSION_COOKIE,
        auth.make_session_cookie(username),
        max_age=auth.SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.base_url.startswith("https://"),
    )
    return response


@web_router.post("/logout")
async def logout(request: Request) -> Response:
    _check_same_origin(request)
    try:
        session = auth.read_session_data(request)
    except HTTPException:
        session = None
    if session is not None:
        form = await request.form()
        auth.verify_csrf_token(session, form.get("csrf"))
    settings = get_settings()
    response = RedirectResponse("/admin/login", status_code=302)
    response.delete_cookie(
        auth.SESSION_COOKIE,
        httponly=True,
        samesite="lax",
        secure=settings.base_url.startswith("https://"),
    )
    return response


@api_router.post("/codes", status_code=201)
def create_code(payload: CodeCreate, admin_user: str = Depends(auth.require_admin)):
    fields = _code_fields(payload)
    slug = payload.slug
    if slug is not None and not is_valid_slug(slug):
        raise HTTPException(status_code=422, detail="invalid slug charset")
    conn = get_connection()
    try:
        if slug:
            fields["slug"] = slug
            try:
                new_slug = repository.create_code(conn, **fields)
            except sqlite3.IntegrityError:
                raise HTTPException(status_code=409, detail="slug already exists")
        else:
            new_slug = None
            for _ in range(5):
                try:
                    new_slug = repository.create_code(conn, **fields)
                    break
                except sqlite3.IntegrityError:
                    continue
            if new_slug is None:
                raise HTTPException(status_code=409, detail="failed to allocate unique slug")
        repository.log_audit(conn, admin_user, "create", new_slug, json.dumps(fields))
        return {"slug": new_slug}
    finally:
        conn.close()


@api_router.get("/codes")
def list_codes(
    admin_user: str = Depends(auth.require_admin),
    campaign: str | None = None,
    active: bool | None = None,
):
    conn = get_connection()
    try:
        return [dict(row) for row in repository.list_codes(conn, campaign=campaign, active=active)]
    finally:
        conn.close()


@api_router.get("/codes/import/template")
def import_template(admin_user: str = Depends(auth.require_admin)):
    return Response(
        content=csv_import.sample_csv(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="codes-template.csv"'},
    )


@api_router.post("/codes/import")
async def bulk_import_codes(
    request: Request,
    on_duplicate: str = "error",
    dry_run: bool = False,
    admin_user: str = Depends(auth.require_admin),
):
    content_type = request.headers.get("content-type", "").lower()
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(status_code=422, detail="missing 'file' upload")
        raw_bytes = await upload.read(csv_import.MAX_CSV_BYTES + 1)
    else:
        raw_bytes = await request.body()

    conn = get_connection()
    try:
        try:
            result = csv_import.import_codes_csv(
                conn,
                raw_bytes,
                admin_user=admin_user,
                on_duplicate=on_duplicate,
                dry_run=dry_run,
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    finally:
        conn.close()

    if result.errors:
        return JSONResponse(
            {"detail": "csv validation failed", "errors": result.errors},
            status_code=422,
        )
    return JSONResponse(result.to_dict(), status_code=200 if dry_run else 201)


@api_router.get("/codes/{slug}")
def get_code(slug: str, admin_user: str = Depends(auth.require_admin)):
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        if code is None:
            raise HTTPException(status_code=404, detail="code not found")
        return {**dict(code), "stats": repository.code_stats_summary(conn, code["id"])}
    finally:
        conn.close()


@api_router.patch("/codes/{slug}")
def update_code(slug: str, payload: CodeUpdate, admin_user: str = Depends(auth.require_admin)):
    fields = _code_fields(payload, is_update=True)
    conn = get_connection()
    try:
        existing = repository.get_code_by_slug(conn, slug)
        if existing is None:
            raise HTTPException(status_code=404, detail="code not found")
        effective_from = fields["valid_from"] if "valid_from" in fields else existing["valid_from"]
        effective_until = (
            fields["valid_until"] if "valid_until" in fields else existing["valid_until"]
        )
        validate_time_window(effective_from, effective_until)
        repository.update_code(conn, slug, **fields)
        repository.log_audit(conn, admin_user, "update", slug, json.dumps(fields))
        return dict(repository.get_code_by_slug(conn, slug))
    finally:
        conn.close()


@api_router.delete("/codes/{slug}")
def delete_code(slug: str, admin_user: str = Depends(auth.require_admin)):
    conn = get_connection()
    try:
        if not repository.delete_code(conn, slug):
            raise HTTPException(status_code=404, detail="code not found")
        repository.log_audit(conn, admin_user, "delete", slug, None)
        return {"deleted": slug}
    finally:
        conn.close()

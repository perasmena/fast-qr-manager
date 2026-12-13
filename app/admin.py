import json
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from app import auth, repository
from app.db import get_connection
from app.util import is_valid_slug

api_router = APIRouter(prefix="/api")
web_router = APIRouter(prefix="/admin")

LOGIN_HTML = (
    "<h1>Login</h1><form method='post' action='/admin/login'>"
    "<input name='username' placeholder='username'>"
    "<input name='password' type='password' placeholder='password'>"
    "<button type='submit'>Login</button></form>"
)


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


def _validate_url(value: str | None, field: str) -> None:
    if value is None:
        return
    if not value.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise HTTPException(status_code=422, detail=f"{field} must be an absolute https URL")


def _validate_dt(value: str | None, field: str) -> None:
    if value is None:
        return
    try:
        datetime.fromisoformat(value).astimezone(UTC)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{field} must be ISO-8601")


def _code_fields(model: BaseModel) -> dict:
    data = model.model_dump(exclude_unset=True)
    for field in ("destination", "fallback_url"):
        _validate_url(data.get(field), field)
    for field in ("valid_from", "valid_until"):
        _validate_dt(data.get(field), field)
    return {k: v for k, v in data.items() if k in repository.CODE_FIELDS}


@web_router.get("/login", response_class=HTMLResponse)
def login_page() -> HTMLResponse:
    return HTMLResponse(LOGIN_HTML)


@web_router.post("/login")
def login(username: str = Form(...), password: str = Form(...)):
    if not auth.verify_credentials(username, password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    response = RedirectResponse("/admin/codes", status_code=302)
    response.set_cookie(
        auth.SESSION_COOKIE,
        auth.make_session_cookie(username),
        max_age=auth.SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=False,
    )
    return response


@web_router.post("/logout")
def logout() -> Response:
    response = RedirectResponse("/admin/login", status_code=302)
    response.delete_cookie(auth.SESSION_COOKIE)
    return response


@api_router.post("/codes", status_code=201)
def create_code(payload: CodeCreate, admin_user: str = Depends(auth.require_admin)):
    fields = _code_fields(payload)
    slug = payload.slug
    if slug is not None and not is_valid_slug(slug):
        raise HTTPException(status_code=422, detail="invalid slug charset")
    conn = get_connection()
    try:
        if slug and repository.get_code_by_slug(conn, slug):
            raise HTTPException(status_code=409, detail="slug already exists")
        if slug:
            fields["slug"] = slug
        new_slug = repository.create_code(conn, **fields)
        repository.log_audit(conn, admin_user, "create", new_slug, json.dumps(fields))
        return {"slug": new_slug}
    finally:
        conn.close()


@api_router.get("/codes")
def list_codes(admin_user: str = Depends(auth.require_admin), campaign: str | None = None, active: bool | None = None):
    conn = get_connection()
    try:
        return [dict(row) for row in repository.list_codes(conn, campaign=campaign, active=active)]
    finally:
        conn.close()


@api_router.get("/codes/{slug}")
def get_code(slug: str, admin_user: str = Depends(auth.require_admin)):
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        if code is None:
            raise HTTPException(status_code=404, detail="code not found")
        return dict(code)
    finally:
        conn.close()


@api_router.patch("/codes/{slug}")
def update_code(slug: str, payload: CodeUpdate, admin_user: str = Depends(auth.require_admin)):
    fields = _code_fields(payload)
    conn = get_connection()
    try:
        if not repository.get_code_by_slug(conn, slug):
            raise HTTPException(status_code=404, detail="code not found")
        repository.update_code(conn, slug, **fields)
        repository.log_audit(conn, admin_user, "update", slug, json.dumps(fields))
        return repository.get_code_by_slug(conn, slug)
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

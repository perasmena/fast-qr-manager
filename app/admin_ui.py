from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import URLSafeTimedSerializer

from app import auth, repository
from app.config import get_settings
from app.db import get_connection

router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def _csrf_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="fqm-csrf")


def _csrf_token(user: str) -> str:
    return _csrf_serializer().dumps(user)


def _check_csrf(user: str, token: str | None) -> None:
    if not token or token != _csrf_token(user):
        raise HTTPException(status_code=403, detail="invalid csrf token")


def _opt(value) -> str | None:
    value = (value or "").strip()
    return value or None


def _parse_code_form(form) -> dict:
    scan_cap = _opt(form.get("scan_cap"))
    return {
        "destination": _opt(form.get("destination")),
        "fallback_url": _opt(form.get("fallback_url")),
        "title": _opt(form.get("title")),
        "page": _opt(form.get("page")),
        "campaign": _opt(form.get("campaign")),
        "notes": _opt(form.get("notes")),
        "valid_from": _opt(form.get("valid_from")),
        "valid_until": _opt(form.get("valid_until")),
        "scan_cap": int(scan_cap) if scan_cap else None,
        "one_time": 1 if form.get("one_time") == "on" else 0,
        "active": 1 if form.get("active") == "on" else 0,
    }


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    try:
        auth.read_session(request)
        return RedirectResponse("/admin/codes", status_code=302)
    except HTTPException:
        return templates.TemplateResponse(request, "login.html", {"error": None})


@router.get("/codes", response_class=HTMLResponse)
def codes_list(request: Request, campaign: str | None = None, active: str | None = None, admin_user: str = Depends(auth.require_admin)):
    conn = get_connection()
    try:
        codes = repository.list_codes(
            conn,
            campaign=campaign or None,
            active=None if active not in ("0", "1") else active == "1",
        )
    finally:
        conn.close()
    return templates.TemplateResponse(
        request,
        "codes_list.html",
        {"codes": codes, "campaign": campaign, "active": active, "flash": None},
    )


@router.get("/codes/new", response_class=HTMLResponse)
def code_new(request: Request, admin_user: str = Depends(auth.require_admin)):
    return templates.TemplateResponse(
        request,
        "code_form.html",
        {"code": None, "action": "/admin/codes", "csrf": _csrf_token(admin_user), "flash": None},
    )


@router.post("/codes")
async def code_create(request: Request, admin_user: str = Depends(auth.require_admin)):
    form = await request.form()
    _check_csrf(admin_user, form.get("csrf"))
    fields = _parse_code_form(form)
    slug = _opt(form.get("slug"))
    conn = get_connection()
    try:
        if slug and repository.get_code_by_slug(conn, slug):
            raise HTTPException(status_code=409, detail="slug already exists")
        if slug:
            fields["slug"] = slug
        new_slug = repository.create_code(conn, **fields)
        repository.log_audit(conn, admin_user, "create", new_slug, None)
    finally:
        conn.close()
    return RedirectResponse(f"/admin/codes/{new_slug}", status_code=303)


@router.get("/codes/{slug}", response_class=HTMLResponse)
def code_detail(request: Request, slug: str, admin_user: str = Depends(auth.require_admin)):
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        if code is None:
            raise HTTPException(status_code=404, detail="code not found")
        stats = repository.stats_for_code(conn, code["id"])
        totals = {
            "scans": sum(p["scans"] for p in stats["series"]),
            "fallbacks": sum(p["fallbacks"] for p in stats["series"]),
        }
        max_scans = max((p["scans"] for p in stats["series"]), default=0)
    finally:
        conn.close()
    return templates.TemplateResponse(
        request,
        "code_detail.html",
        {
            "code": code,
            "stats": {**stats, "totals": totals, "max_scans": max_scans},
            "csrf": _csrf_token(admin_user),
            "base_url": get_settings().base_url,
            "flash": None,
        },
    )


@router.get("/codes/{slug}/edit", response_class=HTMLResponse)
def code_edit(request: Request, slug: str, admin_user: str = Depends(auth.require_admin)):
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        if code is None:
            raise HTTPException(status_code=404, detail="code not found")
    finally:
        conn.close()
    return templates.TemplateResponse(
        request,
        "code_form.html",
        {"code": code, "action": f"/admin/codes/{slug}", "csrf": _csrf_token(admin_user), "flash": None},
    )


@router.post("/codes/{slug}")
async def code_update(request: Request, slug: str, admin_user: str = Depends(auth.require_admin)):
    form = await request.form()
    _check_csrf(admin_user, form.get("csrf"))
    fields = _parse_code_form(form)
    conn = get_connection()
    try:
        if repository.get_code_by_slug(conn, slug) is None:
            raise HTTPException(status_code=404, detail="code not found")
        repository.update_code(conn, slug, **fields)
        repository.log_audit(conn, admin_user, "update", slug, None)
    finally:
        conn.close()
    return RedirectResponse(f"/admin/codes/{slug}", status_code=303)


@router.post("/codes/{slug}/delete")
async def code_delete(request: Request, slug: str, admin_user: str = Depends(auth.require_admin)):
    form = await request.form()
    _check_csrf(admin_user, form.get("csrf"))
    conn = get_connection()
    try:
        if not repository.delete_code(conn, slug):
            raise HTTPException(status_code=404, detail="code not found")
        repository.log_audit(conn, admin_user, "delete", slug, None)
    finally:
        conn.close()
    return RedirectResponse("/admin/codes", status_code=303)

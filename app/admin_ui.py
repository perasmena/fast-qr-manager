import json
import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app import admin, auth, csv_import, repository
from app import stats as stats_mod
from app.config import get_settings
from app.db import get_connection
from app.util import is_valid_slug

router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

FLASH_COOKIE = "fqm_flash"
FLASH_MAX_AGE = 300


def _flash_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="fqm-flash")


def _set_flash(response: Response, message: str) -> None:
    response.set_cookie(
        FLASH_COOKIE,
        _flash_serializer().dumps(message),
        max_age=FLASH_MAX_AGE,
        path="/admin",
        httponly=True,
        samesite="lax",
        secure=get_settings().base_url.startswith("https://"),
    )


def _read_flash(request: Request) -> str | None:
    raw = request.cookies.get(FLASH_COOKIE)
    if not raw:
        return None
    try:
        val = _flash_serializer().loads(raw, max_age=FLASH_MAX_AGE)
    except BadSignature:
        return None
    return val if isinstance(val, str) else None


def _clear_flash(request: Request, response: Response) -> None:
    if FLASH_COOKIE in request.cookies:
        response.delete_cookie(
            FLASH_COOKIE,
            path="/admin",
            httponly=True,
            samesite="lax",
            secure=get_settings().base_url.startswith("https://"),
        )


def _opt(value) -> str | None:
    value = (value or "").strip()
    return value or None


def _session_or_redirect(request: Request) -> dict | RedirectResponse:
    try:
        return auth.read_session_data(request)
    except HTTPException:
        return RedirectResponse("/admin/login", status_code=302)


def _parse_and_validate_code_form(form, *, is_create: bool) -> tuple[dict, str | None, str | None]:
    raw_scan_cap = _opt(form.get("scan_cap"))
    fields: dict = {
        "destination": _opt(form.get("destination")),
        "fallback_url": _opt(form.get("fallback_url")),
        "title": _opt(form.get("title")),
        "page": _opt(form.get("page")),
        "campaign": _opt(form.get("campaign")),
        "notes": _opt(form.get("notes")),
        "valid_from": _opt(form.get("valid_from")),
        "valid_until": _opt(form.get("valid_until")),
        "scan_cap": None,
        "one_time": 1 if form.get("one_time") == "on" else 0,
        "active": 1 if form.get("active") == "on" else 0,
    }
    slug = _opt(form.get("slug")) if is_create else None

    if not fields["destination"]:
        return fields, slug, "destination is required"
    try:
        admin.validate_url(fields["destination"], "destination")
        admin.validate_url(fields["fallback_url"], "fallback_url")
        admin.validate_text_lengths(fields)
        admin.validate_time_window(fields["valid_from"], fields["valid_until"])
    except HTTPException as exc:
        return fields, slug, str(exc.detail)

    if is_create and slug is not None and not is_valid_slug(slug):
        return fields, slug, "slug must be 3-64 lowercase alphanumeric characters or hyphens"

    if raw_scan_cap is not None:
        try:
            cap_val = int(raw_scan_cap)
        except ValueError:
            return fields, slug, "scan_cap must be an integer >= 1"
        if cap_val < 1:
            return fields, slug, "scan_cap must be >= 1"
        fields["scan_cap"] = cap_val

    return fields, slug, None


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    try:
        auth.read_session_data(request)
        return RedirectResponse("/admin/codes", status_code=302)
    except HTTPException:
        return templates.TemplateResponse(request, "login.html", {"error": None})


@router.get("/codes", response_class=HTMLResponse)
def codes_list(request: Request, campaign: str | None = None, active: str | None = None):
    session = _session_or_redirect(request)
    if isinstance(session, RedirectResponse):
        return session
    flash = _read_flash(request)
    conn = get_connection()
    try:
        codes = repository.list_codes(
            conn,
            campaign=campaign or None,
            active=None if active not in ("0", "1") else active == "1",
        )
    finally:
        conn.close()
    response = templates.TemplateResponse(
        request,
        "codes_list.html",
        {
            "codes": codes,
            "campaign": campaign,
            "active": active,
            "csrf": auth.make_csrf_token(session),
            "flash": flash,
        },
    )
    _clear_flash(request, response)
    return response


@router.get("/codes/new", response_class=HTMLResponse)
def code_new(request: Request):
    session = _session_or_redirect(request)
    if isinstance(session, RedirectResponse):
        return session
    return templates.TemplateResponse(
        request,
        "code_form.html",
        {
            "code": None,
            "form_values": None,
            "action": "/admin/codes",
            "csrf": auth.make_csrf_token(session),
            "error": None,
            "flash": None,
        },
    )


@router.post("/codes")
async def code_create(request: Request):
    session = auth.read_session_data(request)
    form = await request.form()
    auth.verify_csrf_token(session, form.get("csrf"))
    fields, slug, error = _parse_and_validate_code_form(form, is_create=True)
    if error:
        return templates.TemplateResponse(
            request,
            "code_form.html",
            {
                "code": None,
                "form_values": {**fields, "slug": slug or "", "scan_cap": form.get("scan_cap", "")},
                "action": "/admin/codes",
                "csrf": auth.make_csrf_token(session),
                "error": error,
                "flash": None,
            },
            status_code=422,
        )
    conn = get_connection()
    try:
        if slug:
            fields["slug"] = slug
            try:
                new_slug = repository.create_code(conn, **fields)
            except sqlite3.IntegrityError:
                return templates.TemplateResponse(
                    request,
                    "code_form.html",
                    {
                        "code": None,
                        "form_values": {**fields, "slug": slug},
                        "action": "/admin/codes",
                        "csrf": auth.make_csrf_token(session),
                        "error": "slug already exists",
                        "flash": None,
                    },
                    status_code=409,
                )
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
        repository.log_audit(conn, session["u"], "create", new_slug, json.dumps(fields))
    finally:
        conn.close()
    response = RedirectResponse(f"/admin/codes/{new_slug}", status_code=303)
    _set_flash(response, f"Code '{new_slug}' created.")
    return response


@router.get("/codes/import", response_class=HTMLResponse)
def codes_import_page(request: Request):
    session = _session_or_redirect(request)
    if isinstance(session, RedirectResponse):
        return session
    return templates.TemplateResponse(
        request,
        "codes_import.html",
        {
            "csrf": auth.make_csrf_token(session),
            "on_duplicate": "error",
            "dry_run": False,
            "csv_text": "",
            "preview": None,
            "errors": [],
            "error": None,
            "flash": None,
        },
    )


@router.post("/codes/import", response_class=HTMLResponse)
async def codes_import_submit(request: Request):
    session = auth.read_session_data(request)
    form = await request.form()
    auth.verify_csrf_token(session, form.get("csrf"))

    on_duplicate = (form.get("on_duplicate") or "error").strip()
    dry_run = form.get("dry_run") == "1"
    csv_text = form.get("csv_text") or ""
    upload = form.get("file")

    raw_bytes = b""
    if upload is not None and hasattr(upload, "read"):
        raw_bytes = await upload.read(csv_import.MAX_CSV_BYTES + 1)
    if not raw_bytes and isinstance(csv_text, str) and csv_text.strip():
        raw_bytes = csv_text.encode("utf-8")

    conn = get_connection()
    try:
        try:
            result = csv_import.import_codes_csv(
                conn,
                raw_bytes,
                admin_user=session["u"],
                on_duplicate=on_duplicate,
                dry_run=dry_run,
            )
        except HTTPException as exc:
            return templates.TemplateResponse(
                request,
                "codes_import.html",
                {
                    "csrf": auth.make_csrf_token(session),
                    "on_duplicate": on_duplicate,
                    "dry_run": dry_run,
                    "csv_text": csv_text if isinstance(csv_text, str) else "",
                    "preview": None,
                    "errors": [],
                    "error": str(exc.detail),
                    "flash": None,
                },
                status_code=exc.status_code,
            )
    finally:
        conn.close()

    if result.errors:
        return templates.TemplateResponse(
            request,
            "codes_import.html",
            {
                "csrf": auth.make_csrf_token(session),
                "on_duplicate": on_duplicate,
                "dry_run": dry_run,
                "csv_text": csv_text if isinstance(csv_text, str) else "",
                "preview": None,
                "errors": result.errors,
                "error": None,
                "flash": None,
            },
            status_code=422,
        )

    if dry_run:
        return templates.TemplateResponse(
            request,
            "codes_import.html",
            {
                "csrf": auth.make_csrf_token(session),
                "on_duplicate": on_duplicate,
                "dry_run": True,
                "csv_text": csv_text if isinstance(csv_text, str) else "",
                "preview": result.to_dict(),
                "errors": [],
                "error": None,
                "flash": None,
            },
            status_code=200,
        )

    response = RedirectResponse("/admin/codes", status_code=303)
    _set_flash(
        response,
        f"Imported CSV: {result.created} created, {result.updated} updated, {result.skipped} skipped.",
    )
    return response


@router.get("/codes/{slug}", response_class=HTMLResponse)
def code_detail(request: Request, slug: str):
    session = _session_or_redirect(request)
    if isinstance(session, RedirectResponse):
        return session
    flash = _read_flash(request)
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
    response = templates.TemplateResponse(
        request,
        "code_detail.html",
        {
            "code": code,
            "stats": {**stats, "totals": totals, "max_scans": max_scans},
            "csrf": auth.make_csrf_token(session),
            "base_url": get_settings().base_url,
            "flash": flash,
        },
    )
    _clear_flash(request, response)
    return response


@router.get("/codes/{slug}/stats", response_class=HTMLResponse)
def code_stats_page(
    request: Request,
    slug: str,
    from_day: str | None = Query(default=None, alias="from"),
    to_day: str | None = Query(default=None, alias="to"),
    exclude_bots: str | None = None,
    submitted: str | None = None,
):
    session = _session_or_redirect(request)
    if isinstance(session, RedirectResponse):
        return session
    from_val = _opt(from_day)
    to_val = _opt(to_day)
    # Default exclude_bots=True when opening page directly; respect unchecked box when form submitted
    filter_bots = True if not submitted else (exclude_bots == "1")
    error = None
    try:
        stats_mod._validate_day(from_val, "from")
        stats_mod._validate_day(to_val, "to")
    except HTTPException as exc:
        error = str(exc.detail)
        from_val = None
        to_val = None
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        if code is None:
            raise HTTPException(status_code=404, detail="code not found")
        stats = repository.stats_for_code(
            conn, code["id"], from_day=from_val, to_day=to_val, exclude_bots=filter_bots
        )
        totals = {
            "scans": sum(p["scans"] for p in stats["series"]),
            "fallbacks": sum(p["fallbacks"] for p in stats["series"]),
        }
        max_scans = max((p["scans"] for p in stats["series"]), default=0)
    finally:
        conn.close()
    return templates.TemplateResponse(
        request,
        "code_stats.html",
        {
            "code": code,
            "stats": {**stats, "totals": totals, "max_scans": max_scans},
            "from_day": from_day or "",
            "to_day": to_day or "",
            "exclude_bots": filter_bots,
            "error": error,
            "csrf": auth.make_csrf_token(session),
            "flash": None,
        },
        status_code=422 if error else 200,
    )


@router.get("/codes/{slug}/edit", response_class=HTMLResponse)
def code_edit(request: Request, slug: str):
    session = _session_or_redirect(request)
    if isinstance(session, RedirectResponse):
        return session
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
        {
            "code": code,
            "form_values": None,
            "action": f"/admin/codes/{slug}",
            "csrf": auth.make_csrf_token(session),
            "error": None,
            "flash": None,
        },
    )


@router.post("/codes/{slug}")
async def code_update(request: Request, slug: str):
    session = auth.read_session_data(request)
    form = await request.form()
    auth.verify_csrf_token(session, form.get("csrf"))
    fields, _, error = _parse_and_validate_code_form(form, is_create=False)
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        if code is None:
            raise HTTPException(status_code=404, detail="code not found")
        if error:
            return templates.TemplateResponse(
                request,
                "code_form.html",
                {
                    "code": code,
                    "form_values": {**fields, "scan_cap": form.get("scan_cap", "")},
                    "action": f"/admin/codes/{slug}",
                    "csrf": auth.make_csrf_token(session),
                    "error": error,
                    "flash": None,
                },
                status_code=422,
            )
        existing_dict = dict(code)
        previous = {k: existing_dict[k] for k in fields if k in existing_dict}
        repository.update_code(conn, slug, **fields)
        repository.log_audit(
            conn, session["u"], "update", slug, json.dumps({**fields, "previous": previous})
        )
    finally:
        conn.close()
    response = RedirectResponse(f"/admin/codes/{slug}", status_code=303)
    _set_flash(response, f"Code '{slug}' updated.")
    return response


@router.post("/codes/{slug}/delete")
async def code_delete(request: Request, slug: str):
    session = auth.read_session_data(request)
    form = await request.form()
    auth.verify_csrf_token(session, form.get("csrf"))
    conn = get_connection()
    try:
        existing = repository.get_code_by_slug(conn, slug)
        if existing is None or not repository.delete_code(conn, slug):
            raise HTTPException(status_code=404, detail="code not found")
        repository.log_audit(
            conn,
            session["u"],
            "delete",
            slug,
            json.dumps({"destination": existing["destination"], "campaign": existing["campaign"]}),
        )
    finally:
        conn.close()
    response = RedirectResponse("/admin/codes", status_code=303)
    _set_flash(response, f"Code '{slug}' deleted.")
    return response

import time
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import geoip, repository
from app.config import get_settings
from app.db import get_connection
from app.util import device_class_from_ua, hash_ip, hash_token, new_token

router = APIRouter()

RATE_LIMIT_REQUESTS = 30
RATE_LIMIT_WINDOW_SECONDS = 1.0

FALLBACK_HTML = (
    "<h1>This link has expired or has already been used.</h1>"
    "<p><a href='/privacy'>Privacy policy</a></p>"
)

NOT_FOUND_HTML = (
    "<h1>Not found</h1><p>This QR code is unknown.</p>"
    "<p><a href='/privacy'>Privacy policy</a></p>"
)

_buckets: dict[str, tuple[float, int]] = {}


def _rate_limited(ip: str) -> bool:
    now = time.monotonic()
    window_start, count = _buckets.get(ip, (now, 0))
    if now - window_start >= RATE_LIMIT_WINDOW_SECONDS:
        window_start, count = now, 0
    count += 1
    _buckets[ip] = (window_start, count)
    return count > RATE_LIMIT_REQUESTS


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value).astimezone(UTC)


def _fallback_response(code) -> RedirectResponse | HTMLResponse:
    if code["fallback_url"]:
        return RedirectResponse(code["fallback_url"], status_code=302)
    return HTMLResponse(FALLBACK_HTML, status_code=410)


def _log_scan(conn, code_id: int, outcome: str, request: Request, settings, token_hash: str | None) -> None:
    ip = _client_ip(request)
    salt = repository.get_ip_hash_salt(conn, settings.ip_hash_salt)
    repository.insert_scan(
        conn,
        code_id,
        outcome=outcome,
        country=geoip.country_from_ip(ip, settings.geoip_db_path),
        device_class=device_class_from_ua(request.headers.get("user-agent", "")),
        ip_hash=hash_ip(salt, ip) if ip else None,
        visitor_token=token_hash,
    )


@router.get("/q/{slug}")
def redirect_slug(slug: str, request: Request):
    settings = get_settings()
    ip = _client_ip(request)
    if _rate_limited(ip):
        return HTMLResponse("Too many requests", status_code=429)

    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        if code is None:
            return HTMLResponse(NOT_FOUND_HTML, status_code=404)

        cookie_name = f"qrt_{slug}"
        cookie_token = request.cookies.get(cookie_name)
        token_hash = hash_token(cookie_token) if cookie_token else None

        now = datetime.now(UTC)
        if not code["active"]:
            _log_scan(conn, code["id"], "inactive", request, settings, token_hash)
            return _fallback_response(code)

        valid_from = _parse_dt(code["valid_from"])
        valid_until = _parse_dt(code["valid_until"])
        if (valid_from and now < valid_from) or (valid_until and now > valid_until):
            _log_scan(conn, code["id"], "fallback", request, settings, token_hash)
            return _fallback_response(code)

        if code["scan_cap"] and repository.count_destination_scans(conn, code["id"]) >= code["scan_cap"]:
            _log_scan(conn, code["id"], "fallback", request, settings, token_hash)
            return _fallback_response(code)

        if code["one_time"] and token_hash and repository.has_visitor_token(conn, code["id"], token_hash):
            _log_scan(conn, code["id"], "fallback", request, settings, token_hash)
            return _fallback_response(code)

        fresh_token = None
        if code["one_time"] and not cookie_token:
            fresh_token = new_token()
            token_hash = hash_token(fresh_token)

        _log_scan(conn, code["id"], "destination", request, settings, token_hash)
        response = RedirectResponse(code["destination"], status_code=302)
        if fresh_token:
            response.set_cookie(
                cookie_name,
                fresh_token,
                max_age=90 * 24 * 3600,
                httponly=True,
                samesite="lax",
                secure=settings.base_url.startswith("https://"),
            )
        return response
    finally:
        conn.close()

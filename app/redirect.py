import ipaddress
import logging
import threading
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import auth, geoip, repository
from app.config import get_settings
from app.db import get_connection
from app.util import device_class_from_ua, hash_ip, hash_token, new_token

logger = logging.getLogger(__name__)

router = APIRouter()

RATE_LIMIT_REQUESTS = 30
RATE_LIMIT_WINDOW_SECONDS = 1.0
RATE_LIMIT_MAX_BUCKETS = 10_000
MAX_COOKIE_TOKEN_LEN = 256

NO_CACHE_HEADERS = {"Cache-Control": "no-store"}

FALLBACK_HTML = (
    "<h1>This link has expired or has already been used.</h1>"
    "<p><a href='/privacy'>Privacy policy</a></p>"
)

NOT_FOUND_HTML = (
    "<h1>Not found</h1><p>This QR code is unknown.</p>"
    "<p><a href='/privacy'>Privacy policy</a></p>"
)

_buckets_lock = threading.Lock()
_buckets: dict[str, tuple[float, int]] = {}


def _rate_limited(ip: str) -> bool:
    key = auth.rate_limit_key(ip)
    now = time.monotonic()
    with _buckets_lock:
        if len(_buckets) >= RATE_LIMIT_MAX_BUCKETS:
            stale = [
                k
                for k, (start, _) in _buckets.items()
                if now - start >= RATE_LIMIT_WINDOW_SECONDS
            ]
            for k in stale:
                del _buckets[k]
            if len(_buckets) >= RATE_LIMIT_MAX_BUCKETS and key not in _buckets:
                del _buckets[next(iter(_buckets))]
        window_start, count = _buckets.get(key, (now, 0))
        if now - window_start >= RATE_LIMIT_WINDOW_SECONDS:
            window_start, count = now, 0
        count += 1
        _buckets[key] = (window_start, count)
        return count > RATE_LIMIT_REQUESTS


DEFAULT_TRUSTED_PROXY_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
)


def _is_trusted_proxy(ip_str: str, trusted_proxies: tuple[str, ...]) -> bool:
    if not ip_str:
        return False
    if trusted_proxies:
        if ip_str in trusted_proxies:
            return True
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        for entry in trusted_proxies:
            try:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            except ValueError:
                continue
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in network for network in DEFAULT_TRUSTED_PROXY_NETWORKS)


def _parse_valid_ip(raw: str) -> str | None:
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


def _client_ip(request: Request, trusted_proxies: tuple[str, ...] = ()) -> str:
    peer = request.client.host if request.client else ""
    if not peer:
        return ""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded and _is_trusted_proxy(peer, trusted_proxies):
        valid_hops = []
        for raw_hop in forwarded.split(","):
            parsed = _parse_valid_ip(raw_hop.strip())
            if parsed is not None:
                valid_hops.append(parsed)
        for hop in reversed(valid_hops):
            if not _is_trusted_proxy(hop, trusted_proxies):
                return hop
        if valid_hops:
            return valid_hops[0]
    return peer


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        logger.warning("ignoring invalid ISO datetime in code rule: %r", value)
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _fallback_response(code) -> RedirectResponse | HTMLResponse:
    if code["fallback_url"]:
        return RedirectResponse(code["fallback_url"], status_code=302, headers=NO_CACHE_HEADERS)
    return HTMLResponse(FALLBACK_HTML, status_code=410, headers=NO_CACHE_HEADERS)


def _log_scan(
    conn,
    code_id: int,
    outcome: str,
    device_class: str,
    settings,
    ip: str,
    token_hash: str | None,
    *,
    count_towards_cap: bool = True,
) -> None:
    db_salt = repository.get_ip_hash_salt(conn, "")
    repository.insert_scan(
        conn,
        code_id,
        outcome=outcome,
        country=geoip.country_from_ip(ip, settings.geoip_db_path),
        device_class=device_class,
        ip_hash=hash_ip(db_salt, ip, pepper=settings.ip_hash_salt) if ip else None,
        visitor_token=token_hash,
        count_towards_cap=count_towards_cap,
    )


@router.get("/q/{slug}")
def redirect_slug(slug: str, request: Request):
    settings = get_settings()
    ip = _client_ip(request, settings.trusted_proxies)
    if _rate_limited(ip):
        return HTMLResponse("Too many requests", status_code=429, headers=NO_CACHE_HEADERS)

    device_class = device_class_from_ua(request.headers.get("user-agent", ""))
    is_bot = device_class == "bot"

    conn = get_connection()
    try:
        if repository.get_code_by_slug(conn, slug) is None:
            return HTMLResponse(NOT_FOUND_HTML, status_code=404, headers=NO_CACHE_HEADERS)

        conn.execute("BEGIN IMMEDIATE")
        code = repository.get_code_by_slug(conn, slug)
        if code is None:
            conn.rollback()
            return HTMLResponse(NOT_FOUND_HTML, status_code=404, headers=NO_CACHE_HEADERS)

        cookie_name = f"qrt_{slug}"
        cookie_token = request.cookies.get(cookie_name)
        if cookie_token and len(cookie_token) > MAX_COOKIE_TOKEN_LEN:
            cookie_token = None
        token_hash = hash_token(cookie_token) if cookie_token else None

        now = datetime.now(UTC)
        if not code["active"]:
            _log_scan(conn, code["id"], "inactive", device_class, settings, ip, token_hash)
            return _fallback_response(code)

        valid_from = _parse_dt(code["valid_from"])
        valid_until = _parse_dt(code["valid_until"])
        if (valid_from and now < valid_from) or (valid_until and now > valid_until):
            _log_scan(conn, code["id"], "fallback", device_class, settings, ip, token_hash)
            return _fallback_response(code)

        if (
            code["scan_cap"]
            and repository.count_destination_scans(conn, code["id"]) >= code["scan_cap"]
        ):
            _log_scan(conn, code["id"], "fallback", device_class, settings, ip, token_hash)
            return _fallback_response(code)

        if (
            code["one_time"]
            and token_hash
            and repository.has_visitor_token(conn, code["id"], token_hash)
        ):
            _log_scan(conn, code["id"], "fallback", device_class, settings, ip, token_hash)
            return _fallback_response(code)

        fresh_token = None
        if code["one_time"] and not cookie_token:
            fresh_token = new_token()
            token_hash = hash_token(fresh_token)

        _log_scan(
            conn,
            code["id"],
            "destination",
            device_class,
            settings,
            ip,
            token_hash,
            count_towards_cap=not is_bot,
        )
        response = RedirectResponse(code["destination"], status_code=302, headers=NO_CACHE_HEADERS)
        if fresh_token:
            response.set_cookie(
                cookie_name,
                fresh_token,
                max_age=90 * 24 * 3600,
                path=f"/q/{slug}",
                httponly=True,
                samesite="lax",
                secure=settings.base_url.startswith("https://"),
            )
        return response
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()

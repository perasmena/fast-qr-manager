import ipaddress
import secrets
import threading
import time

from fastapi import HTTPException, Request, status
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app import repository
from app.config import get_settings
from app.db import get_connection

SESSION_COOKIE = "fqm_session"
HOST_SESSION_COOKIE = "__Host-fqm_session"
SESSION_MAX_AGE = 8 * 3600

MAX_USERNAME_CHARS = 128
MAX_PASSWORD_BYTES = 1024

LOGIN_RATE_LIMIT_REQUESTS = 10
LOGIN_RATE_LIMIT_WINDOW_SECONDS = 60.0
LOGIN_RATE_LIMIT_MAX_BUCKETS = 10_000

ACCOUNT_LOGIN_RATE_LIMIT_REQUESTS = 20
ACCOUNT_LOGIN_RATE_LIMIT_WINDOW_SECONDS = 300.0

_pwd_context = None
_login_buckets_lock = threading.Lock()
_login_buckets: dict[str, tuple[float, int]] = {}
_account_login_buckets: dict[str, tuple[float, int]] = {}


def session_cookie_name() -> str:
    return HOST_SESSION_COOKIE if get_settings().base_url.startswith("https://") else SESSION_COOKIE


def rate_limit_key(ip: str) -> str:
    if not ip:
        return ""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        return str(ipaddress.IPv6Network(f"{addr}/64", strict=False))
    return str(addr)


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="fqm-session")


def get_password_context():
    global _pwd_context
    if _pwd_context is None:
        from passlib.context import CryptContext

        _pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")
    return _pwd_context


def _consume_bucket(
    buckets: dict[str, tuple[float, int]],
    key: str,
    limit: int,
    window_seconds: float,
    max_buckets: int,
    now: float,
) -> bool:
    if len(buckets) >= max_buckets:
        stale = [k for k, (start, _) in buckets.items() if now - start >= window_seconds]
        for k in stale:
            del buckets[k]
        if len(buckets) >= max_buckets and key not in buckets:
            del buckets[next(iter(buckets))]
    window_start, count = buckets.get(key, (now, 0))
    if now - window_start >= window_seconds:
        window_start, count = now, 0
    count += 1
    buckets[key] = (window_start, count)
    return count > limit


def is_login_rate_limited(ip: str, username: str | None = None) -> bool:
    now = time.monotonic()
    ip_key = rate_limit_key(ip)
    with _login_buckets_lock:
        ip_limited = _consume_bucket(
            _login_buckets,
            ip_key,
            LOGIN_RATE_LIMIT_REQUESTS,
            LOGIN_RATE_LIMIT_WINDOW_SECONDS,
            LOGIN_RATE_LIMIT_MAX_BUCKETS,
            now,
        )
        acct_limited = False
        if username is not None:
            acct_key = username[:MAX_USERNAME_CHARS].lower()
            acct_limited = _consume_bucket(
                _account_login_buckets,
                acct_key,
                ACCOUNT_LOGIN_RATE_LIMIT_REQUESTS,
                ACCOUNT_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
                LOGIN_RATE_LIMIT_MAX_BUCKETS,
                now,
            )
        return ip_limited or acct_limited


def clear_login_rate_limit(ip: str, username: str | None = None) -> None:
    ip_key = rate_limit_key(ip)
    with _login_buckets_lock:
        _login_buckets.pop(ip_key, None)
        if username is not None:
            _account_login_buckets.pop(username[:MAX_USERNAME_CHARS].lower(), None)


def verify_credentials(username: str, password: str) -> bool:
    settings = get_settings()
    if not settings.admin_password_hash:
        return False
    if len(username) > MAX_USERNAME_CHARS or len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return False
    user_ok = secrets.compare_digest(username, settings.admin_user)
    try:
        pwd_ok = get_password_context().verify(password, settings.admin_password_hash)
    except ValueError:
        pwd_ok = False
    return user_ok and pwd_ok


def make_session_cookie(username: str) -> str:
    sid = secrets.token_urlsafe(24)
    conn = get_connection()
    try:
        repository.create_session(conn, sid, username, SESSION_MAX_AGE)
    finally:
        conn.close()
    return _serializer().dumps({"u": username, "sid": sid})


def revoke_session(session: dict) -> None:
    sid = session.get("sid")
    if not sid:
        return
    conn = get_connection()
    try:
        repository.revoke_session(conn, str(sid))
    finally:
        conn.close()


def read_session_data(request: Request) -> dict:
    raw = request.cookies.get(session_cookie_name())
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required"
        )
    try:
        data = _serializer().loads(raw, max_age=SESSION_MAX_AGE)
    except BadSignature:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid session")
    if not isinstance(data, dict) or not data.get("u") or not data.get("sid"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid session")
    conn = get_connection()
    try:
        active = repository.is_session_active(conn, str(data["sid"]), str(data["u"]))
    finally:
        conn.close()
    if not active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid session")
    return data


def read_session(request: Request) -> str:
    return read_session_data(request)["u"]


def require_admin(request: Request) -> str:
    return read_session(request)


def require_monitoring_or_admin(request: Request) -> str:
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        expected = get_settings().monitoring_token
        if expected and token and secrets.compare_digest(token, expected):
            return "monitoring"
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid monitoring token"
        )
    return require_admin(request)


def _csrf_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="fqm-csrf")


def make_csrf_token(session: dict) -> str:
    return _csrf_serializer().dumps({"u": session["u"], "sid": session.get("sid", "")})


def verify_csrf_token(session: dict, token: str | None) -> None:
    if not token:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid csrf token")
    try:
        decoded = _csrf_serializer().loads(token, max_age=SESSION_MAX_AGE)
    except BadSignature:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid csrf token")
    if not isinstance(decoded, dict):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid csrf token")
    user_ok = secrets.compare_digest(str(decoded.get("u", "")), str(session["u"]))
    sid_ok = secrets.compare_digest(str(decoded.get("sid", "")), str(session.get("sid", "")))
    if not (user_ok and sid_ok):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid csrf token")

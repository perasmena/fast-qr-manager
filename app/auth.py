import secrets
import threading
import time

from fastapi import HTTPException, Request, status
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config import get_settings

SESSION_COOKIE = "fqm_session"
SESSION_MAX_AGE = 8 * 3600

LOGIN_RATE_LIMIT_REQUESTS = 10
LOGIN_RATE_LIMIT_WINDOW_SECONDS = 60.0
LOGIN_RATE_LIMIT_MAX_BUCKETS = 10_000

_pwd_context = None
_login_buckets_lock = threading.Lock()
_login_buckets: dict[str, tuple[float, int]] = {}


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="fqm-session")


def get_password_context():
    global _pwd_context
    if _pwd_context is None:
        from passlib.context import CryptContext

        _pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")
    return _pwd_context


def is_login_rate_limited(ip: str) -> bool:
    now = time.monotonic()
    with _login_buckets_lock:
        if len(_login_buckets) >= LOGIN_RATE_LIMIT_MAX_BUCKETS:
            stale = [
                key
                for key, (start, _) in _login_buckets.items()
                if now - start >= LOGIN_RATE_LIMIT_WINDOW_SECONDS
            ]
            for key in stale:
                del _login_buckets[key]
            if len(_login_buckets) >= LOGIN_RATE_LIMIT_MAX_BUCKETS and ip not in _login_buckets:
                del _login_buckets[next(iter(_login_buckets))]
        window_start, count = _login_buckets.get(ip, (now, 0))
        if now - window_start >= LOGIN_RATE_LIMIT_WINDOW_SECONDS:
            window_start, count = now, 0
        count += 1
        _login_buckets[ip] = (window_start, count)
        return count > LOGIN_RATE_LIMIT_REQUESTS


def clear_login_rate_limit(ip: str) -> None:
    with _login_buckets_lock:
        _login_buckets.pop(ip, None)


def verify_credentials(username: str, password: str) -> bool:
    settings = get_settings()
    if not settings.admin_password_hash:
        return False
    user_ok = secrets.compare_digest(username, settings.admin_user)
    try:
        pwd_ok = get_password_context().verify(password, settings.admin_password_hash)
    except ValueError:
        pwd_ok = False
    return user_ok and pwd_ok


def make_session_cookie(username: str) -> str:
    return _serializer().dumps({"u": username, "sid": secrets.token_urlsafe(16)})


def read_session_data(request: Request) -> dict:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required"
        )
    try:
        data = _serializer().loads(raw, max_age=SESSION_MAX_AGE)
    except BadSignature:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid session")
    return data


def read_session(request: Request) -> str:
    return read_session_data(request)["u"]


def require_admin(request: Request) -> str:
    return read_session(request)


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

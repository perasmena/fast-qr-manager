from fastapi import HTTPException, Request, status
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config import get_settings

SESSION_COOKIE = "fqm_session"
SESSION_MAX_AGE = 8 * 3600

_pwd_context = None


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="fqm-session")


def get_password_context():
    global _pwd_context
    if _pwd_context is None:
        from passlib.context import CryptContext

        _pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")
    return _pwd_context


def verify_credentials(username: str, password: str) -> bool:
    settings = get_settings()
    if not settings.admin_password_hash:
        return False
    if username != settings.admin_user:
        return False
    try:
        return get_password_context().verify(password, settings.admin_password_hash)
    except ValueError:
        return False


def make_session_cookie(username: str) -> str:
    return _serializer().dumps({"u": username})


def read_session(request: Request) -> str:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    try:
        data = _serializer().loads(raw, max_age=SESSION_MAX_AGE)
    except BadSignature:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid session")
    return data["u"]


def require_admin(request: Request) -> str:
    return read_session(request)

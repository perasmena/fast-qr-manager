import hashlib
import re
import secrets

SLUG_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"


def new_slug(length: int = 8) -> str:
    return "".join(secrets.choice(SLUG_ALPHABET) for _ in range(length))


def hash_ip(salt: str, ip: str) -> str:
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def device_class_from_ua(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if not ua:
        return "other"
    if "bot" in ua or "crawl" in ua or "spider" in ua:
        return "bot"
    if "ipad" in ua or "tablet" in ua:
        return "tablet"
    if "mobile" in ua or "iphone" in ua or "android" in ua:
        return "mobile"
    return "desktop"


def is_valid_slug(slug: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9-]{3,64}", slug or ""))

import hashlib
import hmac
import re
import secrets

SLUG_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"


def new_slug(length: int = 8) -> str:
    return "".join(secrets.choice(SLUG_ALPHABET) for _ in range(length))


def hash_ip(salt: str, ip: str, *, pepper: str = "") -> str:
    key = f"{pepper}:{salt}".encode() if pepper else salt.encode()
    return hmac.new(key, ip.encode(), hashlib.sha256).hexdigest()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


BOT_TOKENS = (
    "bot",
    "crawl",
    "spider",
    "slurp",
    "facebookexternalhit",
    "whatsapp",
    "curl/",
    "python-requests",
    "python-httpx",
    "wget",
    "headless",
)


def device_class_from_ua(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if not ua:
        return "other"
    if any(token in ua for token in BOT_TOKENS):
        return "bot"
    if "ipad" in ua or "tablet" in ua or ("android" in ua and "mobile" not in ua):
        return "tablet"
    if "mobile" in ua or "iphone" in ua or "android" in ua:
        return "mobile"
    return "desktop"


def is_valid_slug(slug: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9-]{3,64}", slug or ""))

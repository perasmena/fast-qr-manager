import logging
import os
from dataclasses import dataclass

logger = logging.getLogger(__name__)

DEFAULT_SECRET_KEY = "dev-insecure-secret-change-me"
DEFAULT_IP_HASH_SALT = "dev-insecure-salt-change-me"


@dataclass(frozen=True)
class Settings:
    database_path: str
    base_url: str
    secret_key: str
    admin_user: str
    admin_password_hash: str
    geoip_db_path: str
    ip_hash_salt: str
    trusted_proxies: tuple[str, ...] = ()
    privacy_contact_email: str = ""
    controller_name: str = ""
    expected_countries: tuple[str, ...] = ()
    monitoring_token: str = ""
    enable_docs: bool = False


def get_settings() -> Settings:
    raw_proxies = os.environ.get("TRUSTED_PROXIES", "")
    trusted_proxies = tuple(p.strip() for p in raw_proxies.split(",") if p.strip())
    raw_countries = os.environ.get("EXPECTED_COUNTRIES", "")
    expected_countries = tuple(
        c.strip().upper() for c in raw_countries.split(",") if c.strip()
    )
    enable_docs = os.environ.get("ENABLE_DOCS", "").strip().lower() in ("1", "true", "yes")
    return Settings(
        database_path=os.environ.get("DATABASE_PATH", "data/fast-qr-manager.db"),
        base_url=os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/"),
        secret_key=os.environ.get("SECRET_KEY", DEFAULT_SECRET_KEY),
        admin_user=os.environ.get("ADMIN_USER", "admin"),
        admin_password_hash=os.environ.get("ADMIN_PASSWORD_HASH", ""),
        geoip_db_path=os.environ.get("GEOIP_DB_PATH", "data/geoip.mmdb"),
        ip_hash_salt=os.environ.get("IP_HASH_SALT", DEFAULT_IP_HASH_SALT),
        trusted_proxies=trusted_proxies,
        privacy_contact_email=os.environ.get("PRIVACY_CONTACT_EMAIL", "").strip(),
        controller_name=os.environ.get("CONTROLLER_NAME", "").strip(),
        expected_countries=expected_countries,
        monitoring_token=os.environ.get("MONITORING_TOKEN", "").strip(),
        enable_docs=enable_docs,
    )


def _is_insecure_secret(value: str, default: str) -> bool:
    stripped = (value or "").strip()
    if not stripped or stripped == default:
        return True
    return stripped.startswith("[") and stripped.endswith("]")


def warn_insecure_defaults(settings: Settings) -> None:
    if not settings.base_url.startswith("https://"):
        return
    insecure = []
    if _is_insecure_secret(settings.secret_key, DEFAULT_SECRET_KEY):
        insecure.append("SECRET_KEY")
    if _is_insecure_secret(settings.ip_hash_salt, DEFAULT_IP_HASH_SALT):
        insecure.append("IP_HASH_SALT")
    if insecure:
        raise RuntimeError(
            f"Refusing to start with BASE_URL=https:// and insecure/default secrets: "
            f"{', '.join(insecure)}. Set strong random values in production."
        )
    if len(settings.secret_key) < 32:
        logger.warning("SECRET_KEY is shorter than 32 characters; use at least 32 random bytes.")
    if len(settings.ip_hash_salt) < 32:
        logger.warning("IP_HASH_SALT is shorter than 32 characters; use at least 32 random bytes.")

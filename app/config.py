import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_path: str
    base_url: str
    secret_key: str
    admin_user: str
    admin_password_hash: str
    geoip_db_path: str
    ip_hash_salt: str


def get_settings() -> Settings:
    return Settings(
        database_path=os.environ.get("DATABASE_PATH", "data/fast-qr-manager.db"),
        base_url=os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/"),
        secret_key=os.environ.get("SECRET_KEY", "dev-insecure-secret-change-me"),
        admin_user=os.environ.get("ADMIN_USER", "admin"),
        admin_password_hash=os.environ.get("ADMIN_PASSWORD_HASH", ""),
        geoip_db_path=os.environ.get("GEOIP_DB_PATH", "data/geoip.mmdb"),
        ip_hash_salt=os.environ.get("IP_HASH_SALT", "dev-insecure-salt-change-me"),
    )

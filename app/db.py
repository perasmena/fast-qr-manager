import sqlite3
import threading
from pathlib import Path

from app.config import get_settings

SQLITE_TIMEOUT_SECONDS = 10.0
SQLITE_BUSY_TIMEOUT_MS = 5000

_wal_lock = threading.Lock()
_wal_initialized: set[str] = set()


def get_connection() -> sqlite3.Connection:
    settings = get_settings()
    db_path = settings.database_path
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=SQLITE_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
    if db_path not in _wal_initialized:
        with _wal_lock:
            if db_path not in _wal_initialized:
                conn.execute("PRAGMA journal_mode=WAL")
                _wal_initialized.add(db_path)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

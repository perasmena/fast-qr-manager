import sqlite3
from pathlib import Path

SCHEMA_PATH = Path(__file__).parent / "schema.sql"

MIGRATIONS = {
    "001_initial": None,
    "002_audit_log": (
        "CREATE TABLE IF NOT EXISTS audit_log ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "ts TEXT NOT NULL DEFAULT (datetime('now')), "
        "admin_user TEXT NOT NULL, "
        "action TEXT NOT NULL, "
        "code_slug TEXT, "
        "detail TEXT)"
    ),
    "003_sessions_and_indexes": (
        "CREATE TABLE IF NOT EXISTS sessions ("
        "sid TEXT PRIMARY KEY, "
        "admin_user TEXT NOT NULL, "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')), "
        "expires_at TEXT NOT NULL); "
        "CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at); "
        "CREATE INDEX IF NOT EXISTS idx_scans_code_visitor ON scans(code_id, visitor_token);"
    ),
}


def apply_migrations(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT UNIQUE NOT NULL, "
        "applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    for name, ddl in MIGRATIONS.items():
        row = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE name = ?", (name,)
        ).fetchone()
        if row is None:
            if ddl is None:
                conn.executescript(SCHEMA_PATH.read_text())
            else:
                conn.executescript(ddl)
            conn.execute(
                "INSERT INTO schema_migrations (name) VALUES (?)", (name,)
            )
            conn.commit()

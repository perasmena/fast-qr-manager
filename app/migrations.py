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
}


def apply_migrations(conn: sqlite3.Connection) -> None:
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

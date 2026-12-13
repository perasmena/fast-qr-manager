import sqlite3
from pathlib import Path

SCHEMA_PATH = Path(__file__).parent / "schema.sql"
INITIAL_MIGRATION = "001_initial"


def apply_migrations(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT UNIQUE NOT NULL, "
        "applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    row = conn.execute(
        "SELECT 1 FROM schema_migrations WHERE name = ?", (INITIAL_MIGRATION,)
    ).fetchone()
    if row is None:
        conn.executescript(SCHEMA_PATH.read_text())
        conn.execute(
            "INSERT INTO schema_migrations (name) VALUES (?)", (INITIAL_MIGRATION,)
        )
        conn.commit()

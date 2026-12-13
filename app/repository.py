import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

from app.util import new_slug

CODE_FIELDS = (
    "destination",
    "fallback_url",
    "title",
    "page",
    "campaign",
    "notes",
    "active",
    "valid_from",
    "valid_until",
    "scan_cap",
    "one_time",
)


def _validate_code_fields(fields: dict) -> None:
    unknown = set(fields) - set(CODE_FIELDS)
    if unknown:
        raise ValueError(f"Unknown code fields: {', '.join(sorted(unknown))}")


def create_code(conn: sqlite3.Connection, **fields) -> str:
    slug = fields.pop("slug", None) or new_slug()
    _validate_code_fields(fields)
    columns = ", ".join(["slug", *fields.keys()])
    placeholders = ", ".join(["?"] * (len(fields) + 1))
    conn.execute(
        f"INSERT INTO codes ({columns}) VALUES ({placeholders})",
        (slug, *fields.values()),
    )
    conn.commit()
    return slug


def get_code_by_slug(conn: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM codes WHERE slug = ?", (slug,)).fetchone()


def list_codes(
    conn: sqlite3.Connection,
    campaign: str | None = None,
    active: bool | None = None,
) -> list[sqlite3.Row]:
    query = "SELECT * FROM codes"
    clauses, params = [], []
    if campaign is not None:
        clauses.append("campaign = ?")
        params.append(campaign)
    if active is not None:
        clauses.append("active = ?")
        params.append(1 if active else 0)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY created_at DESC"
    return conn.execute(query, params).fetchall()


def update_code(conn: sqlite3.Connection, slug: str, **fields) -> bool:
    if not fields:
        return False
    _validate_code_fields(fields)
    assignments = ", ".join(f"{field} = ?" for field in fields)
    params = [*fields.values(), slug]
    cursor = conn.execute(
        f"UPDATE codes SET {assignments}, updated_at = datetime('now') WHERE slug = ?",
        params,
    )
    conn.commit()
    return cursor.rowcount > 0


def delete_code(conn: sqlite3.Connection, slug: str) -> bool:
    cursor = conn.execute("DELETE FROM codes WHERE slug = ?", (slug,))
    conn.commit()
    return cursor.rowcount > 0


def insert_scan(
    conn: sqlite3.Connection,
    code_id: int,
    outcome: str,
    country: str | None = None,
    device_class: str | None = None,
    ip_hash: str | None = None,
    visitor_token: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO scans (code_id, country, device_class, outcome, ip_hash, visitor_token)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (code_id, country, device_class, outcome, ip_hash, visitor_token),
    )
    if outcome == "destination":
        conn.execute(
            "UPDATE codes SET destination_scans = destination_scans + 1 WHERE id = ?",
            (code_id,),
        )
    conn.commit()


def count_destination_scans(conn: sqlite3.Connection, code_id: int) -> int:
    row = conn.execute(
        "SELECT destination_scans FROM codes WHERE id = ?",
        (code_id,),
    ).fetchone()
    return row["destination_scans"] if row else 0


def has_visitor_token(conn: sqlite3.Connection, code_id: int, token_hash: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM scans WHERE code_id = ? AND visitor_token = ?"
        " AND outcome = 'destination' LIMIT 1",
        (code_id, token_hash),
    ).fetchone()
    return row is not None


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


def get_ip_hash_salt(conn: sqlite3.Connection, fallback: str) -> str:
    return get_setting(conn, "ip_hash_salt") or fallback


def rotate_ip_hash_salt(conn: sqlite3.Connection) -> str:
    salt = secrets.token_hex(32)
    set_setting(conn, "ip_hash_salt", salt)
    return salt


def log_audit(conn: sqlite3.Connection, admin_user: str, action: str, code_slug: str | None, detail: str | None) -> None:
    conn.execute(
        "INSERT INTO audit_log (admin_user, action, code_slug, detail) VALUES (?, ?, ?, ?)",
        (admin_user, action, code_slug, detail),
    )
    conn.commit()


def list_audit(conn: sqlite3.Connection, limit: int = 100) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()


def code_stats_summary(conn: sqlite3.Connection, code_id: int) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS total_scans,"
        " SUM(CASE WHEN outcome != 'destination' THEN 1 ELSE 0 END) AS fallbacks"
        " FROM scans WHERE code_id = ?",
        (code_id,),
    ).fetchone()
    return {
        "destination_scans": count_destination_scans(conn, code_id),
        "total_scans": row["total_scans"] if row else 0,
        "fallbacks": (row["fallbacks"] or 0) if row else 0,
    }


def purge_old_scans(conn: sqlite3.Connection, retention_days: int = 90) -> int:
    cutoff = (datetime.now(UTC) - timedelta(days=retention_days)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    cursor = conn.execute("DELETE FROM scans WHERE ts < ?", (cutoff,))
    conn.commit()
    return cursor.rowcount

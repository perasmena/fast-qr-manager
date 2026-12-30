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


def create_code(conn: sqlite3.Connection, *, commit: bool = True, **fields) -> str:
    slug = fields.pop("slug", None) or new_slug()
    _validate_code_fields(fields)
    columns = ", ".join(["slug", *fields.keys()])
    placeholders = ", ".join(["?"] * (len(fields) + 1))
    conn.execute(
        f"INSERT INTO codes ({columns}) VALUES ({placeholders})",
        (slug, *fields.values()),
    )
    if commit:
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


def update_code(conn: sqlite3.Connection, slug: str, *, commit: bool = True, **fields) -> bool:
    if not fields:
        return False
    _validate_code_fields(fields)
    assignments = ", ".join(f"{field} = ?" for field in fields)
    params = [*fields.values(), slug]
    cursor = conn.execute(
        f"UPDATE codes SET {assignments}, updated_at = datetime('now') WHERE slug = ?",
        params,
    )
    if commit:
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
    *,
    count_towards_cap: bool = True,
) -> None:
    conn.execute(
        "INSERT INTO scans (code_id, country, device_class, outcome, ip_hash, visitor_token)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (code_id, country, device_class, outcome, ip_hash, visitor_token),
    )
    if outcome == "destination" and count_towards_cap:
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
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("ip_hash_salt", salt),
    )
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("ip_hash_salt_rotated_at", now),
    )
    conn.commit()
    return salt


def rotate_ip_hash_salt_if_due(conn: sqlite3.Connection, max_age_days: int = 30) -> str | None:
    rotated_raw = get_setting(conn, "ip_hash_salt_rotated_at")
    cutoff = (datetime.now(UTC) - timedelta(days=max_age_days)).strftime("%Y-%m-%d %H:%M:%S")
    if rotated_raw is not None:
        if rotated_raw <= cutoff:
            return rotate_ip_hash_salt(conn)
        return None
    oldest = conn.execute("SELECT MIN(ts) AS min_ts FROM scans").fetchone()
    if oldest and oldest["min_ts"] and oldest["min_ts"] <= cutoff:
        return rotate_ip_hash_salt(conn)
    return None


def log_audit(
    conn: sqlite3.Connection,
    admin_user: str,
    action: str,
    code_slug: str | None,
    detail: str | None,
    *,
    commit: bool = True,
) -> None:
    conn.execute(
        "INSERT INTO audit_log (admin_user, action, code_slug, detail) VALUES (?, ?, ?, ?)",
        (admin_user, action, code_slug, detail),
    )
    if commit:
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


def aggregate_daily(conn: sqlite3.Connection, exclude_bots: bool = True) -> int:
    where = "WHERE COALESCE(device_class, '') != 'bot'" if exclude_bots else ""
    rows = conn.execute(
        "SELECT code_id, date(ts) AS day, COUNT(*) AS scans,"
        " COUNT(DISTINCT COALESCE(ip_hash, visitor_token)) AS uniques,"
        " SUM(CASE WHEN outcome != 'destination' THEN 1 ELSE 0 END) AS fallbacks"
        f" FROM scans {where} GROUP BY code_id, date(ts)"
    ).fetchall()
    conn.executemany(
        "INSERT INTO scan_daily (code_id, day, scans, uniques, fallbacks)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(code_id, day) DO UPDATE SET"
        " scans = excluded.scans,"
        " uniques = excluded.uniques,"
        " fallbacks = excluded.fallbacks",
        [(r["code_id"], r["day"], r["scans"], r["uniques"], r["fallbacks"]) for r in rows],
    )
    conn.commit()
    return len(rows)


def stats_for_code(
    conn: sqlite3.Connection,
    code_id: int,
    from_day: str | None = None,
    to_day: str | None = None,
    exclude_bots: bool = True,
) -> dict:
    clauses = ["code_id = ?"]
    params: list = [code_id]
    if from_day:
        clauses.append("date(ts) >= ?")
        params.append(from_day)
    if to_day:
        clauses.append("date(ts) <= ?")
        params.append(to_day)
    if exclude_bots:
        clauses.append("COALESCE(device_class, '') != 'bot'")
    where = " AND ".join(clauses)

    raw_series = conn.execute(
        f"SELECT date(ts) AS day, COUNT(*) AS scans,"
        f" COUNT(DISTINCT COALESCE(ip_hash, visitor_token)) AS uniques,"
        f" SUM(CASE WHEN outcome != 'destination' THEN 1 ELSE 0 END) AS fallbacks"
        f" FROM scans WHERE {where} GROUP BY date(ts) ORDER BY day",
        params,
    ).fetchall()

    daily_clauses = ["code_id = ?"]
    daily_params: list = [code_id]
    if from_day:
        daily_clauses.append("day >= ?")
        daily_params.append(from_day)
    if to_day:
        daily_clauses.append("day <= ?")
        daily_params.append(to_day)
    daily_where = " AND ".join(daily_clauses)
    daily_rows = conn.execute(
        f"SELECT day, scans, uniques, fallbacks FROM scan_daily WHERE {daily_where} ORDER BY day",
        daily_params,
    ).fetchall()

    merged: dict[str, dict] = {r["day"]: dict(r) for r in daily_rows}
    for r in raw_series:
        merged[r["day"]] = dict(r)
    series = [merged[day] for day in sorted(merged)]

    countries = conn.execute(
        f"SELECT country, COUNT(*) AS n FROM scans WHERE {where} AND country IS NOT NULL"
        f" GROUP BY country ORDER BY n DESC LIMIT 10",
        params,
    ).fetchall()

    devices = conn.execute(
        f"SELECT device_class, COUNT(*) AS n FROM scans WHERE {where}"
        f" GROUP BY device_class ORDER BY n DESC",
        params,
    ).fetchall()

    outcomes = conn.execute(
        f"SELECT outcome, COUNT(*) AS n FROM scans WHERE {where} GROUP BY outcome",
        params,
    ).fetchall()

    return {
        "series": series,
        "countries": [dict(r) for r in countries],
        "devices": [dict(r) for r in devices],
        "outcomes": [dict(r) for r in outcomes],
    }


def stats_for_campaign(
    conn: sqlite3.Connection,
    campaign: str,
    from_day: str | None = None,
    to_day: str | None = None,
    exclude_bots: bool = True,
) -> dict:
    code_count = conn.execute(
        "SELECT COUNT(*) AS n FROM codes WHERE campaign = ?", (campaign,)
    ).fetchone()["n"]

    daily_clauses = ["c.campaign = ?"]
    daily_params: list = [campaign]
    if from_day:
        daily_clauses.append("d.day >= ?")
        daily_params.append(from_day)
    if to_day:
        daily_clauses.append("d.day <= ?")
        daily_params.append(to_day)
    daily_where = " AND ".join(daily_clauses)
    daily_rows = conn.execute(
        f"SELECT d.code_id, d.day, d.scans, d.uniques, d.fallbacks"
        f" FROM scan_daily d JOIN codes c ON c.id = d.code_id WHERE {daily_where}",
        daily_params,
    ).fetchall()

    raw_clauses = ["c.campaign = ?"]
    raw_params: list = [campaign]
    if from_day:
        raw_clauses.append("date(s.ts) >= ?")
        raw_params.append(from_day)
    if to_day:
        raw_clauses.append("date(s.ts) <= ?")
        raw_params.append(to_day)
    if exclude_bots:
        raw_clauses.append("COALESCE(s.device_class, '') != 'bot'")
    raw_where = " AND ".join(raw_clauses)
    raw_rows = conn.execute(
        f"SELECT s.code_id, date(s.ts) AS day, COUNT(*) AS scans,"
        f" COUNT(DISTINCT COALESCE(s.ip_hash, s.visitor_token)) AS uniques,"
        f" SUM(CASE WHEN s.outcome != 'destination' THEN 1 ELSE 0 END) AS fallbacks"
        f" FROM scans s JOIN codes c ON c.id = s.code_id"
        f" WHERE {raw_where} GROUP BY s.code_id, date(s.ts)",
        raw_params,
    ).fetchall()

    by_code_day: dict[tuple[int, str], dict] = {
        (r["code_id"], r["day"]): {
            "day": r["day"],
            "scans": r["scans"],
            "uniques": r["uniques"],
            "fallbacks": r["fallbacks"],
        }
        for r in daily_rows
    }
    for r in raw_rows:
        by_code_day[(r["code_id"], r["day"])] = {
            "day": r["day"],
            "scans": r["scans"],
            "uniques": r["uniques"],
            "fallbacks": r["fallbacks"],
        }

    series: dict[str, dict] = {}
    totals = {"scans": 0, "uniques": 0, "fallbacks": 0}
    for point in by_code_day.values():
        day = point["day"]
        if day not in series:
            series[day] = {"day": day, "scans": 0, "uniques": 0, "fallbacks": 0}
        series[day]["scans"] += point["scans"]
        series[day]["uniques"] += point["uniques"]
        series[day]["fallbacks"] += point["fallbacks"]
        totals["scans"] += point["scans"]
        totals["uniques"] += point["uniques"]
        totals["fallbacks"] += point["fallbacks"]

    return {
        "campaign": campaign,
        "codes": code_count,
        "totals": totals,
        "series": [series[d] for d in sorted(series)],
    }


def iter_export_scans(
    conn: sqlite3.Connection, code_id: int, *, batch_size: int = 1000
):
    cursor = conn.execute(
        "SELECT ts, country, device_class, outcome FROM scans WHERE code_id = ? ORDER BY ts",
        (code_id,),
    )
    while True:
        batch = cursor.fetchmany(batch_size)
        if not batch:
            break
        for row in batch:
            yield dict(row)


def export_scans(conn: sqlite3.Connection, code_id: int) -> list[dict]:
    return list(iter_export_scans(conn, code_id))


def export_daily(conn: sqlite3.Connection, code_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT day, scans, uniques, fallbacks FROM scan_daily WHERE code_id = ? ORDER BY day",
        (code_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def detect_anomalies(
    conn: sqlite3.Connection,
    *,
    window_hours: int = 24,
    min_scans: int = 10,
    fallback_threshold: float = 0.3,
    expected_countries: tuple[str, ...] = (),
    foreign_threshold: float = 0.5,
    bot_min_scans: int = 50,
) -> list[dict]:
    cutoff = (datetime.now(UTC) - timedelta(hours=window_hours)).strftime("%Y-%m-%d %H:%M:%S")
    alerts: list[dict] = []

    fallback_rows = conn.execute(
        "SELECT c.slug AS slug, COUNT(*) AS total_scans,"
        " SUM(CASE WHEN s.outcome != 'destination' THEN 1 ELSE 0 END) AS fallbacks"
        " FROM scans s JOIN codes c ON c.id = s.code_id"
        " WHERE s.ts >= ? AND COALESCE(s.device_class, '') != 'bot'"
        " GROUP BY s.code_id ORDER BY c.slug",
        (cutoff,),
    ).fetchall()
    for row in fallback_rows:
        total = row["total_scans"]
        fallbacks = row["fallbacks"] or 0
        if total >= min_scans and (fallbacks / total) >= fallback_threshold:
            alerts.append(
                {
                    "type": "fallback_spike",
                    "slug": row["slug"],
                    "total_scans": total,
                    "fallbacks": fallbacks,
                    "fallback_ratio": round(fallbacks / total, 4),
                }
            )

    expected = {c.upper() for c in expected_countries if c}
    if expected:
        country_rows = conn.execute(
            "SELECT c.slug AS slug, UPPER(s.country) AS country, COUNT(*) AS n"
            " FROM scans s JOIN codes c ON c.id = s.code_id"
            " WHERE s.ts >= ? AND s.country IS NOT NULL"
            " AND COALESCE(s.device_class, '') != 'bot'"
            " GROUP BY s.code_id, UPPER(s.country) ORDER BY c.slug, n DESC",
            (cutoff,),
        ).fetchall()
        by_slug: dict[str, list[tuple[str, int]]] = {}
        for row in country_rows:
            by_slug.setdefault(row["slug"], []).append((row["country"], row["n"]))
        for slug, counts in by_slug.items():
            geo_total = sum(n for _, n in counts)
            foreign = [(cc, n) for cc, n in counts if cc not in expected]
            foreign_total = sum(n for _, n in foreign)
            if geo_total >= min_scans and (foreign_total / geo_total) >= foreign_threshold:
                alerts.append(
                    {
                        "type": "foreign_country_spike",
                        "slug": slug,
                        "geo_scans": geo_total,
                        "foreign_scans": foreign_total,
                        "foreign_ratio": round(foreign_total / geo_total, 4),
                        "top_foreign_countries": [
                            {"country": cc, "n": n} for cc, n in foreign[:5]
                        ],
                    }
                )

    bot_rows = conn.execute(
        "SELECT c.slug AS slug, COUNT(*) AS bot_scans,"
        " SUM(CASE WHEN s.outcome != 'destination' THEN 1 ELSE 0 END) AS bot_fallbacks"
        " FROM scans s JOIN codes c ON c.id = s.code_id"
        " WHERE s.ts >= ? AND s.device_class = 'bot'"
        " GROUP BY s.code_id ORDER BY c.slug",
        (cutoff,),
    ).fetchall()
    for row in bot_rows:
        bot_scans = row["bot_scans"]
        if bot_scans >= bot_min_scans:
            alerts.append(
                {
                    "type": "bot_spike",
                    "slug": row["slug"],
                    "bot_scans": bot_scans,
                    "bot_fallbacks": row["bot_fallbacks"] or 0,
                }
            )

    return alerts


def purge_old_scans(conn: sqlite3.Connection, retention_days: int = 90) -> int:
    cutoff = (datetime.now(UTC) - timedelta(days=retention_days)).strftime(
        "%Y-%m-%d 00:00:00"
    )
    cursor = conn.execute("DELETE FROM scans WHERE ts < ?", (cutoff,))
    conn.commit()
    return cursor.rowcount


def create_session(
    conn: sqlite3.Connection, sid: str, admin_user: str, ttl_seconds: int
) -> None:
    expires_at = (datetime.now(UTC) + timedelta(seconds=ttl_seconds)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    conn.execute(
        "INSERT INTO sessions (sid, admin_user, expires_at) VALUES (?, ?, ?)",
        (sid, admin_user, expires_at),
    )
    conn.commit()


def is_session_active(conn: sqlite3.Connection, sid: str, admin_user: str) -> bool:
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    row = conn.execute(
        "SELECT 1 FROM sessions WHERE sid = ? AND admin_user = ? AND expires_at > ? LIMIT 1",
        (sid, admin_user, now),
    ).fetchone()
    return row is not None


def revoke_session(conn: sqlite3.Connection, sid: str) -> bool:
    cursor = conn.execute("DELETE FROM sessions WHERE sid = ?", (sid,))
    conn.commit()
    return cursor.rowcount > 0


def purge_expired_sessions(conn: sqlite3.Connection) -> int:
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    cursor = conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    conn.commit()
    return cursor.rowcount

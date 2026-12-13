import pytest

from app import jobs, migrations, repository
from app.db import get_connection
from app.util import device_class_from_ua


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    conn = get_connection()
    migrations.apply_migrations(conn)
    yield conn
    conn.close()


def test_schema_applied_idempotently(conn):
    migrations.apply_migrations(conn)
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    assert {"codes", "scans", "scan_daily", "settings", "schema_migrations"} <= tables


def test_code_crud_round_trip(conn):
    slug = repository.create_code(
        conn, destination="https://example.com/a", title="Ch. 1", campaign="edition-1"
    )
    code = repository.get_code_by_slug(conn, slug)
    assert code["destination"] == "https://example.com/a"
    assert code["active"] == 1
    assert code["one_time"] == 0

    assert repository.update_code(conn, slug, destination="https://example.com/b")
    assert repository.get_code_by_slug(conn, slug)["destination"] == "https://example.com/b"

    codes = repository.list_codes(conn, campaign="edition-1", active=True)
    assert len(codes) == 1

    assert repository.delete_code(conn, slug)
    assert repository.get_code_by_slug(conn, slug) is None


def test_code_crud_rejects_unknown_fields(conn):
    with pytest.raises(ValueError, match="Unknown code fields"):
        repository.create_code(conn, destination="https://example.com", bogus="x")

    slug = repository.create_code(conn, destination="https://example.com")
    with pytest.raises(ValueError, match="Unknown code fields"):
        repository.update_code(conn, slug, **{"id = 1; --": "x"})


def test_insert_scan_and_destination_count(conn):
    slug = repository.create_code(conn, destination="https://example.com")
    code = repository.get_code_by_slug(conn, slug)
    repository.insert_scan(conn, code["id"], outcome="destination", country="DE")
    repository.insert_scan(conn, code["id"], outcome="fallback", country="FR")
    assert repository.count_destination_scans(conn, code["id"]) == 1


def test_visitor_token_check(conn):
    slug = repository.create_code(conn, destination="https://example.com", one_time=1)
    code = repository.get_code_by_slug(conn, slug)
    assert not repository.has_visitor_token(conn, code["id"], "abc123")
    repository.insert_scan(conn, code["id"], outcome="destination", visitor_token="abc123")
    assert repository.has_visitor_token(conn, code["id"], "abc123")


def test_purge_old_scans_preserves_destination_count_and_rotates_salt(conn, monkeypatch):
    monkeypatch.setenv("IP_HASH_SALT", "initial-salt")
    slug = repository.create_code(conn, destination="https://example.com")
    code = repository.get_code_by_slug(conn, slug)
    repository.insert_scan(conn, code["id"], outcome="destination")
    conn.execute(
        "UPDATE scans SET ts = datetime('now', '-120 days') WHERE code_id = ?",
        (code["id"],),
    )
    conn.commit()

    assert repository.get_ip_hash_salt(conn, "initial-salt") == "initial-salt"
    deleted = repository.purge_old_scans(conn, retention_days=90)
    assert deleted == 1
    raw_count = conn.execute(
        "SELECT COUNT(*) AS n FROM scans WHERE code_id = ?", (code["id"],)
    ).fetchone()["n"]
    assert raw_count == 0
    assert repository.count_destination_scans(conn, code["id"]) == 1

    new_salt = repository.rotate_ip_hash_salt(conn)
    assert new_salt != "initial-salt"
    assert repository.get_ip_hash_salt(conn, "initial-salt") == new_salt


def test_jobs_purge_retention_rotates_salt_only_when_rows_deleted(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "jobs.db"))
    conn = get_connection()
    migrations.apply_migrations(conn)
    slug = repository.create_code(conn, destination="https://example.com")
    code = repository.get_code_by_slug(conn, slug)
    repository.insert_scan(conn, code["id"], outcome="destination")
    conn.close()

    # Recent scan: nothing purged, salt must NOT rotate
    assert jobs.purge_retention() == 0
    conn = get_connection()
    try:
        assert repository.get_setting(conn, "ip_hash_salt") is None
        conn.execute(
            "UPDATE scans SET ts = datetime('now', '-100 days') WHERE code_id = ?",
            (code["id"],),
        )
        conn.commit()
    finally:
        conn.close()

    # Old scan purged: salt MUST rotate
    assert jobs.purge_retention() == 1
    conn = get_connection()
    try:
        assert repository.get_setting(conn, "ip_hash_salt") is not None
    finally:
        conn.close()


def test_jobs_thread_stops_cleanly():
    thread, stop_event = jobs.start_jobs(interval=60.0)
    assert thread.is_alive()
    stop_event.set()
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_device_class_from_ua():
    assert device_class_from_ua("") == "other"
    assert device_class_from_ua("Mozilla/5.0 (compatible; Googlebot/2.1)") == "bot"
    assert device_class_from_ua("curl/8.5.0") == "bot"
    assert device_class_from_ua("WhatsApp/2.23") == "bot"
    assert device_class_from_ua("Mozilla/5.0 (Linux; Android 13; Pixel Tablet)") == "tablet"
    assert device_class_from_ua("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X)") == "tablet"
    assert device_class_from_ua("Mozilla/5.0 (Linux; Android 14; Pixel 8) Mobile") == "mobile"
    assert device_class_from_ua("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)") == "mobile"
    assert device_class_from_ua("Mozilla/5.0 (X11; Linux x86_64)") == "desktop"
    assert device_class_from_ua("testclient") == "desktop"

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import redirect, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "redirect.db"))
    monkeypatch.setenv("GEOIP_DB_PATH", str(tmp_path / "missing.mmdb"))
    monkeypatch.setenv("IP_HASH_SALT", "test-salt")
    redirect._buckets.clear()
    with TestClient(create_app()) as c:
        yield c


def _conn():
    return get_connection()


def _mkcode(**fields):
    conn = _conn()
    try:
        return repository.create_code(conn, **fields)
    finally:
        conn.close()


def _scans(slug):
    conn = _conn()
    try:
        code = repository.get_code_by_slug(conn, slug)
        return conn.execute(
            "SELECT * FROM scans WHERE code_id = ? ORDER BY id", (code["id"],)
        ).fetchall()
    finally:
        conn.close()


def test_unknown_slug_404(client):
    r = client.get("/q/nope123")
    assert r.status_code == 404
    assert "/privacy" in r.text


def test_active_code_redirects_and_logs(client):
    slug = _mkcode(destination="https://example.com/book")
    r = client.get(f"/q/{slug}", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "https://example.com/book"
    scans = _scans(slug)
    assert len(scans) == 1
    assert scans[0]["outcome"] == "destination"
    assert scans[0]["device_class"] == "desktop"
    assert scans[0]["ip_hash"] != "testclient"


def test_inactive_code_falls_back(client):
    slug = _mkcode(destination="https://example.com", active=0)
    r = client.get(f"/q/{slug}", follow_redirects=False)
    assert r.status_code == 410
    assert _scans(slug)[0]["outcome"] == "inactive"


def test_custom_fallback_url(client):
    slug = _mkcode(
        destination="https://example.com", active=0, fallback_url="https://example.com/expired"
    )
    r = client.get(f"/q/{slug}", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "https://example.com/expired"


def test_timed_url_expired(client):
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    slug = _mkcode(destination="https://example.com", valid_until=past)
    r = client.get(f"/q/{slug}", follow_redirects=False)
    assert r.status_code == 410
    assert _scans(slug)[0]["outcome"] == "fallback"


def test_timed_url_not_yet_valid(client):
    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    slug = _mkcode(destination="https://example.com", valid_from=future)
    r = client.get(f"/q/{slug}", follow_redirects=False)
    assert r.status_code == 410


def test_timed_url_inside_window_redirects(client):
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    slug = _mkcode(destination="https://example.com", valid_from=past, valid_until=future)
    r = client.get(f"/q/{slug}", follow_redirects=False)
    assert r.status_code == 302


def test_scan_cap(client):
    slug = _mkcode(destination="https://example.com", scan_cap=1)
    r1 = client.get(f"/q/{slug}", follow_redirects=False)
    assert r1.status_code == 302
    r2 = client.get(f"/q/{slug}", follow_redirects=False)
    assert r2.status_code == 410
    outcomes = [s["outcome"] for s in _scans(slug)]
    assert outcomes == ["destination", "fallback"]


def test_one_time_per_user(client):
    slug = _mkcode(destination="https://example.com", one_time=1)
    r1 = client.get(f"/q/{slug}", follow_redirects=False)
    assert r1.status_code == 302
    cookie = r1.headers["set-cookie"]
    assert f"qrt_{slug}=" in cookie
    r2 = client.get(f"/q/{slug}", follow_redirects=False)
    assert r2.status_code == 410
    outcomes = [s["outcome"] for s in _scans(slug)]
    assert outcomes == ["destination", "fallback"]


def test_rate_limit(client):
    slug = _mkcode(destination="https://example.com")
    codes = [client.get(f"/q/{slug}", follow_redirects=False).status_code for _ in range(31)]
    assert codes[-1] == 429

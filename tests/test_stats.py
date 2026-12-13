import pytest
from fastapi.testclient import TestClient

from app import auth, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "stats.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret"))
    with TestClient(create_app()) as c:
        c.post("/admin/login", data={"username": "admin", "password": "s3cret"})
        yield c


def _mkcode(**fields):
    conn = get_connection()
    try:
        return repository.create_code(conn, **fields)
    finally:
        conn.close()


def _add_scans(slug, outcomes):
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        for outcome, country, device in outcomes:
            repository.insert_scan(
                conn, code["id"], outcome=outcome, country=country, device_class=device,
                ip_hash=f"hash-{outcome}-{country}-{len(outcomes)}",
            )
    finally:
        conn.close()


def test_stats_requires_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "x.db"))
    monkeypatch.setenv("SECRET_KEY", "s")
    with TestClient(create_app()) as c:
        assert c.get("/api/codes/abc/stats").status_code == 401


def test_code_stats_and_filters(client):
    slug = _mkcode(destination="https://x.co", campaign="ed1")
    _add_scans(slug, [
        ("destination", "DE", "mobile"),
        ("destination", "DE", "mobile"),
        ("fallback", "FR", "bot"),
    ])
    r = client.get(f"/api/codes/{slug}/stats")
    assert r.status_code == 200
    data = r.json()
    assert data["series"][0]["scans"] == 2
    assert data["series"][0]["fallbacks"] == 0
    assert data["countries"][0] == {"country": "DE", "n": 2}
    assert {d["device_class"]: d["n"] for d in data["devices"]} == {"mobile": 2}

    data_nb = client.get(f"/api/codes/{slug}/stats", params={"exclude_bots": False}).json()
    assert data_nb["series"][0]["scans"] == 3
    assert data_nb["series"][0]["fallbacks"] == 1
    assert client.get(f"/api/codes/{slug}/stats", params={"from": "bad"}).status_code == 422
    assert client.get("/api/codes/nope99/stats").status_code == 404


def test_campaign_rollup(client):
    s1 = _mkcode(destination="https://x.co", campaign="ed1")
    s2 = _mkcode(destination="https://y.co", campaign="ed1")
    _add_scans(s1, [("destination", "DE", "mobile")])
    _add_scans(s2, [("destination", "US", "desktop"), ("fallback", "US", "desktop")])
    data = client.get("/api/campaigns/ed1/stats").json()
    assert data["codes"] == 2
    assert data["totals"]["scans"] == 3
    assert data["totals"]["fallbacks"] == 1


def test_export_json_and_csv(client):
    slug = _mkcode(destination="https://x.co")
    _add_scans(slug, [("destination", "DE", "mobile")])
    r = client.get(f"/api/codes/{slug}/export", params={"format": "json"})
    assert r.status_code == 200
    assert r.json()["scans"][0]["country"] == "DE"
    r = client.get(f"/api/codes/{slug}/export", params={"format": "csv"})
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "ts,country,device_class,outcome" in r.text
    assert client.get(f"/api/codes/{slug}/export", params={"format": "xml"}).status_code == 422


def test_aggregate_daily(client):
    slug = _mkcode(destination="https://x.co")
    _add_scans(slug, [("destination", "DE", "mobile"), ("fallback", None, "desktop")])
    conn = get_connection()
    try:
        n = repository.aggregate_daily(conn)
        assert n == 1
        row = conn.execute("SELECT * FROM scan_daily WHERE code_id = (SELECT id FROM codes WHERE slug = ?)", (slug,)).fetchone()
        assert row["scans"] == 2
        assert row["fallbacks"] == 1
    finally:
        conn.close()

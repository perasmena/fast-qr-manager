import pytest
from fastapi.testclient import TestClient

from app import auth, jobs, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "stats.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret"))
    auth._login_buckets.clear()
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
        for idx, (outcome, country, device) in enumerate(outcomes):
            repository.insert_scan(
                conn,
                code["id"],
                outcome=outcome,
                country=country,
                device_class=device,
                ip_hash=f"hash-{outcome}-{country}-{idx}",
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
    _add_scans(
        slug,
        [
            ("destination", "DE", "mobile"),
            ("destination", "DE", None),
            ("fallback", "FR", "bot"),
        ],
    )
    r = client.get(f"/api/codes/{slug}/stats")
    assert r.status_code == 200
    data = r.json()
    # NULL device_class must NOT be dropped by exclude_bots=True
    assert data["series"][0]["scans"] == 2
    assert data["series"][0]["fallbacks"] == 0
    assert data["countries"][0] == {"country": "DE", "n": 2}
    assert {d["device_class"]: d["n"] for d in data["devices"]} == {"mobile": 1, None: 1}

    data_nb = client.get(f"/api/codes/{slug}/stats", params={"exclude_bots": False}).json()
    assert data_nb["series"][0]["scans"] == 3
    assert data_nb["series"][0]["fallbacks"] == 1
    assert client.get(f"/api/codes/{slug}/stats", params={"from": "bad"}).status_code == 422
    assert client.get(f"/api/codes/{slug}/stats", params={"from": "2026-99-99"}).status_code == 422
    assert client.get("/api/codes/nope99/stats").status_code == 404


def test_campaign_rollup(client):
    s1 = _mkcode(destination="https://x.co", campaign="ed1")
    s2 = _mkcode(destination="https://y.co", campaign="ed1")
    _add_scans(s1, [("destination", "DE", "mobile")])
    _add_scans(s2, [("destination", "US", "desktop"), ("fallback", "US", "desktop")])
    data = client.get("/api/campaigns/ed1/stats").json()
    assert data["codes"] == 2
    assert data["totals"]["scans"] == 3
    assert data["totals"]["uniques"] == 3
    assert data["totals"]["fallbacks"] == 1

    # Date filter on campaign stats works and validates real dates
    filtered = client.get(
        "/api/campaigns/ed1/stats", params={"from": "2099-01-01", "to": "2099-12-31"}
    ).json()
    assert filtered["totals"] == {"scans": 0, "uniques": 0, "fallbacks": 0}
    assert (
        client.get("/api/campaigns/ed1/stats", params={"from": "2026-02-30"}).status_code == 422
    )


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


def test_aggregate_daily_and_maintenance_preserves_history(client):
    slug = _mkcode(destination="https://x.co")
    _add_scans(
        slug,
        [
            ("destination", "DE", "mobile"),
            ("fallback", None, "desktop"),
            ("destination", "US", "bot"),
        ],
    )
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        conn.execute(
            "UPDATE scans SET ts = '2024-01-15 10:00:00' WHERE code_id = ?",
            (code["id"],),
        )
        conn.commit()
    finally:
        conn.close()

    # Maintenance aggregates BEFORE purging >90d raw scans
    aggregated, deleted = jobs.run_maintenance()
    assert aggregated == 1
    assert deleted == 3

    # Running maintenance again with empty raw scans must NOT wipe scan_daily
    aggregated2, deleted2 = jobs.run_maintenance()
    assert aggregated2 == 0
    assert deleted2 == 0

    # Historical day is preserved in scan_daily (excluding bot) and returned by stats endpoint
    data = client.get(f"/api/codes/{slug}/stats").json()
    assert data["series"] == [{"day": "2024-01-15", "scans": 2, "uniques": 2, "fallbacks": 1}]

    # JSON export includes scan_daily aggregates even after raw scans are purged
    exported = client.get(f"/api/codes/{slug}/export", params={"format": "json"}).json()
    assert exported["scans"] == []
    assert exported["daily"] == [{"day": "2024-01-15", "scans": 2, "uniques": 2, "fallbacks": 1}]


def test_monitoring_anomalies_fallback_and_foreign_spikes(client, tmp_path, monkeypatch):
    # Requires admin auth
    with TestClient(create_app()) as anon:
        assert anon.get("/api/monitoring/anomalies").status_code == 401

    healthy_slug = _mkcode(destination="https://x.co/healthy")
    _add_scans(healthy_slug, [("destination", "DE", "mobile")] * 5)
    ok = client.get(
        "/api/monitoring/anomalies",
        params={"min_scans": 5, "expected_countries": "DE,AT,CH"},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "ok"
    assert ok.json()["alerts"] == []

    # Fallback spike + foreign-country surge (bots excluded from alert calculation)
    attacked_slug = _mkcode(destination="https://x.co/attacked")
    _add_scans(
        attacked_slug,
        [("fallback", "BR", "mobile")] * 4
        + [("destination", "BR", "mobile")] * 2
        + [("fallback", "US", "bot")] * 20,
    )
    monkeypatch.setenv("EXPECTED_COUNTRIES", "DE,AT,CH")
    r = client.get("/api/monitoring/anomalies", params={"min_scans": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "alert"
    by_type = {a["type"]: a for a in body["alerts"]}
    assert set(by_type) == {"fallback_spike", "foreign_country_spike"}
    assert by_type["fallback_spike"]["slug"] == attacked_slug
    assert by_type["fallback_spike"]["total_scans"] == 6
    assert by_type["fallback_spike"]["fallbacks"] == 4
    assert by_type["foreign_country_spike"]["slug"] == attacked_slug
    assert by_type["foreign_country_spike"]["foreign_scans"] == 6
    assert by_type["foreign_country_spike"]["top_foreign_countries"] == [{"country": "BR", "n": 6}]

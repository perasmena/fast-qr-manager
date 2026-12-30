import pytest
from fastapi.testclient import TestClient

from app import auth, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "admin.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv(
        "ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret")
    )
    auth._login_buckets.clear()
    with TestClient(create_app()) as c:
        yield c


def _login(client):
    return client.post(
        "/admin/login",
        data={"username": "admin", "password": "s3cret"},
        follow_redirects=False,
    )


def test_api_requires_auth(client):
    assert client.get("/api/codes").status_code == 401
    assert client.post("/api/codes", json={"destination": "https://example.com"}).status_code == 401


def test_login_flow(client):
    bad = client.post(
        "/admin/login", data={"username": "admin", "password": "wrong"}
    )
    assert bad.status_code == 401
    ok = _login(client)
    assert ok.status_code == 302
    assert "Secure" not in ok.headers["set-cookie"]
    assert client.get("/api/codes").status_code == 200
    assert (
        client.post(
            "/admin/logout",
            headers={"Origin": "https://evil.example"},
            follow_redirects=False,
        ).status_code
        == 403
    )
    import re

    csrf = re.search(r'name="csrf" value="([^"]+)"', client.get("/admin/codes").text).group(1)
    client.post("/admin/logout", data={"csrf": csrf}, follow_redirects=False)
    assert client.get("/api/codes").status_code == 401


def test_login_cookie_is_secure_over_https(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "https.db"))
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    monkeypatch.setenv("SECRET_KEY", "strong-secret")
    monkeypatch.setenv("IP_HASH_SALT", "strong-salt")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv(
        "ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret")
    )
    auth._login_buckets.clear()
    with TestClient(create_app(), base_url="https://testserver") as c:
        ok = _login(c)
        assert ok.status_code == 302
        assert "Secure" in ok.headers["set-cookie"]
        assert c.get("/api/codes").status_code == 200


def test_login_rate_limited(client):
    statuses = [
        client.post(
            "/admin/login", data={"username": "admin", "password": "wrong"}
        ).status_code
        for _ in range(auth.LOGIN_RATE_LIMIT_REQUESTS + 1)
    ]
    assert statuses[-1] == 429


def test_create_list_get_patch_delete(client):
    _login(client)
    r = client.post(
        "/api/codes",
        json={
            "destination": "https://example.com/a",
            "title": "Ch. 1",
            "campaign": "ed1",
            "one_time": True,
            "scan_cap": 5,
        },
    )
    assert r.status_code == 201
    slug = r.json()["slug"]

    r = client.post("/api/codes", json={"destination": "https://example.com/b", "slug": slug})
    assert r.status_code == 409

    codes = client.get("/api/codes", params={"campaign": "ed1", "active": True}).json()
    assert len(codes) == 1 and codes[0]["slug"] == slug
    assert codes[0]["one_time"] == 1 and codes[0]["scan_cap"] == 5

    r = client.patch(f"/api/codes/{slug}", json={"destination": "https://example.com/c"})
    assert r.status_code == 200
    assert isinstance(r.json(), dict)
    assert r.json()["destination"] == "https://example.com/c"

    detail = client.get(f"/api/codes/{slug}").json()
    assert detail["destination"] == "https://example.com/c"
    assert detail["stats"] == {"destination_scans": 0, "total_scans": 0, "fallbacks": 0}

    r = client.delete(f"/api/codes/{slug}")
    assert r.status_code == 200
    missing = client.get(f"/api/codes/{slug}")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/json")
    assert missing.json()["detail"] == "code not found"
    assert client.delete(f"/api/codes/{slug}").status_code == 404


def test_validation(client):
    _login(client)
    for bad_url in (
        "ftp://no",
        "https://",
        "http://localhost.evil.com/path",
        "javascript:alert(1)",
        "https://example.com/has space",
    ):
        assert client.post("/api/codes", json={"destination": bad_url}).status_code == 422

    assert (
        client.post(
            "/api/codes", json={"destination": "https://x.co", "slug": "BAD SLUG!"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/codes",
            json={
                "destination": "https://x.co",
                "valid_from": "2026-12-31T00:00:00Z",
                "valid_until": "2026-01-01T00:00:00Z",
            },
        ).status_code
        == 422
    )

    slug = client.post("/api/codes", json={"destination": "https://x.co"}).json()["slug"]
    assert client.patch(f"/api/codes/{slug}", json={"destination": None}).status_code == 422
    assert client.patch(f"/api/codes/{slug}", json={"valid_from": "not-a-date"}).status_code == 422
    assert client.patch(f"/api/codes/{slug}", json={"scan_cap": 0}).status_code == 422
    assert (
        client.patch(
            f"/api/codes/{slug}", json={"valid_from": "2026-06-01T00:00:00Z"}
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/codes/{slug}", json={"valid_until": "2026-01-01T00:00:00Z"}
        ).status_code
        == 422
    )


def test_audit_log_written(client):
    _login(client)
    slug = client.post("/api/codes", json={"destination": "https://x.co"}).json()["slug"]
    client.patch(f"/api/codes/{slug}", json={"destination": "https://y.co"})
    client.delete(f"/api/codes/{slug}")
    conn = get_connection()
    try:
        rows = repository.list_audit(conn)
    finally:
        conn.close()
    actions = [row["action"] for row in rows]
    assert actions == ["delete", "update", "create", "login_success"]
    assert all(row["admin_user"] == "admin" for row in rows)

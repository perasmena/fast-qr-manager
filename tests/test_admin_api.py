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
    assert client.get("/api/codes").status_code == 200
    client.post("/admin/logout", follow_redirects=False)
    assert client.get("/api/codes").status_code == 401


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
    assert client.get(f"/api/codes/{slug}").json()["destination"] == "https://example.com/c"

    r = client.delete(f"/api/codes/{slug}")
    assert r.status_code == 200
    assert client.get(f"/api/codes/{slug}").status_code == 404
    assert client.delete(f"/api/codes/{slug}").status_code == 404


def test_validation(client):
    _login(client)
    assert client.post("/api/codes", json={"destination": "ftp://no"}).status_code == 422
    assert client.post("/api/codes", json={"destination": "https://x.co", "slug": "BAD SLUG!"}).status_code == 422
    slug = client.post("/api/codes", json={"destination": "https://x.co"}).json()["slug"]
    assert client.patch(f"/api/codes/{slug}", json={"valid_from": "not-a-date"}).status_code == 422
    assert client.patch(f"/api/codes/{slug}", json={"scan_cap": 0}).status_code == 422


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
    assert actions == ["delete", "update", "create"]
    assert all(row["admin_user"] == "admin" for row in rows)

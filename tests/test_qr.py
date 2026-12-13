import pytest
import segno
from fastapi.testclient import TestClient

from app import auth, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "qr.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("IP_HASH_SALT", "test-salt")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret"))
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    auth._login_buckets.clear()
    with TestClient(create_app(), base_url="https://testserver") as c:
        c.post("/admin/login", data={"username": "admin", "password": "s3cret"})
        yield c


def _mkcode(**fields):
    conn = get_connection()
    try:
        return repository.create_code(conn, **fields)
    finally:
        conn.close()


def test_qr_requires_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "x.db"))
    monkeypatch.setenv("SECRET_KEY", "s")
    with TestClient(create_app()) as c:
        assert c.get("/api/codes/abc/qr.svg").status_code == 401


def test_qr_svg_encodes_short_url_only(client):
    slug = _mkcode(destination="https://elsewhere.example/secret-destination")
    r = client.get(f"/api/codes/{slug}/qr.svg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/svg+xml"
    assert r.headers["cache-control"] == "private, max-age=300"
    assert r.text.startswith("<svg")
    assert "elsewhere.example" not in r.text
    import io

    qr = segno.make(f"https://qr.example.com/q/{slug}", error="h")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", border=4, scale=1, xmldecl=False)
    assert r.content == buf.getvalue()


def test_qr_png(client):
    slug = _mkcode(destination="https://x.co")
    r = client.get(f"/api/codes/{slug}/qr.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "private, max-age=300"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    # Verify 300 DPI pHYs chunk is embedded (11811 px/m)
    assert b"pHYs" in r.content
    assert client.get(f"/api/codes/{slug}/qr.png", params={"scale": 99}).status_code == 422


def test_qr_unknown_slug_404(client):
    assert client.get("/api/codes/nope99/qr.svg").status_code == 404
    assert client.get("/api/codes/nope99/qr.png").status_code == 404

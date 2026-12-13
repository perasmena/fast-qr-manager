import pytest
from fastapi.testclient import TestClient

from app.main import SECURITY_HEADERS, create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "gdpr.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    with TestClient(create_app()) as c:
        yield c


def test_privacy_page_live_and_linked(client):
    r = client.get("/privacy")
    assert r.status_code == 200
    assert "90 days" in r.text
    assert "never stored" in r.text

    r = client.get("/q/unknown99")
    assert r.status_code == 404
    assert "/privacy" in r.text

    r = client.get("/admin/login")
    assert "/privacy" in r.text


def test_security_headers_present(client):
    r = client.get("/healthz")
    for key, value in SECURITY_HEADERS.items():
        assert r.headers[key] == value
    assert r.headers["Strict-Transport-Security"].startswith("max-age=")


def test_hsts_absent_over_http(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "gdpr2.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("BASE_URL", "http://localhost:8000")
    with TestClient(create_app()) as c:
        r = c.get("/healthz")
        assert "Strict-Transport-Security" not in r.headers

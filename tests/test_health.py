import logging

import pytest
from fastapi.testclient import TestClient

from app.db import SQLITE_BUSY_TIMEOUT_MS, get_connection
from app.main import create_app


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "health.db"))
    return TestClient(create_app())


def test_healthz(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_unknown_slug_returns_404_with_privacy_link(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        response = client.get("/q/doesnotexist")
        assert response.status_code == 404
        assert "/privacy" in response.text


def test_privacy_page(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        response = client.get("/privacy")
        assert response.status_code == 200


def test_404_returns_json_for_api_and_html_otherwise(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        api_resp = client.get("/api/doesnotexist")
        assert api_resp.status_code == 404
        assert api_resp.headers["content-type"].startswith("application/json")
        assert "detail" in api_resp.json()

        web_resp = client.get("/doesnotexist")
        assert web_resp.status_code == 404
        assert web_resp.headers["content-type"].startswith("text/html")
        assert "/privacy" in web_resp.text


def test_sqlite_connection_pragmas(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "pragmas.db"))
    conn = get_connection()
    try:
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == SQLITE_BUSY_TIMEOUT_MS
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()


def test_fails_closed_on_https_with_default_secrets(monkeypatch):
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("IP_HASH_SALT", raising=False)
    with pytest.raises(RuntimeError) as exc_info:
        create_app()
    assert "SECRET_KEY" in str(exc_info.value)
    assert "IP_HASH_SALT" in str(exc_info.value)


def test_no_warning_with_custom_secrets_or_http(monkeypatch, caplog):
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    monkeypatch.setenv("SECRET_KEY", "custom-strong-secret-at-least-32-chars")
    monkeypatch.setenv("IP_HASH_SALT", "custom-strong-salt-at-least-32-chars")
    with caplog.at_level(logging.WARNING, logger="app.config"):
        create_app()
    assert caplog.text == ""

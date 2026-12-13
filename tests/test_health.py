from fastapi.testclient import TestClient

from app.main import create_app


def test_healthz():
    client = TestClient(create_app())
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_unknown_slug_returns_404_with_privacy_link():
    client = TestClient(create_app())
    response = client.get("/q/doesnotexist")
    assert response.status_code == 404
    assert "/privacy" in response.text


def test_privacy_page():
    client = TestClient(create_app())
    response = client.get("/privacy")
    assert response.status_code == 200

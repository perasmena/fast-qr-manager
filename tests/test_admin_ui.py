import re

import pytest
from fastapi.testclient import TestClient

from app import auth, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "ui.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret"))
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    with TestClient(create_app()) as c:
        yield c


def _login(client):
    return client.post(
        "/admin/login",
        data={"username": "admin", "password": "s3cret"},
        follow_redirects=False,
    )


def _csrf_from(page_html):
    m = re.search(r'name="csrf" value="([^"]+)"', page_html)
    assert m, "csrf token not found in form"
    return m.group(1)


def test_login_page_and_flow(client):
    r = client.get("/admin/login")
    assert r.status_code == 200
    assert "Login" in r.text
    assert _login(client).status_code == 302
    assert client.get("/admin/codes").status_code == 200


def test_pages_require_auth(client):
    assert client.get("/admin/codes", follow_redirects=False).status_code == 401


def test_create_edit_delete_via_forms(client):
    _login(client)
    new_page = client.get("/admin/codes/new")
    assert new_page.status_code == 200
    csrf = _csrf_from(new_page.text)

    r = client.post(
        "/admin/codes",
        data={
            "csrf": csrf,
            "destination": "https://example.com/landing",
            "title": "Chapter 3",
            "campaign": "ed1",
            "one_time": "on",
            "scan_cap": "10",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    slug = r.headers["location"].rsplit("/", 1)[-1]

    listing = client.get("/admin/codes")
    assert slug in listing.text
    assert "Chapter 3" in listing.text

    detail = client.get(f"/admin/codes/{slug}")
    assert detail.status_code == 200
    assert f"/api/codes/{slug}/qr.svg" in detail.text
    assert "https://qr.example.com/q/" in detail.text

    edit_page = client.get(f"/admin/codes/{slug}/edit")
    csrf = _csrf_from(edit_page.text)
    r = client.post(
        f"/admin/codes/{slug}",
        data={"csrf": csrf, "destination": "https://example.com/new-landing", "active": "on"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, slug)
        assert code["destination"] == "https://example.com/new-landing"
        assert code["one_time"] == 0
    finally:
        conn.close()

    detail = client.get(f"/admin/codes/{slug}")
    csrf = _csrf_from(detail.text)
    r = client.post(f"/admin/codes/{slug}/delete", data={"csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    conn = get_connection()
    try:
        assert repository.get_code_by_slug(conn, slug) is None
    finally:
        conn.close()


def test_csrf_enforced(client):
    _login(client)
    r = client.post(
        "/admin/codes",
        data={"destination": "https://example.com"},
        follow_redirects=False,
    )
    assert r.status_code == 403

import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import auth, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "ui.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("IP_HASH_SALT", "test-salt")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret"))
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    auth._login_buckets.clear()
    with TestClient(create_app(), base_url="https://testserver") as c:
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

    bad = client.post(
        "/admin/login",
        data={"username": "admin", "password": "wrong"},
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert bad.status_code == 401
    assert "Invalid username or password" in bad.text

    assert _login(client).status_code == 302
    listing = client.get("/admin/codes")
    assert listing.status_code == 200
    csrf = _csrf_from(listing.text)

    # Form logout without CSRF is rejected; with CSRF succeeds
    assert (
        client.post("/admin/logout", data={}, follow_redirects=False).status_code == 403
    )
    assert (
        client.post("/admin/logout", data={"csrf": csrf}, follow_redirects=False).status_code
        == 302
    )


def test_pages_require_auth(client):
    r = client.get("/admin/codes", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/admin/login"
    assert client.post("/admin/codes", data={"destination": "https://example.com"}).status_code == 401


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
        audits = repository.list_audit(conn)
        assert json.loads(audits[0]["detail"])["destination"] == "https://example.com/new-landing"
        assert json.loads(audits[1]["detail"])["destination"] == "https://example.com/landing"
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


def test_csrf_enforced_and_valid_after_delay(client, monkeypatch):
    _login(client)
    # Missing CSRF token rejected
    r = client.post(
        "/admin/codes",
        data={"destination": "https://example.com"},
        follow_redirects=False,
    )
    assert r.status_code == 403

    # Token obtained at T=0 MUST still work at T=+5s (regression test for broken == check)
    new_page = client.get("/admin/codes/new")
    csrf = _csrf_from(new_page.text)
    real_time = time.time
    monkeypatch.setattr("itsdangerous.timed.time.time", lambda: real_time() + 5)
    ok = client.post(
        "/admin/codes",
        data={"csrf": csrf, "destination": "https://example.com/delayed"},
        follow_redirects=False,
    )
    assert ok.status_code == 303


def test_form_validation_rejects_invalid_inputs(client):
    _login(client)
    csrf = _csrf_from(client.get("/admin/codes/new").text)

    for bad_data in (
        {"csrf": csrf, "destination": ""},
        {"csrf": csrf, "destination": "javascript:alert(1)"},
        {"csrf": csrf, "destination": "https://example.com", "slug": "BAD SLUG!"},
        {"csrf": csrf, "destination": "https://example.com", "valid_from": "not-a-date"},
        {"csrf": csrf, "destination": "https://example.com", "scan_cap": "abc"},
        {"csrf": csrf, "destination": "https://example.com", "scan_cap": "0"},
    ):
        r = client.post("/admin/codes", data=bad_data, follow_redirects=False)
        assert r.status_code == 422
        assert 'class="error"' in r.text


def test_flash_messages_scan_counts_and_stats_page(client):
    _login(client)
    csrf = _csrf_from(client.get("/admin/codes/new").text)

    r = client.post(
        "/admin/codes",
        data={"csrf": csrf, "slug": "book-ch1", "destination": "https://example.com/ch1"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    # Flash message appears once on detail page, then clears
    detail = client.get("/admin/codes/book-ch1")
    assert "Code &#39;book-ch1&#39; created." in detail.text
    detail_again = client.get("/admin/codes/book-ch1")
    assert 'class="flash"' not in detail_again.text

    # Add scans and verify list scan count + detail breakdown + /admin/codes/{slug}/stats
    conn = get_connection()
    try:
        code = repository.get_code_by_slug(conn, "book-ch1")
        repository.insert_scan(
            conn, code["id"], outcome="destination", country="DE", device_class="mobile"
        )
        repository.insert_scan(
            conn, code["id"], outcome="fallback", country="FR", device_class="bot"
        )
    finally:
        conn.close()

    listing = client.get("/admin/codes")
    assert "<th>Scans</th>" in listing.text
    assert "<td>1</td>" in listing.text

    detail = client.get("/admin/codes/book-ch1")
    assert "Top countries" in detail.text
    assert "<td>DE</td>" in detail.text
    assert "<td>mobile</td>" in detail.text

    stats_page = client.get("/admin/codes/book-ch1/stats")
    assert stats_page.status_code == 200
    assert "<td>DE</td>" in stats_page.text
    assert "<td>FR</td>" not in stats_page.text  # bot excluded by default

    stats_with_bots = client.get(
        "/admin/codes/book-ch1/stats", params={"submitted": "1"}
    )
    assert stats_with_bots.status_code == 200
    assert "<td>FR</td>" in stats_with_bots.text
    assert "<td>bot</td>" in stats_with_bots.text

    bad_range = client.get("/admin/codes/book-ch1/stats", params={"from": "not-a-day"})
    assert bad_range.status_code == 422
    assert 'class="error"' in bad_range.text

    # Update & delete flash messages
    edit_csrf = _csrf_from(client.get("/admin/codes/book-ch1/edit").text)
    client.post(
        "/admin/codes/book-ch1",
        data={"csrf": edit_csrf, "destination": "https://example.com/ch1-v2", "active": "on"},
        follow_redirects=False,
    )
    assert "Code &#39;book-ch1&#39; updated." in client.get("/admin/codes/book-ch1").text

    del_csrf = _csrf_from(client.get("/admin/codes/book-ch1").text)
    client.post(
        "/admin/codes/book-ch1/delete",
        data={"csrf": del_csrf},
        follow_redirects=False,
    )
    assert "Code &#39;book-ch1&#39; deleted." in client.get("/admin/codes").text

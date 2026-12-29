import json
import re

import pytest
from fastapi.testclient import TestClient

from app import auth, csv_import, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "import.db"))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("IP_HASH_SALT", "test-salt")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret"))
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    auth._login_buckets.clear()
    with TestClient(create_app(), base_url="https://testserver") as c:
        yield c


def _login(client):
    r = client.post(
        "/admin/login",
        data={"username": "admin", "password": "s3cret"},
        follow_redirects=False,
    )
    assert r.status_code == 302


def _csrf_from(html: str) -> str:
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    assert m, "csrf token not found"
    return m.group(1)


def test_import_requires_auth(client):
    assert client.get("/api/codes/import/template").status_code == 401
    assert client.post("/api/codes/import", content=b"destination\nhttps://x.co\n").status_code == 401
    ui_get = client.get("/admin/codes/import", follow_redirects=False)
    assert ui_get.status_code == 302
    assert ui_get.headers["location"] == "/admin/login"
    assert client.post("/admin/codes/import", data={"csv_text": "destination\nhttps://x.co"}).status_code == 401


def test_template_download_and_reimport(client):
    _login(client)
    tmpl = client.get("/api/codes/import/template")
    assert tmpl.status_code == 200
    assert "text/csv" in tmpl.headers["content-type"]
    assert "codes-template.csv" in tmpl.headers["content-disposition"]
    assert "destination" in tmpl.text

    res = client.post(
        "/api/codes/import",
        files={"file": ("codes.csv", tmpl.content, "text/csv")},
    )
    assert res.status_code == 201
    body = res.json()
    assert body["created"] == 1
    assert body["slugs"] == ["ch1-quiz"]


def test_api_import_bom_auto_slug_raw_csv_and_audit(client):
    _login(client)
    csv_body = (
        "\ufeffSlug,Destination,Title,Page,Campaign,Active,One_Time,Scan_Cap\n"
        "book-p1,https://example.com/p1,Intro,p. 1,ed1,true,yes,50\n"
        ",https://example.com/p2,Chapter 2,p. 20,ed1,false,0,\n"
        "\n"
    ).encode("utf-8")

    r = client.post(
        "/api/codes/import",
        content=csv_body,
        headers={"Content-Type": "text/csv"},
    )
    assert r.status_code == 201
    data = r.json()
    assert data["created"] == 2
    assert data["updated"] == 0
    assert data["skipped"] == 0
    assert len(data["slugs"]) == 2
    assert data["slugs"][0] == "book-p1"

    conn = get_connection()
    try:
        c1 = repository.get_code_by_slug(conn, "book-p1")
        assert c1["destination"] == "https://example.com/p1"
        assert c1["title"] == "Intro"
        assert c1["active"] == 1
        assert c1["one_time"] == 1
        assert c1["scan_cap"] == 50

        c2 = repository.get_code_by_slug(conn, data["slugs"][1])
        assert c2["destination"] == "https://example.com/p2"
        assert c2["active"] == 0
        assert c2["one_time"] == 0
        assert c2["scan_cap"] is None

        audits = repository.list_audit(conn)
        assert audits[0]["action"] == "bulk_import"
        assert json.loads(audits[0]["detail"]) == {
            "created": 2,
            "updated": 0,
            "skipped": 0,
            "on_duplicate": "error",
            "slugs": data["slugs"],
        }
    finally:
        conn.close()


def test_api_import_duplicate_modes_and_dry_run(client):
    _login(client)
    initial = (
        b"slug,destination,title,campaign\n"
        b"ch1,https://example.com/v1,Chapter 1,ed1\n"
    )
    assert client.post("/api/codes/import", content=initial).status_code == 201

    batch = (
        b"slug,destination\n"
        b"ch1,https://example.com/v2\n"
        b"ch2,https://example.com/ch2\n"
    )

    # Default on_duplicate=error fails atomically (ch2 must NOT be created)
    err = client.post("/api/codes/import", content=batch)
    assert err.status_code == 422
    assert any("already exists" in e["message"] for e in err.json()["errors"])
    assert client.get("/api/codes/ch2").status_code == 404

    # Dry run with update previews counts without mutating DB
    dry = client.post(
        "/api/codes/import",
        params={"on_duplicate": "update", "dry_run": True},
        content=batch,
    )
    assert dry.status_code == 200
    assert dry.json()["dry_run"] is True
    assert dry.json()["created"] == 1
    assert dry.json()["updated"] == 1
    assert client.get("/api/codes/ch2").status_code == 404
    assert client.get("/api/codes/ch1").json()["destination"] == "https://example.com/v1"

    # on_duplicate=skip creates ch2 and leaves ch1 untouched
    skipped = client.post(
        "/api/codes/import",
        params={"on_duplicate": "skip"},
        content=batch,
    )
    assert skipped.status_code == 201
    assert skipped.json()["created"] == 1
    assert skipped.json()["skipped"] == 1
    assert client.get("/api/codes/ch1").json()["destination"] == "https://example.com/v1"
    assert client.get("/api/codes/ch2").json()["destination"] == "https://example.com/ch2"

    # on_duplicate=update repoints ch1 while preserving columns absent from the CSV (title/campaign)
    updated = client.post(
        "/api/codes/import",
        params={"on_duplicate": "update"},
        content=b"slug,destination\nch1,https://example.com/v2\n",
    )
    assert updated.status_code == 201
    assert updated.json()["updated"] == 1
    ch1 = client.get("/api/codes/ch1").json()
    assert ch1["destination"] == "https://example.com/v2"
    assert ch1["title"] == "Chapter 1"
    assert ch1["campaign"] == "ed1"


def test_api_import_validation_errors_are_atomic(client, monkeypatch):
    _login(client)

    # Missing destination column
    r = client.post("/api/codes/import", content=b"slug,title\nabc,Hello\n")
    assert r.status_code == 422

    # Unknown header typo
    r = client.post("/api/codes/import", content=b"destinaton\nhttps://example.com\n")
    assert r.status_code == 422
    assert "unknown columns" in r.json()["errors"][0]["message"]

    # Bad row mixed with valid row: entire batch rolled back / rejected
    bad_batch = (
        b"slug,destination,fallback_url,valid_from,valid_until,scan_cap,active\n"
        b"good-one,https://example.com/ok,,,,,true\n"
        b"BAD SLUG,javascript:alert(1),http://localhost.evil.com,2026-12-31T00:00:00Z,2026-01-01T00:00:00Z,0,maybe\n"
    )
    r = client.post("/api/codes/import", content=bad_batch)
    assert r.status_code == 422
    fields = {e["field"] for e in r.json()["errors"]}
    assert {"slug", "destination", "fallback_url", "valid_from", "scan_cap", "active"} <= fields
    assert client.get("/api/codes/good-one").status_code == 404

    # Duplicate slug within the same CSV
    dup_csv = b"slug,destination\nsame-slug,https://a.example\nsame-slug,https://b.example\n"
    r = client.post("/api/codes/import", content=dup_csv)
    assert r.status_code == 422
    assert "first seen on row 2" in r.json()["errors"][0]["message"]

    # Invalid UTF-8 & empty body & invalid duplicate mode
    assert client.post("/api/codes/import", content=b"\xff\xfe").status_code == 422
    assert client.post("/api/codes/import", content=b"   \n").status_code == 422
    assert (
        client.post(
            "/api/codes/import",
            params={"on_duplicate": "explode"},
            content=b"destination\nhttps://x.co\n",
        ).status_code
        == 422
    )

    # Payload byte limit -> 413
    monkeypatch.setattr(csv_import, "MAX_CSV_BYTES", 64)
    big = b"destination\n" + (b"https://example.com/very-long-path\n" * 5)
    assert client.post("/api/codes/import", content=big).status_code == 413

    # Row limit -> 422
    monkeypatch.setattr(csv_import, "MAX_CSV_BYTES", 1024 * 1024)
    monkeypatch.setattr(csv_import, "MAX_CSV_ROWS", 2)
    too_many = b"destination\nhttps://a.example\nhttps://b.example\nhttps://c.example\n"
    assert client.post("/api/codes/import", content=too_many).status_code == 422


def test_admin_ui_csv_import_flow_and_csrf(client):
    _login(client)
    page = client.get("/admin/codes/import")
    assert page.status_code == 200
    assert "Bulk import QR codes" in page.text
    csrf = _csrf_from(page.text)

    # CSRF enforced
    no_csrf = client.post(
        "/admin/codes/import",
        data={"csv_text": "slug,destination\nui-1,https://example.com/1"},
        follow_redirects=False,
    )
    assert no_csrf.status_code == 403

    # Validation error renders per-row error table
    bad = client.post(
        "/admin/codes/import",
        data={"csrf": csrf, "csv_text": "slug,destination\nui-bad,ftp://nope"},
        follow_redirects=False,
    )
    assert bad.status_code == 422
    assert "Validation failed" in bad.text
    assert "destination" in bad.text

    # Dry-run preview renders counts without saving
    dry = client.post(
        "/admin/codes/import",
        data={
            "csrf": csrf,
            "csv_text": "slug,destination,title\nui-1,https://example.com/1,Page 1\n",
            "dry_run": "1",
        },
        follow_redirects=False,
    )
    assert dry.status_code == 200
    assert "Dry run succeeded" in dry.text
    assert "would create 1" in dry.text
    assert client.get("/api/codes/ui-1").status_code == 404

    # Real file upload imports and redirects to /admin/codes with flash banner
    uploaded = client.post(
        "/admin/codes/import",
        data={"csrf": csrf, "on_duplicate": "error"},
        files={
            "file": (
                "book.csv",
                b"slug,destination,title\nui-1,https://example.com/1,Page 1\nui-2,https://example.com/2,Page 2\n",
                "text/csv",
            )
        },
        follow_redirects=False,
    )
    assert uploaded.status_code == 303
    assert uploaded.headers["location"] == "/admin/codes"

    listing = client.get("/admin/codes")
    assert "Imported CSV: 2 created, 0 updated, 0 skipped." in listing.text
    assert "ui-1" in listing.text
    assert "ui-2" in listing.text

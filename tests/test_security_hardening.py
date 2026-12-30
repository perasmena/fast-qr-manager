import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import auth, config, csv_import, redirect, repository
from app.db import get_connection
from app.main import create_app


@pytest.fixture()
def https_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "sec.db"))
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")
    monkeypatch.setenv("SECRET_KEY", "s" * 48)
    monkeypatch.setenv("IP_HASH_SALT", "i" * 48)
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", auth.get_password_context().hash("s3cret"))
    monkeypatch.setenv("MONITORING_TOKEN", "mon-token-secret-value")
    auth._login_buckets.clear()
    auth._account_login_buckets.clear()
    redirect._buckets.clear()
    with TestClient(create_app(), base_url="https://qr.example.com") as c:
        yield c


def _login(client: TestClient) -> None:
    r = client.post(
        "/admin/login",
        data={"username": "admin", "password": "s3cret"},
        follow_redirects=False,
    )
    assert r.status_code == 302


def test_fail_closed_on_default_or_placeholder_secrets_over_https(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bad.db"))
    monkeypatch.setenv("BASE_URL", "https://qr.example.com")

    # Default SECRET_KEY must refuse to start
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setenv("IP_HASH_SALT", "a" * 48)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app()

    # Placeholder from .env.prod.example must refuse to start
    monkeypatch.setenv("SECRET_KEY", "[64-char-random]")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app()

    # Default IP_HASH_SALT must refuse to start
    monkeypatch.setenv("SECRET_KEY", "a" * 48)
    monkeypatch.setenv("IP_HASH_SALT", config.DEFAULT_IP_HASH_SALT)
    with pytest.raises(RuntimeError, match="IP_HASH_SALT"):
        create_app()


def test_openapi_docs_disabled_over_https_by_default(https_client, tmp_path, monkeypatch):
    assert https_client.get("/docs").status_code == 404
    assert https_client.get("/redoc").status_code == 404
    assert https_client.get("/openapi.json").status_code == 404

    # Explicit ENABLE_DOCS=1 re-enables docs if desired
    monkeypatch.setenv("ENABLE_DOCS", "1")
    with TestClient(create_app(), base_url="https://qr.example.com") as c:
        assert c.get("/openapi.json").status_code == 200


def test_same_site_and_cross_origin_csrf_blocked_on_mutations_and_login(https_client):
    # Login CSRF blocked
    assert (
        https_client.post(
            "/admin/login",
            data={"username": "admin", "password": "s3cret"},
            headers={"Sec-Fetch-Site": "same-site", "Origin": "https://blog.example.com"},
            follow_redirects=False,
        ).status_code
        == 403
    )

    _login(https_client)
    slug = https_client.post("/api/codes", json={"destination": "https://example.com/a"}).json()[
        "slug"
    ]

    # Sibling subdomain CSRF against POST /api/codes/import (multipart and text/plain)
    for headers in (
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://blog.example.com"},
        {"Referer": "https://blog.example.com/hijack.html"},
    ):
        r_raw = https_client.post(
            "/api/codes/import",
            params={"on_duplicate": "update"},
            content=f"slug,destination\n{slug},https://evil.example/phish\n".encode(),
            headers={"Content-Type": "text/plain", **headers},
        )
        assert r_raw.status_code == 403

        r_mp = https_client.post(
            "/api/codes/import",
            params={"on_duplicate": "update"},
            files={"file": ("evil.csv", f"slug,destination\n{slug},https://evil.example\n".encode())},
            headers=headers,
        )
        assert r_mp.status_code == 403

    # Other API mutation routes also reject cross-origin / same-site headers
    assert (
        https_client.post(
            "/api/codes",
            json={"destination": "https://example.com/x"},
            headers={"Sec-Fetch-Site": "same-site"},
        ).status_code
        == 403
    )
    assert (
        https_client.patch(
            f"/api/codes/{slug}",
            json={"destination": "https://evil.example"},
            headers={"Origin": "https://blog.example.com"},
        ).status_code
        == 403
    )
    assert (
        https_client.delete(
            f"/api/codes/{slug}",
            headers={"Sec-Fetch-Site": "same-site"},
        ).status_code
        == 403
    )

    # Original destination remains untouched
    assert https_client.get(f"/api/codes/{slug}").json()["destination"] == "https://example.com/a"


def test_host_cookie_prefix_and_server_side_session_revocation(https_client):
    r = https_client.post(
        "/admin/login",
        data={"username": "admin", "password": "s3cret"},
        follow_redirects=False,
    )
    assert r.status_code == 302
    set_cookie = r.headers["set-cookie"]
    assert "__Host-fqm_session=" in set_cookie
    assert "Secure" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Path=/" in set_cookie

    stolen_cookie = https_client.cookies.get("__Host-fqm_session")
    assert stolen_cookie

    # Logout with valid CSRF revokes the session on the server
    csrf = re.search(r'name="csrf" value="([^"]+)"', https_client.get("/admin/codes").text).group(1)
    out = https_client.post("/admin/logout", data={"csrf": csrf}, follow_redirects=False)
    assert out.status_code == 302

    # Replaying the captured cookie must now be rejected with 401
    https_client.cookies.set("__Host-fqm_session", stolen_cookie)
    assert https_client.get("/api/codes").status_code == 401


def test_ipv6_slash64_rate_limit_aggregation_and_account_throttle():
    redirect._buckets.clear()
    auth._login_buckets.clear()
    auth._account_login_buckets.clear()

    # 31 distinct IPv6 addresses inside the same /64 share one redirect bucket
    results = [redirect._rate_limited(f"2001:db8:abcd:1234::{i:x}") for i in range(1, 32)]
    assert results[-1] is True

    # 11 distinct IPv6 addresses inside the same /64 share one login bucket
    login_results = [
        auth.is_login_rate_limited(f"2001:db8:abcd:5678::{i:x}", "admin")
        for i in range(1, auth.LOGIN_RATE_LIMIT_REQUESTS + 2)
    ]
    assert login_results[-1] is True

    # Per-account throttle triggers even when rotating distinct IPv4 addresses
    auth._login_buckets.clear()
    auth._account_login_buckets.clear()
    distributed = [
        auth.is_login_rate_limited(f"198.51.100.{i}", "admin")
        for i in range(1, auth.ACCOUNT_LOGIN_RATE_LIMIT_REQUESTS + 2)
    ]
    assert distributed[-1] is True


def test_invalid_xff_strings_ignored():
    req = SimpleNamespace(
        client=SimpleNamespace(host="172.18.0.2"),
        headers={"x-forwarded-for": "not-an-ip, <script>, 203.0.113.42, garbage"},
    )
    assert redirect._client_ip(req) == "203.0.113.42"

    req_all_bad = SimpleNamespace(
        client=SimpleNamespace(host="172.18.0.2"),
        headers={"x-forwarded-for": "spoof-bucket-1, spoof-bucket-2"},
    )
    assert redirect._client_ip(req_all_bad) == "172.18.0.2"


def test_bots_do_not_exhaust_scan_cap(https_client):
    conn = get_connection()
    try:
        slug = repository.create_code(conn, destination="https://example.com/limited", scan_cap=1)
    finally:
        conn.close()

    # Link previewers / bot UAs must NOT consume scan_cap
    for ua in ("WhatsApp/2.23.1", "curl/8.5.0", "facebookexternalhit/1.1"):
        r = https_client.get(f"/q/{slug}", headers={"User-Agent": ua}, follow_redirects=False)
        assert r.status_code == 302

    # First real human reader still succeeds; second hits fallback
    r_human1 = https_client.get(
        f"/q/{slug}",
        headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Mobile"},
        follow_redirects=False,
    )
    assert r_human1.status_code == 302
    r_human2 = https_client.get(
        f"/q/{slug}",
        headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Mobile"},
        follow_redirects=False,
    )
    assert r_human2.status_code == 410


def test_overlong_password_rejected_before_argon2(https_client, monkeypatch):
    called = False

    class _SentinelCtx:
        def verify(self, *_args, **_kwargs):
            nonlocal called
            called = True
            return False

    monkeypatch.setattr(auth, "get_password_context", lambda: _SentinelCtx())
    assert auth.verify_credentials("admin", "A" * (auth.MAX_PASSWORD_BYTES + 1)) is False
    assert called is False


def test_monitoring_token_readonly_and_bot_spike_alert(https_client):
    # Read-only MONITORING_TOKEN works on /api/monitoring/anomalies
    r = https_client.get(
        "/api/monitoring/anomalies",
        headers={"Authorization": "Bearer mon-token-secret-value"},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    # Invalid token rejected
    assert (
        https_client.get(
            "/api/monitoring/anomalies",
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 401
    )

    # MONITORING_TOKEN cannot access admin code endpoints
    assert (
        https_client.get(
            "/api/codes",
            headers={"Authorization": "Bearer mon-token-secret-value"},
        ).status_code
        == 401
    )

    # Bot flood triggers bot_spike anomaly alert
    conn = get_connection()
    try:
        slug = repository.create_code(conn, destination="https://example.com/target")
        code = repository.get_code_by_slug(conn, slug)
        for _ in range(55):
            repository.insert_scan(
                conn, code["id"], outcome="fallback", country="US", device_class="bot"
            )
    finally:
        conn.close()

    alert_resp = https_client.get(
        "/api/monitoring/anomalies",
        headers={"Authorization": "Bearer mon-token-secret-value"},
    )
    assert alert_resp.status_code == 200
    body = alert_resp.json()
    assert body["status"] == "alert"
    bot_alerts = [a for a in body["alerts"] if a["type"] == "bot_spike"]
    assert len(bot_alerts) == 1
    assert bot_alerts[0]["slug"] == slug
    assert bot_alerts[0]["bot_scans"] == 55


def test_url_userinfo_prod_localhost_and_length_validation(https_client, monkeypatch):
    _login(https_client)
    # Phishing userinfo URL rejected
    assert (
        https_client.post(
            "/api/codes", json={"destination": "https://trusted.example@evil.example/path"}
        ).status_code
        == 422
    )
    # http://localhost rejected when BASE_URL is https://
    assert (
        https_client.post("/api/codes", json={"destination": "http://localhost:8000/x"}).status_code
        == 422
    )
    # Oversized metadata rejected
    assert (
        https_client.post(
            "/api/codes",
            json={"destination": "https://example.com", "title": "x" * 201},
        ).status_code
        == 422
    )
    # Bounded CSV read rejects > MAX_CSV_BYTES with 413
    monkeypatch.setattr(csv_import, "MAX_CSV_BYTES", 32)
    assert (
        https_client.post(
            "/api/codes/import",
            content=b"destination\n" + b"https://example.com/long\n" * 4,
        ).status_code
        == 413
    )


def test_admin_and_api_no_store_headers_and_csp(https_client):
    _login(https_client)
    r_api = https_client.get("/api/codes")
    assert r_api.headers["cache-control"] == "no-store"
    assert "base-uri 'none'" in r_api.headers["content-security-policy"]
    assert "form-action 'self'" in r_api.headers["content-security-policy"]
    assert "object-src 'none'" in r_api.headers["content-security-policy"]
    assert "permissions-policy" in r_api.headers

    # QR endpoints preserve their explicit private cache header
    slug = https_client.post("/api/codes", json={"destination": "https://example.com"}).json()[
        "slug"
    ]
    r_qr = https_client.get(f"/api/codes/{slug}/qr.svg")
    assert r_qr.headers["cache-control"] == "private, max-age=300"


def test_csp_has_no_unsafe_inline_and_static_css_loads(https_client):
    _login(https_client)
    css = https_client.get("/static/style.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]

    for path in ("/privacy", "/admin/login", "/admin/codes", "/admin/codes/new", "/admin/codes/import"):
        resp = https_client.get(path)
        assert resp.status_code == 200
        assert "'unsafe-inline'" not in resp.headers["content-security-policy"]
        assert "style-src 'self'" in resp.headers["content-security-policy"]
        assert "<style" not in resp.text
        assert 'style="' not in resp.text


def test_ip_hash_uses_out_of_band_pepper_and_calendar_rotation(https_client, monkeypatch):
    from app.util import hash_ip

    # Out-of-band pepper changes output even when DB salt is identical
    h1 = hash_ip("db-salt", "203.0.113.7", pepper="env-pepper-A")
    h2 = hash_ip("db-salt", "203.0.113.7", pepper="env-pepper-B")
    assert h1 != h2

    # Calendar rotation triggers after 30 days even when no scans are old enough to purge
    conn = get_connection()
    try:
        repository.set_setting(conn, "ip_hash_salt", "old-db-salt")
        repository.set_setting(conn, "ip_hash_salt_rotated_at", "2020-01-01 00:00:00")
        rotated = repository.rotate_ip_hash_salt_if_due(conn, max_age_days=30)
        assert rotated is not None and rotated != "old-db-salt"
        # Immediate re-check must not rotate again
        assert repository.rotate_ip_hash_salt_if_due(conn, max_age_days=30) is None
    finally:
        conn.close()


def test_enriched_audit_log_auth_diffs_and_exports(https_client):
    import json

    # Failed login recorded with hashed IP only (never raw IP)
    bad = https_client.post(
        "/admin/login",
        data={"username": "admin", "password": "wrong"},
        follow_redirects=False,
    )
    assert bad.status_code == 401

    _login(https_client)
    slug = https_client.post("/api/codes", json={"destination": "https://example.com/v1"}).json()[
        "slug"
    ]
    https_client.patch(f"/api/codes/{slug}", json={"destination": "https://example.com/v2"})
    assert https_client.get(f"/api/codes/{slug}/export", params={"format": "csv"}).status_code == 200
    https_client.delete(f"/api/codes/{slug}")

    csrf = re.search(r'name="csrf" value="([^"]+)"', https_client.get("/admin/codes").text).group(1)
    https_client.post("/admin/logout", data={"csrf": csrf}, follow_redirects=False)

    conn = get_connection()
    try:
        rows = repository.list_audit(conn, limit=20)
    finally:
        conn.close()

    by_action = {r["action"]: r for r in rows}
    assert {"login_failure", "login_success", "create", "update", "export", "delete", "logout"} <= set(
        by_action
    )

    fail_detail = json.loads(by_action["login_failure"]["detail"])
    assert fail_detail["ip_hash"] and fail_detail["ip_hash"] != "testclient"

    upd_detail = json.loads(by_action["update"]["detail"])
    assert upd_detail["destination"] == "https://example.com/v2"
    assert upd_detail["previous"]["destination"] == "https://example.com/v1"

    del_detail = json.loads(by_action["delete"]["detail"])
    assert del_detail["destination"] == "https://example.com/v2"

    exp_detail = json.loads(by_action["export"]["detail"])
    assert exp_detail == {"format": "csv"}


def test_campaign_stats_merges_daily_and_raw_without_n_plus_1(https_client):
    _login(https_client)
    conn = get_connection()
    try:
        s1 = repository.create_code(conn, destination="https://example.com/1", campaign="book-2026")
        s2 = repository.create_code(conn, destination="https://example.com/2", campaign="book-2026")
        c1 = repository.get_code_by_slug(conn, s1)
        c2 = repository.get_code_by_slug(conn, s2)
        conn.execute(
            "INSERT INTO scan_daily (code_id, day, scans, uniques, fallbacks) VALUES (?, ?, ?, ?, ?)",
            (c1["id"], "2025-05-01", 10, 8, 1),
        )
        conn.execute(
            "INSERT INTO scan_daily (code_id, day, scans, uniques, fallbacks) VALUES (?, ?, ?, ?, ?)",
            (c2["id"], "2025-05-01", 5, 4, 0),
        )
        conn.commit()
        repository.insert_scan(
            conn, c1["id"], outcome="destination", country="DE", device_class="mobile", ip_hash="h1"
        )
        repository.insert_scan(
            conn, c2["id"], outcome="fallback", country="DE", device_class="desktop", ip_hash="h2"
        )
    finally:
        conn.close()

    r = https_client.get("/api/campaigns/book-2026/stats")
    assert r.status_code == 200
    body = r.json()
    assert body["codes"] == 2
    assert body["totals"] == {"scans": 17, "uniques": 14, "fallbacks": 2}
    assert body["series"][0] == {"day": "2025-05-01", "scans": 15, "uniques": 12, "fallbacks": 1}

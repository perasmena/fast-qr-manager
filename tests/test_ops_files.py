import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent


def test_prod_compose_parses_and_has_required_services():
    compose = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text())
    services = compose["services"]
    assert {"app", "caddy"} <= set(services)
    assert services["app"]["restart"] == "unless-stopped"
    assert services["caddy"]["restart"] == "unless-stopped"
    assert "data" in compose["volumes"]

    # GeoIP must be mounted on app, NOT caddy
    app_volumes = services["app"]["volumes"]
    caddy_volumes = services["caddy"]["volumes"]
    assert any("geoip" in v and v.endswith(":ro") for v in app_volumes)
    assert not any("geoip" in v for v in caddy_volumes)

    # App is isolated on an internal network and both services configure log rotation
    assert compose["networks"]["internal"]["internal"] is True
    assert services["app"]["networks"] == ["internal"]
    assert "logging" in services["app"]
    assert "logging" in services["caddy"]

    # Container hardening and no secret sprawl into internet-facing caddy
    assert "env_file" not in services["caddy"]
    assert services["app"]["read_only"] is True
    assert "ALL" in services["app"]["cap_drop"]
    assert "no-new-privileges:true" in services["app"]["security_opt"]
    assert "mem_limit" in services["app"]
    assert "pids_limit" in services["app"]
    assert "ALL" in services["caddy"]["cap_drop"]
    assert "no-new-privileges:true" in services["caddy"]["security_opt"]
    assert "mem_limit" in services["caddy"]
    assert "pids_limit" in services["caddy"]

    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "USER appuser" in dockerfile
    assert "--no-access-log" in dockerfile
    assert "--workers" in dockerfile


def test_dev_compose_parses():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    assert {"app", "caddy"} <= set(compose["services"])


def test_scripts_exist_executable_and_valid_posix_sh():
    for name in ("fetch-geoip.sh", "backup.sh", "healthcheck.sh", "check-anomalies.sh"):
        path = ROOT / "scripts" / name
        assert path.exists()
        assert path.stat().st_mode & 0o111, f"{name} not executable"
        res = subprocess.run(
            ["/bin/sh", "-n", str(path)], check=False, capture_output=True, text=True
        )
        assert res.returncode == 0, f"{name} failed sh -n: {res.stderr}"

    backup = (ROOT / "scripts" / "backup.sh").read_text()
    assert "<<<" not in backup
    assert "age -r " in backup
    assert "rclone copyto " in backup
    assert "src.backup(" in backup
    assert "PRAGMA quick_check" in backup
    assert "BACKUP_PRUNE_REMOTE" in backup

    health = (ROOT / "scripts" / "healthcheck.sh").read_text()
    assert "--max-redirs 0" not in health
    assert "MAX_LATENCY_MS" in health
    assert "time_total" in health

    anomalies = (ROOT / "scripts" / "check-anomalies.sh").read_text()
    assert "/api/monitoring/anomalies" in anomalies
    assert "MONITORING_TOKEN" in anomalies

    geoip_script = (ROOT / "scripts" / "fetch-geoip.sh").read_text()
    assert "--no-same-owner" in geoip_script
    assert "tar.gz.sha256" in geoip_script
    assert "safe_extract_mmdb" in geoip_script


def test_prod_caddyfile_and_env_example_exist():
    caddyfile = (ROOT / "Caddyfile.prod").read_text().strip()
    assert caddyfile
    assert "auto_https on" not in caddyfile
    assert "reverse_proxy app:8000" in caddyfile
    assert "request_body" in caddyfile
    assert "max_size" in caddyfile
    assert "?Strict-Transport-Security" in caddyfile
    assert caddyfile.count("{") == caddyfile.count("}")

    env = (ROOT / ".env.prod.example").read_text()
    for key in (
        "QR_DOMAIN",
        "BASE_URL",
        "SECRET_KEY",
        "ADMIN_PASSWORD_HASH",
        "IP_HASH_SALT",
        "GEOIP_DB_PATH",
        "PRIVACY_CONTACT_EMAIL",
        "BACKUP_REMOTE",
        "BACKUP_AGE_PUBLIC_KEY",
        "EXPECTED_COUNTRIES",
        "MAX_LATENCY_MS",
        "MONITORING_TOKEN",
        "TRUSTED_PROXIES",
    ):
        assert key in env


def test_ops_docs_exist():
    for name in (
        "ops-runbook.md",
        "privacy-notice.md",
        "dpia-assessment.md",
        "dsr-process.md",
        "breach-runbook.md",
        "security-checklist.md",
    ):
        assert (ROOT / "docs" / name).exists(), name

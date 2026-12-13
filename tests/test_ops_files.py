from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent


def test_prod_compose_parses_and_has_required_services():
    compose = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text())
    services = compose["services"]
    assert {"app", "caddy"} <= set(services)
    assert services["app"]["restart"] == "unless-stopped"
    assert "data" in compose["volumes"]


def test_dev_compose_parses():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    assert {"app", "caddy"} <= set(compose["services"])


def test_scripts_exist_and_executable():
    for name in ("fetch-geoip.sh", "backup.sh", "healthcheck.sh"):
        path = ROOT / "scripts" / name
        assert path.exists()
        assert path.stat().st_mode & 0o111, f"{name} not executable"


def test_prod_caddyfile_and_env_example_exist():
    assert (ROOT / "Caddyfile.prod").read_text().strip()
    env = (ROOT / ".env.prod.example").read_text()
    for key in ("BASE_URL", "SECRET_KEY", "ADMIN_PASSWORD_HASH", "IP_HASH_SALT", "BACKUP_REMOTE"):
        assert key in env


def test_ops_docs_exist():
    for name in ("ops-runbook.md", "privacy-notice.md", "dpia-assessment.md", "dsr-process.md", "breach-runbook.md", "security-checklist.md"):
        assert (ROOT / "docs" / name).exists(), name

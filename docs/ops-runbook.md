# Ops Runbook — fast-qr-manager

## Deploy (first time)

1. Provision an EU VPS (Hetzner/OVH), full-disk encryption, SSH key only, firewall 80/443 only,
   unattended security updates on.
2. Install Docker + rclone; configure an rclone remote pointing to EU object storage.
3. Clone the repo; `cp .env.prod.example .env.prod` and fill in every value (generate
   `SECRET_KEY` and `IP_HASH_SALT` with `openssl rand -hex 32`; create the admin password hash
   with `python -c "from passlib.context import CryptContext; print(CryptContext(schemes=['argon2']).hash('...'))"`).
4. Put the real domain in `Caddyfile.prod`.
5. `GEOIP_LICENSE_KEY=... scripts/fetch-geoip.sh`
6. `docker compose -f docker-compose.prod.yml up -d --build`
7. Verify: `curl https://[qr-domain]/healthz`, scan a canary QR end to end.

## Daily operations

- `scripts/backup.sh` via cron (daily, encrypted, 30-day retention).
- `scripts/healthcheck.sh` via cron (every 5 min); alert on non-"ok".
- Background jobs inside the app: 90-day scan purge + salt rotation + daily aggregation (every 24 h).

## Rollback

`git checkout <previous-tag> && docker compose -f docker-compose.prod.yml up -d --build`

## Restore from backup

1. `rclone copy [remote]:backups/<stamp>.tar.gz.age .`
2. `age -d -o backup.tar.gz backup.tar.gz.age` (enter passphrase)
3. Stop app, replace `data/fast-qr-manager.db*` with the extracted files, start app.

## Secret rotation

- `SECRET_KEY`: set new value, restart (sessions invalidated — acceptable).
- `IP_HASH_SALT`: rotate together with a purge (old hashes become unmatchable; aggregates unaffected).
- Admin password: regenerate argon2 hash, update `ADMIN_PASSWORD_HASH`, restart.

## Incident response

Follow `docs/breach-runbook.md` (72-hour authority notification). Incident contact: [name/email].

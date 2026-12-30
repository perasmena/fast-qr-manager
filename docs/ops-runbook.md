# Ops Runbook — fast-qr-manager

## Deploy (first time)

1. Provision an EU VPS (Hetzner/OVH), full-disk encryption, SSH key only, firewall 80/443 only,
   unattended security updates on.
2. Install Docker, `age`, and `rclone`; configure an `rclone` remote pointing to EU object storage
   with **put-only / append-only credentials** and a **30-day object lifecycle expiration rule**
   (so a compromised host cannot delete offsite backups).
   Generate an age keypair offline (`age-keygen -o backup-key.txt`), keep the private key offline,
   and put only the `age1...` public key in `BACKUP_AGE_PUBLIC_KEY`.
3. Clone the repo; `cp .env.prod.example .env.prod` and fill in every value (`QR_DOMAIN`,
   `BASE_URL`, `PRIVACY_CONTACT_EMAIL`, `CONTROLLER_NAME`, `BACKUP_REMOTE`, `BACKUP_AGE_PUBLIC_KEY`,
   `TRUSTED_PROXIES`; generate `SECRET_KEY`, `IP_HASH_SALT`, and `MONITORING_TOKEN` with
   `openssl rand -hex 32`; create the admin password hash with
   `python -c "from passlib.context import CryptContext; print(CryptContext(schemes=['argon2']).hash('...'))"`).
   The app refuses to start over `https://` if `SECRET_KEY` or `IP_HASH_SALT` are empty, default, or placeholders.
4. `GEOIP_LICENSE_KEY=... scripts/fetch-geoip.sh` (verifies MaxMind SHA-256 and writes `geoip/geoip.mmdb`, mounted read-only into `app`; running containers reload automatically on replacement).
5. `docker compose -f docker-compose.prod.yml up -d --build` (keep `--workers 1`: SQLite write coordination, rate-limit buckets, and background jobs assume a single Uvicorn worker).
6. Verify: `curl https://[qr-domain]/healthz`, scan a dedicated canary QR code end to end (do **not** set `scan_cap` or `one_time` on `CANARY_SLUG`).

## Daily operations

- `scripts/backup.sh` via cron (daily, online SQLite snapshot verified with `PRAGMA quick_check`, `age -r` encrypted, uploaded append-only; enforce 30-day retention via bucket lifecycle rules or set `BACKUP_PRUNE_REMOTE=1`).
- `scripts/healthcheck.sh` via cron (every 5 min); alerts on downtime, non-302/303 canary response, or latency > `MAX_LATENCY_MS` (default 300 ms).
- `scripts/check-anomalies.sh` via cron (hourly) using the read-only `MONITORING_TOKEN` (no admin password needed on the cron host); queries `GET /api/monitoring/anomalies` and alerts on fallback spikes, foreign-country surges, or bot floods.
- Maintenance jobs: daily aggregation → expired-session cleanup → 90-day scan purge + 30-day calendar salt rotation run inside the app every 24 h. If containers restart frequently, also trigger via host cron:
  `docker compose -f docker-compose.prod.yml exec -T app python -m app.jobs`

## Rollback

`git checkout <previous-tag> && docker compose -f docker-compose.prod.yml up -d --build`

## Restore from backup

1. `rclone copyto "$BACKUP_REMOTE/backups/<stamp>.tar.gz.age" backup.tar.gz.age`
2. `age -d -i /path/to/offline-backup-key.txt -o backup.tar.gz backup.tar.gz.age`
3. `tar -xzf backup.tar.gz` (produces `fast-qr-manager.db`)
4. Stop app and restore into the Docker `data` volume (clearing old `-wal`/`-shm` files):
   ```sh
   docker compose -f docker-compose.prod.yml stop app
   docker compose -f docker-compose.prod.yml run --rm --no-deps --entrypoint sh app \
     -c 'rm -f /srv/app/data/fast-qr-manager.db*'
   docker compose -f docker-compose.prod.yml cp fast-qr-manager.db app:/srv/app/data/fast-qr-manager.db
   docker compose -f docker-compose.prod.yml start app
   ```

## Secret rotation

- `SECRET_KEY`: set new value, restart (sessions invalidated — acceptable).
- `IP_HASH_SALT`: env-only HMAC pepper (never stored in SQLite); DB salt also rotates automatically on purge and every 30 days.
- `MONITORING_TOKEN`: generate new random token, update `.env.prod` + cron env, restart.
- Admin password: regenerate argon2 hash, update `ADMIN_PASSWORD_HASH`, restart.

## Incident response

Follow `docs/breach-runbook.md` (72-hour authority notification). Incident contact: [name/email].

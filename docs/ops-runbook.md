# Ops Runbook — fast-qr-manager

## Deploy (first time)

1. Provision an EU VPS (Hetzner/OVH), full-disk encryption, SSH key only, firewall 80/443 only,
   unattended security updates on.
2. Install Docker, `age`, and `rclone`; configure an `rclone` remote pointing to EU object storage.
   Generate an age keypair offline (`age-keygen -o backup-key.txt`), keep the private key offline,
   and put only the `age1...` public key in `BACKUP_AGE_PUBLIC_KEY`.
3. Clone the repo; `cp .env.prod.example .env.prod` and fill in every value (`QR_DOMAIN`,
   `BASE_URL`, `PRIVACY_CONTACT_EMAIL`, `CONTROLLER_NAME`, `BACKUP_REMOTE`, `BACKUP_AGE_PUBLIC_KEY`;
   generate `SECRET_KEY` and `IP_HASH_SALT` with `openssl rand -hex 32`; create the admin password
   hash with `python -c "from passlib.context import CryptContext; print(CryptContext(schemes=['argon2']).hash('...'))"`).
4. `GEOIP_LICENSE_KEY=... scripts/fetch-geoip.sh` (writes `geoip/geoip.mmdb`, mounted read-only into `app`).
5. `docker compose -f docker-compose.prod.yml up -d --build`
6. Verify: `curl https://[qr-domain]/healthz`, scan a canary QR end to end.

## Daily operations

- `scripts/backup.sh` via cron (daily, online SQLite snapshot, `age -r` encrypted, 30-day retention).
- `scripts/healthcheck.sh` via cron (every 5 min); alerts on downtime, non-302/303 canary response, or latency > `MAX_LATENCY_MS` (default 300 ms).
- `scripts/check-anomalies.sh` via cron (hourly); queries `GET /api/monitoring/anomalies` and alerts on fallback spikes or unexpected foreign-country scan surges (possible sticker-over attacks).
- Background jobs inside the app: daily aggregation → 90-day scan purge + salt rotation (every 24 h).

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
- `IP_HASH_SALT`: rotated automatically when raw scans are purged (old hashes become unmatchable; aggregates unaffected).
- Admin password: regenerate argon2 hash, update `ADMIN_PASSWORD_HASH`, restart.

## Incident response

Follow `docs/breach-runbook.md` (72-hour authority notification). Incident contact: [name/email].

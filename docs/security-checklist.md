# Security Checklist — fast-qr-manager

## Transport and headers
- [ ] HTTPS everywhere (Caddy auto-TLS in prod), HSTS enabled without duplicate headers
- [ ] Strict CSP without `'unsafe-inline'`, `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy`, `Cache-Control: no-store` on `/admin/*` and `/api/*`
- [ ] OpenAPI `/docs`, `/redoc`, `/openapi.json` disabled over HTTPS (`ENABLE_DOCS` unset)
- [ ] QR short URLs are always `https://`

## Data protection
- [ ] Raw IP addresses never stored (verify: no IP column, HMAC-SHA256 hash-only logging, `--no-access-log` on Uvicorn)
- [ ] Out-of-band `IP_HASH_SALT` pepper kept only in `.env.prod` + rotating DB salt (every 30d and on 90d purge)
- [ ] SQLite file on encrypted disk; DB not exposed to the network; fail-closed startup on default/placeholder secrets
- [ ] Secrets only via environment variables (never mounted into `caddy`); `.env.prod` never committed
- [ ] Backups verified (`PRAGMA quick_check`), `age`-encrypted, and uploaded with put-only IAM + bucket 30-day lifecycle rules in the EU

## Access control
- [ ] Admin login with Argon2-hashed password (max 1024-byte cap), IPv6 `/64` + per-account login throttling
- [ ] Session cookie: `__Host-fqm_session` in prod, signed, `HttpOnly`, `SameSite=Lax`, `Secure`, 8 h expiry, server-side revocation on logout
- [ ] CSRF tokens on HTML forms + `Sec-Fetch-Site`/`Origin`/`Referer` enforcement on all API mutations and login
- [ ] Audit log records logins/failures/logouts (hashed IP), creates, before/after update diffs, bulk-import slugs, deletes, and exports
- [ ] Read-only `MONITORING_TOKEN` used for automated anomaly checks instead of admin password

## Service hardening
- [ ] Non-root container (`appuser`), `read_only` rootfs, `cap_drop: [ALL]`, `no-new-privileges`, memory & PID limits, Caddy `request_body` cap (3 MB)
- [ ] Rate limiting on `/q/*` (30 req/s per IP / IPv6 `/64`); bot UAs excluded from `scan_cap` consumption
- [ ] Host: SSH key only, firewall 80/443 only, unattended security updates, `TRUSTED_PROXIES` pinned
- [ ] Monitoring: `/healthz` uptime, canary QR code (no `scan_cap`/`one_time`), fallback/foreign/bot-spike alerts, SHA-256-verified GeoIP updates

## GDPR
- [ ] Privacy notice live at `/privacy` and linked from fallback/404/login pages
- [ ] Book carries the one-line notice (see `docs/privacy-notice.md`)
- [ ] 90-day retention purge running (in-app + optional `python -m app.jobs` cron); DSR process and breach runbook in place

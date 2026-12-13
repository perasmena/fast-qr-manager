# Security Checklist — fast-qr-manager

## Transport and headers
- [ ] HTTPS everywhere (Caddy auto-TLS in prod), HSTS enabled
- [ ] Security headers on all responses: CSP, X-Content-Type-Options, Referrer-Policy, X-Frame-Options
- [ ] QR short URLs are always `https://`

## Data protection
- [ ] Raw IP addresses never stored (verify: no IP column, hash-only logging)
- [ ] IP-hash salt rotated on every 90-day purge
- [ ] SQLite file on encrypted disk; DB not exposed to the network
- [ ] Secrets only via environment variables; `.env` never committed
- [ ] Backups encrypted (age/gpg) and stored in the EU

## Access control
- [ ] Admin login with argon2-hashed password; optional TOTP 2FA (v3)
- [ ] Session cookie: signed, HttpOnly, SameSite=Lax, Secure in prod, 8 h expiry
- [ ] CSRF token on all state-changing forms
- [ ] Audit log on every admin mutation (who/what/when)

## Service hardening
- [ ] Rate limiting on `/q/*` (30 req/s per IP)
- [ ] Host: SSH key only, firewall 80/443 only, unattended security updates
- [ ] Monitoring: `/healthz` uptime, canary QR code, fallback-spike alerts (sticker-over attacks)

## GDPR
- [ ] Privacy notice live at `/privacy` and linked from fallback/404/login pages
- [ ] Book carries the one-line notice (see `docs/privacy-notice.md`)
- [ ] 90-day retention purge running; DSR process and breach runbook in place

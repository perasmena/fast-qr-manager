# Design Document: fast-qr-manager

**Version:** 1.0 · **Status:** Draft
**Scope:** Self-hosted dynamic QR generation, backend-controlled redirects, per-code metadata, scan statistics, timed/one-time URLs, GDPR compliance by default.

---

## 1. Goals and non-goals

**Goals**

- Print QR codes in a book that encode a short redirect URL on a domain we control — never the final destination.
- Change the destination of any printed code at any time, without reprinting.
- Attach metadata to each code (page, chapter, campaign, edition, notes).
- Collect per-code scan statistics (time, country, device class) in a GDPR-minimal way.
- Support **timed URLs**, **scan-capped URLs**, and **one-time-per-user URLs** that fall back to a default page.
- Self-host in the EU; no third-party processors in v1.

**Non-goals (v1)**

- A/B testing framework, geo/device routing rules, hosted landing pages, bulk CSV import, multi-user teams, public API. All are compatible with this architecture (see §10).

---

## 2. Architecture overview

```
                ┌─────────────┐   ┌────────────────────────────┐
 Reader scans ─▶│  QR code    │──▶│ Redirect service (public)  │──┐
 (printed)      │ short URL   │   │ GET /q/{slug}              │  │ 302
                └─────────────┘   │  - resolve rules           │  ├────▶ destination
                                  │  - log minimal scan row    │  │      or fallback
                                  │  - set one-time cookie     │──┘
                                  └────────────────────────────┘
                                               │ write
                                               ▼
                                  ┌────────────────────────────┐
                                  │ SQLite (single file, WAL)    │
                                  │  codes | scans | scan_daily  │
                                  └────────────────────────────┘
                                               ▲
                ┌─────────────┐   ┌────────────┴───────────┐
  Admin ───────▶│ Admin UI    │──▶│ Admin API (auth)       │── QR rendering (segno)
  (browser)    │ (HTTPS)     │   │  CRUD codes, stats,    │    SVG/PNG per code
                └─────────────┘   │  export                │
                                  └────────────────────────┘
```

**Components**

1. **Redirect service** — public, minimal, fast (<100 ms). One job: resolve `/q/{slug}` → `302` to destination or fallback, writing one minimal scan row.
2. **Admin API + UI** — authenticated. Manages codes, metadata, rules, statistics, exports.
3. **SQLite database** — single file in WAL mode. The whole database is one file, so backup = file copy and retention purge = one `DELETE`.
4. **QR renderer** — server-side library (Python `segno`) producing print-safe SVG/PNG.

**Stack:** Python (FastAPI) + SQLite + `segno` + server-rendered admin (Jinja2). Deployed as Docker Compose on a single EU VPS behind Caddy/nginx for automatic TLS.

**Why SQLite and not Postgres:** the workload is one small `INSERT` per scan plus indexed lookups by slug and simple aggregates. SQLite handles this easily, removes an entire service to operate, and the data model in §3 is portable to Postgres later if the project ever needs multiple writers or heavy analytics.

---

## 3. Data model

```sql
codes (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  slug          TEXT UNIQUE NOT NULL,        -- short code, e.g. "abc123"
  destination   TEXT NOT NULL,              -- current redirect target
  fallback_url  TEXT,                        -- default page for expired/used codes
  title         TEXT,                        -- human label, e.g. "Ch. 3 – quiz link"
  page          TEXT,                        -- metadata: page/chapter
  campaign      TEXT,                        -- metadata: campaign/edition
  notes         TEXT,
  active        INTEGER DEFAULT 1,           -- master switch (pause a code)
  valid_from    TEXT,                        -- timed URL: start (ISO-8601 UTC)
  valid_until   TEXT,                        -- timed URL: end
  scan_cap      INTEGER,                     -- optional: first N scans get destination
  one_time      INTEGER DEFAULT 0,           -- one-time-per-user flag
  created_at    TEXT DEFAULT (datetime('now')),
  updated_at    TEXT DEFAULT (datetime('now'))
)

scans (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  code_id       INTEGER REFERENCES codes(id),
  ts            TEXT DEFAULT (datetime('now')),
  country       TEXT,                        -- ISO code derived from IP; raw IP never stored
  device_class  TEXT,                        -- mobile/tablet/desktop/other (from user-agent)
  outcome       TEXT,                        -- 'destination' | 'fallback' | 'inactive'
  ip_hash       TEXT,                        -- salted SHA-256, unique counting only
  visitor_token TEXT                         -- hash of one-time cookie value, if used
)

-- aggregates for fast dashboards; raw rows deleted after the retention window
scan_daily (
  code_id  INTEGER,
  day      TEXT,
  scans    INTEGER,
  uniques  INTEGER,
  fallbacks INTEGER,
  PRIMARY KEY (code_id, day)
)
```

Indexes: `scans(code_id, ts)`, `scans(ts)` (retention purge), `codes(slug)` (unique), `codes(campaign)`.

**Design notes**

- The raw IP is **never persisted**. It is used in-memory for a country lookup against a local GeoIP database (e.g. a MaxMind DB file on the server — no external calls), then discarded. `ip_hash` is a salted SHA-256 used only to estimate unique scanners.
- `visitor_token` stores only the **hash** of the one-time cookie value, scoped per code.

---

## 4. Redirect resolution flow — `GET /q/{slug}`

Evaluated in this order; first match wins:

1. **Unknown slug** → hosted 404 page.
2. **`active = 0`** → log scan with `outcome='inactive'` → fallback page.
3. **Timed URL:** now < `valid_from` or now > `valid_until` → log `outcome='fallback'` → fallback.
4. **Scan cap:** prior `outcome='destination'` scans for this code ≥ `scan_cap` → fallback.
5. **One-time per user:** if `one_time` and the request carries the one-time cookie whose hash matches a prior `destination` scan for this code → fallback. Otherwise the cookie is set on success.
6. **Success:** log `outcome='destination'`, set the one-time cookie if applicable, respond `302` to `destination`.

**Fallback page:** per-code `fallback_url` if set; otherwise a hosted default page ("This link has expired or has already been used"). The fallback is served from our own domain and carries the privacy-notice link.

**One-time semantics:** "one-time per user" means per *device/cookie*, not per human — one person with two phones gets two uses. True per-person identity would require login and is out of scope. This is the standard, GDPR-sane interpretation.

---

## 5. Timed / capped / one-time URLs — feature spec

| Feature | Config field | Behavior | Fallback |
|---|---|---|---|
| Timed URL | `valid_from`, `valid_until` | Outside the window → fallback | `fallback_url` or hosted default |
| Scan-limited URL | `scan_cap = N` | First N scans → destination, rest → fallback | same |
| One-time per user | `one_time = 1` | First scan per cookie → destination; repeats → fallback | same |
| Combinations | all together | Evaluated in the order of §4 | same |

The admin UI exposes these as optional fields on the code form. API: `PATCH /api/codes/{slug}`.

---

## 6. QR generation for print

- Encode **only** the short URL (`https://qr.example.com/q/{slug}`).
- **Error correction level H** (30 % recovery) so a center logo or slight print damage does not break scanning.
- Minimum printed size **2 cm × 2 cm**; quiet zone ≥ 4 modules; high contrast (dark on light).
- Export **SVG** for the print designer plus PNG at 300 dpi as fallback.
- Print the short human-readable URL beneath each code (books are read in places with no signal).

---

## 7. Statistics and dashboards

Per code and per campaign (aggregate over codes):

- Total scans, estimated unique scans (via `ip_hash` + `visitor_token`), fallback/expired counts.
- Scans over time (hourly/daily), top countries, device-class split.
- Bot filtering: exclude known crawler user-agents; alert on suspicious spikes.

Dashboards read `scan_daily` aggregates; drill-down reads raw `scans` within the retention window. Export: CSV/JSON.

---

## 8. GDPR compliance (built in)

**Controller / processor.** The operator is the controller. The VPS provider is a processor: sign its DPA and choose an EU region. No other sub-processors in v1 (GeoIP lookup is local).

**Legal basis.** Legitimate interest for strictly aggregate, non-identifying scan statistics. The one-time cookie is first-party, short-lived, and disclosed in the privacy notice.

**Data minimization (enforced in code, not by policy).**

- Raw IP never persisted; only `country`, `device_class`, and a salted `ip_hash` are stored.
- No persistent cross-code tracking; `visitor_token` is per-code and hashed.
- No profiling, no ad-tech, no data sales.

**Retention.** Raw `scans` rows: **90 days**, deleted by a scheduled job. `scan_daily` aggregates: kept indefinitely. The IP-hash salt is rotated whenever raw rows are purged.

**Transparency.** A one-line notice in the book near the QR codes plus a full privacy policy at a stable URL, linked from the fallback page and every destination we host.

**Data subject rights.** Access and erasure via a contact email. Because only hashes are stored, erasure means deleting matching scan rows. Documented process, 30-day response SLA.

**Security measures.**

- TLS everywhere (Caddy auto-HTTPS); the QR URL is always `https://`.
- Database on a private network / local socket; encrypted disk on the VPS.
- Admin authentication: salted password hashes, HttpOnly + SameSite session cookies, optional TOTP 2FA.
- Audit log of admin actions (who changed which destination, and when).
- Rate limiting on `/q/*`; monitoring for sticker-over attacks (sudden fallback spikes or anomalous foreign-country scans on a book code — printed codes can be covered by malicious stickers, so own the domain and watch for anomalies).

**International transfers.** All data stays in the EU. Any future non-EEA sub-processor requires EU-US Data Privacy Framework certification or SCCs plus a DPA.

**DPIA.** Assessed as not required for v1: no systematic monitoring of identifiable individuals, data minimized at ingest. Re-assess if login-based per-person tracking or ad integration is added.

**Breach response.** Documented procedure with 72-hour notification to the supervisory authority.

---

## 9. Admin API (authenticated)

```
POST   /api/codes                  create code (auto or given slug) + metadata
GET    /api/codes                  list; filter by campaign / active
GET    /api/codes/{slug}           detail incl. stats summary
PATCH  /api/codes/{slug}           change destination, timers, cap, one_time, active
DELETE /api/codes/{slug}           retire
GET    /api/codes/{slug}/stats     time series, countries, devices, outcomes
GET    /api/codes/{slug}/qr.svg    print-ready QR
```

---

## 10. Deployment and roadmap

**Deployment.** Single EU VPS (e.g. Hetzner / OVH). Docker Compose: `app` (FastAPI), `db` (SQLite file on a mounted volume, daily encrypted backups to EU object storage), `caddy` (TLS + reverse proxy). OS hardening, unattended security updates, uptime and error monitoring.

**Phases**

1. **v1:** redirect service + admin CRUD + stats + QR rendering + fallback page + GDPR baseline + timed/one-time/scan-cap fields (they are just columns and resolution order — cheap to ship now).
2. **v2:** CSV bulk import, campaign rollups, export.
3. **v3:** routing rules (device / geo / time-of-day), A/B splits, webhooks, team roles, public API, Postgres migration if needed.

---

## 11. Open decisions

1. One-time = per device/cookie (recommended) — confirmed in §4.
2. Fallback: hosted default page and optional per-code `fallback_url` — both supported.
3. Admin auth: password + optional TOTP (recommended) vs. SSO — decide at build time.
4. Code granularity: per-chapter codes vs. single back-cover code — the schema supports both; decide per book.

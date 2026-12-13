# fast-qr-manager

Self-hosted dynamic QR codes for print with redirect control, scan stats, and GDPR-safe analytics

## Quickstart

```bash
pip install .[dev]          # or: pip install -e .[dev]
pytest -q                   # run tests
ruff check .                # lint
uvicorn app.main:app --port 8000   # run locally
```

With Docker:

```bash
cp .env.example .env         # fill in secrets
docker compose up --build   # app + caddy, http://localhost
```

`GET /healthz` returns `{"status": "ok"}`. Design doc: [docs/design.md](docs/design.md).

## Print guidance

- Use `GET /api/codes/{slug}/qr.svg` (vector, preferred for print layout) or `GET /api/codes/{slug}/qr.png?scale=10` (300 DPI PNG fallback).
- Codes encode only the short redirect URL (`{BASE_URL}/q/{slug}`), with error correction level **H** (30% recovery) and a 4-module quiet zone.
- Print at least **2 cm × 2 cm** with high contrast (dark modules on a light background).
- Print the human-readable short URL beneath each QR code for readers in low-signal environments.

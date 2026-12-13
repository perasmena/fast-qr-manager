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

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import admin, admin_ui, jobs, migrations, qr_render, redirect, stats
from app.config import get_settings, warn_insecure_defaults
from app.db import get_connection

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
STATIC_DIR = Path(__file__).parent / "static"

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self';"
        " base-uri 'none'; form-action 'self'; object-src 'none'; frame-ancestors 'none'"
    ),
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = get_connection()
    try:
        migrations.apply_migrations(conn)
    finally:
        conn.close()
    thread, stop_event = jobs.start_jobs()
    try:
        yield
    finally:
        stop_event.set()
        thread.join(timeout=2)


def create_app() -> FastAPI:
    settings = get_settings()
    warn_insecure_defaults(settings)
    show_docs = settings.enable_docs or not settings.base_url.startswith("https://")
    app = FastAPI(
        title="fast-qr-manager",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if show_docs else None,
        redoc_url="/redoc" if show_docs else None,
        openapi_url="/openapi.json" if show_docs else None,
    )

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(redirect.router)
    app.include_router(admin.api_router)
    app.include_router(admin.web_router)
    app.include_router(admin_ui.router)
    app.include_router(qr_render.router)
    app.include_router(stats.router)

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers[key] = value
        if get_settings().base_url.startswith("https://"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        path = request.url.path
        if path in ("/admin", "/api") or path.startswith(("/admin/", "/api/")):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.get("/privacy", response_class=HTMLResponse)
    def privacy(request: Request) -> HTMLResponse:
        settings = get_settings()
        return templates.TemplateResponse(
            request,
            "privacy.html",
            {
                "privacy_contact_email": settings.privacy_contact_email,
                "controller_name": settings.controller_name,
            },
        )

    @app.exception_handler(404)
    async def not_found(request: Request, exc) -> HTMLResponse | JSONResponse:
        if request.url.path == "/api" or request.url.path.startswith("/api/"):
            detail = getattr(exc, "detail", "Not found")
            return JSONResponse({"detail": detail}, status_code=404)
        return HTMLResponse(
            "<h1>Not found</h1><p><a href='/privacy'>Privacy policy</a></p>",
            status_code=404,
        )

    return app


app = create_app()

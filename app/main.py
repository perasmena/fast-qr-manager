from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

from app import admin, qr_render, redirect, stats


def create_app() -> FastAPI:
    app = FastAPI(title="fast-qr-manager", version="0.1.0")

    app.include_router(redirect.router)
    app.include_router(admin.router)
    app.include_router(qr_render.router)
    app.include_router(stats.router)

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @app.get("/privacy", response_class=HTMLResponse)
    def privacy() -> HTMLResponse:
        return HTMLResponse(
            "<h1>Privacy policy</h1><p>Full policy is being prepared. "
            "We collect anonymous scan statistics only.</p>"
        )

    @app.exception_handler(404)
    async def not_found(request, exc) -> HTMLResponse:
        return HTMLResponse(
            "<h1>Not found</h1><p><a href='/privacy'>Privacy policy</a></p>",
            status_code=404,
        )

    return app


app = create_app()

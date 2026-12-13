import io

import segno
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from app import auth, repository
from app.config import get_settings
from app.db import get_connection

router = APIRouter(prefix="/api")

CACHE_HEADERS = {"Cache-Control": "private, max-age=300"}
PNG_PRINT_DPI = 300


def _qr_payload(slug: str) -> str:
    return f"{get_settings().base_url}/q/{slug}"


def _render(slug: str, kind: str, scale: int) -> bytes:
    qr = segno.make(_qr_payload(slug), error="h")
    buf = io.BytesIO()
    kwargs: dict = {"border": 4, "scale": scale}
    if kind == "svg":
        kwargs["xmldecl"] = False
    elif kind == "png":
        kwargs["dpi"] = PNG_PRINT_DPI
    qr.save(buf, kind=kind, **kwargs)
    return buf.getvalue()


@router.get("/codes/{slug}/qr.svg")
def qr_svg(slug: str, admin_user: str = Depends(auth.require_admin)):
    conn = get_connection()
    try:
        if repository.get_code_by_slug(conn, slug) is None:
            raise HTTPException(status_code=404, detail="code not found")
    finally:
        conn.close()
    return Response(content=_render(slug, "svg", 1), media_type="image/svg+xml", headers=CACHE_HEADERS)


@router.get("/codes/{slug}/qr.png")
def qr_png(slug: str, scale: int = 10, admin_user: str = Depends(auth.require_admin)):
    if not 1 <= scale <= 40:
        raise HTTPException(status_code=422, detail="scale must be 1..40")
    conn = get_connection()
    try:
        if repository.get_code_by_slug(conn, slug) is None:
            raise HTTPException(status_code=404, detail="code not found")
    finally:
        conn.close()
    return Response(content=_render(slug, "png", scale), media_type="image/png", headers=CACHE_HEADERS)

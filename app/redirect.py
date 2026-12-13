from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()


@router.get("/q/{slug}", response_class=HTMLResponse)
def redirect_slug(slug: str) -> HTMLResponse:
    return HTMLResponse(
        "<h1>Not found</h1><p>This QR code is unknown.</p>"
        '<p><a href="/privacy">Privacy policy</a></p>',
        status_code=404,
    )

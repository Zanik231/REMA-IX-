"""Media controllers: archived screenshots, ru09 photos and /media files."""

import logging
import re

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response

from ..services.media import (
    PhotoQueueFull,
    listing_photos,
    media_content_type,
    read_screenshot,
    resolve_media_file,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["media"])
files_router = APIRouter(prefix="/media", tags=["media"])

PHOTO_ID = re.compile(r"\d{1,12}")
SCREENSHOT_ID = re.compile(r"\d{1,100}")


@router.get("/listing-photos", response_model=list[str])
async def photos(id: str | None = Query(default=None), source: str = Query(default='ru09')):
    """Return up to ten archived photo URLs for a listing."""
    if not id or not PHOTO_ID.fullmatch(id) or source not in ('ru09', 'cian', 'avito'):
        return JSONResponse(status_code=400, content=[])
    try:
        return await listing_photos(id, source)
    except PhotoQueueFull:
        logger.warning("Listing photos queue is full")
        return JSONResponse(status_code=502, content=[])
    except Exception as error:
        # An unavailable upstream listing is an expected outcome, not a crash.
        logger.warning("Listing photos unavailable for id=%s: %s", id, error)
        return JSONResponse(status_code=502, content=[])


def _screenshot_response(identifier: str | None, head: bool, source: str = 'ru09') -> Response:
    if not identifier or not SCREENSHOT_ID.fullmatch(identifier) or source not in ('ru09', 'cian', 'avito'):
        return JSONResponse(status_code=400, content=None)
    image = read_screenshot(identifier, source)
    if image is None:
        return JSONResponse(status_code=404, content=None)

    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"}
    if head:
        headers["Content-Length"] = str(len(image))
        return Response(status_code=200, media_type="image/png", headers=headers)
    return Response(content=image, media_type="image/png", headers=headers)


@router.get("/listing-screenshot")
def listing_screenshot(id: str | None = Query(default=None), source: str = Query(default='ru09')):
    return _screenshot_response(id, head=False, source=source)


@router.head("/listing-screenshot")
def listing_screenshot_head(id: str | None = Query(default=None), source: str = Query(default='ru09')):
    return _screenshot_response(id, head=True, source=source)


@files_router.get("/{file_path:path}")
def media_file(file_path: str):
    path = resolve_media_file(file_path)
    if path is None:
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type=media_content_type(path))

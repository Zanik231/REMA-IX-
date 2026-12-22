"""Media controllers: archived screenshots, listing photos and /media files."""

import logging
import re

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response

from ..services.media import (
    PhotoQueueFull,
    listing_photos,
    media_content_type,
    find_screenshot,
    history_screenshot,
    resolve_media_file,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["media"])
files_router = APIRouter(prefix="/media", tags=["media"])

PHOTO_ID = re.compile(r"\d{1,32}")
SCREENSHOT_ID = re.compile(r"\d{1,100}")


@router.get("/listing-photos", response_model=list[str])
async def photos(
    id: str | None = Query(default=None),
    source: str | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=10),
):
    """Return up to 10 photo URLs for a listing."""
    if not id or not PHOTO_ID.fullmatch(id):
        return JSONResponse(status_code=400, content=[])
    try:
        return await listing_photos(id, source=source, limit=limit)
    except PhotoQueueFull:
        logger.warning("Listing photos queue is full")
        return JSONResponse(status_code=502, content=[])
    except Exception as error:
        logger.warning("Listing photos unavailable for id=%s: %s", id, error)
        return JSONResponse(status_code=502, content=[])


def _screenshot_response(
    identifier: str | None, source: str | None, head: bool, history_id: int | None = None
) -> Response:
    if not identifier or not SCREENSHOT_ID.fullmatch(identifier):
        return JSONResponse(status_code=400, content=None)
    captured_at = None
    if history_id is not None:
        result = history_screenshot(identifier, source, history_id)
        path, captured_at = result if result else (None, None)
    else:
        path = find_screenshot(identifier, source)
    if path is None:
        return JSONResponse(status_code=404, content=None)
    content_type = media_content_type(path) or "image/png"

    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"}
    if captured_at:
        headers["X-Screenshot-Captured-At"] = str(captured_at)
    if head:
        headers["Content-Length"] = str(path.stat().st_size)
        return Response(status_code=200, media_type=content_type, headers=headers)
    return FileResponse(path, media_type=content_type, headers=headers)


@router.get("/listing-screenshot")
def listing_screenshot(
    id: str | None = Query(default=None),
    source: str | None = Query(default=None),
    history_id: int | None = Query(default=None, ge=1),
):
    return _screenshot_response(id, source, head=False, history_id=history_id)


@router.head("/listing-screenshot")
def listing_screenshot_head(
    id: str | None = Query(default=None),
    source: str | None = Query(default=None),
    history_id: int | None = Query(default=None, ge=1),
):
    return _screenshot_response(id, source, head=True, history_id=history_id)


@files_router.get("/{file_path:path}")
def media_file(file_path: str):
    path = resolve_media_file(file_path)
    if path is None:
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type=media_content_type(path))

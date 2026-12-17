"""Filter reference data controller."""

import logging

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from ..repositories.listings import fetch_listing_rows
from ..schemas.filters import MetaFilters
from ..services import cache
from ..services.listings import (
    DB_ERROR_MESSAGE,
    build_meta_filters,
    normalize_rows,
    normalize_section,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["meta"])


@router.get("/meta/filters", response_model=MetaFilters)
def meta_filters(section: str = Query(default="land")):
    """Return district/region/VRI/condition reference lists for a section."""
    sec = normalize_section(section or "land")
    try:
        return cache.get_or_set(
            f"meta:{sec}",
            30.0,
            lambda: build_meta_filters(
                normalize_rows(fetch_listing_rows(active_only=True, section=sec)),
                sec,
            ),
        )
    except Exception:
        logger.exception("Meta filters: request failed")
        return JSONResponse(status_code=503, content={"message": DB_ERROR_MESSAGE})
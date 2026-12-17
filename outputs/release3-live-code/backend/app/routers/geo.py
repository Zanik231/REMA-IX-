"""Geocoding controller: address suggestions for radius search."""

import logging
from typing import Any

from fastapi import APIRouter, Query

from ..services.auth import ServiceHttpError
from ..services.geocoder import geocode_suggestions

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/geo", tags=["geo"])


@router.get("/suggest")
def suggest(
    q: str = Query(min_length=3, max_length=255),
    limit: int = Query(default=5, ge=1, le=10),
) -> list[dict[str, Any]]:
    """Return address suggestions ``[{displayName, lat, lon}]``."""
    try:
        return geocode_suggestions(q, limit=limit)
    except ServiceHttpError:
        raise
    except Exception:
        logger.exception("Address suggestions failed for %r", q)
        return []

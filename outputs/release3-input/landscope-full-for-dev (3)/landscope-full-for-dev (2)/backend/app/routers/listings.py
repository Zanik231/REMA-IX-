"""Land listings controller (filter, sort, paginate)."""

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ..repositories.listings import fetch_listing_rows
from ..schemas.listings import ListingPage, ListingQuery
from ..services.auth import ServiceHttpError
from ..services.geocoder import resolve_center
from ..services.listings import (
    DB_ERROR_MESSAGE,
    build_listings,
    normalize_rows,
    normalize_section,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["listings"])


def _as_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@router.post("/listings", response_model=ListingPage)
def listings(form: ListingQuery | None = None):
    data = form.model_dump() if form is not None else {}
    sec = normalize_section(data.get("section") or "land")
    try:
        lat, lon, radius_km, center = resolve_center(
            _as_float(data.get("lat")),
            _as_float(data.get("lon")),
            data.get("addressQuery"),
            _as_float(data.get("radiusKm")),
            data.get("radiusMeters"),
        )
        rows = normalize_rows(
            fetch_listing_rows(
                active_only=True,
                section=sec,
                operation=data.get("operation"),
                region=data.get("region"),
                district=data.get("district"),
                vri=data.get("vri"),
                condition=data.get("condition"),
                lat=lat,
                lon=lon,
                radius_km=radius_km,
            )
        )
        page = build_listings(rows, data, sec)
        page["center"] = center
        return page
    except ServiceHttpError:
        raise
    except Exception:
        logger.exception("Listings: request failed")
        return JSONResponse(status_code=503, content={"message": DB_ERROR_MESSAGE})
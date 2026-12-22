"""Commercial catalogue controller."""

import logging

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from ..repositories.listings import fetch_listing_rows
from ..schemas.listing import Listing
from ..schemas.listings import ListingPage, ListingQuery
from ..services import cache
from ..services.auth import ServiceHttpError
from ..services.geocoder import resolve_center
from ..services.listings import (
    DB_ERROR_MESSAGE,
    build_catalog,
    build_catalog_search,
    normalize_rows,
    normalize_section,
    paginate_catalog,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["catalog"])

MAX_RADIUS_KM = 500.0


def _as_float(value: float | str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _validate_geo(
    lat: float | None,
    lon: float | None,
    radius_km: float | None,
    radius_meters: float | None = None,
    address_query: str | None = None,
) -> None:
    address = (address_query or "").strip()
    if (lat is None) != (lon is None):
        raise HTTPException(
            status_code=422, detail="lat и lon должны передаваться только парой."
        )
    if lat is not None and not -90.0 <= lat <= 90.0:
        raise HTTPException(
            status_code=422, detail="lat должен быть в диапазоне от -90 до 90."
        )
    if lon is not None and not -180.0 <= lon <= 180.0:
        raise HTTPException(
            status_code=422, detail="lon должен быть в диапазоне от -180 до 180."
        )
    if radius_km is not None and radius_meters is not None:
        raise HTTPException(
            status_code=422,
            detail="Нельзя одновременно передавать radiusKm и radiusMeters.",
        )
    if radius_km is not None:
        if not 0.0 < radius_km <= MAX_RADIUS_KM:
            raise HTTPException(
                status_code=422,
                detail="radiusKm должен быть больше 0 и не больше 500.",
            )
    if radius_km is not None or radius_meters is not None:
        if (lat is None or lon is None) and not address:
            raise HTTPException(
                status_code=422,
                detail="Для поиска по радиусу укажите lat+lon или addressQuery.",
            )


def _form_from_query(
    *,
    operation: str | None,
    region: str | None,
    district: str | None,
    min_area: float | None,
    max_area: float | None,
    min_price: float | None,
    max_price: float | None,
    min_price_per_unit: float | None,
    max_price_per_unit: float | None,
    search: str | None,
    sort: str | None,
) -> dict[str, object]:
    return {
        "operation": operation,
        "region": region,
        "district": district,
        "minArea": min_area,
        "maxArea": max_area,
        "minPrice": min_price,
        "maxPrice": max_price,
        "minPricePerUnit": min_price_per_unit,
        "maxPricePerUnit": max_price_per_unit,
        "search": search,
        "sort": sort,
    }


@router.get("/catalog/commercial", response_model=list[Listing])
def commercial_catalog(
    section: str = Query(default="commercial"),
    lat: float | None = Query(default=None, ge=-90, le=90),
    lon: float | None = Query(default=None, ge=-180, le=180),
    radius_km: float | None = Query(default=None, alias="radiusKm", gt=0, le=500),
    radius_meters: float | None = Query(
        default=None, alias="radiusMeters", ge=50, le=500000
    ),
    address_query: str | None = Query(
        default=None, alias="addressQuery", min_length=3, max_length=255
    ),
    operation: str | None = Query(default=None),
    region: str | None = Query(default=None),
    district: str | None = Query(default=None),
    min_area: float | None = Query(default=None, alias="minArea"),
    max_area: float | None = Query(default=None, alias="maxArea"),
    min_price: float | None = Query(default=None, alias="minPrice"),
    max_price: float | None = Query(default=None, alias="maxPrice"),
    min_price_per_unit: float | None = Query(
        default=None, alias="minPricePerUnit"
    ),
    max_price_per_unit: float | None = Query(
        default=None, alias="maxPricePerUnit"
    ),
    search: str | None = Query(default=None),
    sort: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=5000),
    offset: int | None = Query(default=None, ge=0),
):
    """Return active listings for a catalogue section (commercial by default).

    Without query parameters the legacy 30-second TTL cache path is used. Any
    filter, pagination or geo parameter switches to a server-side search; with
    ``lat``/``lon`` the database calculates PostGIS distances and, optionally,
    filters by ``radiusKm``.
    """
    sec = normalize_section(section or "commercial")
    _validate_geo(lat, lon, radius_km, radius_meters, address_query)

    form = _form_from_query(
        operation=operation,
        region=region,
        district=district,
        min_area=min_area,
        max_area=max_area,
        min_price=min_price,
        max_price=max_price,
        min_price_per_unit=min_price_per_unit,
        max_price_per_unit=max_price_per_unit,
        search=search,
        sort=sort,
    )
    has_search = any(
        value is not None and value != ""
        for value in (
            lat,
            lon,
            radius_km,
            radius_meters,
            address_query,
            limit,
            offset,
            *form.values(),
        )
    )

    try:
        if not has_search:
            return cache.get_or_set(
                f"catalog:{sec}",
                30.0,
                lambda: build_catalog(
                    normalize_rows(
                        fetch_listing_rows(
                            active_only=True,
                            section=sec,
                            include_commercial_land=(sec == "commercial"),
                        )
                    ),
                    sec,
                ),
            )

        lat, lon, radius_km, _center = resolve_center(
            lat, lon, address_query, radius_km, radius_meters
        )

        rows = fetch_listing_rows(
            active_only=True,
            section=sec,
            include_commercial_land=(sec == "commercial"),
            operation=operation,
            region=region,
            district=district,
            lat=lat,
            lon=lon,
            radius_km=radius_km,
        )
        items = build_catalog_search(rows, form, sec)
        if offset:
            items = items[offset:]
        if limit is not None:
            items = items[:limit]
        return items
    except ServiceHttpError:
        raise
    except Exception:
        logger.exception("Commercial catalogue: request failed")
        return JSONResponse(status_code=503, content={"message": DB_ERROR_MESSAGE})


@router.post("/catalog/commercial/search", response_model=ListingPage)
def commercial_search(payload: ListingQuery):
    """Paginated server-side commercial search with optional radius filter."""
    sec = normalize_section(payload.section or "commercial")
    lat = _as_float(payload.lat)
    lon = _as_float(payload.lon)
    radius_km = _as_float(payload.radiusKm)
    _validate_geo(
        lat, lon, radius_km, payload.radiusMeters, payload.addressQuery
    )
    lat, lon, radius_km, center = resolve_center(
        lat, lon, payload.addressQuery, radius_km, payload.radiusMeters
    )

    form = payload.model_dump()
    try:
        rows = fetch_listing_rows(
            active_only=True,
            section=sec,
            include_commercial_land=(sec == "commercial"),
            operation=payload.operation,
            region=payload.region,
            district=payload.district,
            lat=lat,
            lon=lon,
            radius_km=radius_km,
        )
        items = build_catalog_search(rows, form, sec)
        page = paginate_catalog(items, form)
        page["center"] = center
        return page
    except ServiceHttpError:
        raise
    except Exception:
        logger.exception("Commercial catalogue search: request failed")
        return JSONResponse(status_code=503, content={"message": DB_ERROR_MESSAGE})

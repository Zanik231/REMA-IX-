"""Address geocoding for Avito-style radius search.

Primary source is OpenStreetMap Nominatim. Results are cached for 24 hours
through :mod:`app.services.cache`. If Nominatim is unreachable or returns no
matches, the local PostgreSQL address table is searched as a fallback.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from ..db import fetch_all
from . import cache
from .auth import ServiceHttpError

logger = logging.getLogger(__name__)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_USER_AGENT = "LandScope/1.0"
NOMINATIM_TIMEOUT_SECONDS = 5.0
GEO_CACHE_TTL_SECONDS = 24 * 60 * 60.0
GEO_CACHE_PREFIX = "geo:"

MIN_QUERY_LENGTH = 3
MAX_QUERY_LENGTH = 255

_ADDRESS_NOT_FOUND = (
    "Адрес не найден. Уточните улицу/дом или укажите точку на карте."
)


def _normalize_query(query: str) -> str:
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    return cleaned


def _cache_key(query: str, limit: int) -> str:
    return f"{GEO_CACHE_PREFIX}nominatim:{query.casefold()}:{limit}"


def _fetch_nominatim(query: str, limit: int) -> list[dict[str, Any]]:
    """Perform the HTTP call; separated so tests can monkeypatch it."""
    response = httpx.get(
        NOMINATIM_URL,
        params={
            "q": query,
            "format": "jsonv2",
            "countrycodes": "ru",
            "limit": limit,
        },
        headers={"User-Agent": NOMINATIM_USER_AGENT},
        timeout=NOMINATIM_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    payload = response.json()
    return payload if isinstance(payload, list) else []


def _serialize_nominatim(payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        try:
            lat = float(item["lat"])
            lon = float(item["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        display_name = str(item.get("display_name") or "").strip()
        if not display_name:
            display_name = f"{lat:.5f}, {lon:.5f}"
        results.append({"displayName": display_name, "lat": lat, "lon": lon})
    return results


def _search_local_addresses(query: str, limit: int) -> list[dict[str, Any]]:
    tokens = [token for token in re.split(r"[\s,]+", query) if len(token) >= 2]
    if not tokens:
        return []

    conditions = []
    params: list[Any] = []
    for token in tokens[:8]:
        conditions.append("search_text ILIKE %s")
        params.append(f"%{token}%")

    sql = f"""
        WITH candidates AS (
            SELECT
                concat_ws(', ',
                    NULLIF(r.name, ''),
                    NULLIF(d.name, ''),
                    NULLIF(s.name, ''),
                    NULLIF(a.street, ''),
                    NULLIF(a.house_number, '')
                ) AS display_name,
                COALESCE(
                    p.latitude::float8,
                    NULLIF(to_jsonb(a)->>'latitude', '')::numeric::float8
                ) AS latitude,
                COALESCE(
                    p.longitude::float8,
                    NULLIF(to_jsonb(a)->>'longitude', '')::numeric::float8
                ) AS longitude,
                concat_ws(' ',
                    r.name, d.name, s.name, a.street, a.house_number,
                    a.microdistrict_or_zone
                ) AS search_text
            FROM public.address a
            LEFT JOIN public.settlement s ON s.id_settlement = a.id_settlement
            LEFT JOIN public.district_or_okrug d
                   ON d.id_district_or_okrug = s.id_district_or_okrug
            LEFT JOIN public.region r ON r.id_region = d.id_region
            LEFT JOIN LATERAL (
                SELECT latitude, longitude
                FROM public.object_profile op
                WHERE op.id_address = a.id_address
                  AND op.latitude IS NOT NULL
                  AND op.longitude IS NOT NULL
                ORDER BY op.id_profile
                LIMIT 1
            ) p ON TRUE
        )
        SELECT display_name, latitude, longitude
        FROM candidates
        WHERE latitude IS NOT NULL
          AND longitude IS NOT NULL
          AND {' AND '.join(conditions)}
        LIMIT %s
    """
    params.append(limit)

    try:
        rows = fetch_all(sql, params)
    except Exception:
        logger.exception("Local address fallback failed for %r", query)
        return []

    results: list[dict[str, Any]] = []
    for row in rows:
        display_name = str(row.get("display_name") or "").strip()
        if not display_name:
            continue
        results.append(
            {
                "displayName": display_name,
                "lat": float(row["latitude"]),
                "lon": float(row["longitude"]),
            }
        )
    return results


def geocode_suggestions(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Return up to ``limit`` geocoding suggestions for ``query``.

    Each item has ``displayName``, ``lat`` and ``lon``. Nominatim results are
    cached for 24 hours; failures fall back to the local address table.
    """
    normalized = _normalize_query(query)
    if not MIN_QUERY_LENGTH <= len(normalized) <= MAX_QUERY_LENGTH:
        raise ServiceHttpError(
            422, "Адрес должен содержать от 3 до 255 символов."
        )

    safe_limit = max(1, min(int(limit or 5), 10))
    key = _cache_key(normalized, safe_limit)

    def loader() -> list[dict[str, Any]]:
        try:
            payload = _fetch_nominatim(normalized, safe_limit)
        except (httpx.HTTPError, ValueError):
            logger.warning("Nominatim request failed for %r", normalized, exc_info=True)
            payload = []

        results = _serialize_nominatim(payload)
        if results:
            return results

        local = _search_local_addresses(normalized, safe_limit)
        if local:
            return local

        return []

    return cache.get_or_set(key, GEO_CACHE_TTL_SECONDS, loader)


def _display_name(
    lat: float, lon: float, address_query: str | None
) -> str:
    if address_query and address_query.strip():
        return address_query.strip()
    return f"{lat:.5f}, {lon:.5f}"


def resolve_center(
    lat: float | None,
    lon: float | None,
    address_query: str | None,
    radius_km: float | None,
    radius_meters: float | None,
) -> tuple[float | None, float | None, float | None, dict[str, Any] | None]:
    """Resolve a search centre and radius.

    Returns ``(lat, lon, radius_km, center)``. ``radiusMeters`` is converted
    to kilometres only when ``radiusKm`` is absent. An address is geocoded
    when no coordinates were supplied. ``center`` is only returned when a
    radius is active, and has the shape
    ``{"lat", "lon", "displayName", "radiusKm"}``.
    """
    resolved_radius = radius_km
    if resolved_radius is None and radius_meters is not None:
        resolved_radius = float(radius_meters) / 1000.0

    query = (address_query or "").strip()
    has_point = lat is not None and lon is not None

    if resolved_radius is None:
        # No radius: a plain filter search does not need a centre.
        return lat, lon, None, None

    if not has_point:
        if not query:
            raise ServiceHttpError(
                422, "Для поиска по радиусу укажите lat+lon или addressQuery."
            )
        suggestions = geocode_suggestions(query, limit=1)
        if not suggestions:
            raise ServiceHttpError(404, _ADDRESS_NOT_FOUND)
        first = suggestions[0]
        lat = float(first["lat"])
        lon = float(first["lon"])
        display_name = first["displayName"]
    else:
        display_name = _display_name(lat, lon, query)

    center = {
        "lat": lat,
        "lon": lon,
        "displayName": display_name,
        "radiusKm": resolved_radius,
    }
    return lat, lon, resolved_radius, center

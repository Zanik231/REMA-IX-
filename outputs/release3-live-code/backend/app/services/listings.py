"""Business logic for listing normalisation, filtering and pagination."""

from __future__ import annotations

import math
import re
from typing import Any, Iterable

LAND_UNITS = {"sotka": 100.0, "sot": 100.0, "hectare": 10000.0, "ha": 10000.0}
SECTIONS = ("commercial", "residential", "structures")
SEGMENT_PATTERNS = {
    "commercial": re.compile(r"^коммерч", re.IGNORECASE),
    "residential": re.compile(r"^жил", re.IGNORECASE),
    "structures": re.compile(r"^сооруж", re.IGNORECASE),
}
LAND_TYPE_PATTERN = re.compile(r"^земельн", re.IGNORECASE)
SORTS: dict[str, tuple[str, int]] = {
    "price-asc": ("pricePerUnit", 1),
    "price-desc": ("pricePerUnit", -1),
    "area-asc": ("area", 1),
    "area-desc": ("area", -1),
}
SEARCH_FIELDS = ("title", "address", "cadastralNumber")
DB_ERROR_MESSAGE = (
    "Не удалось загрузить данные PostgreSQL. "
    "Подробности в логах контейнера backend."
)


def to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _round_opt(value: float | None, digits: int) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _to_int(value: Any, default: int) -> int:
    number = to_float(value)
    return default if number is None else int(number)


def _clean(value: Any) -> str:
    return str(value or "").strip()


def is_land_row(object_type: Any, object_view: Any) -> bool:
    return _clean(object_view) == "Земля" or bool(
        LAND_TYPE_PATTERN.match(_clean(object_type))
    )


def normalize_section(value: Any) -> str:
    return value if value in SECTIONS else "land"


def normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    object_type = row.get("objectType") or ""
    object_view = row.get("objectView") or ""
    land = is_land_row(object_type, object_view)

    raw_area = to_float(row.get("area"))
    # object_profile.total_area is already normalised to square metres in DB.
    square_metres = (
        raw_area
        if raw_area is not None and raw_area > 0
        else None
    )
    raw_norm_area = (
        None
        if square_metres is None
        else square_metres / (100.0 if land else 1.0)
    )
    area = _round_opt(raw_norm_area, 4)

    operation = row.get("operation")
    external_id = _clean(row.get("externalId"))
    history_source = {"ру09":"ru09", "ru09":"ru09", "циан":"cian", "cian":"cian", "авито":"avito", "avito":"avito"}.get(_clean(row.get("source")).lower())
    history: list[dict[str, Any]] = []
    for entry in row.get("history") or []:
        if not isinstance(entry, dict):
            continue
        amount = to_float(entry.get("amount"))
        price = amount if entry.get("basis") == "total" and amount is not None else None
        if operation == "rent" and price is not None:
            period = entry.get("period")
            if period == "year":
                price = price / 12.0
            elif period and period != "month":
                price = None
        price = _round_opt(price, 2)
        unit = None
        if raw_norm_area and price is not None and price >= 0:
            candidate = price / raw_norm_area
            if math.isfinite(candidate):
                unit = _round_opt(candidate, 2)
        screenshot_url = entry.get("screenshotUrl")
        history_id = entry.get("id")
        if (not screenshot_url or history_source == "cian") and external_id.isascii() and external_id.isdigit() and history_source and history_id:
            screenshot_url = f"/api/listing-screenshot?id={external_id}&source={history_source}&history_id={history_id}"
        elif history_source == "cian":
            screenshot_url = None
        candidates = [screenshot_url] if screenshot_url else []
        if history and price is not None and (history[-1]["price"], history[-1]["unit"]) == (price, unit):
            # The database remains an observation log. The UI shows changes:
            # keep the earliest date of a consecutive unchanged-price run.
            previous = history[-1]
            previous["date"] = entry.get("date")
            previous["screenshotCandidates"] = list(dict.fromkeys(candidates + previous["screenshotCandidates"]))
            previous["screenshotUrl"] = next(iter(previous["screenshotCandidates"]), None)
        else:
            history.append({"date": entry.get("date"), "price": price, "unit": unit,
                            "screenshotUrl": screenshot_url, "screenshotCandidates": candidates})

    price = history[0]["price"] if history else None
    unit = history[0]["unit"] if history else None

    external_id = _clean(row.get("externalId"))
    source = row.get("source")
    source_slug = {
        "ру09": "ru09",
        "ru09": "ru09",
        "авито": "avito",
        "avito": "avito",
        "циан": "cian",
        "cian": "cian",
    }.get(_clean(source).lower())
    archived_screenshot_url = (
        f"/api/listing-screenshot?id={external_id}&source={source_slug}"
        if source_slug and re.fullmatch(r"\d{1,100}", external_id)
        else None
    )

    locality = row.get("locality")
    street = row.get("street")
    house = row.get("house")
    district = row.get("district")
    latitude = to_float(row.get("latitude"))
    longitude = to_float(row.get("longitude"))
    distance_m = to_float(row.get("distanceMeters"))

    return {
        "id": str(row.get("id")),
        "externalId": external_id or None,
        "title": row.get("title") or object_type,
        "description": row.get("description"),
        "operation": operation,
        "sourceUrl": row.get("sourceUrl"),
        "datePublished": row.get("datePublished"),
        "active": row.get("active"),
        "floor": row.get("floor"),
        "exposure": to_float(row.get("exposure")),
        "area": area,
        "sourceAreaUnit": row.get("sourceAreaUnit"),
        "cadastralNumber": row.get("cadastralNumber"),
        "latitude": latitude,
        "longitude": longitude,
        "ceiling": to_float(row.get("ceiling")),
        "objectForm": row.get("objectForm"),
        "photos": row.get("photos"),
        "screenshotUrl": row.get("screenshotUrl"),
        "objectType": object_type,
        "objectView": object_view,
        "source": source,
        "region": row.get("region"),
        "district": district,
        "locality": locality,
        "street": street,
        "house": house,
        "floors": row.get("floors"),
        "year": row.get("year"),
        "condition": row.get("condition"),
        "hasNds": row.get("hasNds"),
        "vri": row.get("vri"),
        "separateEntrance": row.get("separateEntrance"),
        "wallMaterial": row.get("wallMaterial"),
        "hasBathroom": row.get("hasBathroom"),
        "history": history,
        "isLand": land,
        "areaUnit": "сотка" if land else "м²",
        "archivedScreenshotUrl": archived_screenshot_url,
        "pricePerUnit": unit,
        "unit": unit,
        "settlement": locality,
        "published": row.get("datePublished"),
        "link": row.get("sourceUrl"),
        "address": ", ".join(
            str(part) for part in (locality, street, house) if part
        )
        or district
        or "",
        "point": (
            [latitude, longitude]
            if latitude is not None and longitude is not None
            else None
        ),
        "price": price,
        "distanceMeters": _round_opt(distance_m, 2),
        "distanceKm": _round_opt(distance_m / 1000.0, 2) if distance_m is not None else None,
    }


def normalize_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [normalize_row(row) for row in rows]


def in_segment(row: dict[str, Any], section: str) -> bool:
    if section == "land":
        return bool(row.get("isLand"))
    if row.get("isLand"):
        return False
    pattern = SEGMENT_PATTERNS[section]
    return bool(pattern.match(_clean(row.get("objectView"))))


def _same(value: Any, filter_value: Any) -> bool:
    if not filter_value or filter_value == "all":
        return True
    return _clean(value).lower() == _clean(filter_value).lower()


def _first(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


def _within(value: Any, minimum: Any, maximum: Any) -> bool:
    if minimum is None and maximum is None:
        return True
    number = to_float(value)
    if number is None:
        return False
    low = to_float(minimum)
    high = to_float(maximum)
    if (minimum is not None and low is None) or (maximum is not None and high is None):
        return False
    return (low is None or number >= low) and (high is None or number <= high)


def filter_rows(rows: Iterable[dict[str, Any]], form: dict[str, Any]) -> list[dict[str, Any]]:
    search = str(form.get("search") or "").lower()
    result: list[dict[str, Any]] = []
    for row in rows:
        if not (
            _same(row.get("region"), form.get("region"))
            and _same(row.get("district"), form.get("district"))
            and _same(row.get("operation"), form.get("operation"))
            and _same(row.get("vri"), form.get("vri"))
            and _same(row.get("condition"), form.get("condition"))
            and _same(row.get("categoryLand"), form.get("categoryLand"))
            and _within(
                row.get("area"),
                _first(form.get("minArea"), form.get("areaFrom")),
                _first(form.get("maxArea"), form.get("areaTo")),
            )
            and _within(
                row.get("pricePerUnit"),
                _first(form.get("minPricePerUnit"), form.get("priceFrom")),
                _first(form.get("maxPricePerUnit"), form.get("priceTo")),
            )
            and _within(row.get("price"), form.get("minPrice"), form.get("maxPrice"))
            and _within(row.get("floor"), form.get("minFloor"), form.get("maxFloor"))
            and _within(row.get("floors"), form.get("minFloors"), form.get("maxFloors"))
            and _within(row.get("year"), form.get("minYear"), form.get("maxYear"))
            and _within(
                row.get("ceiling"), form.get("minCeiling"), form.get("maxCeiling")
            )
        ):
            continue
        if search:
            haystack = " ".join(_clean(row.get(key)) for key in SEARCH_FIELDS).lower()
            if search not in haystack:
                continue
        result.append(row)
    return result


def _sort_rows(rows: list[dict[str, Any]], sort: Any) -> None:
    rule = SORTS.get(sort) if isinstance(sort, str) else None
    if not rule:
        return
    field, direction = rule

    def key(row: dict[str, Any]) -> tuple[bool, float]:
        value = row.get(field)
        if value is None:
            return True, 0.0
        number = float(value)
        return False, number if direction == 1 else -number

    rows.sort(key=key)


def build_listings(
    rows: Iterable[dict[str, Any]], form: dict[str, Any], section: str
) -> dict[str, Any]:
    active = [row for row in rows if row.get("active") is True]
    filtered = filter_rows(
        (row for row in active if in_segment(row, section)), form
    )
    _sort_rows(filtered, form.get("sort"))

    size = _to_int(form.get("pageSize"), 12) or 12
    size = max(1, min(100, size))
    page = _to_int(form.get("page"), 1) or 1
    page = max(1, page)

    total = len(filtered)
    return {
        "total": total,
        "pages": math.ceil(total / size),
        "items": filtered[(page - 1) * size : page * size],
    }


def _commercial_land(row: dict[str, Any]) -> dict[str, Any]:
    area = row.get("area")
    unit = row.get("unit")
    converted = dict(row)
    converted["area"] = _round_opt(area * 100, 4) if area is not None else None
    converted["areaUnit"] = "м²"
    converted["unit"] = _round_opt(unit / 100, 2) if unit is not None else None
    converted["pricePerUnit"] = converted["unit"]
    converted["history"] = [
        {
            **entry,
            "unit": (
                _round_opt(entry["unit"] / 100, 2)
                if isinstance(entry, dict) and entry.get("unit") is not None
                else None
            ),
        }
        for entry in row.get("history") or []
    ]
    return converted


def build_catalog(
    rows: Iterable[dict[str, Any]], section: str
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        if row.get("active") is not True:
            continue
        land_in_commercial = (
            section == "commercial"
            and bool(row.get("isLand"))
            and SEGMENT_PATTERNS["commercial"].match(_clean(row.get("objectView")))
        )
        if not (in_segment(row, section) or land_in_commercial):
            continue
        result.append(
            _commercial_land(row)
            if section == "commercial" and row.get("isLand")
            else row
        )
    return result


def build_catalog_search(
    rows: Iterable[dict[str, Any]], form: dict[str, Any], section: str
) -> list[dict[str, Any]]:
    """Filter an already radius-scoped result set and keep catalogue semantics.

    SQL ordering (distance, then publication date) is preserved unless the
    caller explicitly requested one of the supported sorts.
    """
    catalog_items = build_catalog(normalize_rows(rows), section)
    filtered = filter_rows(catalog_items, form)
    _sort_rows(filtered, form.get("sort"))
    return filtered


def paginate_catalog(
    items: list[dict[str, Any]], form: dict[str, Any]
) -> dict[str, Any]:
    size = _to_int(form.get("pageSize"), 12) or 12
    size = max(1, min(100, size))
    page = _to_int(form.get("page"), 1) or 1
    page = max(1, page)
    total = len(items)
    return {
        "total": total,
        "pages": math.ceil(total / size),
        "items": items[(page - 1) * size : page * size],
    }


def _ru_key(value: str) -> str:
    return value.casefold().replace("ё", "е")


def build_meta_filters(
    rows: Iterable[dict[str, Any]], section: str
) -> dict[str, Any]:
    scoped = [
        row for row in rows if row.get("active") is True and in_segment(row, section)
    ]

    def values(key: str) -> list[str]:
        unique = {row[key] for row in scoped if row.get(key)}
        return sorted(unique, key=lambda item: _ru_key(str(item)))

    locations: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any]] = set()
    for row in scoped:
        pair = (row.get("region"), row.get("district"))
        if pair in seen:
            continue
        seen.add(pair)
        locations.append({"region": pair[0], "district": pair[1]})

    return {
        "districts": values("district"),
        "regions": values("region"),
        "categories": values("categoryLand"),
        "vri": values("vri"),
        "conditions": values("condition"),
        "locations": locations,
    }


def clean_unit_prices(values: Iterable[Any], k: float = 2.0) -> list[float]:
    """Keep positive finite unit prices and filter extreme log-scale outliers for stats."""
    pos = sorted(
        float(v)
        for v in values
        if v is not None and not isinstance(v, bool) and math.isfinite(float(v)) and float(v) > 0
    )
    if len(pos) < 8:
        return pos
    logs = [math.log10(v) for v in pos]
    n = len(logs)
    q1 = logs[n // 4]
    q3 = logs[(3 * n) // 4]
    iqr = q3 - q1
    if iqr <= 0:
        return pos
    lo = 10.0 ** (q1 - k * iqr)
    hi = 10.0 ** (q3 + k * iqr)
    cleaned = [v for v in pos if lo <= v <= hi]
    return cleaned if cleaned else pos

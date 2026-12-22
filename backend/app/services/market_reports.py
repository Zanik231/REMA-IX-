"""Business logic for POST /api/report/calculate.

A faithful port of ``report()`` from the reference server.cjs: period
validation, year-over-year history, monthly/quarterly buckets and area
segmentation. Statistics only consider rows with a finite ``pricePerUnit``,
while ``announcementCount`` counts every row in the bucket.
"""

from __future__ import annotations

import calendar
import math
import re
from typing import Any, Iterable

from .listings import _same as same_value
from .listings import in_segment

DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CITY_PREFIX = re.compile(r"^г\.\s*", re.IGNORECASE)

PERIOD_ERROR = "Укажите корректный период."
NO_DATA_MESSAGE = "Нет данных за выбранный период"

LAND_SEGMENTS = ("До 30 соток", "От 30 до 50 соток", "Свыше 50 соток")
OTHER_SEGMENTS = ("До 50 м²", "От 50 до 150 м²", "Свыше 150 м²")


class InvalidPeriod(ValueError):
    """Raised when start/end are missing, malformed or reversed."""


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _stats(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Port of ``stats()``: prices are sorted and median uses the two
    middle values for even counts."""
    materialised = list(rows)
    prices = sorted(
        float(row["pricePerUnit"])
        for row in materialised
        if _is_number(row.get("pricePerUnit"))
    )
    count = len(prices)
    return {
        "announcementCount": len(materialised),
        "average": sum(prices) / count if count else None,
        "median": (
            (prices[(count - 1) // 2] + prices[count // 2]) / 2
            if count
            else None
        ),
        "minimumPerUnit": prices[0] if count else None,
        "maximumPerUnit": prices[-1] if count else None,
    }


def _timeline(
    records: Iterable[dict[str, Any]], quarterly: bool
) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in records:
        published = row.get("datePublished")
        if not published:
            continue
        year, month = str(published).split("-")[:2]
        period = (
            f"Q{math.ceil(int(month) / 3)} {year}"
            if quarterly
            else f"{year}-{month}"
        )
        buckets.setdefault(period, []).append(row)
    return [
        {"period": period, **_stats(group)}
        for period, group in buckets.items()
    ]


def _prior_year(date_value: str) -> str:
    """Shift a date one year back, clamping 29 February to 28 February."""
    year, month, day = (int(part) for part in date_value.split("-"))
    last_day = calendar.monthrange(year - 1, month)[1]
    return f"{year - 1:04d}-{month:02d}-{min(day, last_day):02d}"


def _strip_city(value: str) -> str:
    return CITY_PREFIX.sub("", value)


def _matches_territory(row: dict[str, Any], region: str | None) -> bool:
    if not region:
        return True
    target = _strip_city(str(region))
    return any(
        same_value(_strip_city(str(value or "")), target)
        for value in (
            row.get("region"),
            row.get("district"),
            row.get("locality"),
        )
    )


def _delta(current: Any, previous: Any) -> float | None:
    if current is None or previous is None or previous <= 0:
        return None
    return (current / previous - 1) * 100


def calculate_report(
    rows: Iterable[dict[str, Any]], form: dict[str, Any], section: str
) -> dict[str, Any]:
    start = str(form.get("start") or "")[:10]
    end = str(form.get("end") or "")[:10]
    if (
        not DATE_PATTERN.match(start)
        or not DATE_PATTERN.match(end)
        or start > end
    ):
        raise InvalidPeriod(PERIOD_ERROR)

    operation = form.get("operation")
    scoped = [
        row
        for row in rows
        if in_segment(row, section) and same_value(row.get("operation"), operation)
    ]

    region = form.get("region")
    records = [row for row in scoped if _matches_territory(row, region)]

    def in_range(date_from: str, date_to: str) -> list[dict[str, Any]]:
        return [
            row
            for row in records
            if row.get("datePublished")
            and date_from <= str(row["datePublished"]) <= date_to
        ]

    current = in_range(start, end)
    previous = in_range(_prior_year(start), _prior_year(end))
    if not current:
        return {"message": NO_DATA_MESSAGE}

    now = _stats(current)
    before = _stats(previous)
    quarterly = form.get("interval") == "По кварталам"

    if section == "land":
        low, high, labels = 30, 50, LAND_SEGMENTS
    else:
        low, high, labels = 50, 150, OTHER_SEGMENTS

    groups: dict[str, list[dict[str, Any]]] = {}
    for row in current:
        area = row.get("area")
        if not _is_number(area):
            continue
        index = 0 if area < low else 1 if area <= high else 2
        groups.setdefault(labels[index], []).append(row)

    return {
        "summary": {
            "totalAnnouncements": now["announcementCount"],
            "averagePrice": now["average"],
            "medianPrice": now["median"],
            "priceChangeDeltaPercentage": _delta(
                now["median"], before["median"]
            ),
            "countChangeDeltaPercentage": _delta(
                now["announcementCount"], before["announcementCount"]
            ),
        },
        "timeline": _timeline(current, quarterly),
        "historyTimeline": _timeline(previous, quarterly),
        "areaAnalytics": [
            {"segmentGroup": label, **_stats(group)}
            for label, group in groups.items()
        ],
    }

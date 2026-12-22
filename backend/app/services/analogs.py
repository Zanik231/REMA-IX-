"""Business logic for POST /api/analog/find.

The reference endpoint is::

    filterRows(active.filter(row => inSegment(row, type)), form).slice(0, 100)

Rows are already ordered newest-first by the repository query, so slicing
after filtering keeps the 100 most recent matching listings.
"""

from __future__ import annotations

from typing import Any, Iterable

from .listings import filter_rows, in_segment

ANALOG_LIMIT = 100


def find_analogs(
    rows: Iterable[dict[str, Any]], form: dict[str, Any], section: str
) -> list[dict[str, Any]]:
    active = [row for row in rows if row.get("active") is True]
    scoped = [row for row in active if in_segment(row, section)]
    return filter_rows(scoped, form)[:ANALOG_LIMIT]

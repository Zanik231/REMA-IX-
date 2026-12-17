"""Database access for health checks."""

from typing import Any

from ..db import fetch_one

HEALTH_SQL = """
SELECT 1 AS ok,
       (SELECT count(*) FROM public.market_supply)::bigint AS market_supply_count
"""


def fetch_health() -> dict[str, Any] | None:
    return fetch_one(HEALTH_SQL)

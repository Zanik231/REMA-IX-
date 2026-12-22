"""Database access for report endpoints."""

from typing import Any

from ..db import fetch_one

# Sections are derived from object_view ("Земля", "Коммерческая", "Жилая",
# "Сооружения"). The legacy object_type "Земельн..." fallback is kept for
# compatibility with the reference server.
SECTION_TOTAL_SQL = """
WITH rows AS (
    SELECT t.name AS object_type,
           v.name AS object_view
    FROM public.market_supply AS m
    JOIN public.object_profile AS p USING (id_profile)
    JOIN public.object_type AS t USING (id_type)
    JOIN public.object_view AS v USING (id_view)
    WHERE m.operation_kind IN ('sale', 'rent')
),
classified AS (
    SELECT CASE
        WHEN object_view = 'Земля' OR starts_with(lower(object_type), 'земельн') THEN 'land'
        WHEN object_view = 'Коммерческая' THEN 'commercial'
        WHEN object_view = 'Жилая' THEN 'residential'
        WHEN object_view = 'Сооружения' THEN 'structures'
    END AS section
    FROM rows
)
SELECT count(*)::bigint AS total
FROM classified
WHERE section = %s
"""


def fetch_section_total(section: str) -> dict[str, Any] | None:
    return fetch_one(SECTION_TOTAL_SQL, (section,))

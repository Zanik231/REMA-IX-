"""Database access for listings with optional SQL WHERE pushdown filters."""

from typing import Any

from ..db import fetch_all

BASE_LISTINGS_SELECT = """
SELECT m.id_supply AS id, m.external_obj_id AS "externalId", m.title,
       m.description_text AS description, m.operation_kind AS operation,
       m.link_url AS "sourceUrl",
       COALESCE(m.date_publication::date, m.date_first::date)::text AS "datePublished",
       m.is_active AS active, m.floor_number AS floor,
       m.exposure_months::float8 AS exposure,
       p.total_area::float8 AS area, m.source_area_unit::text AS "sourceAreaUnit",
       p.cadastral_number AS "cadastralNumber",
       COALESCE(
           p.latitude::float8,
           NULLIF(to_jsonb(a)->>'latitude', '')::numeric::float8
       ) AS latitude,
       COALESCE(
           p.longitude::float8,
           NULLIF(to_jsonb(a)->>'longitude', '')::numeric::float8
       ) AS longitude, p.ceiling_height::float8 AS ceiling,
       p.object_form::text AS "objectForm",
       p.has_separate_entrance AS "separateEntrance",
       wm.name AS "wallMaterial",
       EXISTS (
           SELECT 1
           FROM public.object_rooms rr
           JOIN public.room_type rtt ON rtt.id_room_type = rr.id_room_type
           WHERE rr.id_profile = p.id_profile
             AND TRIM(rtt.name) = 'Санузел'
       ) AS "hasBathroom",
       COALESCE(to_jsonb(m)->'photos', to_jsonb(m)->'photo_urls',
                to_jsonb(p)->'photos', to_jsonb(p)->'photo_urls') AS photos,
       COALESCE(to_jsonb(m)->>'screenshot_url',
                to_jsonb(m)->>'source_screenshot_url') AS "screenshotUrl",
       t.name AS "objectType", v.name AS "objectView", s.name AS source,
       r.name AS region, d.name AS district, l.name AS locality,
       a.street, a.house_number AS house,
       b.total_floors AS floors, b.building_year AS year,
       COALESCE(rt.name, deal.renovation_state::text) AS condition,
       deal.has_nds AS "hasNds",
       vri.name AS vri,
       COALESCE(h.entries, '[]'::jsonb) AS history
FROM public.market_supply m
JOIN public.object_profile p USING (id_profile)
JOIN public.object_type t USING (id_type)
JOIN public.object_view v USING (id_view)
LEFT JOIN public.source_platform s USING (id_source)
LEFT JOIN public.address a ON a.id_address = p.id_address
LEFT JOIN public.settlement l USING (id_settlement)
LEFT JOIN public.district_or_okrug d USING (id_district_or_okrug)
LEFT JOIN public.region r USING (id_region)
LEFT JOIN LATERAL (
    SELECT * FROM public.spec_land x
    WHERE x.id_profile = p.id_profile
    ORDER BY x.id_land DESC LIMIT 1
) land ON true
LEFT JOIN public.land_vri_types vri ON vri.id_vri = land.id_vri
LEFT JOIN LATERAL (
    SELECT * FROM public.spec_building x
    WHERE x.id_profile = p.id_profile
    ORDER BY x.id_building DESC LIMIT 1
) b ON true
LEFT JOIN public.wall_material wm ON wm.id_material = b.id_material
LEFT JOIN LATERAL (
    SELECT * FROM public.spec_market_deal x
    WHERE x.id_supply = m.id_supply
    ORDER BY x.id_market_deal DESC LIMIT 1
) deal ON true
LEFT JOIN public.renovation_types rt ON rt.id_renovation = deal.id_renovation
LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object(
               'id', x.id_history,
               'date', x.date_recording::date,
               'amount', COALESCE(
                   x.price_amount,
                   NULLIF(to_jsonb(x)->>'source_price_per_m2', '')::numeric
                       * NULLIF(p.total_area, 0),
                   NULLIF(to_jsonb(x)->>'source_price_per_m2_rent_period', '')::numeric
                       * NULLIF(p.total_area, 0)
               ),
               'basis', CASE
                   WHEN x.price_amount IS NOT NULL THEN x.price_basis
                   ELSE 'total'
               END,
               'period', x.rent_period,
               'screenshotUrl', COALESCE(
                   NULLIF(to_jsonb(x)->>'screenshot_url', ''),
                   NULLIF(to_jsonb(x)->>'source_screenshot_url', '')
               )
           ) ORDER BY x.date_recording DESC NULLS LAST, x.id_history DESC) AS entries
    FROM public.price_history x
    WHERE x.id_supply = m.id_supply
) h ON true
"""

_SEGMENT_SQL_REGEX = {
    "commercial": "^коммерч",
    "residential": "^жил",
    "structures": "^сооруж",
}

# Coordinates may live in the legacy object_profile columns or arrive from the
# newer parser in the address JSON payload. to_jsonb() keeps this readable even
# when the optional address keys are absent.
_COORDINATE_LAT_SQL = (
    "COALESCE(p.latitude::float8, "
    "NULLIF(to_jsonb(a)->>'latitude', '')::numeric::float8)"
)
_COORDINATE_LON_SQL = (
    "COALESCE(p.longitude::float8, "
    "NULLIF(to_jsonb(a)->>'longitude', '')::numeric::float8)"
)
_GEOGRAPHY_SQL = (
    "ST_SetSRID(ST_MakePoint("
    f"{_COORDINATE_LON_SQL}, {_COORDINATE_LAT_SQL}"
    "), 4326)::geography"
)


def _has_filter(value: Any) -> bool:
    return bool(value and str(value).strip() and str(value).strip().lower() != "all")


def fetch_listing_rows(
    *,
    active_only: bool = False,
    section: str | None = None,
    include_commercial_land: bool = False,
    operation: str | None = None,
    region: str | None = None,
    district: str | None = None,
    vri: str | None = None,
    condition: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    radius_km: float | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> list[dict[str, Any]]:
    """Return sale/rent listings with optional SQL WHERE pushdown filters.

    When ``lat``/``lon`` are supplied the query also calculates
    ``distanceMeters`` with PostGIS geography and orders by it. ``radius_km``
    additionally filters with ``ST_DWithin``.
    """
    clauses = ["m.operation_kind IN ('sale', 'rent')"]
    params: list[Any] = []
    select_sql = BASE_LISTINGS_SELECT
    has_point = lat is not None and lon is not None

    if has_point:
        point_sql = "ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography"
        distance_sql = f"ST_Distance({_GEOGRAPHY_SQL}, {point_sql})"
        select_sql = select_sql.replace(
            "\nFROM public.market_supply",
            f',\n       {distance_sql} AS "distanceMeters"\nFROM public.market_supply',
            1,
        )
        # SELECT expressions come before WHERE placeholders.
        params.extend([float(lon), float(lat)])

    if active_only:
        clauses.append("m.is_active IS TRUE")

    if section == "land":
        clauses.append("(TRIM(COALESCE(v.name, '')) = 'Земля' OR TRIM(COALESCE(t.name, '')) ~* '^земельн')")
    elif section in _SEGMENT_SQL_REGEX:
        pattern = _SEGMENT_SQL_REGEX[section]
        if include_commercial_land and section == "commercial":
            clauses.append("TRIM(COALESCE(v.name, '')) ~* %s")
            params.append(pattern)
        else:
            clauses.append("NOT (TRIM(COALESCE(v.name, '')) = 'Земля' OR TRIM(COALESCE(t.name, '')) ~* '^земельн')")
            clauses.append("TRIM(COALESCE(v.name, '')) ~* %s")
            params.append(pattern)

    if radius_km is not None and has_point:
        clauses.append(
            f"ST_DWithin({_GEOGRAPHY_SQL}, "
            "ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)"
        )
        params.extend([float(lon), float(lat), float(radius_km) * 1000.0])

    if _has_filter(operation):
        clauses.append("LOWER(TRIM(COALESCE(m.operation_kind::text, ''))) = LOWER(TRIM(%s))")
        params.append(str(operation))
    if _has_filter(region):
        clauses.append("LOWER(TRIM(COALESCE(r.name, ''))) = LOWER(TRIM(%s))")
        params.append(str(region))
    if _has_filter(district):
        clauses.append("LOWER(TRIM(COALESCE(d.name, ''))) = LOWER(TRIM(%s))")
        params.append(str(district))
    if _has_filter(vri):
        clauses.append("LOWER(TRIM(COALESCE(vri.name, ''))) = LOWER(TRIM(%s))")
        params.append(str(vri))
    if _has_filter(condition):
        clauses.append("LOWER(TRIM(COALESCE(rt.name, deal.renovation_state::text, ''))) = LOWER(TRIM(%s))")
        params.append(str(condition))

    if has_point:
        order_sql = (
            ' ORDER BY "distanceMeters" ASC NULLS LAST,'
            " COALESCE(m.date_publication::date, m.date_first::date) DESC NULLS LAST,"
            " m.id_supply DESC"
        )
    else:
        order_sql = (
            " ORDER BY COALESCE(m.date_publication::date, m.date_first::date)"
            " DESC NULLS LAST, m.id_supply DESC"
        )

    sql = select_sql + " WHERE " + " AND ".join(clauses) + order_sql

    if limit is not None:
        sql += " LIMIT %s"
        params.append(int(limit))
    if offset is not None:
        sql += " OFFSET %s"
        params.append(int(offset))

    return fetch_all(sql, params)

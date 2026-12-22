"""Карточка здания объединяет предложения по полному адресу, без слияния в БД."""
from collections import defaultdict

from .deduplication import address_key
from .records import TOMSK_TIMEZONE, VIEW_COMMERCIAL


def key(row):
    if row.get("category") != VIEW_COMMERCIAL:
        return None
    if (row.get("original") or {}).get("address", row.get("address")) != row.get("address"):
        return None
    return address_key(dict(region=row.get("region"), locality=row.get("town"),
                            street=row.get("street"), house=row.get("house")))


def group(rows):
    buildings = {}
    for r in rows:
        r.pop("building", None)
        address = key(r)
        if address:
            r["building"] = buildings.setdefault(address, r["id"])
    return buildings


def archived(cur, rows, start):
    """Старые снятые карточки только для домов текущей выборки."""
    buildings = group(rows)
    if not buildings:
        return {}
    cur.execute("""
        SELECT s.id_supply AS id, s.external_obj_id AS ext, src.name AS site,
               v.name AS category, t.name AS type, s.operation_kind AS op,
               a.house_number AS house, a.street, l.name AS town, r.name AS region,
               p.total_area::float8 AS area, s.floor_number AS floor,
               s.date_first, s.delisted_at
        FROM market_supply s JOIN source_platform src USING(id_source)
        JOIN object_profile p USING(id_profile) JOIN object_type t USING(id_type)
        JOIN object_view v USING(id_view) JOIN address a USING(id_address)
        JOIN settlement l USING(id_settlement) JOIN district_or_okrug d USING(id_district_or_okrug)
        JOIN region r USING(id_region)
        WHERE NOT s.is_active AND s.verification_status='removed_confirmed'
              AND s.delisted_at < %s AND v.name=%s
              AND a.street IS NOT NULL AND a.house_number IS NOT NULL
              AND a.id_settlement IN (
                  SELECT a2.id_settlement FROM address a2 JOIN object_profile p2 USING(id_address)
                  JOIN market_supply s2 USING(id_profile) WHERE s2.id_supply=ANY(%s::bigint[]))
        ORDER BY s.delisted_at DESC, s.id_supply""", (start, VIEW_COMMERCIAL,
                                                     [r["id"] for r in rows if "building" in r]))
    result, offers = defaultdict(list), {}
    for row in cur:
        building = buildings.get(key(row))
        if building is None:
            continue
        item = {k: row[k] for k in ("site", "ext", "op", "area", "floor", "type")}
        item.update(first=row["date_first"].astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y"),
                    removed=row["delisted_at"].astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y"),
                    prices=[])
        offers[row["id"]] = item
        result[building].append(item)
    if offers:
        cur.execute("""SELECT id_supply, date_recording, price_amount::float8, price_basis, rent_period
                       FROM price_history WHERE id_supply=ANY(%s::bigint[])
                       ORDER BY date_recording DESC NULLS LAST, id_history DESC""", (list(offers),))
        for price in cur:
            stamp = price["date_recording"]
            offers[price["id_supply"]]["prices"].append([
                stamp.astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y") if stamp else "—",
                price["price_amount"], price["price_basis"], price["rent_period"]])
    return dict(result)

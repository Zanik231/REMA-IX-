"""Локальная сверка адресов и районов. ГАР идентифицирует улицу, но не даёт точку дома."""
from collections import defaultdict
from contextlib import closing
import json
from math import asin, cos, radians, sin, sqrt
import os
from pathlib import Path
from statistics import median

from .geography import TOMSK_ZONES, clean, district_name, locality, is_zone
from .geocoding import ATTRIBUTION, classify, ensure_geocoding
from .settings import PROJECT_ROOT


def point(row):
    x, y = row.get("lat"), row.get("lon")
    if x is not None and y is not None and -90 <= x <= 90 and -180 <= y <= 180:
        return x, y


def distance(a, b):
    x,y = map(radians,a)
    u,v = map(radians,b)
    return 12742 * asin(min(1,sqrt(sin((x-u)/2)**2 + cos(x)*cos(u)*sin((y-v)/2)**2)))


def _key(value):
    return clean(value).casefold().replace("ё", "е")


STREET_KINDS = {"улица":"ул", "ул":"ул", "переулок":"пер", "пер":"пер", "проспект":"пр-кт",
                "пр-т":"пр-кт", "пр-кт":"пр-кт", "проезд":"пр-д", "пр-д":"пр-д", "шоссе":"ш", "ш":"ш"}


def _street(value):
    text = _key(value)
    for marker, kind in STREET_KINDS.items():
        if text.startswith((marker+" ",marker+".")):
            return text[len(marker):].lstrip(". "), kind
        if text.rstrip(".").endswith(" "+marker):
            return text.rstrip(".")[:-len(marker)].strip(), kind
    return text, ""


def _address(row):
    region = _key(row.get("region")).removesuffix(".")
    if region.endswith(" обл"):
        region = region[:-4] + " область"
    town = _key(locality(row.get("town")))
    street, kind = _street(row.get("street"))
    house = _key(row.get("house")).replace(" /", "/").replace("/ ", "/")
    if (not region or not town or not street or is_zone(street) or not any(c.isalpha() for c in street)
            or not house or not house[0].isdigit() or not all(c.isalnum() or c in "/-" for c in house)):
        return None
    return (region, town, street, house, _key(row.get("zone"))), kind


def _verified(row, kind):
    # Поле latitude адреса может позднее поменяться при разборе новой карточки.
    # Проверяем исходное подтверждение здания, а не только сохранённый статус.
    meta = row.get("geocode_result")
    if (row.get("geocode_status") != "confirmed" or not isinstance(meta,dict)
            or meta.get("provider") != "geoapify" or not point(row)):
        return False
    try:
        _, pin = classify(meta.get("response"), row["house"],
                          expected=(row["region"], row["town"], row["street"]))
        types = {_street(item.get("street"))[1] for item in meta["response"]["results"]
                 if (item.get("lat"),item.get("lon")) == pin} - {""}
        if kind and types - {kind}:
            return False
    except (ValueError,TypeError,AttributeError,KeyError):
        return False
    return bool(pin and pin != (0,0) and distance(pin,point(row)) < .0001)


def _gar(cur, groups):
    """Сопоставление на текущем справочнике. Одноимённые улицы ГАР не выбираются наугад."""
    from psycopg2.extras import Json, execute_values
    cur.execute("SELECT to_regprocedure('match_gar_street(jsonb)') IS NOT NULL AND to_regclass('gar_object') IS NOT NULL")
    if not cur.fetchone()[0]:
        return {}
    # При COLLATE C PostgreSQL не меняет регистр кириллицы. Сохраняем
    # написание улицы и города в исходной подтверждённой записи.
    queries = {}
    for key, entries in groups.items():
        for row, _ in entries:
            if row["geocode_status"] == "confirmed":
                raw = clean(row["street"])
                at = _key(raw).find(key[2])
                street = raw[at:at+len(key[2])] if at >= 0 else key[2]
                queries.setdefault(key[:3], dict(region=clean(row["region"]),
                                                  settlement=locality(row["town"]), street=street))
    addresses = sorted(queries)
    if not addresses:
        return {}
    values = [(i, Json(queries[key])) for i, key in enumerate(addresses)]
    rows = execute_values(cur, """
        SELECT a.i,g.object_id,g.type_name FROM (VALUES %s) AS a(i,addr)
        LEFT JOIN gar_object g ON g.object_id=match_gar_street(a.addr::jsonb)
        WHERE g.object_id IS NOT NULL OR EXISTS (
            SELECT 1 FROM gar_object x WHERE x.level=8 AND lower(x.name)=lower(a.addr::jsonb->>'street'))
        """, values, page_size=500, fetch=True)
    return {addresses[i]:(obj,STREET_KINDS.get(_key(kind).rstrip("."))) for i,obj,kind in rows}


def _plan(groups, gar):
    for key, entries in groups.items():
        street_id, kind = gar.get(key[:3], (None,None))
        # Имя найдено, но ГАР не смог однозначно подтвердить иерархию улицы.
        if key[:3] in gar and street_id is None:
            continue
        # Улица и переулок с одним именем не эквивалентны. Без ГАР не дополняем
        # опущенный тип улицы по другому адресу.
        kinds = {k for row,k in entries}
        if (len(kinds)>1 and not kind) or (kind and kinds-{kind,""}):
            continue
        districts = {_key(district_name(row["district"])) for row,k in entries} - {""}
        if len(districts)>1:
            continue
        donors = [row for row,k in entries if _verified(row,kind or k)]
        if not donors:
            continue
        donor = donors[0]
        pin = point(donor)
        if any(point(other) != pin for other in donors):
            continue
        if any(point(r) and distance(point(r),pin) > .05 for r,_ in entries):
            continue
        for row, _ in entries:
            if row["lat"] is not None or row["lon"] is not None or row["geocode_status"] == "review":
                continue
            if not street_id and _key(district_name(row["district"])) != _key(district_name(donor["district"])):
                continue
            yield row["id"],pin,dict(provider="local_exact", source_address_id=donor["id"],
                                     source_provider="geoapify", attribution=ATTRIBUTION,
                                     gar_street_id=street_id, coordinates=pin)


def complete(config):
    """Дополняем только пустые координаты точных адресов. Не обращаемся в сеть."""
    import psycopg2
    from psycopg2.extras import Json, RealDictCursor, execute_values
    with closing(psycopg2.connect(**config)) as conn:
        with conn, conn.cursor() as cur:
            cur.execute("""SELECT count(*) FROM pg_attribute WHERE attrelid='address'::regclass
                AND attnum > 0 AND NOT attisdropped AND attname IN
                ('latitude','longitude','geocode_query','geocode_result','geocode_status','geocoded_at')""")
            ready = cur.fetchone()[0] == 6
        if not ready:
            ensure_geocoding(conn)
        conn.set_session(isolation_level="REPEATABLE READ")
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout='5s'")
            cur.execute("SET LOCAL statement_timeout='60s'")
            cur.execute("SELECT pg_try_advisory_xact_lock(742319,1),to_regclass('listing_address_review')")
            locked, reviews = cur.fetchone()
            if not locked:
                raise ValueError("Геокодирование уже запущено")
            blocked = set()
            if reviews:
                cur.execute("""SELECT DISTINCT p.id_address FROM listing_address_review a
                    JOIN market_supply s USING(id_supply) JOIN object_profile p USING(id_profile)
                    WHERE a.status IN ('invalid','conflict','ambiguous')""")
                blocked = {r[0] for r in cur}
            groups = defaultdict(list)
            with conn.cursor(cursor_factory=RealDictCursor) as reader:
                reader.execute("""
                    SELECT a.id_address AS id,r.name AS region,d.name AS district,t.name AS town,
                           a.microdistrict_or_zone AS zone,a.street,a.house_number AS house,
                           a.latitude::float8 AS lat,a.longitude::float8 AS lon,
                           a.geocode_status,a.geocode_result
                    FROM address a JOIN settlement t USING(id_settlement)
                    JOIN district_or_okrug d USING(id_district_or_okrug) JOIN region r USING(id_region)
                    WHERE a.street IS NOT NULL AND a.house_number IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM object_profile p JOIN object_type o USING(id_type)
                                      JOIN object_view v USING(id_view)
                                      WHERE p.id_address=a.id_address AND v.name='Земля')
                    ORDER BY a.id_address""")
                for row in reader:
                    address = _address(row)
                    if address and row["id"] not in blocked:
                        groups[address[0]].append((row,address[1]))
            groups = {k:v for k,v in groups.items() if any(r["lat"] is None for r,_ in v)
                      and any(r["geocode_status"]=="confirmed" for r,_ in v)}
            plan = list(_plan(groups, _gar(cur,groups)))
            if not plan:
                return 0
            cur.execute("SELECT id_address FROM address WHERE id_address=ANY(%s) FOR SHARE",
                        (list({m["source_address_id"] for _,_,m in plan}),))
            updated = execute_values(cur, """
                UPDATE address a SET latitude=p.lat,longitude=p.lon,geocode_status='confirmed',
                    geocode_query=NULL,geocode_result=p.meta::jsonb,geocoded_at=clock_timestamp()
                FROM (VALUES %s) AS p(id,lat,lon,meta) WHERE p.id=a.id_address
                    AND a.latitude IS NULL AND a.longitude IS NULL RETURNING a.id_address""",
                [(key,*pin,Json(meta)) for key,pin,meta in plan], page_size=500, fetch=True)
            cur.execute("""UPDATE object_profile p SET latitude=a.latitude,longitude=a.longitude
                FROM address a WHERE p.id_address=a.id_address AND a.id_address=ANY(%s)
                AND p.latitude IS NULL AND p.longitude IS NULL""", ([r[0] for r in updated],))
            return len(updated)


def _area(r):
    return (_key(r.get("region")), _key(locality(r.get("town")) or r.get("town")),
            _key(district_name(r.get("district"))))


def _boundaries():
    """Опциональный локальный GeoJSON с координатами WGS84 в порядке долгота, широта."""
    configured = os.getenv("REMA_DISTRICT_GEOJSON")
    if not configured:
        return {}
    areas = defaultdict(list)
    try:
        path = PROJECT_ROOT / configured
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if data.get("type") != "FeatureCollection":
            raise ValueError()
        for feature in data["features"]:
            key = _area(feature["properties"])
            geometry = feature["geometry"]
            if not all(key) or geometry["type"] not in ("Polygon","MultiPolygon"):
                raise ValueError()
            parts = geometry["coordinates"] if geometry["type"]=="MultiPolygon" else [geometry["coordinates"]]
            for polygon in parts:
                if not polygon:
                    raise ValueError()
                for ring in polygon:
                    if (len(ring)<4 or ring[0]!=ring[-1] or
                            any(not (-180<=x<=180 and -90<=y<=90) for x,y in ring)):
                        raise ValueError()
                xs, ys = zip(*polygon[0])
                areas[key].append(((min(xs),min(ys),max(xs),max(ys)),polygon))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        print("[География] Не удалось прочитать границы районов. Проверьте REMA_DISTRICT_GEOJSON.")
        return {}
    return areas


def _ring(pin, ring):
    """Точное попадание на границу не считается ошибкой для смежных районов."""
    y,x = pin
    inside = False
    a,b = ring[-1]
    for c,d in ring:
        if (min(a,c)<=x<=max(a,c) and min(b,d)<=y<=max(b,d)
                and abs((x-a)*(d-b)-(y-b)*(c-a))<1e-12):
            return None
        if (b>y) != (d>y) and x < a+(c-a)*(y-b)/(d-b):
            inside = not inside
        a,b = c,d
    return inside


def _inside(pin, parts):
    y,x = pin
    for (left,bottom,right,top), polygon in parts:
        if left <= x <= right and bottom <= y <= top:
            if _ring(pin, polygon[0]) is not False and not any(_ring(pin,hole) for hole in polygon[1:]):
                return True
    return False


ANNEXES = {_key(zone) for zone in TOMSK_ZONES}


def _urban(r,key):
    # На сельхозземле и в муниципальных районах далёкое расположение от
    # центра застройки само по себе ничего не говорит о точности.
    zone = _key(r.get("zone"))
    return (key[1].startswith("г.") and key[2] not in ("","без района")
            and r.get("category") not in ("Земля","Земельный участок")
            and not any(part in ANNEXES or is_zone(part) or locality(part) for part in zone.split(" | ")))


def location_checks(rows):
    areas = defaultdict(set)
    houses = defaultdict(list)
    boundaries = _boundaries()
    for r in rows:
        pin, key = point(r), _area(r)
        if not pin or not r["active"]:
            continue
        if key not in boundaries and _urban(r,key):
            areas[key].add(pin)
        address = _address(r)
        if address and r.get("category")!="Земля":
            houses[address].append(pin)
    centers = {k:tuple(median(v) for v in zip(*pins)) for k,pins in houses.items() if len(pins)>=3}
    bounds = {}
    for key,pins in areas.items():
        if len(pins)<10:
            continue
        center = tuple(median(v) for v in zip(*pins))
        radii = [distance(p,center) for p in pins]
        mid = median(radii)
        bounds[key] = (center, max(5,mid*3,mid+6*median(abs(v-mid) for v in radii)))
    for r in rows:
        pin, key = point(r), _area(r)
        if not pin:
            continue
        if r.get("category")!="Земля":
            if r.get("ref_lat") is not None and r.get("ref_lon") is not None and r.get("house"):
                km = distance(pin,(r["ref_lat"],r["ref_lon"]))
                if km > .5:
                    r["geo_issue"] = f"Расхождение с точкой дома на {km:.1f} км"
            address = _address(r)
            if address in centers and distance(pin,centers[address])>.5:
                r.setdefault("geo_issue","Точка отличается более чем на 500 м от других объявлений по адресу")
        if key in boundaries:
            if not _inside(pin,boundaries[key]):
                r.setdefault("geo_issue","Точка за пределами границ района по GeoJSON")
        elif key in bounds and _urban(r,key):
            center, radius = bounds[key]
            if distance(pin,center)>radius:
                # Обособленная группа домов одного района может быть анклавом.
                neighbours = sum(distance(pin,p)<1.5 for p in areas[key] if p!=pin)
                if neighbours<2:
                    r.setdefault("geo_issue","Точка далеко от остальных объектов района")

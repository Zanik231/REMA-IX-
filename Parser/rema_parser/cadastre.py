"""Точные кадастровые совпадения. Координаты относятся к профилю, а не всему адресу."""
from collections import defaultdict
from contextlib import closing
import csv
from hashlib import sha256
import json
import os
from pathlib import Path

from .geography import locality
from .local_geo import _key, _street, _verified, distance
from .quality import cadastral_number
from .records import VIEW_COMMERCIAL, VIEW_LAND
from .settings import PROJECT_ROOT


COLUMNS = ("cadastral_number", "category", "latitude", "longitude")


def _number(raw):
    value = str(raw or "").strip()
    if not value or len(value) > 50 or cadastral_number(value) != value:
        return None
    if not all(int(part) for part in value.split(":")):
        return None
    return value


def _pin(number, lat, lon):
    try:
        lat, lon = (round(float(str(value).strip().replace(",", ".")), 6) for value in (lat, lon))
    except (ValueError, OverflowError):
        return None
    if not (-85 <= lat <= 85 and -180 <= lon <= 180) or not lat or not lon:
        return None
    # Грубая защита от перепутанных осей и точек вне региона пилота.
    if number.startswith("70:") and not (55 <= lat <= 63 and 73 <= lon <= 92):
        return None
    return lat, lon


def _reference(path, stats):
    """Два разных значения одного номера в справочнике делают его неоднозначным."""
    by_number = defaultdict(set)
    if path:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            header = stream.readline(2048)
            delimiter = ";" if ";" in header else ","
            if tuple(next(csv.reader([header], delimiter=delimiter, strict=True))) != COLUMNS:
                raise ValueError("Проверьте заголовок REMA_CADASTRE_CSV")
            for fields in csv.reader(stream, delimiter=delimiter, strict=True):
                if not fields:
                    continue
                number = _number(fields[0])
                if len(fields) != 4 or not number:
                    stats["invalid"] += 1
                    continue
                category = fields[1].strip()
                pin = _pin(number,*fields[2:])
                if category not in (VIEW_LAND, VIEW_COMMERCIAL) or not pin:
                    stats["invalid"] += 1
                    by_number[number].add(None)
                    continue
                by_number[number].add((category,pin))
    return by_number


def _groups(cur, stats):
    cur.execute("SELECT to_regclass('listing_address_review') IS NOT NULL AS ready")
    review = """EXISTS (SELECT 1 FROM listing_address_review ar JOIN market_supply ms USING(id_supply)
                       WHERE ms.id_profile=p.id_profile AND ms.is_active
                       AND ar.status IN ('invalid','conflict','ambiguous'))""" if cur.fetchone()["ready"] else "false"
    cur.execute(f"""
        SELECT p.id_profile AS id, p.id_address, p.cadastral_number AS number, v.name AS category,
               p.latitude::float8 AS own_lat, p.longitude::float8 AS own_lon,
               a.latitude::float8 AS lat, a.longitude::float8 AS lon,
               a.street, a.house_number AS house, s.name AS town, r.name AS region,
               a.microdistrict_or_zone AS zone, d.name AS district,
               to_jsonb(a)->>'geocode_status' AS geocode_status,
               to_jsonb(a)->'geocode_result' AS geocode_result, {review} AS blocked
        FROM object_profile p JOIN object_type t USING(id_type) JOIN object_view v USING(id_view)
        JOIN address a USING(id_address) JOIN settlement s USING(id_settlement)
        JOIN district_or_okrug d USING(id_district_or_okrug) JOIN region r USING(id_region)
        WHERE p.cadastral_number IS NOT NULL
          AND EXISTS (SELECT 1 FROM market_supply m WHERE m.id_profile=p.id_profile AND m.is_active)
        ORDER BY p.id_profile""")
    groups = defaultdict(list)
    for row in cur:
        if number := _number(row["number"]):
            groups[number].append(row)
        else:
            stats["invalid"] += 1
    return groups


def _revision(entries):
    payload = json.dumps(entries, sort_keys=True, ensure_ascii=False, separators=(",",":"))
    return sha256(payload.encode()).hexdigest()


def _empty(row):
    return all(row[k] is None for k in ("own_lat","own_lon","lat","lon"))


def _select(number, entries, candidates):
    category = entries[0]["category"]
    if (category not in (VIEW_LAND,VIEW_COMMERCIAL)
            or any(r["blocked"] or r["geocode_status"] == "review" or r["category"] != category for r in entries)):
        return None
    if len(candidates)>1 or None in candidates:
        return None
    # При явных противоречиях адресов перенос пропускаем. Неполный адрес допустим.
    for values in ([_key(row["region"]) for row in entries],
                   [_key(locality(row["town"]) or row["town"]) for row in entries],
                   [_street(row["street"])[0] for row in entries],
                   [_street(row["street"])[1] for row in entries],
                   [_key(row["zone"]) for row in entries],
                   [_key(row["district"]) for row in entries],
                   [_key(row["house"]).replace(" ","") for row in entries]):
        if len(set(values)-{"","не указан","не указано"}) > 1:
            return None
    if any(_key(r["region"]).startswith("томская") for r in entries) and not number.startswith("70:"):
        return None
    # Адрес здания, даже подтверждённый Geoapify, не задаёт точку участка.
    kind = next((kind for r in entries if (kind := _street(r["street"])[1])), "")
    verified = {(r["lat"],r["lon"]) for r in entries
                if category == VIEW_COMMERCIAL and r["street"] and r["house"]
                and _verified(r, kind)}
    if len(verified)>1:
        return None
    if candidates:
        reference_category, pin = next(iter(candidates))
        if category != reference_category:
            return None
        provider = "cadastre_csv"
    elif verified:
        pin = _pin(number,*next(iter(verified)))
        if not pin:
            return None
        provider = "cadastre_confirmed"
    else:
        return ()
    for row in entries:
        for x,y in (("own_lat","own_lon"),("lat","lon")):
            if row[x] is None and row[y] is None:
                continue
            observed = _pin(number,row[x],row[y])
            if not observed or distance(pin,observed) > .05:
                return None
    return pin, provider


def complete(config):
    """Обновить отдельный слой карты. Удалять только устаревшие вычисленные точки."""
    import psycopg2
    from psycopg2.extras import RealDictCursor, execute_values
    stats = dict(csv=0, confirmed=0, conflicts=0, invalid=0)
    path = os.getenv("REMA_CADASTRE_CSV","").strip()
    try:
        reference = _reference(PROJECT_ROOT / path if path else None,stats)
    except (OSError,ValueError,csv.Error):
        print("[Кадастр] Справочник недоступен или повреждён. Проверьте REMA_CADASTRE_CSV.")
        stats["invalid"] += 1
        reference = {}
    with closing(psycopg2.connect(**config)) as conn:
        conn.set_session(isolation_level="REPEATABLE READ")
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL lock_timeout='5s'")
            cur.execute("SET LOCAL statement_timeout='60s'")
            cur.execute("SELECT pg_advisory_xact_lock(742319,1)")
            cur.execute((Path(__file__).resolve().parents[1]/"sql/add_cadastre.sql").read_text(encoding="utf-8"))
            plan = []
            for number,entries in _groups(cur,stats).items():
                if not any(map(_empty,entries)):
                    continue
                selection = _select(number,entries,reference.get(number,set()))
                if selection is None:
                    stats["conflicts"] += 1
                if not selection:
                    continue
                pin, provider = selection
                stamp = _revision(entries)
                for row in entries:
                    if _empty(row):
                        plan.append((row["id"],*pin,provider,stamp))
                        stats[provider.removeprefix("cadastre_")] += 1
            cur.execute("DELETE FROM profile_cadastre_pin WHERE id_profile <> ALL(%s::bigint[])",
                        ([p[0] for p in plan],))
            if plan:
                execute_values(cur,"""INSERT INTO profile_cadastre_pin
                    (id_profile,latitude,longitude,provider,revision) VALUES %s
                    ON CONFLICT(id_profile) DO UPDATE SET latitude=excluded.latitude,longitude=excluded.longitude,
                    provider=excluded.provider,revision=excluded.revision,calculated_at=clock_timestamp()
                    WHERE (profile_cadastre_pin.latitude,profile_cadastre_pin.longitude,
                           profile_cadastre_pin.provider,profile_cadastre_pin.revision)
                       IS DISTINCT FROM (excluded.latitude,excluded.longitude,excluded.provider,excluded.revision)
                    """,plan,page_size=500)
    return stats


def attach(cur, rows):
    """Чтение в транзакции снимка. Номер и данные донора не попадают в HTML."""
    lookup = {r["id"]:r for r in rows if r["active"] and r.get("lat") is None and r.get("lon") is None
              and (not r.get("original") or r["address"] == r["original"]["address"])}
    if not lookup:
        return
    cur.execute("SELECT to_regclass('profile_cadastre_pin') IS NOT NULL AS ready")
    if not cur.fetchone()["ready"]:
        return
    cur.execute("""SELECT s.id_supply, p.id_profile,p.latitude::float8 AS lat,p.longitude::float8 AS lon,
                   p.provider,p.revision FROM profile_cadastre_pin p JOIN market_supply s USING(id_profile)
                   WHERE s.is_active AND s.id_supply=ANY(%s::bigint[])""",(list(lookup),))
    points = cur.fetchall()
    if not points:
        return
    revisions = {}
    for entries in _groups(cur,dict(invalid=0)).values():
        stamp = _revision(entries)
        for row in entries:
            revisions[row["id"]] = stamp
    for point in points:
        if revisions.get(point["id_profile"]) == point["revision"]:
            lookup[point["id_supply"]].update(lat=point["lat"],lon=point["lon"],geo_provider=point["provider"])

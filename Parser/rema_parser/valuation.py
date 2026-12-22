"""Ориентиры по предложениям. Не изменяют цены, признаки достоверности и историю."""

from calendar import monthrange
from collections import defaultdict
from datetime import datetime, timedelta
from math import isfinite, log
from statistics import quantiles

from .land_purpose import purpose
from .records import PROPERTY_VIEWS, TOMSK_TIMEZONE, VIEW_LAND


MIN_PEERS = 5
MAX_PEERS = 12
_MISSING = {"", "Не указан", "Не указана", "Не указано", "Без района", "Другое", "Прочее"}


def _positive(value):
    return type(value) in (float, int) and isfinite(value) and value > 0


def _segment(row):
    # Ручная правка строки адреса не обновляет автоматически город и район.
    if (row.get("original") or {}).get("address", row.get("address")) != row.get("address"):
        return None
    land = row.get("category") == VIEW_LAND
    key = (row.get("region"), row.get("town"), row.get("district"), row.get("category"),
           row.get("purpose" if land else "type"))
    if (_positive(row.get("area")) and row.get("category") in PROPERTY_VIEWS.values()
            and all(k and k not in _MISSING for k in key)):
        return key


def _current(row):
    return (row.get("active") and not row.get("lots") and not row.get("stale") and row.get("hours", 0) < 168
            and not row.get("geo_issue") and row.get("verification") in (None, "found"))


def _priced(row):
    # unit уже приведён к ₽/м² (для аренды — за месяц) функцией market.rate_per_m2.
    return (_positive(row.get("unit")) and row.get("score", 0) >= 80
            and "check" not in row.get("tags", ()) and not row.get("price_issue")
            and row.get("price_state") in (None, "confirmed", "listed")
            and (row["op"] == "sale" or row.get("period") in ("month", "year")))


def _group(row):
    return row.get("grp") or row["id"]


def _range(subject, candidates):
    """Ближайшие по площади аналоги. Цена субъекта не влияет на отбор."""
    area = subject["area"]
    group = _group(subject)
    matches = [peer for gid, peer in candidates.items()
               if gid != group and .67 <= peer["area"] / area <= 1.5]
    if len(matches) < MIN_PEERS:
        return None

    def rank(peer):
        same_street = subject.get("street") and subject["street"] == peer.get("street")
        return (abs(log(peer["area"] / area)), not same_street, peer.get("hours", 0), peer["id"])

    peers = sorted(matches, key=rank)[:MAX_PEERS]
    low, mid, high = quantiles([p["unit"] for p in peers], n=4, method="inclusive")
    if high > 3 * low or round(low * area) <= 0:
        return None
    return dict(low=round(low * area), mid=round(mid * area), high=round(high * area),
                ids=[p["id"] for p in peers])


def _prices(row, own, rent):
    estimate = _range(row, own)
    if estimate:
        row["estimate"] = estimate
    if not _priced(row):
        return
    asking = round(row["unit"] * row["area"])
    if asking <= 1:
        return
    if estimate and asking > estimate["high"] and asking >= 1.2 * estimate["mid"]:
        estimate.update(premium=round(100 * (asking / estimate["mid"] - 1), 1),
                        bargain=[asking - estimate["high"], asking - estimate["mid"]])
    if row["op"] == "sale":
        rental = _range(row, rent)
        if rental:
            annual = 12 * rental["mid"]
            row["income"] = dict(monthly=rental["mid"], annual=annual, ids=rental["ids"],
                                 yield_pct=round(100 * annual / asking, 2),
                                 payback=round(asking / annual, 1))


def history(cur, now, changes=True):
    """Подтверждённые снятия продаж за год в том же снимке, что и действующие карточки.

    Для каждого объекта остаются сегмент, внутренний ключ группы, площадь,
    возраст при первом наблюдении и при снятии. Текст объявления не сохраняем.
    """
    uninterrupted = """AND NOT EXISTS (
                 SELECT 1 FROM listing_change c WHERE c.id_supply=s.id_supply
                 AND (c.kind='returned' OR c.changes ? 'operation'))""" if changes else ""
    cur.execute(f"""
        SELECT coalesce(s.dedup_group_id,s.id_supply) AS gid,
            r.name AS region, l.name AS town,
            coalesce(nullif(d.name,'Не указан'),nullif(a.microdistrict_or_zone,''),'Без района') AS district,
            v.name AS category, t.name AS type, p.total_area::float8 AS area,
            s.date_first, coalesce(s.date_publication,s.date_first) AS published, s.delisted_at,
            u.name AS land_vri, CASE WHEN v.name=%s THEN s.title END AS title,
            CASE WHEN v.name=%s THEN s.description_text END AS description
        FROM market_supply s JOIN object_profile p USING(id_profile)
        JOIN object_type t USING(id_type) JOIN object_view v USING(id_view)
        JOIN address a USING(id_address) JOIN settlement l USING(id_settlement)
        JOIN district_or_okrug d USING(id_district_or_okrug) JOIN region r USING(id_region)
        LEFT JOIN (SELECT DISTINCT ON (id_profile) id_profile,id_vri
                   FROM spec_land ORDER BY id_profile,id_land) sl ON sl.id_profile=s.id_profile
        LEFT JOIN land_vri_types u ON u.id_vri=sl.id_vri
        WHERE NOT s.is_active AND s.operation_kind='sale' AND s.verification_status='removed_confirmed'
            AND s.delisted_at BETWEEN %s AND %s {uninterrupted}
        ORDER BY s.delisted_at DESC, s.id_supply
    """, (VIEW_LAND, VIEW_LAND, now - timedelta(days=365), now))

    def local(value):
        return value.astimezone(TOMSK_TIMEZONE).date()

    observations = {}
    for item in cur:
        if item["gid"] in observations:
            continue
        row = dict(item)
        if row["category"] == VIEW_LAND:
            row["purpose"] = purpose(row)
        key = _segment(row)
        if not key:
            continue
        start = local(row["published"])
        entry = max(0, (local(row["date_first"]) - start).days)
        end = (local(row["delisted_at"]) - start).days
        if entry < end:
            observations[row["gid"]] = [list(key), row["gid"], row["area"], entry, end]
    return list(observations.values())


def _age_interval(row, today):
    """От первого обнаружения объекта до последней фактической проверки."""
    age = row.get("calendar_age",row.get("days"))
    if type(age) is not int or age < 0:
        return None
    entry = 0
    end = age - row.get("hours", 0) // 24
    try:
        if row.get("first"):
            first = datetime.strptime(row["first"], "%d.%m.%Y").date()
            entry = max(0, age - (today - first).days)
        if row.get("checked"):
            checked = datetime.strptime(row["checked"][:10], "%d.%m.%Y").date()
            end = age - max(0, (today - checked).days)
    except (ValueError, TypeError):
        return None
    if entry < end:
        return entry, end


def _interrupted(row):
    # Как и в SQL, не смешиваем несколько публикаций или разные виды сделки.
    return ((row.get("market_age") or {}).get("editions", 1) > 1 or
            (row.get("exposure") or {}).get("returns") or
            any(kind == "returned" or "operation" in changes
                for _, kind, changes in row.get("history", ())))


def _observations(rows, archive, today):
    active = {_group(r) for r in rows if r.get("active") and r.get("op") == "sale"}
    records = defaultdict(dict)
    for key, group, area, entry, end in archive:
        if group not in active:
            records[tuple(key)][group] = (area, entry, end, True)
    for row in rows:
        if row.get("op") != "sale" or _interrupted(row):
            continue
        removed = not row.get("active")
        if removed:
            if archive or _group(row) in active or row.get("verification") != "removed_confirmed":
                continue
        elif not _current(row):
            continue
        key = _segment(row)
        if key and (interval := _age_interval(row, today)):
            records[key].setdefault(_group(row), (row["area"], *interval, removed))
    return records


def _duration(subject, records):
    """Условная медиана Каплана — Мейера до снятия, без подмены снятий сделками."""
    age = subject.get("calendar_age",subject.get("days"))
    if type(age) is not int or age < 0 or _interrupted(subject):
        return None
    # Вход в наблюдение может случиться позже публикации. Незавершённые
    # наблюдения остаются в группе риска до последнего подтверждения.
    group = _group(subject)
    counts = defaultdict(lambda: [0, 0, 0])
    removals = 0
    for gid, (area, entry, end, removed) in records.items():
        if gid == group or end <= age or not .67 <= area / subject["area"] <= 1.5:
            continue
        counts[max(age + 1, entry)][0] += 1
        counts[end][1] += 1
        if removed:
            counts[end][2] += 1
            removals += 1
    if removals < MIN_PEERS or age + 1 not in counts:
        return None
    at_risk, survival = 0, 1.0
    for day in sorted(counts):
        enter, exit_count, events = counts[day]
        at_risk += enter
        if events:
            if at_risk < 3:
                # Единственное оставшееся объявление не определяет срок для всех.
                return None
            survival *= 1 - events / at_risk
            if survival <= .5 + 1e-12:
                return dict(days=day - age, count=removals)
        at_risk -= exit_count
        if not at_risk:
            break
    return None


def _past_month(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return day.replace(year=year, month=month + 1,
                       day=min(day.day, monthrange(year, month + 1)[1]))


def indices(trends, today):
    """Изменение медиан предложений по сегментам. Пропуски не заполняются нулями."""
    def sample(day, category, op):
        data = trends.get(day.isoformat())
        for field in ("by_category", category, op):
            if not isinstance(data, dict):
                return None
            data = data.get(field)
        if (isinstance(data, dict) and _positive(data.get("unit"))
                and type(data.get("priced")) is int and data["priced"] >= MIN_PEERS):
            return data

    bases = dict(day=today - timedelta(days=1), week=today - timedelta(days=7), month=_past_month(today, 1),
                 quarter=_past_month(today, 3), year=_past_month(today, 12))
    result = {}
    for category in PROPERTY_VIEWS.values():
        result[category] = {}
        for op in ("sale", "rent"):
            changes = result[category][op] = {}
            current = sample(today, category, op)
            if not current:
                continue
            for key, base in bases.items():
                for offset in range(1 if key=="day" else 3):
                    day = base - timedelta(days=offset)
                    previous = sample(day, category, op)
                    if previous:
                        changes[key] = dict(date=day.isoformat(), unit=previous["unit"],
                                            count=previous["priced"],
                                            change=round(100 * (current["unit"] / previous["unit"] - 1), 2))
                        paired = trends[today.isoformat()].get("pairs", {}).get(category, {}).get(op, {}).get(key)
                        if paired and paired.get("date") == day.isoformat():
                            changes[key]["paired"] = paired
                        break
    return result


def enrich(rows, trends, now, history=(), *, directory=None, stats=None):
    """Добавить оценки в уже проверенные market_analysis.evaluate строки отчёта."""
    today = now.date()
    from .analytics_cache import PriceResults
    cache = PriceResults(directory)
    offers = defaultdict(dict)
    observations = _observations(rows, history or (), today)
    for row in rows:
        for field in ("estimate", "income", "duration"):
            row.pop(field, None)
        if not _current(row) or row.get("op") not in ("sale", "rent") or not _priced(row):
            continue
        key = _segment(row)
        if key:
            bucket = offers[key, row["op"]]
            group = _group(row)
            if group not in bucket or row.get("hours", 0) < bucket[group].get("hours", 0):
                bucket[group] = row
    for row in rows:
        if not _current(row) or row.get("op") not in ("sale", "rent"):
            continue
        key = _segment(row)
        if not key:
            continue
        cache.prices(row, offers[key,row["op"]], offers[key,"rent"], _priced(row), _prices)
        if row["op"] == "sale" and (duration := _duration(row, observations[key])):
            row["duration"] = duration
    cache_stats = cache.commit()
    if stats is not None:
        stats.update(cache_stats)
    return indices(trends or {}, today)

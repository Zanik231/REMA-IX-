"""Локальный отчёт по согласованному снимку БД. Никаких запросов к площадкам."""
from collections import defaultdict
from contextlib import closing
from datetime import timedelta
import json
import os
from pathlib import Path
from tempfile import mkstemp

from .collection_quality import anomalies
from . import archive_audit, market_analysis, market_review, market_profiles, vision, cadastre
from . import market_buildings, property_insights, valuation
from . import investment, quality_plus
from .performance import measurements
from .records import now_dt, TOMSK_TIMEZONE, RU09_SOURCE


OFFERS = """
SELECT s.id_supply AS id, s.external_obj_id AS ext, s.title, s.link_url AS url,
       s.operation_kind AS op, s.date_publication, s.date_first, s.date_last, s.is_active AS active,
       s.dedup_group_id AS grp, src.name AS site, v.name AS category, t.name AS type,
       s.verification_status AS verification, a.house_number AS house, a.street,
       r.name AS region, a.microdistrict_or_zone AS zone, h.id_history AS history_id,
       s.floor_number AS floor, sb.total_floors AS floors, sb.power_kwt AS power,
       p.ceiling_height::float8 AS ceiling, p.has_separate_entrance AS entrance,
       to_jsonb(a)->'geocode_result'->>'provider' AS geo_provider,
       a.latitude::float8 AS ref_lat, a.longitude::float8 AS ref_lon,
       {diagnostic} AS price_state,
       p.total_area::float8 AS area, coalesce(p.latitude,a.latitude)::float8 AS lat,
       coalesce(p.longitude,a.longitude)::float8 AS lon,
       coalesce(nullif(d.name,'Не указан'),nullif(a.microdistrict_or_zone,''),'Без района') AS district,
       l.name AS town,
       concat_ws(', ',l.name,a.street,a.house_number) AS address,
       h.price_amount::float8 AS price, h.price_basis AS basis, h.rent_period AS period,
       h.source_price_per_m2::float8 AS rate, h.source_price_per_m2_rent_period AS rate_period,
       prev.external_obj_id AS repost, {classification} AS status
FROM market_supply s JOIN source_platform src USING(id_source)
JOIN object_profile p USING(id_profile) JOIN object_type t USING(id_type)
JOIN object_view v USING(id_view) JOIN address a USING(id_address)
JOIN settlement l USING(id_settlement) JOIN district_or_okrug d USING(id_district_or_okrug)
JOIN region r USING(id_region)
LEFT JOIN LATERAL (SELECT total_floors,power_kwt FROM spec_building
                   WHERE id_profile=p.id_profile ORDER BY id_building LIMIT 1) sb ON true
LEFT JOIN LATERAL (SELECT * FROM {history} WHERE id_supply=s.id_supply
    ORDER BY date_recording DESC NULLS LAST, id_history DESC LIMIT 1) h ON true
{reposts}
WHERE {condition}
ORDER BY s.date_last DESC, s.id_supply
"""


def offers_query(schema, *, one=False):
    return OFFERS.format(
        condition="s.id_supply=%s" if one else "s.is_active OR s.delisted_at >= %s",
        diagnostic=("(SELECT price_state FROM listing_diagnostic z WHERE z.id_supply=s.id_supply)"
                    if schema["diagnostic"] else "NULL"),
        classification="h.price_status" if schema["reviewed"] else "NULL",
        history="reviewed_price_history" if schema["reviewed"] else "price_history",
        reposts=("LEFT JOIN listing_repost rp ON rp.id_supply=s.id_supply "
                 "LEFT JOIN market_supply prev ON prev.id_supply=rp.previous_id"
                 if schema["reposts"] else "LEFT JOIN market_supply prev ON false"))


def rate_per_m2(row):
    price = row["price"]
    if row.get("price_state") not in (None, "confirmed", "listed"):
        return None
    if not price or price <= 1 or row["op"] not in ("sale", "rent"):
        return None
    if row["op"] == "rent":
        if row["period"] not in ("month", "year"):
            return None
        if row["period"] == "year":
            price /= 12
    if row["basis"] == "per_sqm":
        return price
    if row["basis"] == "total" and row["area"] and row["area"] > 0:
        return price / row["area"]
    return None


def observation(row):
    return dict(operation_kind=row["op"], price=row["price"], price_basis=row["basis"],
                area_m2=row["area"], rent_period=row["period"], source_price_per_m2=row["rate"],
                source_price_per_m2_rent_period=row["rate_period"], price_status=row["status"])


def prepare(row, events, now):
    row = dict(row)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    last = row.pop("date_last")
    row["stamp"] = last.isoformat()
    first = row.pop("date_first")
    since = row.pop("date_publication") or first
    row["first"] = first.astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y")
    if row.get("status") not in (None,"listed","unverified"):
        row["price_state"] = row["status"]
    row.update(hours=max(0, int((now-last).total_seconds()) // 3600),
               checked=last.astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y %H:%M"),
               days=max(0, (now.date()-since.astimezone(TOMSK_TIMEZONE).date()).days),
               unit=rate_per_m2(row), tags=[], history=[])
    flags = anomalies(observation(row), None)
    if row.get("price_state") in ("auction_start", "negotiable", "on_request", "absent", "parse_error", "short_term"):
        flags.clear()
    if row["status"] in ("auction_start", "negotiable", "on_request"):
        flags.pop("условная цена", None)
    # События упорядочены от свежих к старым. Для каждой правки восстанавливаем
    # тогдашнюю площадь и единицы, даже если позже изменился вид сделки.
    state = row.copy()
    for event in events:
        kind, changes = event["kind"], event["changes"]
        stamp = event["changed_at"].astimezone(TOMSK_TIMEZONE)
        # В HTML не дублируем описания, имена и контакты. Полная разница остаётся в БД.
        delta = {k: v if k not in ("description", "title") else None for k, v in changes.items()}
        row["history"].append([stamp.strftime("%d.%m.%Y %H:%M"), kind, delta])
        if stamp < start:
            continue
        if kind in ("new", "returned", "removed", "edit", "conflict"):
            row["tags"].append("repost" if kind == "new" and row["repost"] else kind)
        if kind not in ("edit", "returned", "qwen"):
            continue
        fields = {("op" if k == "operation" else k): pair for k, pair in changes.items() if pair is not None}
        old = {**state, **{k: pair[0] for k, pair in fields.items()}}
        current = {**state, **{k: pair[1] for k, pair in fields.items()}}
        state = old
        if "price" in fields:
            old["status"] = None
        if kind != "qwen" and "operation" not in changes:
            for name, pair in anomalies(observation(current), observation(old)).items():
                if name != "условная цена" or current["status"] not in ("auction_start", "negotiable", "on_request"):
                    flags.setdefault(name, pair)
            if ("price" in changes and "basis" not in changes and "period" not in changes
                    and current.get("price_state") in (None,"listed","confirmed")
                    and old["price"] and current["price"] and old["price"] > current["price"] > 1
                    and current["basis"] in ("per_sqm", "total")
                    and (current["op"] == "sale" or current["period"] in ("month", "year"))):
                row["tags"].append("drop")
                row.setdefault("drop", changes["price"])
                row.setdefault("drop_basis", current["basis"])
                row.setdefault("drop_period", current["period"])
    if flags or "conflict" in row["tags"]:
        row["tags"].append("check")
    row["flags"] = flags
    row["tags"] = list(dict.fromkeys(row["tags"]))
    return row


def snapshot(config, now, *, context=None):
    import psycopg2
    from psycopg2.extras import RealDictCursor
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    events = defaultdict(list)
    with closing(psycopg2.connect(**config)) as conn:
        conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL statement_timeout = '60s'")
            cur.execute("""SELECT to_regclass('listing_change') IS NOT NULL AS changes,
                        to_regclass('listing_repost') IS NOT NULL AS reposts,
                        to_regclass('listing_diagnostic') IS NOT NULL AS diagnostic,
                        to_regclass('reviewed_price_history') IS NOT NULL AS reviewed""")
            schema = cur.fetchone()
            if schema["changes"]:
                cur.execute("""SELECT c.id_supply, changed_at, kind,
                               (changes - 'description' - 'title')
                               || CASE WHEN changes ? 'description' THEN '{"description":null}'::jsonb ELSE '{}'::jsonb END
                               || CASE WHEN changes ? 'title' THEN '{"title":null}'::jsonb ELSE '{}'::jsonb END AS changes
                               FROM listing_change c JOIN market_supply s USING(id_supply)
                               WHERE s.is_active OR s.delisted_at >= %s ORDER BY id_change DESC""", (start,))
                for item in cur:
                    events[item["id_supply"]].append(item)
            prices = defaultdict(list)
            cur.execute("""SELECT id_supply, date_recording, price_amount::float8, price_basis, rent_period
                           FROM price_history JOIN market_supply s USING(id_supply)
                           WHERE s.is_active OR s.delisted_at >= %s
                           ORDER BY date_recording DESC NULLS LAST, id_history DESC""", (start,))
            for h in cur:
                date = h["date_recording"]
                prices[h["id_supply"]].append([date.astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y %H:%M")
                    if date else "—",h["price_amount"],h["price_basis"],h["rent_period"]])
            cur.execute(offers_query(schema), (start,))
            rows = [prepare(dict(row,prices=prices[row["id"]]), events[row["id"]], now) for row in cur]
            market_review.attach(cur,rows)
            cadastre.attach(cur,rows)
            land = {r["id"]:r for r in rows if r.get("category")=="Земля"}
            if land:
                from .land_purpose import purpose
                cur.execute("""SELECT s.id_supply,s.description_text,v.name AS land_vri
                    FROM market_supply s LEFT JOIN LATERAL (SELECT id_vri FROM spec_land
                        WHERE id_profile=s.id_profile ORDER BY id_land LIMIT 1) sl ON true
                    LEFT JOIN land_vri_types v ON v.id_vri=sl.id_vri
                    WHERE s.id_supply=ANY(%s::bigint[])""",(list(land),))
                for item in cur:
                    row = land[item["id_supply"]]
                    row["purpose"] = purpose(dict(row,land_vri=item["land_vri"],description=item["description_text"]))
            missing = {r["id"]:r for r in rows if r["site"]==RU09_SOURCE and r["op"]=="rent"
                       and not r["period"] and r.get("price") and r["active"] and not r.get("approved")}
            if missing:
                # Для ранее собранных карточек проверяем текст локально. Сам текст в HTML не отдаём.
                from .rent_evidence import infer
                cur.execute("SELECT id_supply,description_text FROM market_supply WHERE id_supply=ANY(%s::bigint[])",
                            (list(missing),))
                for item in cur:
                    row = missing[item["id_supply"]]
                    period, source = infer(dict(observation(row),description=item["description_text"],
                                                _price_state=row.get("price_state")))
                    if period:
                        row["text_period"] = [period,source]
            market_profiles.sellers(cur,rows,schema["reposts"])
            vision.attach(cur,rows)
            property_insights.attach(cur,rows,cache_dir=context.get("cache_dir") if context else None)
            quality_plus.attach(cur,rows)
            if context is not None:
                from . import exposure
                predecessors = investment.attach(cur,rows,schema)
                context["removals"] = exposure.attach(cur,rows,schema,now,predecessors)
                context["buildings"] = market_buildings.archived(cur, rows, start)
                context["history"] = valuation.history(cur, now, changes=schema["changes"])
            return rows


def render(rows, now, notices, *, trends=None, archive=None, monitoring=False, collection=False,
           indices=None, buildings=None, health=False, forecasts=None, quality=None):
    payload = dict(rows=rows, stamp=now.strftime("%d.%m.%Y · %H:%M"), date=now.date().isoformat(),
                   reviewKinds=quality_plus.REVIEW_KINDS, forecasts=forecasts or {}, quality=quality or {},
                   indices=indices or {}, buildings=buildings or {}, health=health,
                   notices=notices, trends=trends or {}, archive=archive or {}, monitoring=monitoring,collection=collection)
    template = Path(__file__).with_name("market.html").read_text(encoding="utf-8")
    scripts = ["market_tools", "market_explorer", "semantic_search", "market_opportunities",
               "market_layers", "jszip.min", "market_workbook", "accuracy", "quality_dashboard"]
    template = template.replace("/*TOOLS*/", "\n".join(
        Path(__file__).with_name(name+".js").read_text(encoding="utf-8") for name in scripts))
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return template.replace("/*DATA*/", data.replace("<", "\\u003c"))


def publish(path, text):
    fd, name = mkstemp(dir=path.parent, prefix=".market-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(text)
        Path(name).replace(path)
    finally:
        Path(name).unlink(missing_ok=True)


def generate(config, directory, notices=(), *, media_dir=None, audit_limit=1200, schedule=False):
    now = now_dt().astimezone(TOMSK_TIMEZONE)
    context = {"cache_dir": directory}
    with measurements.time("report_query"):
        rows = snapshot(config, now, context=context)
    directory.mkdir(parents=True, exist_ok=True)
    notices = list(notices)
    media_dir = media_dir or directory.parent.parent / "media"
    audit = {}
    try:
        with measurements.time("archive_index"):
            audit = archive_audit.inventory(media_dir, directory / "media-audit.json", limit=audit_limit)
            archive_audit.enrich(rows, audit)
        if audit and audit["free"] < max(2*1024**3, audit["capacity"]*.1):
            notices.append("мало места на диске медиаархива")
    except (OSError,ValueError,TypeError,KeyError) as error:
        notices.append(f"проверка архива прервана ({type(error).__name__})")
    vision.validate(rows,audit)
    with measurements.time("property_insights"):
        segments = {}
        photo_stats = property_insights.enrich(rows, audit, directory, limit=audit_limit, segments=segments)
    with measurements.time("market_analysis"):
        market_analysis.evaluate(rows)
        quality = quality_plus.enrich(rows)
        quality["photos"] = dict(photo_stats or {},segments=segments)
        from .release_check import coverage
        quality["coverage"] = coverage(rows)
    if schedule:
        from .release_check import check
        try:
            issues = check(rows,directory,now)
            if issues:
                notices.append(f"проверить качество данных в {len(issues)} группах")
        except (OSError,ValueError,TypeError,AttributeError):
            notices.append("сравнение качества недоступно")
        try:
            market_review.update_queue(config,rows)
        except Exception as error:
            notices.append(f"не удалось обновить очередь сверки цен ({type(error).__name__})")
    trends = market_analysis.daily_series(rows, now, directory/"trends.json")
    with measurements.time("valuation"):
        quality["valuations"] = {}
        indices = valuation.enrich(rows, trends, now, history=context.get("history", ()),
                                   directory=directory, stats=quality["valuations"])
        investment.enrich(rows)
        property_insights.summarize(rows)
        try:
            forecasts = investment.evaluate_forecasts(rows, now, directory/"forecast-history.json",
                                                        removals=context.get("removals", ()))
        except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError):
            forecasts = {}
            notices.append("проверка прежних прогнозов недоступна")
    html = render(rows, now, notices, trends=trends, archive=archive_audit.summary(audit),
                  forecasts=forecasts, quality=quality,
                  indices=indices, buildings=context.get("buildings"), health=True,
                  monitoring=schedule or (directory/"quality-monitor.json").is_file(),
                  collection=(directory/"collection-status.html").is_file())
    publish(directory / f"{now:%Y-%m-%d}.html", html)
    publish(directory / "index.html", html)
    counts = [sum(tag in r["tags"] for r in rows) for tag in ("new", "drop", "check", "removed")]
    summary = (f"Новых {counts[0]}  ·  Снижений {counts[1]}  ·  Проверить {counts[2]}  ·  Снято {counts[3]}")
    if notices:
        summary += "  ·  " + " / ".join(notices)
    publish(directory / "summary.txt", f"{now:%d.%m %H:%M}  ·  {summary}")
    print(f"[Рынок] {summary}. Отчёт {directory / 'index.html'}")
    if schedule:
        from .market_alerts import notify
        notify(rows, directory)

"""Метрики считаются отдельно для продажи и аренды. Исходные поля не меняются."""
from collections import defaultdict
from datetime import timedelta
from statistics import median, quantiles
import json

from .collection_progress import write_json_atomic


from .local_geo import location_checks, distance, point
from .records import PROPERTY_VIEWS, RU09_SOURCE, VIEW_LAND, price_consistency
from .market_profiles import profiles
from .land_purpose import purpose


def mark_price(row, reason):
    row["price_issue"] = reason
    for tag in ("suspect","check"):
        if tag not in row["tags"]:
            row["tags"].append(tag)
    if "reasons" in row and "Аномалия цены или площади" not in row["reasons"]:
        row["reasons"]["Сомнительная цена"] = 20
        row["score"] = max(0,row["score"]-20)


def eligible(r):
    return (r["active"] and not r.get("stale") and not r.get("price_issue")
            and r.get("verification") not in ("fetch_failed", "page_unavailable", "possibly_removed"))


def compare(candidates, detect):
    # Каждую цену проверяем отдельно. От каждой группы дублей в сравнение
    # попадает цена самой свежей подходящей карточки.
    group = {}
    for row in candidates:
        if row["score"] >= 80 and "check" not in row["tags"] and not row.get("price_issue"):
            group.setdefault(row.get("grp") or row["id"],row)
    if len(group) < 5:
        return
    for row in (candidates if detect else group.values()):
        key = row.get("grp") or row["id"]
        peers = [p["unit"] for k,p in group.items() if k != key and .67 <= p["area"]/row["area"] <= 1.5
                 and p["unit"] > 0]
        if len(peers)<5:
            continue
        reference = median(peers)
        gap = (1-row["unit"]/reference)*100
        if detect:
            if (row["unit"] <= reference*.2 or row["unit"] >= reference*5) and not row.get("approved"):
                mark_price(row,"Ставка отличается от медианы аналогов минимум в пять раз")
                row.update(reference=reference,peers=len(peers),gap=round(gap,1))
        else:
            row.update(reference=reference, peers=len(peers), gap=round(gap,1))
            if row["unit"] <= reference*.8:
                row["tags"].append("deal")


def evaluate(rows):
    for r in rows:
        r.pop("geo_issue",None)
        if r["category"]==VIEW_LAND and "purpose" not in r:
            r["purpose"] = purpose(r)
    location_checks(rows)
    for r in rows:
        if "suspect" in r["tags"] and "check" in r["tags"] and not r.get("flags") and "conflict" not in r["tags"]:
            r["tags"].remove("check")
        r["tags"] = [t for t in r["tags"] if t not in ("stale","deal","suspect","combined","long","similar")]
        for key in ("price_issue","price_check","reference","peers","gap","members"):
            r.pop(key,None)
        r["stale"] = r["active"] and r.get("hours",0) >= 168
        if r["stale"]:
            r["tags"].append("stale")
        check = price_consistency(dict(price=r.get("price"), price_basis=r.get("basis"), area_m2=r.get("area"),
                  source_price_per_m2=r.get("rate"), source_price_per_m2_rent_period=r.get("rate_period"),
                  operation_kind=r["op"], rent_period=r.get("period"), _price_state=r.get("price_state")))
        if check:
            r["price_check"] = check
        if not r.get("approved"):
            if check and check["status"]=="conflict":
                mark_price(r,"Общая сумма расходится со ставкой и площадью")
            elif any(key in r.get("flags",{}) for key in ("цена","цена за м²","ставка на сайте и по расчёту")):
                mark_price(r,"Резкое изменение или несогласованная ставка")
            elif r.get("price_state") in ("unverified","parse_error"):
                mark_price(r,"Требуется повторная проверка исходной цены")
        reasons = {}
        if r.get("pictures"):
            r["pictures"].sort()
        def deduct(label, points):
            reasons[label] = points
        if r.get("lots"):
            r["unit"] = None
            deduct("Несколько объектов с разными ценами",25)
            if "check" not in r["tags"]:
                r["tags"].append("check")
        elif not r.get("unit"):
            deduct("Нет сравнимой цены", 25)
        if not r.get("area"):
            deduct("Нет площади", 25)
        if not point(r):
            deduct("Нет координат", 10)
        if r.get("geo_issue"):
            deduct(r["geo_issue"], 20)
        if r.get("hours",0) >= 24:
            deduct("Давность проверки", 20 if r["hours"] >= 168 else 10 if r["hours"] >= 72 else 5)
        if r.get("flags") or r.get("price_issue"):
            deduct("Аномалия цены или площади", 20)
        if "conflict" in r["tags"]:
            deduct("Расхождение с Qwen", 15)
        if r.get("damaged"):
            deduct("Не удалось прочитать изображение", 5)
        if r.get("verification") in ("fetch_failed", "page_unavailable", "possibly_removed"):
            deduct("Последняя проверка не удалась",15)
        r.update(score=max(0,100-sum(reasons.values())), reasons=reasons)
        if r.get("similar"):
            r["tags"].append("similar")
        if not r.get("approved") and (r.get("geo_issue") or r.get("flags") or r.get("damaged") or r.get("price_state") in ("absent","parse_error","unverified")
                or r.get("similar") or r.get("insights",{}).get("conflicts") or r["score"] < 65) and "check" not in r["tags"]:
            r["tags"].append("check")

    groups = defaultdict(list)
    for r in rows:
        comparable_type = r.get("purpose") if r["category"]==VIEW_LAND else r.get("type")
        if (eligible(r) and r.get("unit") and r["area"]
                and r.get("district") not in (None,"Без района")
                and comparable_type not in (None,"Не указано")):
            key = (r["op"],r["town"],r["district"],r["category"],comparable_type)
            groups[key].append(r)
    for group in groups.values():
        compare(group, True)
        compare(group, False)
    profiles(rows)
    rent_hints(rows)


def rent_hints(rows):
    """Подсказки не изменяют цену, период, подбор аналогов или медиану."""
    peers = defaultdict(dict)
    by_id = {r["id"]:r for r in rows}

    def key(r):
        return r["category"],r["town"],r["district"],r.get("purpose") if r["category"]==VIEW_LAND else r["type"]

    def usable(r):
        return (eligible(r) and r.get("unit") and r["op"] == "rent"
                and r.get("period") in ("month","year") and "check" not in r["tags"]
                and r.get("area") and r["score"] >= 80)

    for r in rows:
        r.pop("rent_hint",None)
        r["tags"] = [t for t in r["tags"] if t not in ("missing_period","period_hint")]
        if usable(r):
            peers[key(r)].setdefault(r.get("grp") or r["id"],r)
    for r in rows:
        if (r.get("lots") or r["op"] != "rent" or r.get("period") or not r["active"] or (r.get("price") or 0) <= 1
                or r.get("price_state") not in (None,"listed","confirmed")):
            continue
        r["tags"].append("missing_period")
        if r.get("site") != RU09_SOURCE or not eligible(r) or r.get("approved"):
            continue
        period, source = r.get("text_period") or (None,None)
        hint = None
        if period:
            hint = dict(period=period,source=source)
        elif (r.get("basis") == "total" and r.get("area") and r["area"] > 0
              and (r["category"]!=VIEW_LAND or r.get("purpose"))
              and not r.get("rate_period") and "check" not in r["tags"]):
            matches = []
            for other in r.get("members",()):
                p = by_id[other]
                if (p["site"] != r["site"] and usable(p) and p.get("basis") == "total"
                        and r.get("address") and r.get("house") and p.get("address") == r["address"]
                        and key(p) == key(r) and p["area"] == r["area"] and p["price"] == r["price"]):
                    matches.append(p)
            rate = r["price"]/r["area"]
            if matches and len({p["period"] for p in matches}) == 1:
                hint = dict(period=matches[0]["period"],source="duplicate",id=matches[0]["id"])
            elif (not matches and not r.get("members") and r.get("district") not in (None,"Без района")
                    and r.get("type") not in (None,"Не указано") and r.get("rate")
                    and abs(r["rate"]/rate - 1) <= .05):
                samples = [p["unit"] for p in peers.get(key(r),{}).values()
                           if .67 <= p["area"]/r["area"] <= 1.5]
                if len(samples) >= 7:
                    low, mid, high = quantiles(samples,n=4,method="inclusive")
                    possible = [k for k,unit in (("month",rate),("year",rate/12)) if low <= unit <= high]
                    if len(possible) == 1 and high <= 3*low:
                        hint = dict(period=possible[0],source="peers",count=len(samples),median=mid)
        if hint:
            r["rent_hint"] = hint
            r["tags"].append("period_hint")


def daily_snapshot(rows):
    # Внутри БД цены остаются за м². В сегменте земли график использует рубли за сотку.
    by_category = {}
    categories = dict.fromkeys([*PROPERTY_VIEWS.values(), *(r["category"] for r in rows)])
    for category in categories:
        scale = 100 if category == VIEW_LAND else 1
        segment = by_category[category] = {}
        for op in ("sale","rent"):
            unique = {}
            for r in rows:
                if eligible(r) and r["op"] == op and r["category"] == category:
                    unique.setdefault(r.get("grp") or r["id"],r)
            rates = [r["unit"]*scale for r in unique.values() if r.get("unit")]
            segment[op] = dict(count=len(unique),unit=round(median(rates),2) if rates else None,
                               priced=len(rates))
    snapshot = {"by_category":by_category}
    for op in ("sale","rent"):
        # Старые читатели получают общие счётчики. Смешанная медиана не вычисляется.
        segments = [s[op] for s in by_category.values()]
        total = sum(s["count"] for s in segments)
        priced = sum(s["priced"] for s in segments)
        nonempty = [c for c in by_category if by_category[c][op]["count"]]
        rate = None
        if len(nonempty)==1 and priced:
            c = nonempty[0]
            rate = round(by_category[c][op]["unit"]/(100 if c == VIEW_LAND else 1),2)
        snapshot[op] = dict(count=total,unit=rate,priced=priced)
    return snapshot


def daily_series(rows, now, path):
    try:
        series = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(series, dict):
            series = {}
    except (OSError,ValueError):
        series = {}
    # Год к году с учётом високосного дня и двух дней допуска на пропуски.
    cutoff = (now.date()-timedelta(days=368)).isoformat()
    today = now.date().isoformat()
    series = {d:v for d,v in series.items() if cutoff <= d < today and isinstance(v,dict)}
    series[today] = daily_snapshot(rows)
    from .paired_index import attach
    attach(rows, series, now.date(), path.parent)
    write_json_atomic(path,series)
    return series

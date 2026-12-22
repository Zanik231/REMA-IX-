"""Воспроизводимые подсказки для ручной проверки. Ни одно значение не заменяет исходное."""
from collections import defaultdict
from statistics import median

from . import accuracy, parcel_evidence
from .land_purpose import _resolve
from .local_geo import _address, distance, point
from .property_types import PROPERTY_TYPES
from .records import VIEW_COMMERCIAL, VIEW_LAND


REVIEW_KINDS = {
    VIEW_COMMERCIAL: [t["name"] for t in PROPERTY_TYPES] + ["Торгово-офисные", "Производственно-складские"],
    VIEW_LAND: ["ИЖС", "ЛПХ", "СНТ / ДНП", "Промышленное", "Сельскохозяйственное", "Коммерческое"],
}
_UNKNOWN = {None, "", "Не указано", "Не указан", "Не указана", "Другое", "Прочее"}
_AMBIGUOUS = _UNKNOWN | {"Нежилое"}
_HIDDEN = {"fetch_failed", "page_unavailable", "possibly_removed"}
_USAGE = {
    VIEW_COMMERCIAL: {
        "Офис": ("офис", "офисы", "офисное помещение", "офисные помещения", "бизнес центр"),
        "Склад": ("склад", "склады", "складское помещение", "складская площадь", "ангар"),
        "Производство": ("цех", "производственное помещение", "производство", "автосервис", "мастерская"),
        "Торговля": ("магазин", "торговое помещение", "торговые площади", "торговая площадь", "торговый зал"),
        "Здание": ("отдельно стоящее здание", "отдельностоящее здание"),
        "Нежилое": ("помещение свободного назначения", "помещения свободного назначения", "псн"),
        "Бизнес": ("готовый бизнес", "действующий бизнес"),
        "Торгово-офисные": ("торгово офисные", "торгово офисное"),
        "Производственно-складские": ("производственно складские", "производственно складское"),
    },
    VIEW_LAND: {
        "ИЖС": ("ижс", "индивидуальное жилищное строительство", "для индивидуального жилищного строительства"),
        "ЛПХ": ("лпх", "для ведения личного подсобного хозяйства", "личное подсобное хозяйство"),
        "СНТ / ДНП": ("снт", "днп", "дачное строительство", "садовое товарищество", "для садоводства"),
        "Промышленное": ("промышленного назначения", "промзона", "промназначения", "для размещения производства"),
        "Сельскохозяйственное": ("сельскохозяйственного назначения", "сельхозназначения", "для сельхозпроизводства"),
        "Коммерческое": ("коммерческое назначение", "коммерческого назначения", "коммерческий участок"),
    },
}


def _words(text):
    return "".join(c if c.isalnum() else " " for c in (text or "").casefold().replace("ё","е")).split()


def _kinds(category, text):
    words = _words(text)
    if any(w.startswith(("возмож", "перевод", "подой", "подход", "перспект", "рядом", "сосед", "вблизи",
                         "перевест", "перевед", "смена", "планиру", "бывш", "соседств")) or
           w in {"не", "без", "нет", "или", "напротив", "около"} for w in words):
        return set()
    if category != VIEW_LAND and "под" in words:
        # «Под офис» описывает возможное использование, а не текущую функцию помещения.
        return set()
    phrase = " " + " ".join(words) + " "
    labels = {label for label,examples in _USAGE.get(category,{}).items()
              if any(" "+term+" " in phrase for term in examples)}
    if "Бизнес" in labels:
        return {"Бизнес"}
    return labels


def _description(category, text):
    # Не ищем характеристику в произвольном месте рекламного описания.
    labels = set()
    for line in (text or "")[:1600].replace(";","\n").splitlines()[:5]:
        fragment = " ".join(line.strip(" –•").partition(". ")[0].split()).casefold().replace("ё","е")
        if fragment.startswith(("продается ", "сдается ", "продам ", "сдам ", "назначение", "тип помещения",
                                "вид разрешенного использования", "земельный участок", "участок ", "ври ")):
            labels.update(_kinds(category,fragment))
    return labels


def attach(cur, rows):
    """В снимок выводим только найденные названия из словаря, без фрагментов описания."""
    selected = {r["id"]:r for r in rows if r.get("active")}
    if not selected:
        return
    cur.execute("""
        SELECT s.id_supply, left(s.description_text,16000) AS description_text, v.name AS land_vri,
               p.cadastral_number AS cadastre, to_jsonb(a)->>'geocode_status' AS geocode_status,
               CASE WHEN a.latitude IS NOT NULL AND a.longitude IS NOT NULL
                    THEN to_jsonb(a)->'geocode_result' END AS geocode_result
        FROM market_supply s
        JOIN object_profile p ON p.id_profile=s.id_profile
        JOIN address a ON a.id_address=p.id_address
        LEFT JOIN LATERAL (SELECT id_vri FROM spec_land WHERE id_profile=s.id_profile
                           ORDER BY id_land LIMIT 1) sl ON true
        LEFT JOIN land_vri_types v ON v.id_vri=sl.id_vri
        WHERE s.id_supply=ANY(%s::bigint[])""",(list(selected),))
    groups = defaultdict(list)
    for item in cur:
        r = selected[item["id_supply"]]
        accuracy.observe(r,item,groups)
        if not _needs_label(r):
            continue
        desc = item["description_text"]
        if r["category"]==VIEW_LAND and _resolve(dict(r,description=desc,land_vri=item["land_vri"]))[1]=="conflict":
            r["kind_blocked"] = True
        labels = _description(r["category"],desc)
        if labels:
            r["kind_evidence"] = sorted(labels)
    parcel_evidence.attach_references(groups)


def _needs_label(row):
    if row.get("review_kind"):
        return False
    if row.get("category") == VIEW_LAND:
        return not row.get("purpose")
    return row.get("category")==VIEW_COMMERCIAL and row.get("type") in _AMBIGUOUS


def _current(r):
    return (r.get("active") and not r.get("stale") and r.get("hours",0)<168
            and r.get("verification") in (None,"found"))


def _street_key(row):
    if ((row.get("original") or {}).get("address",row.get("address"))!=row.get("address")
            or row.get("town") in _UNKNOWN or row.get("region") in _UNKNOWN):
        return None
    address = _address(row)
    if not address:
        return None
    (region, town, street, house, zone),kind = address
    return (region,town,street,row.get("district"),zone), kind, house


def _pin(r):
    pin = point(r)
    if not r.get("geo_issue") and pin and pin!=(0,0) and abs(pin[0])<85:
        return pin


def _representative(candidates):
    if not candidates:
        return None
    a = tuple(median(v) for v in zip(*(_pin(r) for r in candidates)))
    if any(distance(a,_pin(r))>.045 for r in candidates):
        return None
    return a, [r["id"] for r in candidates[:4]]


def _geo(key, houses, kinds):
    if not key:
        return
    street, kind, number = key
    group = houses.get(street)
    if len(kinds[street] | ({kind} if kind else set()))>1:
        return
    if group and number in group:
        match = _representative(group[number])
        if match:
            pin, ids = match
            return dict(lat=pin[0],lon=pin[1],ids=ids,method="same_house",reason="Ориентир другого объявления по тому же адресу")
        return
    # Если у цели нет микрорайона, допускаем только один микрорайон этого дома
    # в том же административном районе и с непротиворечивыми точками.
    if not street[-1] and street[-2] not in _UNKNOWN and street[-2]!="Без района":
        broad = (*street[:-1],None)
        candidates = houses.get(broad,{}).get(number,[])
        if (candidates and len(kinds[broad] | ({kind} if kind else set()))<=1
                and len({_street_key(r)[0][-1] for r in candidates})==1):
            match = _representative(candidates)
            if match:
                pin, ids = match
                return dict(lat=pin[0],lon=pin[1],ids=ids,method="same_house",reason="Ориентир по тому же дому и району, микрорайон не указан")
    if not group:
        return
    # Корпуса, дробные номера, противоположная сторона и экстраполяция исключены.
    if not number.isdecimal() or len(number)>4 or not 1<=int(number)<=9999 or str(int(number))!=number:
        return
    center = int(number)
    lo = next((v for v in range(center-2, max(0,center-9), -2) if str(v) in group),None)
    hi = next((v for v in range(center+2, center+9, 2) if str(v) in group),None)
    if not lo or not hi or hi-lo>10:
        return
    left, right = _representative(group[str(lo)]), _representative(group[str(hi)])
    if not left or not right or not .01<=distance(left[0],right[0])<=.45:
        return
    fraction = (center-lo)/(hi-lo)
    x,y = (round(a+(b-a)*fraction,6) for a,b in zip(left[0],right[0]))
    return dict(lat=x,lon=y,ids=[left[1][0],right[1][0]],method="bounds",
                reason=f"Приблизительно между домами {lo} и {hi} по той же стороне улицы")


def _group(r):
    return r.get("grp") or r["id"]


def _land_nearby(row, donors):
    pin = _pin(row)
    if not pin or row.get("town") in _UNKNOWN or row.get("region") in _UNKNOWN:
        return
    neighbors, uses = {}, set()
    for other in donors.get((row["region"], row["town"]), ()):
        p = _pin(other)
        if _group(other)==_group(row) or not .02<=distance(pin,p)<=.6:
            continue
        uses.add(other["purpose"])
        neighbors.setdefault(_group(other), other)
    locations = {(round(o["lat"],4),round(o["lon"],4)) for o in neighbors.values()}
    if len(locations)<3 or len(uses)!=1:
        return
    items = list(neighbors.values())
    return dict(value=items[0]["purpose"],ids=[o["id"] for o in items[:6]],method="neighbors",
                reason=f"У {len(items)} участков в пределах 600 м совпадает назначение. ВРИ нужно проверить")

# В модель попадают только явные решения из журнала текущей версии.
# Модель ближайших соседей строится заново на каждом снимке, без скрытого состояния.
_STOP = {"продам","продается","аренда","продажа","сдам","сдается","помещение","помещения","нежилое",
         "метров","площадь","земельный","участок","соток","сот","для","под","свободного","назначения",
         "срочно","недвижимость","коммерческая","предлагается","город","томск"}


def _features(row):
    terms = {w for w in _words(row.get("title")) if len(w)>=3 and w.isalpha() and w not in _STOP}
    terms.update("+"+k for k,v in row.get("insights",{}).get("signals",{}).items() if v is True)
    return terms


def _train(rows):
    kinds, periods = defaultdict(list), defaultdict(list)
    used = set()
    for r in rows:
        if not (_current(r) and r.get("decision")):
            continue
        if r.get("review_kind") in REVIEW_KINDS.get(r.get("category"), ()) and (terms := _features(r)):
            kinds[r["category"]].append((r,terms))
            used.add(r["id"])
        if (r.get("op")=="rent" and r.get("approved") and r.get("period") in ("month","year")
                and "period" in (r.get("original") or {}) and r["period"]!=r["original"]["period"]
                and _comparable(r)):
            periods[_segment(r)].append(r)
            used.add(r["id"])
    return kinds, periods, len(used)


def _votes(row, ranked, field, minimum):
    if len(ranked)<minimum:
        return
    nearest, votes = {}, set()
    for _,other in sorted(ranked,key=lambda pair:pair[0]):
        group = _group(other)
        if group==_group(row):
            continue
        votes.add(other[field])
        nearest.setdefault(group,other["id"])
    if len(nearest)>=minimum and len(votes)==1:
        return dict(value=votes.pop(),ids=list(nearest.values())[:6],method="learned",
                    reason=f"Локальный классификатор · согласны примеры из {len(nearest)} групп с ручной проверкой")


def _learned_kind(r, kinds):
    samples = kinds.get(r["category"])
    if not samples or not (features := _features(r)):
        return
    # Индекс Жаккара ≥ 0,5 и не менее двух общих информативных признаков.
    ranked = []
    for other,words in samples:
        common = len(features & words)
        similarity = common / len(features | words)
        if common>=2 and similarity>=.5:
            ranked.append((1-similarity,other))
    return _votes(r, ranked, "review_kind", 3)


def _kind(r, donors, kinds):
    if not _needs_label(r) or r.get("kind_blocked") or r.get("use_dispute"):
        return
    category = r["category"]
    if category==VIEW_LAND and _resolve(r)[1]=="conflict":
        return
    sources = [r["land_hint"]] if r.get("land_hint") else []
    title = _kinds(category,r.get("title"))
    for name in title:
        sources.append(dict(value=name,reason="Формулировка заголовка",ids=[],method="title"))
    for name in r.get("kind_evidence",[]):
        sources.append(dict(value=name,reason="Формулировка описания",ids=[],method="description"))
    if category==VIEW_LAND:
        for name in _kinds(category,r.get("zone")):
            sources.append(dict(value=name,reason="Название территории. ВРИ нужно проверить",ids=[],method="zone"))
        if not sources and (nearby := _land_nearby(r,donors)):
            sources.append(nearby)
    if learned := _learned_kind(r,kinds):
        sources.append(learned)
    if len({s["value"] for s in sources})==1 and sources[0]["value"]!=r.get("type"):
        return sources[0]
    if r.get("land_hint") and len({s["value"] for s in sources})>1:
        r["use_dispute"] = True


def _comparable(r):
    return (_current(r) and not r.get("price_issue") and r.get("op")=="rent" and r.get("basis")=="total"
            and r.get("price_state") in (None,"listed","confirmed") and (r.get("price") or 0)>1
            and (r.get("area") or 0)>0 and r.get("type") not in _UNKNOWN
            and (r.get("category")!=VIEW_LAND or r.get("purpose")))


def _segment(r):
    return (r.get("site"),r.get("category"),r.get("region"),r.get("town"),
            r.get("district"),r.get("purpose") or r.get("type"))


def _learned_period(row, periods):
    if row.get("town") in _UNKNOWN or row.get("district") in _UNKNOWN or row.get("district")=="Без района":
        return
    ranked = []
    for other in periods.get(_segment(row),()):
        rate = (other["price"]/other["area"])/(row["price"]/row["area"])
        area = other["area"]/row["area"]
        if .8<=rate<=1.25 and .67<=area<=1.5:
            ranked.append((abs(1-rate)+abs(1-area),other))
    return _votes(row,ranked,"period",5)


def _history(r):
    # Не переносим период через смену сделки или единиц. Прежняя разметка
    # могла подставлять период по умолчанию, поэтому это только подсказка.
    if any("operation" in changes or "area" in changes or "basis" in changes
           for _,_,changes in r.get("history",())):
        return []
    return [dict(value=period,ids=[],method="history",reason=f"Такая же сумма и единица в истории от {stamp}. Проверьте прежний период")
            for stamp,amount,basis,period in r.get("prices",())
            if basis==r.get("basis") and amount==r["price"] and period in ("month","year")]


def _cross_key(r):
    if r.get("category")!=VIEW_COMMERCIAL or not (address := _street_key(r)):
        return
    return (address, r["type"], r["price"], r["area"])


def _period(r, listings, periods):
    current = r.get("rent_hint")
    previous = r.pop("period_dispute",None)
    if current and current["source"]=="enhanced":
        r.pop("rent_hint",None)
        r["tags"] = [t for t in r["tags"] if t!="period_hint"]
        current = None
    if not _comparable(r) or r.get("period") or r.get("rate_period") or r.get("approved") or r.get("flags"):
        return
    if current and current["source"] not in ("peers","enhanced"):
        return
    if not current and previous:
        current = r["rent_hint"] = previous
        if "period_hint" not in r["tags"]:
            r["tags"].append("period_hint")
    sources = _history(r)
    for other in listings.get(_cross_key(r),()):
        if r.get("site")==other.get("site"):
            continue
        if any(other.get(k)!=r[k] for k in ("floor","floors","power") if r.get(k) is not None and other.get(k) is not None):
            continue
        sources.append(dict(value=other["period"],ids=[other["id"]],method="duplicate",
                            reason="На другой площадке совпадают полный адрес, тип, площадь и цена"))
    if learned := _learned_period(r, periods):
        sources.append(learned)
    if r.get("building_period"):
        sources.append(r["building_period"])
    if not sources:
        return
    values = {s["value"] for s in sources}
    if current and current["source"]=="peers":
        values.add(current["period"])
    if len(values)!=1:
        if current:
            r["period_dispute"] = current
            r.pop("rent_hint",None)
            r["tags"] = [t for t in r["tags"] if t!="period_hint"]
        return
    hint = sources[0].copy()
    hint["ids"] = [i for s in sources for i in s["ids"]][:6]
    if len(sources)>1:
        hint["reason"] = " · ".join(dict.fromkeys(s["reason"] for s in sources[:3]))
    r["rent_hint"] = dict(period=hint["value"],source="enhanced",reason=hint["reason"],ids=hint["ids"],method=hint["method"])
    if "period_hint" not in r["tags"]:
        r["tags"].append("period_hint")
    return hint


def _passports(rows):
    grouped = defaultdict(list)
    for r in rows:
        if r.get("grp"):
            grouped[r["grp"],r.get("op"),r.get("category")].append(r)
    count = 0
    for members in grouped.values():
        if len(members)<2:
            continue
        fields = []
        for key in ("type","purpose","review_kind","address","area","floor","floors","power","ceiling","entrance"):
            entries = defaultdict(list)
            for m in members:
                value = m.get(key)
                if value not in _UNKNOWN and (key!="address" or m.get("house")):
                    entries[value].append(m["id"])
            for value,ids in entries.items():
                fields.append(dict(key=key,value=value,ids=ids,conflict=len(entries)>1))
        passport = dict(ids=[m["id"] for m in members],fields=fields)
        for r in members:
            r["passport"] = passport
        count += 1
    return count


def _event_tags(r):
    tags = r["tags"]
    if r.get("active"):
        if "removed" in tags:
            tags.remove("removed")
            if "returned" in tags and "reactivated" not in tags:
                tags.append("reactivated")
        if r.get("verification") in _HIDDEN and "transient" not in tags:
            tags.append("transient")
    elif r.get("verification")!="removed_confirmed":
        if "removed" in tags:
            tags.remove("removed")
        if "transient" not in tags:
            tags.append("transient")


def enrich(rows):
    """После market_analysis.evaluate. Возвращает числа подсказок и уникальных паспортов."""
    summary = dict(geo=0,kind=0,period=0,passports=0,reactivated=0,transient=0,training=0)
    stats = summary["precision"] = accuracy.prepare(rows, _street_key)
    houses = defaultdict(lambda:defaultdict(list))
    kinds = defaultdict(set)
    land = defaultdict(list)
    listings = defaultdict(list)
    for r in rows:
        r.pop("suggestions",None)
        r.pop("passport",None)
        r["tags"] = [x for x in r.get("tags",()) if x not in ("suggestions","transient")]
        if (not r.get("active") or "returned" not in r["tags"]) and "reactivated" in r["tags"]:
            r["tags"].remove("reactivated")
        _event_tags(r)
        for tag in ("transient","reactivated"):
            summary[tag] += tag in r["tags"]
        if not _current(r) or r.get("lots"):
            continue
        if _pin(r) and r.get("geo_precision") not in ("settlement","approximate"):
            if r.get("category")==VIEW_COMMERCIAL and (key := _street_key(r)):
                street,kind,house = key
                if kind:
                    kinds[street].add(kind)
                houses[street][house].append(r)
                broad = (*street[:-1],None)
                if kind:
                    kinds[broad].add(kind)
                houses[broad][house].append(r)
            if r.get("category")==VIEW_LAND and r.get("purpose"):
                land[r.get("region"),r.get("town")].append(r)
        if (_comparable(r) and r.get("period") in ("month","year")
                and "check" not in r["tags"] and (match := _cross_key(r))):
            listings[match].append(r)
    training, periods, summary["training"] = _train(rows)
    summary["passports"] = _passports(rows)
    for r in rows:
        if not r.get("active"):
            continue
        proposals = {}
        if r.get("parcel_hint"):
            proposals["geo"] = r["parcel_hint"]
            stats["parcel"] += 1
        if r.get("category")==VIEW_COMMERCIAL and r.get("lat") is None and r.get("lon") is None:
            if geo := _geo(_street_key(r),houses,kinds):
                proposals["geo"] = geo
        if r.get("lots"):
            r.pop("rent_hint",None)
            r["tags"] = [t for t in r["tags"] if t!="period_hint"]
        else:
            if kind := _kind(r,land,training):
                proposals["kind"] = kind
                stats["purpose"] += r.get("category")==VIEW_LAND
            if period := _period(r,listings,periods):
                proposals["period"] = period
            if hint := r.get("rent_hint"):
                hint.setdefault("method",hint["source"].removesuffix("_rate"))
                stats["periods"] += 1
        for key in ("parcel_hint","land_hint","building_period"):
            r.pop(key,None)
        if proposals:
            r["suggestions"] = proposals
            r["tags"].append("suggestions")
            for key in proposals:
                summary[key] += 1
    return summary

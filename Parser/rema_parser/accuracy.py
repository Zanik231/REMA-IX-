"""Проверка составных предложений, точности и расхождений в одном снимке."""
from collections import Counter, defaultdict
from itertools import combinations
from statistics import median

from . import parcel_evidence
from .local_geo import _key, _street, _verified, distance, point
from .rent_evidence import area_quote
from .records import parse_price_block, VIEW_COMMERCIAL, VIEW_LAND


# У строки есть собственные площадь, цена и валюта. Отдельные списки площадей
# и цен не сопоставляем по позиции. Ремонт, обеспечительные платежи и т.п.
# не попадают в начало строки с таким форматом.
def _lot_sections(text):
    for line in text[:16000].replace(";", "\n").replace("•","\n").splitlines():
        # В однострочных описаниях отделяем только завершённые ценовые блоки.
        # «кв. м.» и «тыс. руб.» остаются внутри блока.
        line = " ".join(line.casefold().split()).lstrip("–—- ")
        start = 0
        if len(line)>1024:
            continue
        for i, char in enumerate(line[:-1]):
            if char not in ".," or line[i+1]!=" ":
                continue
            prefix = line[start:i]
            if prefix.endswith(("₽","руб","рублей","месяц","год","мес","м²","м2")) and (
                    next_word:=line[i+2:i+16]) and (next_word[0].isdecimal() or
                    next_word.startswith(("офис ","помещение ","участок ","блок ","лот ","склад ","кабинет "))):
                if not any(w in prefix for w in ("₽","руб"," р.")):
                    continue
                yield prefix
                start = i+2
        yield line[start:]


def lots(text, op):
    result = {}
    for line in _lot_sections(text):
        if op=="sale":
            for prefix in ("продам ","продажа ","продается ","продаётся "):
                if line.startswith(prefix):
                    line = line[len(prefix):]
                    break
        elif line.startswith(("продам ","продажа ","продается ","продаётся ")):
            continue
        marker,_,rest = line.partition(" ")
        if marker.endswith((")", ".")) and marker[:-1].isdecimal():
            line = rest
        pair = area_quote(line)
        if not pair:
            continue
        area,amount = pair
        quote = parse_price_block(amount.rstrip("."))
        if not area or not quote or quote["price"]<=1 or (op=="sale" and quote["rent_period"]):
            continue
        key = (area,quote["price"],quote["price_basis"],quote["rent_period"])
        result[key] = dict(area=area,price=quote["price"],basis=quote["price_basis"],period=quote["rent_period"])
        if len(result)>30:
            return []
    # Две цены одного помещения могут быть тарифами или скидкой.
    if len({k[0] for k in result})>=2:
        return list(result.values())
    return []


def geocoder_kind(row, item):
    pin = point(row)
    if not pin or pin!=(row.get("ref_lat"),row.get("ref_lon")):
        return
    if row.get("geo_provider")=="local_exact" and item.get("geocode_status")=="confirmed":
        return "building"
    if _verified(dict(row,geocode_status=item.get("geocode_status"),geocode_result=item.get("geocode_result")),
                 _street(row.get("street"))[1]):
        return "building"
    meta = item.get("geocode_result")
    response = meta.get("response") if isinstance(meta,dict) else None
    if not isinstance(response,dict) or not isinstance(response.get("results"),list):
        return
    kinds = {v.get("result_type") for v in response["results"] if isinstance(v,dict)
             and (v.get("lat"),v.get("lon"))==pin and isinstance(v.get("result_type"),str)}
    if kinds and kinds<={"city","town","village","municipality"}:
        return "settlement"
    if kinds and kinds<={"street","district","suburb","neighbourhood","postcode"}:
        return "approximate"


def observe(row,item,groups):
    for field in ("pin_kind","lots","parcel_text","land_evidence","cad_group","parcel_map","parcel_blocked","vri_label"):
        row.pop(field,None)
    if parts := lots(item.get("description_text") or "",row.get("op")):
        row["lots"] = parts
    if level := geocoder_kind(row,item):
        row["pin_kind"] = level
    parcel_evidence.collect(row,item,groups)


def precision(row):
    pin = point(row)
    if not pin or pin==(0,0):
        return "missing"
    if row.get("geo_issue"):
        return "disputed"
    if row.get("geo_provider")=="cadastre_csv":
        return "parcel" if row.get("category")==VIEW_LAND else "cadastre"
    if row.get("geo_provider")=="cadastre_confirmed":
        return "building"
    if "lat" in (old := row.get("original") or {}) and pin!=(old["lat"],old.get("lon")):
        return "manual"
    return row.get("pin_kind") or "unverified"


def _known(r):
    return r.get("active") and not r.get("stale") and r.get("hours",0)<168 and r.get("verification") in (None,"found")


def _equal(left, right, tolerance):
    return abs(left-right)<=max(0.01,tolerance*max(left,right))


def _total(r):
    if (r.get("price_issue") or r.get("flags") or r.get("price_state") not in (None,"confirmed","listed")
            or (r.get("price") or 0)<=1 or r.get("basis") not in ("total","per_sqm")):
        return
    scale = 1
    if r.get("op")=="rent":
        if r.get("period") not in ("month","year"):
            return
        if r["period"]=="year":
            scale = 12
    if r["basis"]=="total":
        return r["price"]/scale
    if (r.get("area") or 0)>0:
        return r["price"]*r["area"]/scale


# Не называем ошибкой отсутствие поля, округление ставки или молчание второй площадки.
_CHECK_FIELDS = {"area":.01,"power":.05,"ceiling":.03,"floor":0,"floors":0,"entrance":None,"purpose":None}
_MISSING = (None,"","Не указано","Не указан","Не указана","Без района")


def _differences(a,b):
    if a.get("category")==VIEW_COMMERCIAL and a.get("type")!=b.get("type") and all(
            v.get("type") not in (*_MISSING,"Нежилое","Другое","Прочее") for v in (a,b)):
        yield "type",a["type"],b["type"]
    for name,tol in _CHECK_FIELDS.items():
        x,y = a.get(name),b.get(name)
        if x in _MISSING or y in _MISSING:
            continue
        if x!=y and (tol is None or not _equal(x,y,tol)):
            yield name,x,y
    # Сравниваем суммы по одной сделке. Отдельный тариф у меньшей площади
    # не является расхождением цены крупного помещения.
    if a.get("op")==b.get("op") and a.get("area") and b.get("area") and _equal(a["area"],b["area"],.01):
        x,y = _total(a),_total(b)
        if x and y and not _equal(x,y,.01):
            yield "total",round(x,2),round(y,2)


def _conflicts(groups):
    seen = set()
    for entries in groups.values():
        # Массовое повторение одного ключа может означать целый деловой центр.
        if len(entries)>25:
            continue
        for a,b in combinations(entries,2):
            pair = tuple(sorted((a["id"],b["id"])))
            if pair in seen or not a.get("site") or not b.get("site") or a["site"]==b["site"]:
                continue
            seen.add(pair)
            for field,x,y in _differences(a,b):
                for left,right,first,second in ((a,b,x,y),(b,a,y,x)):
                    left.setdefault("site_conflicts",[]).append(dict(field=field,id=right["id"],own=first,other=second))


def _land_match(r,others):
    """Блокируем перенос по номеру, если известные адреса или площади расходятся."""
    if r.get("parcel_blocked") or r.get("geo_issue") or not _known(r):
        return False
    group = [r,*others]
    if any(v.get("category")!=VIEW_LAND or v.get("parcel_blocked") or v.get("geo_issue") or
           (v.get("original") or {}).get("address",v.get("address"))!=v.get("address") for v in group):
        return False
    for key in ("region","town","house","zone","district"):
        if len({_key(o[key]) for o in group if o.get(key) not in _MISSING})>1:
            return False
    streets = [_street(o.get("street")) for o in group if o.get("street") not in _MISSING]
    if any(len(set(parts)-{""})>1 for parts in zip(*streets)):
        return False
    areas = [o["area"] for o in group if (o.get("area") or 0)>0]
    return not areas or _equal(max(areas),min(areas),.01)


def _parcel_hints(row, group):
    # Подсказки никогда не переиспользуются в качестве подтверждений.
    others = [o for o in group if o["id"]!=row["id"]]
    if not _land_match(row,others):
        if row.get("parcel_blocked") or others:
            row["parcel_warning"] = True
        return
    candidate = row.get("parcel_map") or {}
    points = []
    if candidate:
        points.append((candidate["pin"],"parcel_map","Точка внутри локального контура с тем же кадастровым номером",[]))
    if row.get("parcel_text"):
        points.append((row["parcel_text"],"coordinates","Координаты участка из описания продавца",[]))
    uses = [(value,"land_use","В описании явно указано назначение",[]) for value in row.get("land_evidence",[])]
    if row.get("vri_label"):
        uses.append((row["vri_label"],"land_use","Назначение по полю ВРИ в карточке",[]))
    if candidate.get("vri"):
        uses.append((candidate["vri"],"parcel_map","ВРИ в локальном справочнике участков",[]))
    if row.get("purpose"):
        uses.append((row["purpose"],"land_use","",[]))
    for other in others:
        if other.get("site")==row.get("site"):
            continue
        if other.get("geo_precision") in ("parcel","manual") and point(other):
            points.append((point(other),"cadastre","Подтверждённая точка с тем же кадастровым номером",[other["id"]]))
        if other.get("purpose") and not other.get("kind_blocked"):
            uses.append((other["purpose"],"cadastre","Назначение на другой площадке с тем же кадастровым номером",[other["id"]]))
    if point(row):
        points.append((point(row),"source","",[]))
    if len(points)>1 and any(distance(points[0][0],v[0])>.05 for v in points[1:]):
        row["parcel_warning"] = True
    elif points and row.get("lat") is None and row.get("lon") is None:
        pin,method,reason,ids = points[0]
        row["parcel_hint"] = dict(lat=pin[0],lon=pin[1],method=method,reason=reason,ids=ids)
    if len({v[0] for v in uses})>1 or row.get("kind_blocked"):
        row["use_dispute"] = True
    elif uses and not row.get("purpose") and not row.get("parcel_warning"):
        value,method,reason,_ = uses[0]
        row["land_hint"] = dict(value=value,method=method,reason=reason,ids=[i for v in uses for i in v[3]][:6])


def _building_period(r,entries):
    """Только ориентир. У всех независимых помещений одна и та же размерность ставки."""
    if (r.get("period") or r.get("rate_period") or not r.get("rate") or not r.get("area")
            or not r.get("price") or not _equal(r["rate"]*r["area"],r["price"],.005)):
        return
    peers = {}
    for other in entries:
        group = other.get("grp") or other["id"]
        if (group==(r.get("grp") or r["id"]) or not .67<=other["area"]/r["area"]<=1.5
                or other["area"]==r["area"] or other.get("price_issue") or other.get("lots")):
            continue
        peers.setdefault(group,other)
    if len(peers)<3 or len({o["area"] for o in peers.values()})<3:
        return
    rates = [v["unit"] for v in peers.values()]
    if min(rates)<=0 or max(rates)>1.8*min(rates):
        return
    mid = median(rates)
    options = [k for k,rate in (("month",r["rate"]),("year",r["rate"]/12)) if .75<=rate/mid<=1.25]
    if len(options)==1:
        return dict(value=options[0],method="building",ids=[v["id"] for v in peers.values()][:6],
                    reason=f"Ставки в том же доме близки только при этом периоде. Помещений для сравнения {len(peers)}. Косвенный признак")


def prepare(rows, street_key):
    groups, parcels, buildings = defaultdict(list), defaultdict(list), defaultdict(list)
    levels = Counter()
    for r in rows:
        for key in ("site_conflicts","parcel_warning","use_dispute","land_hint","parcel_hint","building_period"):
            r.pop(key,None)
        r["tags"] = [t for t in r["tags"] if t not in ("multi_lot","site_conflict","geo_approx")]
        if not r.get("active"):
            continue
        precision_key = r["geo_precision"] = precision(r)
        levels[precision_key]+=1
        if precision_key in ("settlement","approximate","disputed"):
            r["tags"].append("geo_approx")
        if r.get("lots"):
            r["tags"].append("multi_lot")
        if not _known(r) or r.get("lots"):
            continue
        if r.get("grp"):
            groups["group",r["category"],r.get("op"),r["grp"]].append(r)
        if r.get("cad_group"):
            # В рекламе офиса могут дать номер всего здания. Без совпадения
            # этажа и площади такие помещения нельзя сравнивать как один объект.
            if r.get("category")==VIEW_LAND:
                groups["cad",r["category"],r.get("op"),r["cad_group"]].append(r)
            elif r.get("floor") is not None and r.get("area"):
                groups["cad",r["category"],r.get("op"),r["cad_group"],r["floor"],r["area"]].append(r)
            parcels[r["cad_group"]].append(r)
        if (r.get("op")=="rent" and r.get("category")==VIEW_COMMERCIAL
                and r.get("period") in ("month","year") and (r.get("unit") or 0)>0
                and (r.get("area") or 0)>0 and r.get("score",0)>=80 and "check" not in r["tags"]
                and not r.get("geo_issue") and not r.get("price_issue") and (key:=street_key(r))):
            buildings[key,r.get("type")].append(r)
    _conflicts(groups)
    for r in rows:
        if r.get("site_conflicts"):
            r["tags"].append("site_conflict")
        if not _known(r) or r.get("lots"):
            continue
        if r.get("category")==VIEW_LAND:
            _parcel_hints(r,parcels.get(r.get("cad_group"),()))
        elif (r.get("op")=="rent" and r.get("category")==VIEW_COMMERCIAL and not r.get("period")
              and not r.get("geo_issue") and not r.get("site_conflicts") and (key:=street_key(r))):
            if match := _building_period(r,buildings.get((key,r.get("type")),())):
                r["building_period"] = match
    return dict(pins=dict(levels),lots=sum("multi_lot" in r["tags"] for r in rows),
                conflicts=sum("site_conflict" in r["tags"] for r in rows),parcel=0,purpose=0,periods=0)

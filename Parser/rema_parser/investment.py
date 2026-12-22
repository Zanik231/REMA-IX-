"""Анализ истории предложения. Снятие и изменение запрошенной цены не означают сделку."""
from collections import defaultdict
from datetime import datetime, date
import json
from math import isfinite
from statistics import median

from .collection_progress import write_json_atomic
from .records import TOMSK_TIMEZONE
from .valuation import _segment
from .exposure import first_event
from . import drop_forecast


def attach(cur, rows, schema):
    """Цепочка подтверждённых перепубликаций, без цикла и перехода к другому типу сделки."""
    current = {r["id"]:r for r in rows if r.get("repost")}
    if not current or not schema["reposts"]:
        return {}
    history = "reviewed_price_history" if schema["reviewed"] else "price_history"
    cur.execute("""
        WITH RECURSIVE chain AS (
          SELECT id_supply AS target,id_supply AS id,ARRAY[id_supply] AS path FROM market_supply
             WHERE id_supply=ANY(%s::bigint[])
          UNION ALL
          SELECT c.target,r.previous_id,path||r.previous_id
          FROM chain c JOIN listing_repost r ON c.id=r.id_supply
          JOIN market_supply a ON a.id_supply=c.id
          JOIN market_supply b ON b.id_supply=r.previous_id
          JOIN object_profile x ON a.id_profile=x.id_profile
          JOIN object_profile y ON b.id_profile=y.id_profile
          WHERE NOT r.previous_id=ANY(path) AND cardinality(path)<20
            AND a.id_source=b.id_source AND a.operation_kind=b.operation_kind
            AND x.id_type=y.id_type AND x.total_area=y.total_area AND b.date_first<=a.date_first
        )
        SELECT target,id FROM chain WHERE target<>id ORDER BY target,cardinality(path)""", (list(current),))
    prior = defaultdict(list)
    targets = defaultdict(list)
    for item in cur:
        prior[item["target"]].append(item["id"])
        targets[item["id"]].append(item["target"])
    if not prior:
        return {}
    cur.execute(f"""SELECT s.id_supply, s.external_obj_id AS ext,h.date_recording,
               h.price_amount::float8 AS price,h.price_basis,h.rent_period
        FROM market_supply s JOIN {history} h USING(id_supply)
        WHERE s.id_supply=ANY(%s::bigint[]) AND h.date_recording IS NOT NULL
        ORDER BY h.date_recording DESC,h.id_history DESC""",(list(targets),))
    for item in cur:
        stamp=item["date_recording"].astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y %H:%M")
        for target in targets[item["id_supply"]]:
            current[target].setdefault("previous_prices",[]).append(
                [stamp,item["price"],item["price_basis"],item["rent_period"],item["ext"]])
    return prior


def _price(row, price, basis, period):
    if (type(price) not in (int,float) or not isfinite(price) or price<=1
            or basis not in ("total","per_sqm") or not row.get("area")):
        return None
    if row["op"]=="rent":
        if period not in ("month","year"):
            return None
        if period=="year":
            price/=12
    return round(price*row["area"] if basis=="per_sqm" else price,2)


def price_path(row):
    """От последней сравнимой цены назад. Отсекаем смены площади, сделки и неизвестные единицы."""
    if not row.get("unit") or not row.get("area") or row.get("price_issue"):
        return
    last=round(row["unit"]*row["area"],2)
    boundary=None
    for stamp,_,changes in row.get("history",()):
        if any(k in changes for k in ("area","operation","view","object_type")):
            try:
                boundary=datetime.strptime(stamp,"%d.%m.%Y %H:%M")
            except (TypeError,ValueError):
                return
            break
    path=[]
    for stamp,value,basis,period,*earlier in [*row.get("prices",()),*row.get("previous_prices",())]:
        price=_price(row,value,basis,period)
        if price is None or stamp=="—":
            break
        try:
            day=datetime.strptime(stamp,"%d.%m.%Y %H:%M")
        except (ValueError,TypeError):
            break
        if (path and day>path[-1][0]) or (boundary and day<boundary):
            break
        if not path and abs(price-last)>.01:
            break
        path.append((day,price,earlier[0] if earlier else row["ext"]))
        if boundary and day<=boundary:
            break
    if len(path)<2:
        return
    path.reverse()
    changes=[]
    for pt in path:
        if not changes or changes[-1][1]!=pt[1]:
            changes.append(pt)
    if len(changes)<2:
        return
    first=changes[0][1]
    result=dict(start=first,last=last,percent=round(100*(first-last)/first,2),
                since=path[0][0].strftime("%d.%m.%Y"),ext=path[0][2],count=len(changes))
    if len(changes)>=3:
        a,b,c=changes[-3:]
        if (c[0]-b[0]).total_seconds()<=30*86400 and b[1]*100>=a[1]*110 and c[1]*100<=b[1]*95:
            result["rebound"]=dict(before=a[1],peak=b[1],days=(c[0]-b[0]).days,
                                   net=round(100*(a[1]-c[1])/a[1],2))
    return result


def _reconcile(row):
    """Скидка и премия не должны одновременно становиться сигналами к покупке."""
    row.pop("valuation_conflict", None)
    row["tags"] = [t for t in row["tags"] if t != "valuation_conflict"]
    near = row.get("estimate") or {}
    if not (near.get("mid") and row.get("reference") and row.get("area") and row.get("unit")):
        return
    broad = round(row["reference"] * row["area"])
    close = near["mid"]
    asking = round(row["unit"] * row["area"])
    if not broad or not (min(broad, close) <= asking <= max(broad, close)):
        return
    if asking > .8 * max(broad, close) and asking < 1.2 * min(broad, close):
        return
    row["valuation_conflict"] = dict(broad=broad, near=close, asking=asking)
    row["tags"] = [t for t in row["tags"] if t != "deal"] + ["valuation_conflict"]
    near.pop("premium", None)
    near.pop("bargain", None)


def enrich(rows):
    """Сравнительный балл по независимым аналогам. Ценовые предположения не используются."""
    peers=defaultdict(dict)
    for r in rows:
        _reconcile(r)
        r.pop("price_path",None)
        r.pop("liquidity",None)
        r["tags"]=[k for k in r["tags"] if k not in ("real_drop","rebound")]
        if path:=price_path(r):
            r["price_path"]=path
            if path.get("rebound"):
                r["tags"].append("rebound")
            if path["percent"]>0:
                r["tags"].append("real_drop")
        if (r.get("active") and not r.get("stale") and r.get("unit") and not r.get("price_issue")
                and r.get("score",0)>=80 and "check" not in r["tags"] and r.get("verification") in (None,"found")
                and (key:=_segment(r))):
            peers[key,r["op"]].setdefault(r.get("grp") or r["id"],r)
    for r in rows:
        if not r.get("estimate") or not r.get("unit") or "check" in r["tags"] or r.get("price_issue"):
            continue
        key=_segment(r)
        if not key:
            continue
        group=r.get("grp") or r["id"]
        similar=[x for g,x in peers[key,r["op"]].items() if g!=group and .67<=x["area"]/r["area"]<=1.5]
        if len(similar)<5:
            continue
        def percentile(attr):
            return sum(1 if p[attr]>r[attr] else .5 if p[attr]==r[attr] else 0 for p in similar)/len(similar)
        r["liquidity"]=dict(score=round(70*percentile("unit")+30*percentile("days")),count=len(similar),
                            days=round(median(x["days"] for x in similar),1))


def _identity(r):
    return [r.get("site"),str(r.get("ext")),r["category"],r["op"],r.get("area"),r.get("type"),r.get("purpose")]


def _interrupted(row, record):
    if _identity(row)!=record["identity"] or "returned" in row["tags"]:
        return True
    for stamp,kind,changes in row.get("history",()):
        if kind=="returned" or any(k in changes for k in ("area","operation","view","object_type")):
            if datetime.strptime(stamp,"%d.%m.%Y %H:%M").date()>date.fromisoformat(record["date"]):
                return True
    return False


def evaluate_forecasts(rows, now, file, *, removals=()):
    """Один прогноз за 30 дней на объект. Не подгоняем оценки задним числом."""
    today=now.date()
    removals=removals or {}
    state={"pending":{}, "scores":[]}
    if file.exists():
        state=json.loads(file.read_text(encoding="utf-8"))
    by_id={str(r["id"]):r for r in rows}
    pending=state["pending"]
    durations=state.get("durations",{})
    scores=[item for item in state["scores"] if 0<=(today-date.fromisoformat(item[0])).days<=365]
    for key,record in list(durations.items()):
        r=by_id.get(key)
        age=(today-date.fromisoformat(record["date"])).days
        transition=first_event(removals.get(key,()), record, now)
        if transition:
            when,kind=transition
            age=(when-date.fromisoformat(record["date"])).days
            if kind=="removed" and 0<=age<=365 and (today-when).days<=365:
                scores.append([when.isoformat(),"duration",abs(age-record["days"]),None])
            del durations[key]
        elif age>365 or (r and _interrupted(r,record)):
            del durations[key]
        elif r and not r["active"] and r.get("verification")=="removed_confirmed":
            scores.append([today.isoformat(),"duration",abs(age-record["days"]),None])
            del durations[key]
    for key,record in list(pending.items()):
        r=by_id.get(key)
        days=(today-date.fromisoformat(record["date"])).days
        if days<0:
            raise ValueError("Более ранний снимок")
        if first_event(removals.get(key,()),record,now) or (r and _interrupted(r,record)):
            del pending[key]
            continue
        if days>33:
            del pending[key]
            continue
        if not r:
            continue
        if not r["active"] and r.get("verification")=="removed_confirmed":
            del pending[key]
        elif (days>=30 and r["active"] and r.get("unit") and not r.get("price_issue")
              and r.get("hours",999)<=24 and r.get("verification") in (None,"found") and "check" not in r["tags"]):
            observed=r["unit"]*r["area"]
            if observed>0:
                scores.append([today.isoformat(),r["op"],round(100*abs(record["mid"]/observed-1),2),
                               record["low"]<=observed<=record["high"]])
            del pending[key]
    for k,r in by_id.items():
        e=r.get("estimate")
        if r["active"] and r.get("duration"):
            durations.setdefault(k,dict(date=today.isoformat(),at=now.isoformat(),identity=_identity(r),days=r["duration"]["days"]))
        if not e or not r["active"] or r.get("stale") or r.get("price_issue") or "check" in r["tags"]:
            continue
        pending.setdefault(k,dict(date=today.isoformat(),at=now.isoformat(),identity=_identity(r),
            low=e["low"],mid=e["mid"],high=e["high"]))
    drops=state.get("drops", {})
    coverage=drop_forecast.follow(rows,now,drops,removals)
    write_json_atomic(file,dict(pending=pending,durations=durations,scores=scores,drops=drops))
    summary={"pending":len(pending),"durations":len(durations),"drops":coverage}
    for group in ("sale","rent","duration"):
        entries=[x for x in scores if x[1]==group]
        if entries:
            summary[group]=dict(count=len(entries),error=round(median(x[2] for x in entries),2),
                                coverage=round(100*sum(x[3] for x in entries)/len(entries),1) if group!="duration" else None)
    return summary

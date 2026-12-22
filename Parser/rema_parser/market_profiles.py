"""Профили объектов и агрегаты продавцов без включения контактов в HTML."""
from collections import defaultdict
from statistics import median


def seller_role(kind, evidence, count):
    if kind in ("Агентство","Собственник","Застройщик"):
        return dict(role=kind, confidence=95, basis="Тип продавца в карточке")
    if evidence == "agency":
        return dict(role="Вероятно, агентство", confidence=75, basis="Явное указание агентства")
    if evidence == "owner":
        return dict(role="Вероятно, собственник", confidence=70, basis="Указано в описании")
    if count is not None and count >= 10:
        return dict(role="Возможен посредник", confidence=40, basis="Много активных предложений одного профиля")
    return dict(role="Не определён", confidence=0, basis="Недостаточно данных")


def sellers(cur, rows, reposts):
    # Тип или распространённое имя без другого подтверждения не объединяет продавцов.
    join = "LEFT JOIN listing_repost rp USING(id_supply)" if reposts else ""
    repeated = "count(rp.id_supply)" if reposts else "0"
    cur.execute(f"""
        WITH profiles AS (
          SELECT s.id_supply,s.id_source, s.is_active, s.date_first, s.id_seller, t.name AS kind,
              CASE WHEN nullif(to_jsonb(p)->>'phone','') IS NOT NULL
                     OR (t.name IN ('Агентство','Застройщик') AND length(btrim(p.name)) >= 5
                         AND lower(btrim(p.name)) NOT IN ('агентство','агентство недвижимости','не указан','застройщик'))
                   THEN s.id_seller END AS stable,
              CASE WHEN lower(s.description_text) LIKE '%%предложение агентства%%'
                      OR lower(s.description_text) LIKE '%%наше агентство%%' THEN 'agency'
                   WHEN lower(s.description_text) LIKE '%%я собственник%%'
                      OR lower(s.description_text) LIKE '%%напрямую от собственника%%' THEN 'owner' END AS evidence
          FROM market_supply s LEFT JOIN seller_profile p USING(id_seller)
          LEFT JOIN type_seller t USING(id_type_seller)
        ), summary AS (
          SELECT id_source,stable,count(*) AS total,count(*) FILTER (WHERE is_active) AS active,
                 min(date_first) AS since, {repeated} AS reposts
          FROM profiles {join} WHERE stable IS NOT NULL GROUP BY id_source,stable
        )
        SELECT p.id_supply, p.kind, p.evidence, p.stable, a.total, a.active, a.since, a.reposts
        FROM profiles p LEFT JOIN summary a USING(id_source,stable)
        WHERE p.id_supply=ANY(%s::bigint[])
    """, ([r["id"] for r in rows],))
    from .records import TOMSK_TIMEZONE
    by_id = {r["id"]:r for r in rows}
    for item in cur:
        info = seller_role(item["kind"], item["evidence"], item["active"])
        if item["stable"] is not None:
            info.update(total=item["total"],active=item["active"],reposts=item["reposts"],
                        since=item["since"].astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y"),
                        profile=item["stable"])
        by_id[item["id_supply"]]["seller"] = info


def profiles(rows):
    groups, market = defaultdict(list), defaultdict(list)
    unique = set()
    for r in rows:
        key = (r["op"],r["town"],r["type"],r["category"])
        rid = r.get("grp") or r["id"]
        groups[rid].append(r)
        if r["active"] and not r.get("stale") and rid not in unique:
            market[key].append(r.get("days",0))
            unique.add(rid)
    typical = {key:median(days) for key,days in market.items() if len(days)>=5}
    for members in groups.values():
        for r in members:
            if len(members)>1:
                r["members"] = [p["id"] for p in members]
                r["tags"].append("combined")
            prices = r.get("prices") or []
            reductions = sum(1 for latest, earlier in zip(prices,prices[1:])
                             if latest[2:] == earlier[2:] and latest[2] in ("total","per_sqm")
                             and (r["op"] == "sale" or latest[3] in ("month","year"))
                             and latest[1] and earlier[1] and earlier[1] > latest[1] > 1)
            returns = sum(1 for _,kind,_ in r.get("history",[]) if kind=="returned")
            normal = typical.get((r["op"],r["town"],r["type"],r["category"]))
            r["exposure"] = dict(drops=reductions,returns=returns,typical=normal)
            if r["active"] and not r.get("stale") and normal and r.get("days",0)>=max(30,2*normal):
                r["tags"].append("long")

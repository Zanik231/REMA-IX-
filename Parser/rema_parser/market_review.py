"""Подтверждённые решения хранятся отдельно от объявлений. Журнал только дополняется."""
from contextlib import closing
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

SOURCE_FIELDS = ("price","basis","period","area","address","lat","lon")
VERSION = (*SOURCE_FIELDS,"id","ext","site","op","type","active","title","rate","rate_period","price_state","status","history_id")
# Метка обучения не является исходным полем. Хеши старых решений остаются действительными.
FIELDS = (*SOURCE_FIELDS, "review_kind")


def version(row):
    if row.get("status") not in (None,"listed","unverified"):
        row = dict(row,price_state=row["status"])
    payload = json.dumps([row.get(k) for k in VERSION], allow_nan=False, ensure_ascii=False)
    return sha256(payload.encode()).hexdigest()


def validate(row, values):
    if not isinstance(values,dict) or set(values).difference(FIELDS):
        raise ValueError("Разрешены только исправления полей карточки")
    for key,v in values.items():
        if key == "review_kind":
            from .quality_plus import REVIEW_KINDS
            ok = v in REVIEW_KINDS.get(row.get("category"), ())
        elif key == "address":
            ok = isinstance(v,str) and v.strip() and len(v)<=220 and v.isprintable()
        elif key in ("basis","period"):
            ok = v in (("total","per_sqm") if key=="basis" else ("month","year"))
            if key=="period" and row["op"]!="rent":
                ok = False
        else:
            ok = type(v) in (float,int) and abs(v)<=10**13 and isfinite(v)
            if ok:
                ok = (abs(v)<=85 if key=="lat" else abs(v)<=180 if key=="lon" else v>0)
        if not ok:
            raise ValueError("Недопустимое значение поля "+key)
    updated = {**row,**values}
    if (updated.get("lon") is None) != (updated.get("lat") is None):
        raise ValueError("Координаты вводятся парой")
    if "price" in values and (not updated.get("basis") or (row["op"]=="rent" and not updated.get("period"))):
        raise ValueError("Для новой цены укажите единицу и период аренды")
    return values


def attach(cur, rows):
    from .market import rate_per_m2
    from .records import TOMSK_TIMEZONE
    lookup = {r["id"]:r for r in rows}
    for r in rows:
        r.update(revision=version(r),decision=0)
    cur.execute("SELECT to_regclass('listing_decision') IS NOT NULL AS ready")
    if not cur.fetchone()["ready"]:
        return
    cur.execute("""SELECT id_supply,id_decision,decided_at,corrections,revision,approved,undo_of
                   FROM listing_decision WHERE id_supply=ANY(%s::bigint[]) ORDER BY id_decision DESC""",
                (list(lookup),))
    for decision in cur:
        r = lookup[decision["id_supply"]]
        r.setdefault("decisions",[]).append([decision["id_decision"],
            decision["decided_at"].astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y %H:%M"),
            decision["corrections"],decision["undo_of"]])
        if r["decision"]:
            continue
        r["decision"] = decision["id_decision"]
        if not decision["approved"] or r["revision"]!=decision["revision"]:
            continue
        label = decision["corrections"].get("review_kind")
        if label is not None:
            from .quality_plus import REVIEW_KINDS
            if label not in REVIEW_KINDS.get(r.get("category"), ()):
                continue
        r["original"] = {k:r.get(k) for k in FIELDS}
        r.update(decision["corrections"])
        if set(decision["corrections"]) == {"review_kind"}:
            continue
        r.update(approved=True)
        if "price" in decision["corrections"]:
            r["price_state"] = "confirmed"
        r["unit"] = rate_per_m2(r)
        r["tags"] = [t for t in r["tags"] if t!="check"]+["approved"]


def apply(config, filename=None, undo=None):
    """Проверяем всю пачку и фиксируем одной транзакцией с блокировкой версии."""
    import psycopg2
    from psycopg2.extras import RealDictCursor, Json
    from .market_history import ensure_history
    from .market import offers_query
    items = []
    if filename:
        path = Path(filename)
        if path.stat().st_size>4*1024*1024:
            raise ValueError("Слишком большой файл")
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload,dict) or payload.get("format")!="rema-reviews-v1":
            raise ValueError("Неверный формат решений")
        items = payload.get("items")
        if not isinstance(items,list) or not 1<=len(items)<=500:
            raise ValueError("Ожидалось от 1 до 500 решений")
        if not all(isinstance(i,dict) and type(i.get("id")) is int and i["id"]>0 for i in items):
            raise ValueError("Неверный ID")
        if len({i["id"] for i in items})!=len(items):
            raise ValueError("Повторный ID в пачке")
    with closing(psycopg2.connect(**config)) as conn, conn:
        with conn.cursor() as schema:
            schema.execute("SET LOCAL lock_timeout='5s'")
            ensure_history(schema)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT pg_advisory_xact_lock(184617560, 5)")
            if undo:
                cur.execute("SELECT * FROM listing_decision WHERE id_decision=%s",(undo,))
                old = cur.fetchone()
                if not old:
                    raise ValueError("Решение не найдено")
                items = [dict(id=old["id_supply"], decision=undo)]
            if not items:
                raise ValueError("Не заданы решения")
            cur.execute("SELECT to_regclass('reviewed_price_history') IS NOT NULL AS reviewed")
            query = offers_query(dict(cur.fetchone(),diagnostic=True,reposts=True), one=True)
            result = []
            for item in sorted(items,key=lambda i:i["id"]):
                key = item["id"]
                cur.execute("""SELECT p.id_profile FROM object_profile p JOIN market_supply s USING(id_profile)
                               WHERE s.id_supply=%s FOR NO KEY UPDATE OF p, s""",(key,))
                cur.execute(query,(key,))
                row = cur.fetchone()
                if not row:
                    raise ValueError(f"Нет объявления {key}")
                cur.execute("SELECT id_decision FROM listing_decision WHERE id_supply=%s ORDER BY id_decision DESC LIMIT 1",(key,))
                previous = cur.fetchone()
                last = previous["id_decision"] if previous else None
                if item.get("decision") != (last or 0):
                    raise ValueError(f"Решение по {key} уже изменилось, обновите отчёт")
                stamp = version(row)
                if undo:
                    cur.execute("SELECT * FROM listing_decision WHERE id_decision=%s",(old["previous_id"],))
                    prev = cur.fetchone()
                    approved = bool(prev and prev["approved"])
                    changes = prev["corrections"] if prev else {}
                    stamp = prev["revision"] if prev else stamp
                else:
                    if not row["active"]:
                        raise ValueError(f"Объявление {key} неактивно")
                    if stamp!=item.get("revision") or row["site"]!=item.get("site") or row["ext"]!=item.get("ext"):
                        raise ValueError(f"Исходные данные {key} изменились, обновите отчёт")
                    approved,changes = True,validate(row,item.get("values"))
                cur.execute("""INSERT INTO listing_decision(id_supply,revision,previous_id,undo_of,approved,corrections)
                               VALUES (%s,%s,%s,%s,%s,%s) RETURNING id_decision""",
                            (key,stamp,last,undo,approved,Json(changes)))
                result.append(cur.fetchone()["id_decision"])
            return result


def update_queue(config, rows):
    """Не переносить изменения из отчёта, устаревшего во время индексации медиа."""
    import psycopg2
    from psycopg2.extras import execute_values
    from .market_history import ensure_history
    plan = [(r["id"],r.get("price_issue"),r["stamp"]) for r in rows if r["active"] and "stamp" in r]
    with closing(psycopg2.connect(**config)) as conn,conn,conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='5s'")
        ensure_history(cur)
        cur.execute("CREATE TEMP TABLE pending_review(id bigint,reason text,seen timestamptz) ON COMMIT DROP")
        if plan:
            execute_values(cur,"INSERT INTO pending_review VALUES %s",plan,page_size=500)
        cur.execute("""DELETE FROM listing_priority q USING market_supply s
                       WHERE q.id_supply=s.id_supply AND (NOT s.is_active OR EXISTS
                       (SELECT 1 FROM pending_review x WHERE x.id=s.id_supply AND x.seen=s.date_last AND x.reason IS NULL))""")
        cur.execute("""INSERT INTO listing_priority(id_supply,reason)
                       SELECT id,reason FROM pending_review x JOIN market_supply s ON s.id_supply=x.id
                       WHERE reason IS NOT NULL AND s.is_active AND x.seen=s.date_last
                       ON CONFLICT(id_supply) DO UPDATE SET reason=excluded.reason
                       WHERE listing_priority.reason IS DISTINCT FROM excluded.reason""")

"""Время показа объявления и подтверждённые перерывы, включая цепочки перепубликаций."""
from collections import defaultdict
from datetime import datetime, timedelta

from .records import TOMSK_TIMEZONE


def intervals(start, end, events):
    """События поступают по порядку. Повторные снятия не продлевают период показа."""
    opened, spans = start, []
    for at, kind in events:
        if at < start or at > end:
            continue
        if kind == "removed" and opened is not None:
            spans.append((opened, at))
            opened = None
        elif kind == "returned" and opened is None:
            opened = at
    if opened is not None and end >= opened:
        spans.append((opened, end))
    return spans


def elapsed(spans):
    """Считаем полные сутки по объединению наблюдавшихся интервалов."""
    merged = []
    for start, end in sorted(spans):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        else:
            merged[-1] = merged[-1][0], max(end, merged[-1][1])
    if not merged:
        return None
    active = sum((end - start for start, end in merged), timedelta())
    full = merged[-1][1] - merged[0][0]
    return dict(days=active.days, pause=round((full-active).total_seconds()/86400, 2),
                intervals=len(merged), start=merged[0][0].astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y"),
                through=merged[-1][1].astimezone(TOMSK_TIMEZONE).strftime("%d.%m.%Y"))


def attach(cur, rows, schema, now, predecessors):
    """Возвращает события из того же снимка БД для сверки ранее выданных прогнозов.

    Окно в год совпадает с предельным возрастом ожидающего прогноза. Удалённые
    вчера объявления не добавляем в сегодняшнюю витрину.
    """
    ids = {r["id"] for r in rows}
    previous = {p for chain in predecessors.values() for p in chain}
    ids.update(previous)
    cutoff = now - timedelta(days=366)
    cur.execute("""
        SELECT id_supply, least(date_first, date_publication) AS started, date_last,
               delisted_at, is_active, verification_status
          FROM market_supply
         WHERE id_supply=ANY(%s::bigint[]) OR
               (NOT is_active AND verification_status='removed_confirmed' AND delisted_at >= %s)
    """, (list(ids), cutoff))
    known = {r["id_supply"]: r for r in cur}
    events = defaultdict(list)
    if schema["changes"]:
        cur.execute("""
            SELECT id_supply, changed_at, CASE WHEN kind IN ('removed','returned') THEN kind
                                              ELSE 'reset' END AS transition
              FROM listing_change
             WHERE (id_supply=ANY(%s::bigint[]) OR changed_at >= %s)
               AND (kind IN ('removed','returned')
                    OR changes ?| ARRAY['area','operation','view','object_type'])
             ORDER BY changed_at, id_change
        """, (list(ids), cutoff))
        for event in cur:
            events[event["id_supply"]].append((event["changed_at"], event["transition"]))
    for key, record in known.items():
        final = record["delisted_at"]
        if not record["is_active"] and final and record["verification_status"] == "removed_confirmed":
            # delisted_at хранит время проверки. changed_at может быть позже из-за записи в БД.
            seq = events[key]
            if seq and seq[-1][1] == "removed":
                seq.pop()
            seq.append((final, "removed"))
            seq.sort(key=lambda x: x[0])
    for row in rows:
        key = row["id"]
        spans = []
        editions = 0
        for ref in [key, *predecessors.get(key, ())]:
            record = known.get(ref)
            if not record:
                continue
            start = record["started"]
            end = min(record["delisted_at"] or record["date_last"], now)
            transitions = events.get(ref, ())
            reset = next((at for at, kind in reversed(transitions) if kind == "reset"), None)
            if reset:
                start = max(start, min(reset, end))
            intervals_here = intervals(start, end, transitions)
            if intervals_here:
                spans.extend(intervals_here)
                editions += 1
            if reset:
                break
        if age := elapsed(spans):
            age.update(editions=editions)
            row["market_age"] = age
            row["calendar_age"] = row["days"]
            row["days"] = age["days"]
    return {str(k): [(at, kind) for at, kind in seq if cutoff <= at <= now]
            for k, seq in events.items() if seq and seq[-1][0] >= cutoff}


def first_event(events, record, now):
    """Первое подтверждение после выпуска прогноза. Старые прогнозы содержат только день."""
    if record.get("at"):
        since = datetime.fromisoformat(record["at"])
    else:
        day = datetime.fromisoformat(record["date"]).replace(tzinfo=now.tzinfo)
        since = day + timedelta(days=1, microseconds=-1)
        # Архивный прогноз выпускался только для активной карточки. Если
        # последний переход того же дня — снятие без возврата, оно было позже.
        if events and events[-1][1]=="removed" and day <= events[-1][0] <= min(now, since):
            return day.date(), "removed"
    return next(((at.astimezone(TOMSK_TIMEZONE).date(), kind)
                 for at, kind in events if since < at <= now), None)

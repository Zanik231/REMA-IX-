"""Обратимые связи между объявлениями трёх площадок."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import closing
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path
from datetime import timedelta
from .market_history import ensure_history

SOURCES = ('Циан', 'Ру09', 'Авито')


def text(value):
    value = str(value or '').casefold().replace('ё', 'е')
    return ' '.join(''.join(c if c.isalnum() else ' ' for c in value).split())


def cadastral(value):
    parts = str(value or '').strip().split(':')
    if len(parts) != 4 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return ':'.join(str(int(p)) for p in parts) if all(int(p) > 0 for p in parts) else None


def _name(value, prefixes):
    value = text(value)
    for prefix in prefixes:
        if value.startswith(prefix + ' '):
            value = value[len(prefix) + 1:]
            break
    return value if value not in ('', 'не указан', 'не указано', 'нет') else None


def address_key(row):
    region = _name(row.get('region'), ())
    locality = _name(row.get('locality'), ('город', 'г'))
    street = _name(row.get('street'), ('улица', 'ул'))
    # Keep separators: house 1/2 must never become house 12.
    house = ''.join(str(row.get('house') or '').casefold().split())
    if not all((region, locality, street, house)) or not any(c.isdigit() for c in house):
        return None
    return region, locality, street, house


def _area(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _tolerance(area):
    return max(Decimal('.1'), min(Decimal('1'), area * Decimal('.002')))


def match_reason(left, right, *, repost=False):
    """Require physical evidence; never match by price, agency or address alone."""
    if (left.get('source') not in SOURCES or right.get('source') not in SOURCES
            or (left['source'] == right['source']) != repost):
        return None
    if left.get('operation') not in ('sale', 'rent') or left.get('operation') != right.get('operation'):
        return None
    if not left.get('view') or left.get('view') != right.get('view'):
        return None
    for field in ('floor', 'form'):
        if left.get(field) is not None and right.get(field) is not None and left[field] != right[field]:
            return None
    a, b = _area(left.get('area')), _area(right.get('area'))
    if a is None or b is None or abs(a - b) > _tolerance(min(a, b)):
        return None
    first, second = cadastral(left.get('cadastral')), cadastral(right.get('cadastral'))
    if first and second:
        return 'cadastral' if first == second else None
    # Without a shared cadastral number, require complete address and floor
    # (except land), plus a substantial near-identical description.
    key = address_key(left)
    if key is None or key != address_key(right):
        return None
    if left['view'] != 'Земля' and (left.get('floor') is None or right.get('floor') is None):
        return None
    if left.get('type') and right.get('type') and left['type'] != right['type']:
        return None
    first, second = text(left.get('description')), text(right.get('description'))
    if min(len(first), len(second)) < 120 or min(len(first.split()), len(second.split())) < 20:
        return None
    if first == second:
        return 'address_description'
    # Different numbers may describe different rooms inside the same building.
    if [w for w in first.split() if any(c.isdigit() for c in w)] != [w for w in second.split() if any(c.isdigit() for c in w)]:
        return None
    matcher = SequenceMatcher(None, first, second, autojunk=False)
    if matcher.real_quick_ratio() >= .94 and matcher.quick_ratio() >= .94 and matcher.ratio() >= .94:
        return 'address_description'
    return None


def find_groups(rows):
    """Каждая пара внутри группы совпала напрямую, внешних кандидатов нет."""
    buckets = defaultdict(list)
    by_id = {}
    for row in rows:
        if row.get('source') not in SOURCES:
            continue
        area = _area(row.get('area'))
        if area is None:
            continue
        by_id[row['id']] = row
        for kind, key in (('cadastral', cadastral(row.get('cadastral'))), ('address', address_key(row))):
            if key is not None:
                buckets[kind, row.get('view'), row.get('operation'), key].append((area, row['id']))
    candidates = set()
    for entries in buckets.values():
        if len(entries) < 2:
            continue
        sources = defaultdict(list)
        for area, i in entries:
            sources[by_id[i]['source']].append((area, i))
        for left, right in combinations(sources.values(), 2):
            right.sort()
            areas = [area for area, _ in right]
            for area, a in left:
                delta = _tolerance(area)
                for index in range(bisect_left(areas, area - delta), bisect_right(areas, area + delta)):
                    b = right[index][1]
                    candidates.add((min(a, b), max(a, b)))
    neighbours = defaultdict(dict)
    for a, b in sorted(candidates):
        reason = match_reason(by_id[a], by_id[b])
        if reason:
            neighbours[a][b] = neighbours[b][a] = reason
    groups = []
    for a in sorted(neighbours):
        if len(neighbours[a]) >= len(SOURCES):
            continue
        group = {a, *neighbours[a]}
        if a != min(group) or len({by_id[i]['source'] for i in group}) != len(group):
            continue
        if all(neighbours[i].keys() == group - {i} for i in group):
            reason = ('cadastral' if all(neighbours[i][j] == 'cadastral' for i, j in combinations(group, 2))
                      else 'address_description')
            groups.append((tuple(sorted(group)), reason))
    return groups


def find_pairs(rows):
    return [(a, b, reason) for group, reason in find_groups(rows) for a, b in combinations(group, 2)]


def find_reposts(rows):
    """Пары старый ID → новый ID внутри площадки. Исключаем неоднозначность с обеих сторон."""
    buckets = defaultdict(list)
    outgoing, incoming = defaultdict(dict), defaultdict(set)
    for row in sorted(rows, key=lambda x: x['first']):
        keys = (('cad', cadastral(row.get('cadastral'))), ('address', address_key(row)))
        for kind, value in keys:
            if value is None:
                continue
            bucket = buckets[row['source'], row['operation'], row['view'], kind, value]
            for old in bucket:
                if old['first'] >= row['first'] or not -timedelta(days=7) <= row['first'] - old['removed'] <= timedelta(days=180):
                    continue
                if old['type'] != row['type']:
                    continue
                reason = match_reason(old, row, repost=True)
                if reason:
                    outgoing[old['id']][row['id']] = reason
                    incoming[row['id']].add(old['id'])
            if not row['active'] and row['removed']:
                bucket.append(row)
    return [(old, new, why) for old, links in outgoing.items() if len(links) == 1
            for new, why in links.items() if len(incoming[new]) == 1]


SELECT_OFFERS = """
SELECT m.id_supply AS id, s.name AS source, m.operation_kind AS operation,
       m.date_first AS first, m.is_active AS active, m.delisted_at AS removed,
       v.name AS view, t.name AS type, p.object_form AS form,
       p.total_area AS area, p.cadastral_number AS cadastral,
       m.floor_number AS floor, m.description_text AS description,
       r.name AS region, l.name AS locality, a.street, a.house_number AS house
FROM market_supply m JOIN source_platform s USING(id_source)
JOIN object_profile p USING(id_profile) JOIN object_type t USING(id_type)
JOIN object_view v USING(id_view) JOIN address a USING(id_address)
JOIN settlement l USING(id_settlement) JOIN district_or_okrug d USING(id_district_or_okrug)
JOIN region r USING(id_region)
WHERE s.name = ANY(%s)
"""


def deduplicate(config, *, dry_run=False):
    import psycopg2
    from psycopg2.extras import RealDictCursor

    with closing(psycopg2.connect(**config)) as conn, conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute('SELECT pg_advisory_xact_lock(184617560, 1)')
            cur.execute(SELECT_OFFERS, (list(SOURCES),))
            offers = cur.fetchall()
            groups = find_groups(offers)
            reposts = find_reposts(offers)
            if not dry_run:
                with conn.cursor() as schema:
                    ensure_history(schema)
                old_ids = [a for a, b, why in reposts]
                new_ids = [b for a, b, why in reposts]
                cur.execute("""DELETE FROM listing_repost r WHERE NOT EXISTS (
                    SELECT 1 FROM unnest(%s::bigint[], %s::bigint[]) x(a,b)
                    WHERE r.previous_id=x.a AND r.id_supply=x.b)""", (old_ids, new_ids))
                if reposts:
                    cur.execute("""INSERT INTO listing_repost(previous_id,id_supply,reason)
                        SELECT * FROM unnest(%s::bigint[],%s::bigint[],%s::text[])
                        ON CONFLICT (id_supply) DO UPDATE SET reason=excluded.reason
                        WHERE listing_repost.reason IS DISTINCT FROM excluded.reason""",
                                (old_ids, new_ids, [why for a, b, why in reposts]))
                cur.execute("SELECT count(*) AS n FROM pg_attribute WHERE attrelid='market_supply'::regclass "
                            "AND attnum > 0 AND NOT attisdropped "
                            "AND attname IN ('dedup_group_id', 'dedup_reason')")
                if cur.fetchone()['n'] != 2:
                    migration = Path(__file__).resolve().parents[1] / 'sql/add_cross_source_dedup.sql'
                    cur.execute(migration.read_text(encoding='utf-8'))
                # Отсутствие в новом списке снимает старую связь. Совпавшие строки не переписываем.
                ids, anchors, reasons = [], [], []
                for members, reason in groups:
                    ids.extend(members)
                    anchors.extend([members[0]] * len(members))
                    reasons.extend([reason] * len(members))
                cur.execute("""
                    UPDATE market_supply target SET dedup_group_id=x.group_id, dedup_reason=x.reason
                    FROM market_supply m JOIN source_platform s USING (id_source)
                    LEFT JOIN unnest(%s::bigint[], %s::bigint[], %s::text[]) x(id, group_id, reason)
                        ON x.id=m.id_supply
                    WHERE target.id_supply=m.id_supply AND s.name = ANY(%s)
                      AND (target.dedup_group_id, target.dedup_reason) IS DISTINCT FROM (x.group_id, x.reason)
                """, (ids, anchors, reasons, list(SOURCES)))
    triples = sum(len(members) == 3 for members, _ in groups)
    print(f"[Дедупликация] Перепубликаций на той же площадке: {len(reposts)}.")
    print(f"[Дедупликация] {'Найдено' if dry_run else 'Связано'} пар: {len(groups)-triples}, троек: {triples}.")
    return groups

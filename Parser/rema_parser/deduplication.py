"""Conservative, reversible matching of Cian and ru09 offers."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import closing
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path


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


def match_reason(left, right):
    """Require physical evidence; never match by price, agency or address alone."""
    if {left.get('source'), right.get('source')} != {'Циан', 'Ру09'}:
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


def find_pairs(rows):
    """Only mutual, unambiguous one-to-one matches; no transitive merging."""
    buckets = defaultdict(list)
    by_id = {}
    for row in rows:
        if row.get('source') not in ('Циан', 'Ру09'):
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
        ru09 = sorted((area, i) for area, i in entries if by_id[i]['source'] == 'Ру09')
        if not ru09:
            continue
        areas = [area for area, _ in ru09]
        for area, a in entries:
            if by_id[a]['source'] != 'Циан':
                continue
            # Допуск по меньшей площади не превосходит допуска по площади Циана.
            # Не строим все комбинации офисов в одном здании.
            delta = _tolerance(area)
            for index in range(bisect_left(areas, area - delta), bisect_right(areas, area + delta)):
                b = ru09[index][1]
                candidates.add((min(a, b), max(a, b)))
    neighbours = defaultdict(list)
    for a, b in sorted(candidates):
        reason = match_reason(by_id[a], by_id[b])
        if reason:
            neighbours[a].append((b, reason))
            neighbours[b].append((a, reason))
    return [(a, b, reason) for a in sorted(neighbours) for b, reason in neighbours[a]
            if a < b and len(neighbours[a]) == len(neighbours[b]) == 1]


SELECT_OFFERS = """
SELECT m.id_supply AS id, s.name AS source, m.operation_kind AS operation,
       v.name AS view, t.name AS type, p.object_form AS form,
       p.total_area AS area, p.cadastral_number AS cadastral,
       m.floor_number AS floor, m.description_text AS description,
       r.name AS region, l.name AS locality, a.street, a.house_number AS house
FROM market_supply m JOIN source_platform s USING(id_source)
JOIN object_profile p USING(id_profile) JOIN object_type t USING(id_type)
JOIN object_view v USING(id_view) JOIN address a USING(id_address)
JOIN settlement l USING(id_settlement) JOIN district_or_okrug d USING(id_district_or_okrug)
JOIN region r USING(id_region)
WHERE s.name IN ('Циан', 'Ру09')
"""


def deduplicate(config, *, dry_run=False):
    import psycopg2
    from psycopg2.extras import RealDictCursor

    with closing(psycopg2.connect(**config)) as conn, conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute('SELECT pg_advisory_xact_lock(184617560, 1)')
            cur.execute(SELECT_OFFERS)
            pairs = find_pairs(cur.fetchall())
            if not dry_run:
                cur.execute("SELECT count(*) AS n FROM pg_attribute WHERE attrelid='market_supply'::regclass "
                            "AND attnum > 0 AND NOT attisdropped "
                            "AND attname IN ('dedup_group_id', 'dedup_reason')")
                if cur.fetchone()['n'] != 2:
                    migration = Path(__file__).resolve().parents[1] / 'sql/add_cross_source_dedup.sql'
                    cur.execute(migration.read_text(encoding='utf-8'))
                # Отсутствие в новом списке снимает старую связь. Совпавшие строки не переписываем.
                ids, groups, reasons = [], [], []
                for a, b, reason in pairs:
                    ids.extend((a, b))
                    groups.extend((a, a))
                    reasons.extend((reason, reason))
                cur.execute("""
                    UPDATE market_supply target SET dedup_group_id=x.group_id, dedup_reason=x.reason
                    FROM market_supply m JOIN source_platform s USING (id_source)
                    LEFT JOIN unnest(%s::bigint[], %s::bigint[], %s::text[]) x(id, group_id, reason)
                        ON x.id=m.id_supply
                    WHERE target.id_supply=m.id_supply AND s.name IN ('Циан', 'Ру09')
                      AND (target.dedup_group_id, target.dedup_reason) IS DISTINCT FROM (x.group_id, x.reason)
                """, (ids, groups, reasons))
    print(f"[Дедупликация Циан/ru09] {'Найдено' if dry_run else 'Связано'} пар: {len(pairs)}.")
    return pairs

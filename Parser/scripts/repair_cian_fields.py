"""Точечное исправление полей по сохранённым карточкам; по умолчанию только план."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bs4 import BeautifulSoup
import psycopg2
from psycopg2.extras import RealDictCursor

from rema_parser import cian_public as cian
from rema_parser.records import SourceError, now_dt, sanitize_text
from rema_parser.settings import DB_CONFIG, PROJECT_ROOT


def legacy_facts(soup, data):
    facts = {}
    for section in data.get('features', []):
        for item in section.get('features', []):
            if item.get('label') and item.get('value') is not None:
                facts[sanitize_text(item['label']).casefold().rstrip(':')] = sanitize_text(item['value'])
    for key in ('factoids', 'sidebar'):
        for item in data.get(key, []):
            if item.get('title') and item.get('value') is not None:
                facts[sanitize_text(item['title']).casefold().rstrip(':')] = sanitize_text(item['value'])
    for term in soup.select('dt'):
        value = term.find_next_sibling('dd')
        if value:
            facts[sanitize_text(term.get_text(' ', strip=True)).casefold().rstrip(':')] = sanitize_text(value.get_text(' ', strip=True))
    for node in soup.select(cian.FACT_ROWS):
        children = (node.select('span') if node.get('data-name') == 'ObjectFactoidsItem' else
                    [child for child in node.find_all(recursive=False) if child.get_text(strip=True)])
        if len(children) == 2:
            label, value = [sanitize_text(child.get_text(' ', strip=True)) for child in children]
            if label and value:
                facts[label.casefold().rstrip(':')] = value
    return facts


def plan_row(row, soup):
    data = cian._offer_data(soup, row['external_obj_id'])
    offer = data.get('offer') or cian._offer(soup, row['external_obj_id'])
    kind = 'land' if offer.get('category') in ('landSale', 'landRent', 'commercialLandSale', 'commercialLandRent', 'commercialLand') else 'commercial'
    if '/suburban/' in row['link_url']:
        kind = 'land'
    record = cian.detail(soup, row['operation_kind'], kind=kind, url=row['link_url'])
    if record is None:
        return None
    facts = legacy_facts(soup, data)
    changes = {}
    street = row['street'] or ''
    if ('На карте' in street and record.get('street') and 'На карте' not in record['street'] and
            row['house_number'] == record.get('house_number')):
        changes['street'] = dict(old=row['street'], new=record['street'])
    for field, labels, target in (
        ('logistics_markers', ('парковка', 'ворота', 'погрузка и разгрузка'), 'logistics'),
        ('engineering_infrastructure', ('отопление', 'водоснабжение', 'канализация', 'вентиляция', 'электричество', 'газ'), 'engineering'),
    ):
        legacy = '; '.join(f'{label}: {facts[label]}' for label in labels if facts.get(label))
        old, new = row[field], record.get(target)
        if new and new != old and (old is None or old == legacy):
            changes[field] = dict(old=old, new=new)
    if row['has_nds'] is True and record.get('has_nds') is False and 'не включ' in facts.get('налог', '').casefold():
        changes['has_nds'] = dict(old=True, new=False)
    if row['renovation_state'] is None and record.get('finish_state'):
        changes['renovation_state'] = dict(old=None, new=record['finish_state'])
    if not changes:
        return None
    return dict(id_supply=row['id_supply'], id_profile=row['id_profile'], id_address=row['id_address'],
                id_building=row['id_building'], id_market_deal=row['id_market_deal'],
                external_obj_id=row['external_obj_id'], date_last=row['date_last'],
                id_settlement=row['id_settlement'], microdistrict_or_zone=row['microdistrict_or_zone'],
                house_number=row['house_number'], latitude=row['latitude'], longitude=row['longitude'], changes=changes)


def apply_plan(conn, plans):
    counts = Counter()
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '5s'")
        for plan in plans:
            cur.execute('SELECT id_address FROM object_profile WHERE id_profile=%s FOR UPDATE', (plan['id_profile'],))
            profile = cur.fetchone()
            cur.execute('SELECT date_last FROM market_supply WHERE id_supply=%s FOR UPDATE', (plan['id_supply'],))
            observation = cur.fetchone()
            if not profile or profile[0] != plan['id_address'] or not observation or observation[0] != plan['date_last']:
                counts['skipped_concurrent_change'] += 1
                continue
            changes = plan['changes']
            if 'street' in changes:
                values = (plan['id_settlement'], plan['microdistrict_or_zone'], changes['street']['new'], plan['house_number'])
                cur.execute('''SELECT id_address FROM address WHERE id_settlement=%s
                    AND microdistrict_or_zone IS NOT DISTINCT FROM %s AND street IS NOT DISTINCT FROM %s
                    AND house_number IS NOT DISTINCT FROM %s ORDER BY id_address LIMIT 1''', values)
                target = cur.fetchone()
                if target:
                    target_id = target[0]
                else:
                    # Старую строку адреса не меняем: ошибочный адрес мог быть общим для разных улиц.
                    cur.execute('''INSERT INTO address (id_settlement,microdistrict_or_zone,street,house_number,latitude,longitude)
                        VALUES (%s,%s,%s,%s,%s,%s) RETURNING id_address''', (*values, plan['latitude'], plan['longitude']))
                    target_id = cur.fetchone()[0]
                cur.execute('UPDATE object_profile SET id_address=%s WHERE id_profile=%s', (target_id, plan['id_profile']))
                counts['street'] += 1
            for field, table, id_column, identifier in (
                ('logistics_markers', 'spec_building', 'id_building', plan['id_building']),
                ('engineering_infrastructure', 'spec_building', 'id_building', plan['id_building']),
                ('has_nds', 'spec_market_deal', 'id_market_deal', plan['id_market_deal']),
                ('renovation_state', 'spec_market_deal', 'id_market_deal', plan['id_market_deal']),
            ):
                if field in changes and identifier is not None:
                    change = changes[field]
                    if field == 'renovation_state':
                        from rema_parser.renovation import normalize_renovation_state
                        cur.execute('''UPDATE spec_market_deal
                            SET renovation_state=%s,renovation_state_raw=%s
                            WHERE id_market_deal=%s AND renovation_state IS NOT DISTINCT FROM %s''',
                            (normalize_renovation_state(change['new']), change['new'], identifier, change['old']))
                        counts[field] += cur.rowcount
                        continue
                    cur.execute(f'UPDATE {table} SET {field}=%s WHERE {id_column}=%s AND {field} IS NOT DISTINCT FROM %s',
                                (change['new'], identifier, change['old']))
                    counts[field] += cur.rowcount
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='применить точечные исправления после сохранения резервного отчёта')
    args = parser.parse_args()
    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        conn.set_session(readonly=True)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('''SELECT m.id_supply,m.external_obj_id,m.operation_kind,m.link_url,m.date_last,
                (SELECT count(*) FROM market_supply shared WHERE shared.id_profile=p.id_profile) AS profile_uses,
                p.id_profile,p.id_address,p.latitude,p.longitude,a.id_settlement,a.street,a.house_number,a.microdistrict_or_zone,
                b.id_building,b.logistics_markers,b.engineering_infrastructure,d.id_market_deal,d.has_nds,d.renovation_state
                FROM market_supply m JOIN source_platform s USING(id_source) JOIN object_profile p USING(id_profile)
                JOIN address a USING(id_address) LEFT JOIN spec_building b USING(id_profile)
                LEFT JOIN spec_market_deal d USING(id_supply) WHERE s.name='Циан' ORDER BY m.id_supply''')
            rows = [dict(row) for row in cur]
    plans, skipped = [], Counter()
    for number, row in enumerate(rows, 1):
        if row['profile_uses'] != 1:
            skipped['shared_profile'] += 1
            continue
        name = urlsplit(row['link_url']).path.strip('/').replace('/', '_') + '.html'
        path = PROJECT_ROOT / 'logs/cian-pages' / name
        if not path.is_file():
            skipped['no_snapshot'] += 1
            continue
        if row['date_last'] > datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) + timedelta(seconds=3):
            skipped['snapshot_older_than_database'] += 1
            continue
        try:
            soup = BeautifulSoup(path.read_text(encoding='utf-8'), 'lxml')
            plan = plan_row(row, soup)
            if plan:
                plan['snapshot'] = str(path)
                plans.append(plan)
        except (SourceError, OSError, ValueError) as error:
            skipped[type(error).__name__] += 1
        if number % 100 == 0:
            print(f'Проверено {number}/{len(rows)}; исправлений карточек: {len(plans)}', flush=True)
    totals = Counter(field for plan in plans for field in plan['changes'])
    report = dict(created_at=now_dt().isoformat(), applied=False, rows=len(rows), skipped=dict(skipped),
                  planned=dict(totals), plans=plans)
    folder = PROJECT_ROOT / 'logs'
    folder.mkdir(exist_ok=True)
    output = folder / ('cian-field-repair_' + now_dt().strftime('%Y%m%d_%H%M%S_%f') + '.json')
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    print('План:', dict(totals), 'Пропущено:', dict(skipped), flush=True)
    print('Резервный отчёт:', output, flush=True)
    if args.apply:
        with closing(psycopg2.connect(**DB_CONFIG)) as conn:
            report['result'] = apply_plan(conn, plans)
        report['applied'] = True
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
        print('Применено:', report['result'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

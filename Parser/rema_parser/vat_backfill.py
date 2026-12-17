"""Заполнение только пустого НДС у уже сохранённых объявлений."""
import argparse
from collections import Counter, deque
from contextlib import ExitStack, closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from math import isfinite
import json
import logging
import time
from urllib.parse import urlsplit

import psycopg2
from psycopg2.extras import RealDictCursor

from . import avito, cian_public, ru09
from .database import ListingReferences
from .records import DEAL_UNKNOWN, SourceError, VIEW_LAND, now_dt
from .settings import DB_CONFIG, PROJECT_ROOT
from .vat import apply_vat

SOURCES = {'ru09': 'Ру09', 'cian': 'Циан', 'avito': 'Авито'}


def select_missing(conn, source='all', limit=None):
    with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute('''SELECT m.id_supply, m.external_obj_id, m.link_url, m.operation_kind,
            m.description_text, m.date_last, s.name AS source, v.name AS object_view
            FROM market_supply m JOIN source_platform s USING(id_source)
            JOIN object_profile p USING(id_profile) JOIN object_type t USING(id_type)
            JOIN object_view v USING(id_view)
            WHERE NOT EXISTS (SELECT 1 FROM spec_market_deal d
                WHERE d.id_supply=m.id_supply AND d.has_nds IS NOT NULL)
            AND s.name=ANY(%s) ORDER BY CASE s.name WHEN 'Ру09' THEN 0
                WHEN 'Циан' THEN 1 ELSE 2 END, m.id_supply LIMIT %s''',
            (list(SOURCES.values()) if source == 'all' else [SOURCES[source]], limit))
        return [dict(row) for row in cur]


def inventory(conn):
    with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute('''SELECT s.name AS source, count(*) AS total,
            count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM spec_market_deal d
                WHERE d.id_supply=m.id_supply AND d.has_nds IS NOT NULL)) AS missing
            FROM market_supply m JOIN source_platform s USING(id_source)
            GROUP BY s.name ORDER BY s.name''')
        return [dict(row) for row in cur]


def fill_missing(conn, row, value):
    """Сравнение с NULL под блокировкой: повторный запуск не перезаписывает НДС."""
    if not isinstance(value, bool):
        return False
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '5s'")
        cur.execute('SELECT link_url, operation_kind, date_last FROM market_supply WHERE id_supply=%s FOR UPDATE',
                    (row['id_supply'],))
        current = cur.fetchone()
        if not current or tuple(current) != (row['link_url'], row['operation_kind'], row['date_last']):
            return False
        cur.execute('SELECT 1 FROM spec_market_deal WHERE id_supply=%s AND has_nds IS NOT NULL', (row['id_supply'],))
        if cur.fetchone():
            return False
        cur.execute('UPDATE spec_market_deal SET has_nds=%s WHERE id_supply=%s AND has_nds IS NULL',
                    (value, row['id_supply']))
        if not cur.rowcount:
            reference = ListingReferences(cur, {})
            deal = reference._lookup('deal_types', 'id_deal_type', DEAL_UNKNOWN)
            cur.execute('INSERT INTO spec_market_deal (id_supply, id_deal_type, has_nds) VALUES (%s,%s,%s)',
                        (row['id_supply'], deal, value))
    return True


def snapshot_record(row):
    """HTML принимается только для той же карточки и не старее последнего сбора."""
    if row['source'] != SOURCES['cian']:
        return None
    name = urlsplit(row['link_url']).path.strip('/').replace('/', '_') + '.html'
    path = PROJECT_ROOT / 'logs/cian-pages' / name
    if not path.is_file() or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) < row['date_last']:
        return None
    kind = 'land' if row['object_view'] == VIEW_LAND else 'commercial'
    record = cian_public.detail(path.read_text(encoding='utf-8-sig'), row['operation_kind'], kind=kind, url=row['link_url'])
    if record is not None:
        if str(record.get('external_id')) != str(row['external_obj_id']):
            raise SourceError('ID снимка Циана не совпадает с объявлением в БД')
        record['_vat_origin'] = str(path)
    return record


def stored_record(row):
    record = dict(source=row['source'], external_id=row['external_obj_id'], url=row['link_url'],
                  description=row['description_text'], operation_kind=row['operation_kind'], notes=[])
    apply_vat(record)
    record['_vat_origin'] = 'database_description'
    return record


def live_record(row, stack, loaders, wait_seconds=60):
    source = row['source']
    url = row['link_url']
    kind = 'land' if row['object_view'] == VIEW_LAND else 'commercial'
    if source == SOURCES['ru09']:
        if (urlsplit(url).hostname not in ('www.tomsk.ru09.ru', 'tomsk.ru09.ru')
                or ru09._detail_id(url) != str(row['external_obj_id'])):
            raise SourceError('Адрес ru09 не соответствует объявлению в БД')
        response = ru09.http_get(url)
        if response.kind != 'ok':
            raise SourceError(response.error or response.kind)
        record = ru09.parse_detail_html(response.text, object_view=row['object_view'],
                                        operation_kind=row['operation_kind'], expected_id=row['external_obj_id'])
        if record.get('page_state') != 'ok':
            raise SourceError('ru09: карточка недоступна или снята')
    else:
        if source not in loaders:
            context = cian_public.open_browser(wait_seconds=wait_seconds, login=True) if source == SOURCES['cian'] else avito._open_browser()
            loaders[source], _ = stack.enter_context(context)
        selector = cian_public.DETAIL_READY if source == SOURCES['cian'] else avito.DETAIL_TITLE
        html, final_url = loaders[source](url, selector)
        record = (cian_public.detail(html, row['operation_kind'], kind=kind, url=final_url) if source == SOURCES['cian']
                  else avito._detail(html, row['operation_kind'], final_url, kind=kind))
        if record is None or str(record.get('external_id')) != str(row['external_obj_id']):
            raise SourceError('Открыта другая карточка, НДС не сохранён')
    record['_vat_origin'] = 'live_card'
    return record


def _ru09_record(row, delay):
    record = stored_record(row)
    if record.get('has_nds') is not None:
        return record
    try:
        return live_record(row, None, None)
    finally:
        time.sleep(delay)


def _prepare_rows(rows, args):
    """Держим в очереди не более двух заданий на поток, отчёт пишем в порядке БД."""
    pool = None
    pending = deque()
    try:
        for row in rows:
            if args.live and row['source'] == SOURCES['ru09']:
                if pool is None:
                    pool = ThreadPoolExecutor(max_workers=args.threads)
                pending.append((row, pool.submit(_ru09_record, row, args.delay)))
                if len(pending) >= 2 * args.threads:
                    yield pending.popleft()
            else:
                while pending:
                    yield pending.popleft()
                yield row, None
        while pending:
            yield pending.popleft()
    finally:
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='записать найденный НДС только вместо NULL')
    parser.add_argument('--live', action='store_true', help='дочитать оставшиеся карточки с сайтов; Циан/Авито через Chromium')
    parser.add_argument('--status', action='store_true', help='показать количество объявлений без НДС')
    parser.add_argument('--source', choices=('all', *SOURCES), default='all')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--delay', type=float, default=1.0, help='пауза между сетевыми запросами, секунд')
    parser.add_argument('--threads', type=int, default=3, help='потоки повторного чтения ru09; Циан/Авито последовательно')
    parser.add_argument('--wait-seconds', type=int, default=60, help='ожидание ручного входа/проверки Циана')
    args = parser.parse_args()
    if ((args.limit is not None and args.limit < 1) or not isfinite(args.delay) or args.delay < 0
            or not 1 <= args.threads <= 3 or args.wait_seconds < 1):
        parser.error('limit должен быть положительным, delay — неотрицательным, threads — от 1 до 3')
    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        print('До запуска:', json.dumps(inventory(conn), ensure_ascii=False), flush=True)
        if args.status:
            return 0
        rows = select_missing(conn, args.source, args.limit)
        folder = PROJECT_ROOT / 'logs'
        folder.mkdir(exist_ok=True)
        output = folder / ('vat-backfill_' + now_dt().strftime('%Y%m%d_%H%M%S_%f') + '.jsonl')
        counts, loaders, blocked = Counter(), {}, {}
        print(f'Проверка {len(rows)} объявлений. Запись в БД: {args.apply}. Сайты: {args.live}. Отчёт: {output}', flush=True)
        try:
            with output.open('x', encoding='utf-8') as report, ExitStack() as stack:
                # Each source owns a Playwright sync context. Close it before
                # starting another source; nested sync contexts share an event
                # loop and prevent the next browser from opening.
                browser_stack = stack.enter_context(ExitStack())
                browser_source = None
                logger = logging.getLogger('rema_parser.vat')
                stack.callback(logger.setLevel, logger.level)
                logger.setLevel(logging.ERROR)
                prepared = stack.enter_context(closing(_prepare_rows(rows, args)))
                for index, (row, future) in enumerate(prepared, 1):
                    entry = dict(id_supply=row['id_supply'], source=row['source'], id=row['external_obj_id'],
                                 url=row['link_url'], old_value=None)
                    try:
                        if future is not None:
                            record = future.result()
                        else:
                            record = snapshot_record(row)
                            if record is None or (record.get('has_nds') is None
                                                  and record.get('vat_diagnostic', {}).get('status') != 'conflict'):
                                record = stored_record(row)
                        if future is None and record.get('has_nds') is None and args.live:
                            if row['source'] in blocked:
                                raise SourceError(blocked[row['source']])
                            try:
                                if browser_source != row['source']:
                                    browser_stack.close()
                                    loaders.clear()
                                    browser_source = row['source']
                                record = live_record(row, browser_stack, loaders, args.wait_seconds)
                            except (cian_public.CianAccessError, avito.AvitoRateLimited) as error:
                                blocked[row['source']] = str(error)
                                raise
                            finally:
                                time.sleep(args.delay)
                        value = record.get('has_nds')
                        entry.update(has_nds=value, origin=record.get('_vat_origin'), diagnostic=record.get('vat_diagnostic'))
                        if isinstance(value, bool):
                            entry['result'] = ('updated' if fill_missing(conn, row, value) else 'skipped_concurrent_change') if args.apply else 'planned'
                        else:
                            entry['result'] = 'unknown'
                    except (SourceError, OSError, ValueError, psycopg2.Error) as error:
                        conn.rollback()
                        entry.update(result='error', error=str(error))
                    counts[entry['result']] += 1
                    report.write(json.dumps(entry, ensure_ascii=False, default=str) + '\n')
                    report.flush()
                    if index % 25 == 0 or index == len(rows):
                        print(f'Проверено {index}/{len(rows)}: {dict(counts)}', flush=True)
        except KeyboardInterrupt:
            print('Остановлено. Записанные значения сохранены; повторный запуск продолжит оставшиеся.', flush=True)
            return 130
        finally:
            print('Итог:', dict(counts), 'Отчёт:', output, flush=True)
        print('После запуска:', json.dumps(inventory(conn), ensure_ascii=False), flush=True)
        return 3 if counts['error'] else 0


if __name__ == '__main__':
    raise SystemExit(main())

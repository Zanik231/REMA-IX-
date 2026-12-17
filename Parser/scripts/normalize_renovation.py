"""Сохранить текущую отделку отдельно и нормализовать основное поле. Без --apply: просмотр."""
import argparse
from contextlib import closing
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rema_parser.renovation import normalize_renovation_state
from rema_parser.settings import DB_CONFIG


def migrate(conn, apply=False):
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='10s'")
        if apply:
            cur.execute('LOCK TABLE spec_market_deal IN ACCESS EXCLUSIVE MODE')
        cur.execute("""SELECT EXISTS (SELECT 1 FROM pg_attribute
            WHERE attrelid='spec_market_deal'::regclass
            AND attname='renovation_state_raw' AND NOT attisdropped)""")
        exists = cur.fetchone()[0]
        cur.execute('SELECT id_market_deal,renovation_state FROM spec_market_deal ORDER BY id_market_deal')
        rows = cur.fetchall()
        updates = [(normalize_renovation_state(value), ident) for ident, value in rows
                   if value != normalize_renovation_state(value)]
        counts = Counter(normalize_renovation_state(value) for _, value in rows)
        if apply:
            if not exists:
                cur.execute('ALTER TABLE spec_market_deal ADD COLUMN renovation_state_raw TEXT')
                cur.execute('UPDATE spec_market_deal SET renovation_state_raw=renovation_state')
            cur.executemany('UPDATE spec_market_deal SET renovation_state=%s WHERE id_market_deal=%s', updates)
            if not exists:
                cur.execute('SELECT id_market_deal,renovation_state_raw FROM spec_market_deal ORDER BY id_market_deal')
                assert cur.fetchall() == rows, 'Исходные значения изменились'
        return {'applied': apply, 'rows': len(rows), 'changed': len(updates),
                'rawColumnAlreadyExisted': exists,
                'normalized': [{'value': value, 'count': count} for value, count in counts.items()]}


if __name__ == '__main__':
    import psycopg2
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        report = migrate(conn, args.apply)
    print(json.dumps(report, ensure_ascii=False))

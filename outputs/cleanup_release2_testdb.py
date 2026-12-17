"""Remove only the disposable database created for this release's checks."""
import json
from pathlib import Path
import re
import sys

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'Parser'))
from rema_parser.settings import DB_CONFIG
import psycopg2
from psycopg2 import sql

report=json.loads((root/'outputs/release2-testdb.json').read_text(encoding='utf-8'))
name=report['database']
assert re.fullmatch(r'rema_release2_test_\d{8}_\d{6}',name)
assert name != DB_CONFIG['database']
conn=psycopg2.connect(**{**DB_CONFIG,'database':'postgres'})
conn.autocommit=True
try:
    with conn.cursor() as cur:
        cur.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
finally:
    conn.close()
report['removedAfterTests']=True
(root/'outputs/release2-testdb.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        counts={}
        for table in ('market_supply','object_profile','users','subscriptions','payment_orders'):
            cur.execute(f'SELECT count(*) FROM public.{table}')
            counts[table]=cur.fetchone()[0]
(root/'outputs/release2-production-counts.json').write_text(json.dumps(counts,indent=2),encoding='utf-8')
print(json.dumps({'removedTestDatabase':name,'productionRowCounts':counts}))

import json
from pathlib import Path
import sys
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'Parser'))
import psycopg2
from psycopg2 import sql
import requests
from rema_parser.settings import DB_CONFIG
from rema_parser.renovation import RENOVATION_STATES

report = {}
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute('''SELECT count(*),count(renovation_state_raw),count(renovation_state),
            count(*) FILTER (WHERE renovation_state IS NOT NULL AND renovation_state <> ALL(%s))
            FROM spec_market_deal''', (list(RENOVATION_STATES),))
        total, raw, normalized, invalid = cur.fetchone()
        assert invalid == 0
        report['renovation'] = dict(rows=total, raw=raw, normalized=normalized, invalid=invalid)
base = 'http://172.28.0.10'
health = requests.get(base + '/api/health', timeout=15)
health.raise_for_status()
report['health'] = health.json()
response = requests.get(base + '/api/listing-photos', params={'id':'8453328862','source':'avito'}, timeout=20)
response.raise_for_status()
photos = response.json()
assert len(photos) == 6, photos
for url in photos:
    assert url.startswith('/media/avito/62/8453328862/photo-'), url
    result = requests.get(base + url, timeout=15)
    result.raise_for_status()
    assert result.headers.get('Content-Type','').startswith('image/'), result.headers
report['avitoPhotos'] = {'count':len(photos),'allReadableViaWebsite':True,'urls':photos}
test_report = json.loads((root / 'outputs/renovation-testdb.json').read_text(encoding='utf-8'))
name = test_report['database']
assert name.startswith('rema_renovation_test_') and name != DB_CONFIG['database']
assert name.removeprefix('rema_renovation_test_').replace('_','').isdecimal()
admin = psycopg2.connect(**dict(DB_CONFIG, database='postgres'))
admin.autocommit = True
try:
    with admin.cursor() as cur:
        cur.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
finally: admin.close()
test_report['removedAfterTests'] = True
(root / 'outputs/renovation-testdb.json').write_text(json.dumps(test_report,ensure_ascii=False,indent=2),encoding='utf-8')
report['testDatabaseRemoved'] = True
(root / 'outputs/parser-final-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))

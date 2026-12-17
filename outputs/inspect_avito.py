import json
import os
import sys
from pathlib import Path
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'Parser'))
import psycopg2
from psycopg2.extras import RealDictCursor
from rema_parser.settings import DB_CONFIG
report = {}
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute('''SELECT s.id_supply,s.external_obj_id,s.link_url,s.operation_kind,s.is_active,s.title,
            v.name AS object_view,d.renovation_state,d.renovation_state_raw,d.has_nds
            FROM market_supply s JOIN source_platform src USING(id_source)
            JOIN object_profile p USING(id_profile) JOIN object_type t USING(id_type)
            JOIN object_view v USING(id_view) LEFT JOIN spec_market_deal d USING(id_supply)
            WHERE src.name='Авито' ORDER BY s.id_supply''')
        report['listings'] = [dict(row) for row in cur]
report['archives'] = []
for path in (root / 'Parser/media/avito').glob('*/*/manifest.json'):
    manifest = json.loads(path.read_text(encoding='utf-8-sig'))
    report['archives'].append(dict(id=path.parent.name, photos=len(manifest.get('photos') or []),
        screenshot=manifest.get('screenshot_format'), source_date=manifest.get('source_date')))
report['htmlPaths'] = {key: value for key, value in os.environ.items()
    if key.startswith('REMA_AVITO_') and key.endswith('HTML_DIR')}
(root / 'outputs/avito-before.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))

import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Parser'))
import psycopg2
from rema_parser.settings import DB_CONFIG
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute('''SELECT src.name,d.renovation_state,count(*) FROM spec_market_deal d
            JOIN market_supply s USING(id_supply) JOIN source_platform src USING(id_source)
            GROUP BY src.name,d.renovation_state ORDER BY src.name,count(*) DESC''')
        rows = [dict(source=s, value=v, count=n) for s,v,n in cur]
report = {'values': rows}
Path(__file__).with_name('renovation-before.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))

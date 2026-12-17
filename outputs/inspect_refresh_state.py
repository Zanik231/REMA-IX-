import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser'))
import psycopg2
from rema_parser.settings import DB_CONFIG
from rema_parser.renovation import normalize_renovation_state
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute('''SELECT src.name,d.renovation_state_raw,d.renovation_state,count(*)
            FROM spec_market_deal d JOIN market_supply s USING(id_supply)
            JOIN source_platform src USING(id_source)
            GROUP BY src.name,d.renovation_state_raw,d.renovation_state ORDER BY src.name,count(*) DESC''')
        values=[dict(source=s,raw=r,current=v,count=n,normalized=normalize_renovation_state(r if r is not None else v))
                for s,r,v,n in cur]
        cur.execute('''SELECT count(*) FROM spec_market_deal d JOIN description_ai_job j USING(id_supply)
            WHERE d.renovation_state IS NULL AND j.applied_values ? 'finish_state' ''')
        recoverable=cur.fetchone()[0]
        cur.execute('''SELECT src.name,count(*) FILTER(WHERE s.is_active),count(*)
            FROM market_supply s JOIN source_platform src USING(id_source) GROUP BY src.name''')
        counts=cur.fetchall()
report=dict(values=values,appliedFinishButMissingCurrent=recoverable,counts=counts)
(ROOT/'outputs/refresh-before.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))

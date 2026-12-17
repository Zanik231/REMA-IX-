"""Восстановить явно подписанную отделку из карточек, только когда оба поля БД пусты."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser'))
import psycopg2
from psycopg2.extras import RealDictCursor
from bs4 import BeautifulSoup
from rema_parser import cian_public,ru09
from rema_parser.records import sanitize_text
from rema_parser.renovation import normalize_renovation_state
from rema_parser.settings import DB_CONFIG

parser=argparse.ArgumentParser()
parser.add_argument('--apply',action='store_true')
args=parser.parse_args()
plan_path=ROOT/'outputs/archive-finish-plan.json'
if not args.apply:
    with psycopg2.connect(**DB_CONFIG) as conn:
        conn.set_session(readonly=True)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('''SELECT d.id_market_deal,s.external_obj_id,s.link_url,s.operation_kind::text,
                src.name AS source FROM spec_market_deal d JOIN market_supply s USING(id_supply)
                JOIN source_platform src USING(id_source)
                WHERE d.renovation_state IS NULL AND d.renovation_state_raw IS NULL''')
            missing={(x['source'],x['external_obj_id']):dict(x) for x in cur}
    files={}
    for path in (ROOT/'Parser/logs').rglob('*.html'):
        identifier=path.stem.rsplit('_',1)[-1]
        if not identifier.isascii() or not identifier.isdecimal(): continue
        source='Циан' if path.parent.name=='cian-pages' else 'Ру09'
        key=source,identifier
        if key in missing and (key not in files or files[key].stat().st_mtime<path.stat().st_mtime): files[key]=path
    changes=[]
    for index,(key,path) in enumerate(files.items(),1):
        row=missing[key]
        try:
            html=path.read_text(encoding='utf-8-sig')
            if key[0]=='Циан':
                soup=BeautifulSoup(html,'lxml')
                canonical=soup.select_one('link[rel="canonical"][href]')
                if canonical is None or canonical['href'].rstrip('/').rsplit('/',1)[-1]!=key[1]: continue
                data=cian_public._offer_data(soup,key[1])
                facts={**cian_public._facts(soup),**cian_public._data_facts(data)}
                raw=next((facts[label] for label in ('отделка','состояние отделки','состояние','ремонт') if facts.get(label)),None)
                if raw is None:
                    offer=data.get('offer') or cian_public._offer(soup,key[1]) or {}
                    raw=next((offer[label] for label in ('conditionType','repairType') if isinstance(offer.get(label),str) and offer[label].strip()),None)
            else:
                raw=ru09.parse_detail_html(html).get('finish_state')
            raw=sanitize_text(raw) or None
            if raw:
                changes.append(dict(**row,raw=raw,normalized=normalize_renovation_state(raw),file=str(path)))
        except Exception as error:
            print('Skipped',path.name,str(error).splitlines()[0][:180],flush=True)
        if index%25==0: print(f'{index}/{len(files)} candidates={len(changes)}',flush=True)
    report={'scanned':len(files),'candidates':len(changes),'changes':changes,
            'rawValues':[dict(value=k,count=v) for k,v in Counter(x['raw'] for x in changes).items()]}
    plan_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
else:
    report=json.loads(plan_path.read_text(encoding='utf-8'))
    applied=[]
    with psycopg2.connect(**DB_CONFIG) as conn,conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='10s'")
        for change in report['changes']:
            change['normalized']=normalize_renovation_state(change['raw'])
            if change['normalized'] is None: continue
            cur.execute('''UPDATE spec_market_deal SET renovation_state_raw=%s,renovation_state=%s
                WHERE id_market_deal=%s AND renovation_state_raw IS NULL AND renovation_state IS NULL''',
                (change['raw'],change['normalized'],change['id_market_deal']))
            if cur.rowcount: applied.append(change)
    report={'applied':len(applied),'changes':applied}
    (ROOT/'outputs/archive-finish-applied.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k!='changes'},ensure_ascii=False))

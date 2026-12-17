"""Нормализация существующих записей с сохранением исходной отделки и журнала изменений."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from rema_parser.renovation import normalize_renovation_state
from rema_parser.records import now_dt
from rema_parser.settings import DB_CONFIG


def target(raw, current, applied):
    value = raw if isinstance(raw,str) and raw.strip() else current
    if value is None:
        value = (applied or {}).get('finish_state')
    return normalize_renovation_state(value)


def run(conn, apply=False):
    with conn,conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='10s'")
        if apply:
            cur.execute('LOCK TABLE spec_market_deal IN SHARE ROW EXCLUSIVE MODE')
        cur.execute('''SELECT d.id_market_deal,d.id_supply,d.renovation_state_raw,
            d.renovation_state,j.applied_values FROM spec_market_deal d
            LEFT JOIN description_ai_job j USING(id_supply) ORDER BY d.id_market_deal''')
        rows=cur.fetchall()
        changes=[dict(id_market_deal=i,id_supply=s,raw=r,old=v,new=target(r,v,a),
                      evidence='saved_description_ai' if r is None and v is None else 'saved_finish')
                 for i,s,r,v,a in rows if target(r,v,a)!=v]
        report=dict(applied=apply,total=len(rows),changed=len(changes),changes=changes,
                    distribution=[dict(value=k,count=v) for k,v in Counter(target(r,v,a) for _,_,r,v,a in rows).items()])
        if apply:
            audit=ROOT/'backup'/('renovation-redistribution_'+now_dt().strftime('%Y%m%d_%H%M%S')+'.json')
            audit.parent.mkdir(exist_ok=True)
            audit.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            for entry in changes:
                cur.execute('''UPDATE spec_market_deal SET renovation_state=%s
                    WHERE id_market_deal=%s AND renovation_state IS NOT DISTINCT FROM %s
                    AND renovation_state_raw IS NOT DISTINCT FROM %s''',
                    (entry['new'],entry['id_market_deal'],entry['old'],entry['raw']))
                assert cur.rowcount==1,'Concurrent renovation change'
            cur.execute('SELECT id_market_deal,renovation_state_raw FROM spec_market_deal ORDER BY id_market_deal')
            assert cur.fetchall()==[(i,r) for i,_,r,_,_ in rows], 'Исходная отделка изменилась'
            report['audit']=str(audit)
        return report


if __name__=='__main__':
    import psycopg2
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    with closing(psycopg2.connect(**DB_CONFIG)) as conn:
        report=run(conn,args.apply)
    print(json.dumps(report,ensure_ascii=False))

import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser'))
import psycopg2
from playwright.sync_api import sync_playwright
from rema_parser import avito
from rema_parser.settings import DB_CONFIG
from scripts.refresh_avito_media import jobs
first=(ROOT/'outputs/avito-cookie-refresh.log').read_text(encoding='utf-8-sig').splitlines()[0]
previous=json.loads(Path(first.removeprefix('Report: ')).read_text(encoding='utf-8'))
requested={x['id'] for x in previous['items'] if x.get('result')=='expired'}
selected=[x for x in jobs() if x['external_obj_id'] in requested]
report={'requested':len(requested),'deactivated':0,'items':[]}
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute('SELECT count(*) FROM price_history')
        report['priceHistoryBefore']=cur.fetchone()[0]
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    try:
        context=browser.new_context(storage_state=str(avito.browser_storage_state()),locale='ru-RU')
        page=context.new_page()
        for job in selected:
            response=page.goto(job['link_url'],wait_until='domcontentloaded',timeout=45000)
            status=response.status if response else None
            entry={'id':job['external_obj_id'],'status':status}
            if status in avito.BROWSER_CHECK_STATUSES:
                entry['result']='access_check_required'
                report['items'].append(entry)
                break
            if avito.expired_page(page.content()):
                changed=avito.mark_expired(DB_CONFIG,job['external_obj_id'],job['link_url'])
                entry.update(result='deactivated',changed=changed)
                report['deactivated']+=changed
            else: entry['result']='not_confirmed'
            report['items'].append(entry)
            print(json.dumps(entry,ensure_ascii=False),flush=True)
            page.wait_for_timeout(2000)
    finally: browser.close()
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute('''SELECT s.external_obj_id,s.is_active,s.verification_status,s.delisted_at
            FROM market_supply s JOIN source_platform src USING(id_source)
            WHERE src.name='Авито' AND s.external_obj_id=ANY(%s) ORDER BY s.external_obj_id''',(list(requested),))
        report['database']=[dict(id=i,active=a,status=s,delistedAt=str(d) if d else None) for i,a,s,d in cur]
        cur.execute('SELECT count(*) FROM price_history')
        report['priceHistoryAfter']=cur.fetchone()[0]
assert all(not x['active'] and x['status']=='removed_confirmed' and x['delistedAt'] for x in report['database'])
(ROOT/'outputs/avito-expiration-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k not in ('items','database')},ensure_ascii=False))

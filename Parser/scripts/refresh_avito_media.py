"""Обновить медиа Авито и деактивировать подтверждённо истёкшие карточки; цены сохраняются."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import psycopg2
from psycopg2.extras import RealDictCursor
from playwright.sync_api import sync_playwright
from rema_parser import avito,media
from rema_parser.media_store import listing_folder,read_manifest
from rema_parser.records import STATUS_REMOVED, now_dt, price_terms
from rema_parser.settings import DB_CONFIG


def jobs():
    with psycopg2.connect(**DB_CONFIG) as conn:
        conn.set_session(readonly=True)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('''SELECT s.external_obj_id,s.link_url,s.operation_kind::text,v.name AS object_view,
                h.id_history,h.date_recording,h.price_amount,h.price_basis::text,h.rent_period::text
                FROM market_supply s JOIN source_platform src USING(id_source)
                JOIN object_profile p USING(id_profile) JOIN object_type t USING(id_type)
                JOIN object_view v USING(id_view)
                LEFT JOIN LATERAL (SELECT * FROM price_history WHERE id_supply=s.id_supply
                    ORDER BY date_recording DESC NULLS LAST,id_history DESC LIMIT 1) h ON TRUE
                WHERE src.name='Авито' AND s.is_active ORDER BY s.id_supply''')
            return [dict(row) for row in cur]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit',type=int)
    parser.add_argument('--delay',type=float,default=3)
    parser.add_argument('--headed',action='store_true',help='Обычный режим браузера с окном')
    parser.add_argument('--channel',choices=('chrome','msedge'),help='Установленный браузер вместо Chromium')
    parser.add_argument('--skip',type=int,default=0,help='Пропустить первые N записей')
    args=parser.parse_args()
    selected=jobs()
    selected=selected[args.skip:]
    if args.limit: selected=selected[:args.limit]
    report={'total':len(selected),'saved':0,'expired':0,'unavailable':0,'blocked':False,'items':[],'databaseWrites':False}
    target=ROOT/'logs'/('avito-media-refresh_'+now_dt().strftime('%Y%m%d_%H%M%S')+'.json')
    def save(): target.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print('Report:',target,flush=True)
    with sync_playwright() as p:
        launch={'headless':not args.headed}
        if args.channel: launch['channel']=args.channel
        browser=p.chromium.launch(**launch)
        try:
            context_options=dict(locale='ru-RU',viewport={'width':1365,'height':1000})
            state=avito.browser_storage_state()
            if state is not None: context_options['storage_state']=str(state)
            context=browser.new_context(**context_options)
            page=context.new_page()
            for index,job in enumerate(selected,1):
                entry={'id':job['external_obj_id'],'url':job['link_url']}
                try:
                    response=page.goto(job['link_url'],wait_until='domcontentloaded',timeout=45000)
                    status=response.status if response else None
                    if status in avito.BROWSER_CHECK_STATUSES:
                        report['blocked']=True
                        entry.update(result='blocked',status=status,title=page.title())
                        report['items'].append(entry);save()
                        print(json.dumps(entry,ensure_ascii=False),flush=True)
                        break
                    if status not in (200, 404, 410):
                        raise media.MediaError(f'HTTP {status}')
                    kind='land' if job['object_view']=='Земля' else 'commercial'
                    if status == 200 and not avito.expired_page(page.content()):
                        page.wait_for_selector(avito.DETAIL_TITLE,timeout=20000)
                    record=avito._detail(page.content(),job['operation_kind'],page.url,kind=kind)
                    if record['external_id'] != str(job['external_obj_id']):
                        raise media.MediaError('Авито открыло другое объявление')
                    if record['check_status'] == STATUS_REMOVED:
                        changed=avito.mark_expired(DB_CONFIG,job['external_obj_id'],job['link_url'],
                                                   checked_at=record['checked_at'])
                        entry.update(result='expired',status=status,deactivated=changed)
                        report['databaseWrites']=True
                        report['expired']+=1
                        report['items'].append(entry);save()
                        print(f'{index}/{len(selected)} '+json.dumps(entry,ensure_ascii=False),flush=True)
                        time.sleep(args.delay)
                        continue
                    if status != 200:
                        raise media.MediaError(f'HTTP {status}')
                    terms=price_terms(record)
                    same=(terms is not None and job['price_amount'] is not None
                          and Decimal(str(terms[0]))==job['price_amount']
                          and terms[1]==job['price_basis'] and terms[2]==job['rent_period'])
                    version=(job['date_recording'],job['id_history']) if same else None
                    media.capture_browser_media(page,ROOT/'media','avito',record,version)
                    manifest=read_manifest(listing_folder(ROOT/'media','avito',record['external_id']))
                    entry.update(result='saved',photos=len(manifest.get('photos') or []),
                                 linkedHistoryId=job['id_history'] if same else None)
                    report['saved']+=1
                except Exception as error:
                    entry.update(result='unavailable',error=str(error).splitlines()[0][:400])
                    report['unavailable']+=1
                report['items'].append(entry);save()
                print(f'{index}/{len(selected)} '+json.dumps(entry,ensure_ascii=False),flush=True)
                time.sleep(args.delay)
        finally: browser.close()
    save()
    print(json.dumps({k:v for k,v in report.items() if k!='items'},ensure_ascii=False),flush=True)
    return 3 if report['blocked'] or report['unavailable'] else 0


if __name__=='__main__': sys.exit(main())

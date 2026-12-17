"""Refresh Cian archives using a confirmed signed-in browser; leave DB data intact."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import psycopg2
from psycopg2.extras import RealDictCursor
from rema_parser.settings import DB_CONFIG
from rema_parser.records import now_dt, price_terms
from rema_parser import cian_public
from rema_parser.media import capture_browser_listing, CIAN_SCREENSHOT_FORMAT, MediaError
from rema_parser.media_store import listing_folder, read_manifest


def jobs():
    with psycopg2.connect(**DB_CONFIG) as conn:
        conn.set_session(readonly=True)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('''SELECT m.external_obj_id, m.link_url, m.operation_kind::text,
                v.name AS object_view, h.id_history, h.date_recording,
                h.price_amount, h.price_basis::text, h.rent_period::text
                FROM market_supply m JOIN source_platform s USING(id_source)
                JOIN object_profile p USING(id_profile) JOIN object_type t USING(id_type)
                JOIN object_view v USING(id_view)
                LEFT JOIN LATERAL (SELECT * FROM price_history x WHERE x.id_supply=m.id_supply
                    ORDER BY date_recording DESC NULLS LAST,id_history DESC LIMIT 1) h ON true
                WHERE s.name=%s AND m.is_active IS TRUE ORDER BY m.id_supply''', ('Циан',))
            return [dict(x) for x in cur]


def approved(job):
    folder=listing_folder(ROOT/'media','cian',job['external_obj_id'])
    manifest=read_manifest(folder)
    return any(isinstance(x,dict) and x.get('format')==CIAN_SCREENSHOT_FORMAT
               and x.get('authenticated') is True and (folder/str(x.get('file',''))).is_file()
               for x in manifest.get('screenshots',[]))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--status',action='store_true')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--delay',type=float,default=1)
    args=parser.parse_args()
    all_jobs=jobs()
    pending=[x for x in all_jobs if not approved(x)]
    print(json.dumps({'activeCian':len(all_jobs),'approved':len(all_jobs)-len(pending),
                      'pending':len(pending)},ensure_ascii=False),flush=True)
    if args.status: return 0
    selected=pending[:args.limit] if args.limit else pending
    if not selected: return 0
    report=ROOT/'logs'/('cian-screenshot-refresh_'+now_dt().strftime('%Y%m%d_%H%M%S')+'.jsonl')
    print('Report:',report,flush=True)
    saved=unavailable=0
    with report.open('x',encoding='utf-8') as stream:
        try:
            with cian_public.open_browser(wait_seconds=5,login=True,local_captcha=False) as (load,page):
                for index,job in enumerate(selected,1):
                    entry={'id':job['external_obj_id'],'url':job['link_url']}
                    try:
                        html,_=load(job['link_url'],cian_public.DETAIL_READY)
                        kind='land' if job['object_view']=='Земля' else 'commercial'
                        record=cian_public.detail(html,job['operation_kind'],kind=kind,url=job['link_url'])
                        if str(record.get('external_id'))!=str(job['external_obj_id']):
                            raise MediaError('Different listing loaded; screenshot not saved')
                        terms=price_terms(record)
                        same_price=(terms is not None and job['price_amount'] is not None
                            and Decimal(str(terms[0]))==job['price_amount']
                            and terms[1]==job['price_basis'] and terms[2]==job['rent_period'])
                        version=(job['date_recording'],job['id_history']) if same_price else None
                        captured=capture_browser_listing(page,ROOT/'media','cian',record,version)
                        entry.update(result='saved' if captured else 'already_ready',linkedHistoryId=job['id_history'] if same_price else None)
                        saved+=int(captured)
                    except cian_public.CianAccessError as error:
                        entry.update(result='access_required',error=str(error))
                        stream.write(json.dumps(entry,ensure_ascii=False)+'\n');stream.flush()
                        print('Stopped: manual access check required:',str(error),flush=True)
                        return 3
                    except Exception as error:
                        reason=str(error).splitlines()[0]
                        entry.update(result='unavailable',error=reason)
                        unavailable+=1
                        if any(text in reason.lower() for text in ('http 429','http 403','captcha','вход в аккаунт','авторизация потеряна',
                                                                  'has been closed','target closed','browser closed')):
                            stream.write(json.dumps(entry,ensure_ascii=False)+'\n');stream.flush()
                            print('Stopped: access restriction requires manual review:',reason,flush=True)
                            return 3
                    stream.write(json.dumps(entry,ensure_ascii=False,default=str)+'\n');stream.flush()
                    print(f'{index}/{len(selected)} saved={saved} unavailable={unavailable} ID={job["external_obj_id"]} {entry["result"]}',flush=True)
                    time.sleep(args.delay)
        except cian_public.CianAccessError as error:
            print('Stopped: sign-in required:',str(error),flush=True)
            return 3
        except KeyboardInterrupt:
            print('Stopped by operator. Saved archives are preserved; rerun continues pending items.',flush=True)
            return 130
    print(json.dumps({'saved':saved,'unavailable':unavailable,'report':str(report)}),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())

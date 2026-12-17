import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser'))
from playwright.sync_api import sync_playwright
from rema_parser import avito,media
from scripts.refresh_avito_media import jobs
job=jobs()[1]
state=ROOT/'Parser/config/avito-firefox-cookies.json'
report={'cookiesImported':True,'url':job['link_url'],'databaseWrites':False}
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    try:
        context=browser.new_context(storage_state=str(state),locale='ru-RU',viewport={'width':1365,'height':1000})
        report['cookiesLoaded']=len(context.cookies('https://www.avito.ru'))
        page=context.new_page()
        response=page.goto(job['link_url'],wait_until='domcontentloaded',timeout=45000)
        report.update(status=response.status if response else None,title=page.title())
        page.screenshot(path=str(ROOT/'outputs/avito-imported-session-check.png'),full_page=True)
        text=page.locator('body').inner_text()
        if 'Объявление истекло' in text or 'Объявление не посмотреть' in text:
            report['result']='expired'
        elif response and response.status in avito.BROWSER_CHECK_STATUSES:
            report['result']='access_check_required'
        else:
            page.wait_for_selector(avito.DETAIL_TITLE,timeout=20000)
            record=avito._detail(page.content(),job['operation_kind'],page.url)
            assert record['external_id']==job['external_obj_id']
            media.capture_browser_media(page,ROOT/'Parser/media','avito',record)
            report.update(result='ready',photos=len(record['avito_photo_urls']))
    except Exception as error:
        reason=str(error)
        secrets=[x.get('value','') for x in json.loads(state.read_text(encoding='utf-8')).get('cookies',[])]
        for value in sorted(filter(None,secrets),key=len,reverse=True): reason=reason.replace(value,'<cookie>')
        report.update(result='error',error=reason[:2000])
    finally: browser.close()
(ROOT/'outputs/avito-imported-session-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))

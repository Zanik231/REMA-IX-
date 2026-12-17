import json
from pathlib import Path
import sys
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'Parser'))
from playwright.sync_api import sync_playwright
from rema_parser import avito, media
sample = json.loads((root / 'outputs/avito-before.json').read_text(encoding='utf-8'))['listings'][0]
report = {'url': sample['link_url'], 'databaseWrites': False}
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    try:
        page = browser.new_page(locale='ru-RU', viewport={'width': 1365, 'height': 1000})
        response = page.goto(sample['link_url'], wait_until='domcontentloaded', timeout=45000)
        report['status'] = response.status if response else None
        report['title'] = page.title()
        if report['status'] in (403, 429, 439):
            report['blocked'] = True
        else:
            page.wait_for_selector(avito.DETAIL_TITLE, timeout=20000)
            html = page.content()
            (root / 'outputs/avito-live-probe.html').write_text(html, encoding='utf-8')
            record = avito._detail(html, sample['operation_kind'], page.url)
            assert record['external_id'] == sample['external_obj_id']
            report['fields'] = {key: record.get(key) for key in ('title','area_m2','price','floor','finish_state','source_date','date_published','power_kw','has_separate_entrance')}
            report['photoUrls'] = len(record['avito_photo_urls'])
            media.capture_browser_media(page, root / 'outputs/avito-probe-media', 'avito', record)
            report['mediaSaved'] = True
    except Exception as error:
        report['error'] = str(error).splitlines()[0][:400]
    finally:
        browser.close()
(root / 'outputs/avito-live-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,default=str))

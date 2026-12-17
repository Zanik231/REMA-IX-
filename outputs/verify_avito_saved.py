import json
from datetime import datetime
from pathlib import Path
import sys
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'Parser'))
from playwright.sync_api import sync_playwright
from rema_parser import avito, media
from rema_parser.export import db_export_row
path = next((root / 'Parser/avito_html').rglob('*.htm'))
html = path.read_text(encoding='utf-8-sig')
observed = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
record = avito._detail(html, 'sale', checked_at=observed)
record['_photo_urls_source'] = 'saved_html'
report = {'url': record['url'], 'source': 'saved_html', 'databaseWrites': False,
          'fields': {key: record.get(key) for key in ('title','area_m2','price','floor','finish_state','source_date','date_published','power_kw','has_separate_entrance')},
          'photoUrls': len(record['avito_photo_urls']),
          'export': db_export_row(record)}
# Only real source photos are published. An archival render stays a test artifact.
media.capture_avito_photos(None, root / 'Parser/media', record)
folder = media.listing_folder(root / 'Parser/media', 'avito', record['external_id'])
manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
report['savedPhotos'] = len(manifest['photos'])
report['photosComplete'] = manifest['photos_complete']
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    try:
        page = browser.new_page(viewport={'width':1365,'height':1000})
        def route_request(route):
            if route.request.url == record['url']:
                route.fulfill(status=200, content_type='text/html', body=html)
            elif route.request.resource_type == 'script': route.abort()
            else: route.continue_()
        page.route('**/*', route_request)
        page.goto(record['url'], wait_until='domcontentloaded', timeout=45000)
        page.wait_for_timeout(3000)
        # A visible note distinguishes this rendering from a live source capture.
        media._save_avito_screenshot(page, root / 'outputs/avito-saved-preview.png',
            'Сохранённая HTML-копия · ' + (record['source_date'] or 'дата не указана'))
        report['preview'] = str(root / 'outputs/avito-saved-preview.png')
    finally: browser.close()
(root / 'outputs/avito-saved-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,default=str))

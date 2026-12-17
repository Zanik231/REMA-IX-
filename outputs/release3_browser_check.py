import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
out=Path(__file__).resolve().parent
base=os.getenv('RELEASE3_TEST_BASE','http://172.28.0.10:18081')
live='http://172.28.0.10'
item=json.loads((out/'preview-sample.json').read_text(encoding='utf-8-sig'))
items=[dict(item,id=str(900000+i)) for i in range(45)]
user={'id':999999,'email':'preview-ui@example.com','fullName':'Preview UI','role':'user'}
device={'id':1,'isActive':True,'deviceName':'Preview UI'}
session={'token':'ui-test-only','userId':user['id'],'email':user['email'],'deviceKey':'ui-test-only-device-key','deviceId':1}
errors=[]
missing=[]
report={'base':base,'productionDatabaseWrites':False}
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    try:
        context=browser.new_context(viewport={'width':1365,'height':1000})
        context.add_init_script('localStorage.setItem("landscope-auth-v1",'+json.dumps(json.dumps(session))+');')
        def fixture(route):
            path=urlsplit(route.request.url).path
            if path=='/api/catalog/commercial': data=items
            elif path=='/api/auth/me': data={'user':user,'devices':[device]}
            elif path=='/api/devices': data={'devices':[device],'maxDevices':2}
            elif path.startswith('/api/listing-'):
                url=urlsplit(route.request.url)
                response=route.fetch(url=live+url.path+('?' + url.query if url.query else ''))
                route.fulfill(response=response)
                return
            else:
                route.fulfill(status=400,content_type='application/json',body='{}')
                return
            route.fulfill(status=200,content_type='application/json',body=json.dumps(data))
        context.route(base+'/api/**',fixture)
        def media_proxy(route):
            path=urlsplit(route.request.url).path
            route.fulfill(response=route.fetch(url=live+path))
        context.route(base+'/media/**',media_proxy)
        page=context.new_page()
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.on('response',lambda r:missing.append(r.url) if r.status==404 and r.url.startswith(base) else None)
        page.goto(base+'/index.html',wait_until='domcontentloaded')
        assert page.locator('.brand strong').inner_text().strip()=='оценщик-плюс'
        market=page.locator('.section-action',has_text='Отчёт по рынку')
        assert market.get_attribute('href')=='/report/quarterly/?section=commercial'
        page.locator('[data-operation="all"]').click()
        nav=page.locator('#catalog-pages')
        nav.locator('[data-page="2"]:not([aria-label])').click()
        assert nav.locator('[aria-current="page"]').inner_text().strip()=='2'
        assert nav.locator('[aria-current="page"]').is_disabled()
        page.locator('.card-details').first.click()
        dialog=page.locator('#details-dialog')
        snapshot=dialog.locator('.source-snapshot')
        snapshot.wait_for(state='visible',timeout=20000)
        assert snapshot.locator('img').evaluate('el=>el.complete && el.naturalWidth>0')
        historical=dialog.locator('.history-open-screenshot').first
        historical.wait_for(state='visible',timeout=20000)
        assert historical.get_attribute('target')=='_blank'
        assert 'history_id=' in historical.get_attribute('href')
        report['historyOpenButton']=historical.get_attribute('href')
        report['inlineScreenshot']=True
        dialog.screenshot(path=str(out/'release3-details-check.png'))
        dialog.locator('[data-close]').click()
        market.click()
        page.wait_for_url('**/report/quarterly/?section=commercial')
        report['marketReportNavigation']=True
        context.close()
        public=browser.new_context(viewport={'width':390,'height':844})
        public_page=public.new_page()
        public_page.on('pageerror',lambda error:errors.append(str(error)))
        public_page.goto(base+'/login.html',wait_until='domcontentloaded')
        assert 'оценщик-плюс' in public_page.locator('body').inner_text()
        public_page.screenshot(path=str(out/'release3-mobile-login.png'),full_page=True)
        report['mobileLogin']=True
        report['javascriptErrors']=errors
        report['missingAssets']=missing
        assert not errors,errors
        assert not missing,missing
        (out/'release3-browser-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False))
    finally: browser.close()

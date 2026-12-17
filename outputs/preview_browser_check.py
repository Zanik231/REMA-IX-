import json
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

out=Path(__file__).resolve().parent
item=json.loads((out/'preview-sample.json').read_text(encoding='utf-8-sig'))
base='http://172.28.0.10'
user={'id':999999,'email':'preview-ui@example.com','fullName':'Preview UI','role':'user'}
device={'id':1,'isActive':True,'deviceName':'Preview UI'}
session={'token':'ui-test-only','userId':user['id'],'email':user['email'],
         'deviceKey':'ui-test-only-device-key','deviceId':1}
errors=[]
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    try:
        context=browser.new_context(viewport={'width':1365,'height':1000})
        context.add_init_script('localStorage.setItem("landscope-auth-v1", '+json.dumps(json.dumps(session))+');')
        def fixtures(route):
            path=urlsplit(route.request.url).path
            if path=='/api/catalog/commercial': data=[item]
            elif path=='/api/auth/me': data={'user':user,'devices':[device]}
            elif path=='/api/devices': data={'devices':[device],'maxDevices':2}
            elif path.startswith('/api/listing-') and route.request.method in ('GET','HEAD'):
                route.continue_()
                return
            else:
                route.fulfill(status=400,content_type='application/json',body='{}')
                return
            route.fulfill(status=200,content_type='application/json',body=json.dumps(data))
        context.route(base+'/api/**',fixtures)
        page=context.new_page()
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(base+'/index.html',wait_until='domcontentloaded')
        page.locator('[data-operation="all"]').click()
        page.locator('.card-details').first.click(timeout=20000)
        preview=page.locator('#details-dialog .source-snapshot')
        preview.wait_for(state='visible',timeout=20000)
        image=preview.locator('img')
        dimensions=image.evaluate('(el)=>({loaded:el.complete,width:el.naturalWidth,height:el.naturalHeight})')
        assert dimensions['loaded'] and dimensions['width']>0 and dimensions['height']>0
        assert preview.locator('[data-open-screenshot]').get_attribute('href')==image.get_attribute('src')
        preview.locator('[data-screenshot-slot="latest"] a').wait_for(timeout=10000)
        history_rows=page.locator('.detail-history li').count()
        assert history_rows==len(item['history'])
        preview.evaluate("el=>el.scrollIntoView({block:'start'})")
        page.screenshot(path=str(out/'preview-restored-browser.png'))
        assert not errors,errors
        report={'image':dimensions,'src':image.get_attribute('src'),'historyRows':history_rows,
                'javascriptErrors':errors,'productionDatabaseWrites':False}
        (out/'preview-browser-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False),flush=True)
        context.unroute_all(behavior='wait')
    finally:
        browser.close()

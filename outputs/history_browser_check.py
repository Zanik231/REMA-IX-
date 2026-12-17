import hashlib,json,time
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

out=Path(__file__).resolve().parent
base='http://172.28.0.10'
test_api=base+':18000'
errors=[]
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    try:
        context=browser.new_context(viewport={'width':1365,'height':1000})
        created=context.request.post(test_api+'/api/auth/register',data={
            'email':f'history_ui_{time.time_ns()}@example.com','password':'History-Test-Password!','fullName':'History Test'})
        assert created.status==201
        auth=context.request.post(test_api+'/api/auth/links/consume',data={'token':created.json()['link']['devToken']}).json()
        headers={'Authorization':'Bearer '+auth['accessToken']}
        device=context.request.post(test_api+'/api/devices',headers=headers,data={'deviceName':'History browser check','deviceKey':'history-ui-'+str(time.time_ns())}).json()
        catalogue=context.request.get(test_api+'/api/catalog/commercial?section=commercial',headers=headers).json()
        candidates=[x for x in catalogue if x['active'] and len(x['history'])==1 and len(x['history'][0]['screenshotCandidates'])>1]
        candidates.sort(key=lambda x:(x['id']!='1783',x['source']!='Ру09'))
        target=None
        for item in candidates[:30]:
            for url in item['history'][0]['screenshotCandidates']:
                if context.request.head(test_api+url).status==200:
                    target=item
                    break
            if target: break
        assert target,'No archived sample found'
        session={'token':auth['accessToken'],'user':auth['user'],'deviceKey':device['deviceKey'],'deviceId':device['device']['id']}
        context.add_init_script('localStorage.setItem("landscope-auth-v1", '+json.dumps(json.dumps(session))+');')
        def proxy(route):
            url=urlsplit(route.request.url)
            if url.path=='/api/catalog/commercial':
                route.fulfill(status=200,content_type='application/json',body=json.dumps([target]))
            else:
                response=route.fetch(url=test_api+url.path+('?' + url.query if url.query else ''))
                route.fulfill(response=response)
        context.route(base+'/api/**',proxy)
        page=context.new_page()
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(base+'/index.html',wait_until='domcontentloaded')
        page.locator('[data-operation="all"]').click()
        page.locator('.card-details').first.click(timeout=20000)
        dialog=page.locator('#details-dialog')
        assert dialog.locator('.detail-history li').count()==1
        link=dialog.locator('[data-screenshot-slot="0"] a')
        link.wait_for(timeout=20000)
        url=link.get_attribute('href')
        assert 'history_id=' in url and 'undefined' not in url
        response=context.request.get(test_api+url)
        assert response.status==200 and response.body().startswith(b'\x89PNG')
        with page.expect_download(timeout=20000) as event:
            link.click()
        download=event.value
        assert download.failure() is None
        assert hashlib.sha256(Path(download.path()).read_bytes()).digest()==hashlib.sha256(response.body()).digest()
        dialog.locator('.detail-history').scroll_into_view_if_needed()
        dialog.locator('.detail-history').screenshot(path=str(out/'history-browser-verified.png'))
        latest=dialog.locator('[data-screenshot-slot="latest"] a')
        latest.wait_for(timeout=15000)
        assert not errors,errors
        report={'id':target['id'],'externalScreenshot':url,'historyRows':1,
                'downloadBytes':len(response.body()),'latestScreenshotAvailable':True,
                'javascriptErrors':errors,'database':'isolated restored copy'}
        (out/'history-browser-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False),flush=True)
        context.unroute_all(behavior='wait')
    finally:
        browser.close()

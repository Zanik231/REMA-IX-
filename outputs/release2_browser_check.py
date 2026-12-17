"""Test deployed assets with an isolated copy of the API and database."""
import json
import time
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

out=Path(__file__).resolve().parent
base='http://172.28.0.10'
test_api=base+':18000'
errors=[]
api_status=[]
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    try:
        context=browser.new_context(viewport={'width':1365,'height':1000})
        email=f'release2_ui_{time.time_ns()}@example.com'
        response=context.request.post(test_api+'/api/auth/register',data={'email':email,'password':'Release2-Test-Password!','fullName':'Release UI Test'})
        assert response.status==201,response.status
        token=response.json()['link']['devToken']
        auth=context.request.post(test_api+'/api/auth/links/consume',data={'token':token}).json()
        headers={'Authorization':'Bearer '+auth['accessToken']}
        device=context.request.post(test_api+'/api/devices',headers=headers,data={'deviceName':'Isolated browser test','deviceKey':'release2-ui-'+str(time.time_ns())}).json()
        catalogue=context.request.get(test_api+'/api/catalog/commercial?section=commercial',headers=headers).json()
        sample=[next(item for item in catalogue if item['hasNds'] is state) for state in (True,False,None)]
        session={'token':auth['accessToken'],'user':auth['user'],'deviceKey':device['deviceKey'],'deviceId':device['device']['id']}
        context.add_init_script('localStorage.setItem("landscope-auth-v1", '+json.dumps(json.dumps(session))+');')
        def route_api(route):
            url=urlsplit(route.request.url)
            if url.path=='/api/catalog/commercial' and route.request.method=='GET':
                route.fulfill(status=200,content_type='application/json',body=json.dumps(sample))
            else:
                response=route.fetch(url=test_api+url.path+('?' + url.query if url.query else ''))
                api_status.append({'path':url.path,'status':response.status})
                route.fulfill(response=response)
        context.route(base+'/api/**',route_api)
        page=context.new_page()
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(base+'/index.html',wait_until='domcontentloaded')
        page.locator('[data-operation="all"]').click()
        try:
            page.locator('.card-details').first.wait_for(timeout=15000)
        except Exception:
            page.screenshot(path=str(out/'release2-ui-debug.png'),full_page=True)
            print(json.dumps({'url':page.url,'body':page.locator('body').inner_text()[:2000],
                              'errors':errors,'api':api_status,
                              'sample':[{'id':x['id'],'active':x['active'],'operation':x['operation']} for x in sample]},ensure_ascii=False),flush=True)
            raise
        expected=['Включён в цену','Не включён / не облагается','Не указан']
        actual=[]
        for item,label in zip(sample,expected):
            page.locator('.card-details[data-details="'+item['id']+'"]').click()
            dialog=page.locator('#details-dialog')
            facts=dialog.locator('.detail-fact')
            assert facts.nth(0).locator('dt').inner_text()=='Сделка'
            assert facts.nth(1).locator('dt').inner_text()=='НДС'
            assert facts.nth(1).locator('dd').inner_text()==label
            assert facts.nth(2).locator('dt').inner_text()=='Адрес'
            actual.append({'id':item['id'],'label':label})
            if item['hasNds'] is True:
                dialog.screenshot(path=str(out/'release2-vat-details.png'))
            dialog.locator('[data-close]').click()
        page.goto(base+'/profile.html',wait_until='domcontentloaded')
        page.wait_for_timeout(1500)
        assert not errors,errors
        result={'vatDetails':actual,'javascriptErrors':errors,'profileUrl':page.url,
                'apiDatabase':'isolated restored backup','assets':'deployed production files'}
        (out/'release2-browser-check.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False))
    finally:
        browser.close()

import json
from pathlib import Path
from playwright.sync_api import sync_playwright

out = Path(__file__).resolve().parent
base = 'http://172.28.0.10'
errors, missing, pages = [], [], []
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    try:
        context = browser.new_context(ignore_https_errors=True, viewport={'width':1365,'height':900})
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('response', lambda response: missing.append(response.url) if response.status == 404 and response.url.startswith(base) else None)
        for name, path in [('home','/'),('login','/login.html'),('land','/land.html')]:
            response = page.goto(base+path, wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(1500)
            pages.append({'path':path,'status':response.status if response else None,'finalUrl':page.url,'title':page.title()})
            if name in ('home','login'):
                page.screenshot(path=str(out/f'deploy-browser-{name}.png'), full_page=True)
        health = context.request.get(base+'/api/health').json()
        categories = context.request.get(base+'/data/property_types.json').json()
        assert health['status']=='ok' and health['database']=='connected'
        assert len(categories)==7
    finally:
        browser.close()
report={'pages':pages,'javascriptErrors':errors,'missingAssets':sorted(set(missing)),
        'health':health,'categoryCount':len(categories)}
(out/'deploy-browser-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))
assert not errors,errors
assert not missing,missing

import json
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

out = Path(__file__).resolve().parent
item = json.loads((out / 'preview-sample.json').read_text(encoding='utf-8-sig'))
items = [dict(item, id=str(900000 + i)) for i in range(45)]
base = 'http://172.28.0.10'
user = {'id': 999999, 'email': 'preview-ui@example.com', 'fullName': 'Preview UI', 'role': 'user'}
device = {'id': 1, 'isActive': True, 'deviceName': 'Preview UI'}
session = {'token': 'ui-test-only', 'userId': user['id'], 'email': user['email'], 'deviceKey': 'ui-test-only-device-key', 'deviceId': 1}
errors = []
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    try:
        context = browser.new_context(viewport={'width': 1365, 'height': 1000})
        context.add_init_script('localStorage.setItem("landscope-auth-v1", ' + json.dumps(json.dumps(session)) + ');')
        def fixtures(route):
            path = urlsplit(route.request.url).path
            if path == '/api/catalog/commercial': data = items
            elif path == '/api/auth/me': data = {'user': user, 'devices': [device]}
            elif path == '/api/devices': data = {'devices': [device], 'maxDevices': 2}
            else:
                route.fulfill(status=400, content_type='application/json', body='{}')
                return
            route.fulfill(status=200, content_type='application/json', body=json.dumps(data))
        context.route(base + '/api/**', fixtures)
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(base + '/index.html', wait_until='domcontentloaded')
        page.locator('[data-operation="all"]').click()
        nav = page.locator('#catalog-pages')
        current = nav.locator('[aria-current="page"]')
        current.wait_for(state='visible')
        def style(locator):
            return locator.evaluate('(el) => {const s=getComputedStyle(el);return [s.color,s.backgroundColor,s.borderColor,s.opacity]}')
        results = []
        for number in (1, 2, 3):
            if number > 1:
                nav.locator('[data-page="%s"]:not([aria-label])' % number).click()
            assert current.inner_text().strip() == str(number)
            assert current.is_disabled()
            if number in (1, 3):
                arrow = nav.locator('[aria-label="%s"]' % ('Предыдущая страница' if number == 1 else 'Следующая страница'))
                assert arrow.is_disabled()
                assert style(current) == style(arrow), (style(current), style(arrow))
            results.append({'page': number, 'disabled': current.is_disabled(), 'style': style(current)})
        assert not errors, errors
        report = {'pagesChecked': results, 'javascriptErrors': errors, 'productionDatabaseWrites': False}
        (out / 'pagination-browser-check.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False))
    finally:
        browser.close()

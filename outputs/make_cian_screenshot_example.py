"""Render a saved Cian card using the parser's current screenshot layout."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Parser'))

from playwright.sync_api import sync_playwright
from rema_parser.media import _cian_print_date, _save_cian_print_screenshot


def main():
    saved = ROOT / 'Parser/logs/cian-last-page.html'
    target = ROOT / 'outputs/cian-screenshot-example.png'
    html = saved.read_text(encoding='utf-8')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport=dict(width=1366, height=900),
                                    device_scale_factor=1, java_script_enabled=False)
            def route_request(route):
                if route.request.resource_type == 'document':
                    route.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
                elif route.request.resource_type in ('script', 'xhr', 'fetch', 'websocket'):
                    route.abort()
                else:
                    route.continue_()
            page.route('**/*', route_request)
            page.goto('https://tomsk.cian.ru/sale/commercial/329653140/',
                      wait_until='load', timeout=60000)
            page.evaluate("document.querySelectorAll('img').forEach(img => img.loading = 'eager')")
            page.evaluate("document.fonts.ready")
            page.wait_for_function("[...document.images].every(img => img.complete)", timeout=30000)
            print('title:', page.title(), flush=True)
            print('date:', _cian_print_date(page), flush=True)
            _save_cian_print_screenshot(page, target, _cian_print_date(page))
            print('saved:', target, flush=True)
        finally:
            browser.close()


if __name__ == '__main__':
    main()

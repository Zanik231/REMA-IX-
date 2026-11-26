"""Одна живая проба. Перед движением ползунка всегда ждёт подтверждения оператора."""
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright
from rema_parser.cian_captcha import IMAGE, predict_image, try_solve
from rema_parser.cian_public import CATALOG_READY, catalog, search_url
from rema_parser.settings import PROJECT_ROOT


def main():
    output = PROJECT_ROOT / "logs/cian-access-check"
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            page = browser.new_page(viewport={"width": 1366, "height": 900})
            page.goto(search_url('commercial', 'sale', 1), wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(15000)
            if page.locator(CATALOG_READY).count():
                print("Публичная выдача доступна без CAPTCHA; живой проверки решения не было.", flush=True)
                return 0
            frame = next((frame for frame in page.frames if frame.locator(IMAGE).count() == 1), None)
            if frame is None:
                print("Знакомая поворотная CAPTCHA не появилась. Автоматических действий нет.", flush=True)
                return 2
            image = output / "live-rotation.png"
            frame.locator(IMAGE).screenshot(path=str(image))
            prediction = predict_image(image)
            print("LOCAL_PREDICTION " + json.dumps(prediction, ensure_ascii=False), flush=True)
            if prediction['abstain']:
                print("Модель отказалась от попытки. Ползунок не перемещался.", flush=True)
                return 2
            print("WAITING_FOR_APPROVAL: одна отправка решения текущей CAPTCHA; введите YES для продолжения.", flush=True)
            if input().strip() != 'YES':
                print("Отменено. Ползунок не перемещался.", flush=True)
                return 2
            success = try_solve(page, CATALOG_READY)
            result = {"success": success, "prediction": prediction}
            if success:
                links, more = catalog(page.content(), page.url, 'sale', 'commercial')
                result['catalog_cards'] = len(links)
                result['has_next'] = more
            (output / "live-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            print("LIVE_RESULT " + json.dumps(result, ensure_ascii=False), flush=True)
            return 0 if success else 2
        finally:
            browser.close()


if __name__ == '__main__':
    raise SystemExit(main())

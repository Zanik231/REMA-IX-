import tempfile
import unittest
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright
from rema_parser import media


class AvitoScreenshotLayoutTests(unittest.TestCase):
    def test_keeps_card_and_date_but_excludes_header_and_recommendations(self):
        with sync_playwright() as p, tempfile.TemporaryDirectory() as temp:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width':1000,'height':500})
                page.set_content('''<style>body{margin:0} header{height:150px;background:red}
                    h1{margin:0;height:50px} main{height:400px;background:blue}
                    footer{height:800px;background:red}</style><header>Навигация</header>
                    <h1 data-marker="item-view/title-info">Объект</h1>
                    <main data-marker="item-view/item-description">Описание</main>
                    <span data-marker="item-view/item-date">19 ноября в 17:40</span>
                    <footer>Другие объявления</footer>
                    <aside style="position:fixed;top:300px;left:0;width:80px;height:80px;background:lime;z-index:999999">
                    Личные сообщения</aside>''')
                path = Path(temp) / 'capture.png'
                media._save_avito_screenshot(page, path, '19 ноября в 17:40')
                with Image.open(path) as image:
                    self.assertEqual(image.width, 1000)
                    self.assertLess(image.height, 600)
                    self.assertEqual(image.getpixel((20,120))[:3], (0,0,255))
                    self.assertNotIn((0,255,0), image.convert('RGB').getdata())
                self.assertEqual(page.locator('#rema-avito-capture-style').count(), 0)
                self.assertEqual(page.locator('[data-rema-hide-fixed]').count(), 0)
                self.assertTrue(page.locator('aside').is_visible())
            finally:
                browser.close()

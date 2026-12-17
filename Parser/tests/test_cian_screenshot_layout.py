"""Проверка границ печатного снимка на локальной странице в Chromium."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from rema_parser import media


class CianScreenshotLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True)
        except Exception:
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def test_crops_empty_top_and_all_sections_from_first_boundary(self):
        for sections in (
            '<h2>Напишите автору</h2><p>Контакты</p><h2>Похожие объявления</h2>',
            '<h2>Похожие объявления</h2><p>Аналоги</p><h2>Напишите автору</h2>',
            '<h2>Написать автору</h2>',
            '<div data-name="SectionHeading"><span>Напишите автору</span></div>',
            '<span style="display:block">Напишите автору</span>',
            '<span style="display:block">Позвоните автору</span>',
        ):
            with self.subTest(sections=sections), tempfile.TemporaryDirectory() as directory:
                page = self.browser.new_page(viewport=dict(width=1000, height=400), device_scale_factor=1)
                try:
                    page.set_content('''<html><head><style>
                        body { margin: 8px; }
                        header { margin-top: 200px; }
                        svg { display: block; }
                        main { height: 600px; background: rgb(20, 180, 60); }
                        h2 { margin: 0; }
                        footer { height: 400px; background: red; }
                        </style></head><body>
                        <header><svg width="100" height="30"><rect width="100" height="30"
                        fill="blue"/></svg></header>
                        <main id="frontend-offer-card">Сведения об объекте</main>
                        ''' + sections + '<footer>Подвал</footer></body></html>')
                    path = Path(directory) / 'capture.png'
                    media._save_cian_print_screenshot(page, path, 'Обновлено: 1 дек, 12:00')
                    with Image.open(path) as image:
                        self.assertEqual(image.size, (1000, 674))
                        self.assertEqual(image.getpixel((10, 44))[:3], (0, 0, 255))
                        self.assertEqual(image.getpixel((10, 673))[:3], (20, 180, 60))
                    self.assertFalse(page.evaluate("matchMedia('print').matches"))
                    self.assertEqual(page.locator('#rema-cian-print-style').count(), 0)
                    self.assertEqual(page.locator('header').evaluate('el => el.getBoundingClientRect().top'), 200)
                finally:
                    page.close()

    def test_keeps_full_card_when_boundary_is_missing_or_hidden(self):
        with tempfile.TemporaryDirectory() as directory:
            page = self.browser.new_page(viewport=dict(width=1000, height=400))
            try:
                page.set_content('''<style>body {margin:0} h2 {display:none}
                    main {height:600px;background:rgb(20,180,60)}</style>
                    <main><h2>Напишите автору</h2>Описание: похожие объявления есть рядом</main>''')
                path = Path(directory) / 'capture.png'
                media._save_cian_print_screenshot(page, path, 'Обновлено: 1 дек, 12:00')
                with Image.open(path) as image:
                    self.assertGreaterEqual(image.height, 640)
                    self.assertEqual(image.getpixel((10, image.height - 1))[:3], (20, 180, 60))
            finally:
                page.close()


if __name__ == '__main__':
    unittest.main()

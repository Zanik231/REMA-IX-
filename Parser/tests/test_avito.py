import io
import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from rema_parser import avito, media
from rema_parser.export import db_export_row

URL = 'https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_123'
PHOTO = 'https://10.img.avito.st/image/1/own-photo'


def html(identifier=123, **overrides):
    item = {'id': identifier, 'url': URL, 'sortFormatedDate': '19 ноября в 17:40',
            'imageUrls': [{'75x55': PHOTO + '-small', '1280x960': PHOTO}], 'images': [1]}
    item.update(overrides)
    payload = {'loaderData': {'catalog-or-main-or-item': {'buyerItem': {'item': item}}}}
    return '''<h1 data-marker="item-view/title-info">Офис, 60 м²</h1>
        <ul data-marker="item-view/item-params">
        <li>Общая площадь: 60 м²</li><li>Отделка: офисная</li><li>Этаж: 1 из 5</li>
        <li>Отдельный вход: есть</li><li>Мощность электросети: 15 кВт</li>
        <li>Высота потолков: 3,2 м</li><li>Материал стен: Кирпич</li></ul>
        <span data-marker="item-view/item-date">· 19 ноября в 17:40</span>
        <div data-marker="recommendations"><img src="https://10.img.avito.st/image/1/wrong"></div>
        <script>window.__staticRouterHydrationData = JSON.parse(''' + json.dumps(json.dumps(payload)) + ');</script>'


class AvitoAvailabilityTests(unittest.TestCase):
    def test_browser_honors_retry_after_across_collection_cycles(self):
        with patch.object(avito, '_browser_resume_at', 0), patch.object(avito.time, 'monotonic') as clock:
            clock.return_value = 10
            error = avito._browser_limit(429, {"retry-after": "9000"})
            self.assertIn('HTTP 429', str(error))
            clock.return_value += 7200
            with self.assertRaisesRegex(avito.AvitoRateLimited, '1800 сек'), \
                    patch('playwright.sync_api.sync_playwright') as pw:
                with avito._open_browser(headless=True):
                    self.fail("Браузер не должен запускаться во время паузы")
            pw.assert_not_called()
            clock.return_value += 1800
            avito._check_browser_pause()

    def test_http_date_and_untrusted_retry_header(self):
        with patch.object(avito, '_browser_resume_at', 0), \
                patch.object(avito.time, 'time', return_value=1735689600), \
                patch.object(avito.time, 'monotonic', return_value=100):
            self.assertIn('HTTP 429', str(avito._browser_limit(429,
                {'retry-after': 'Wed, 01 Jan 2025 00:01:00 GMT'})))
            self.assertEqual(avito._browser_resume_at, 160)
            self.assertNotIn('private', str(avito._browser_limit(403, {'retry-after': 'private'})))
            self.assertEqual(avito._browser_resume_at, 160)

    def test_browser_timeout_distinguishes_markup_from_manual_check(self):
        page = Mock()
        for state, reason in [('verification', 'ручную проверку'), ('restricted', 'ограничил доступ'),
                              ('empty', 'страница пуста'), ('unknown', 'разметка выдачи')]:
            page.evaluate.return_value = state
            with self.assertRaisesRegex(avito.AvitoRateLimited, reason):
                avito._check_browser_timeout(page, 200, avito.CATALOG_READY)
        avito._check_browser_timeout(page, 200, avito.DETAIL_TITLE)
        page.evaluate.return_value = 'verification'
        with self.assertRaises(avito.AvitoRateLimited):
            avito._check_browser_timeout(page, 200, avito.DETAIL_TITLE)


class AvitoFieldsTests(unittest.TestCase):
    def test_saved_card_reuses_html_and_embedded_data_and_includes_layout(self):
        layout = PHOTO + '-layout'
        doc = html(images=[1, 2], realtyLayoutUrls=[{'1280x960': layout, '75x55': layout + '-small'}, PHOTO])
        with patch.object(avito, 'BeautifulSoup', wraps=avito.BeautifulSoup) as parse, \
                patch.object(avito.json, 'loads', wraps=json.loads) as decode:
            row = avito._detail(doc, 'sale')
            parse.assert_called_once()
            decode.assert_called_once()
        self.assertEqual(row['external_id'], '123')
        self.assertEqual(row['avito_photo_urls'], [PHOTO, layout])
        self.assertEqual(row['avito_expected_photos'], 2)

    def test_gallery_skips_bad_variants_and_handles_empty_srcset(self):
        foreign = 'https://example.test/other.jpg'
        doc = html(imageUrls=[{'1280x960': foreign, '640x480': PHOTO}], realtyLayoutUrls=[foreign])
        self.assertEqual(avito._detail(doc, 'sale', URL)['avito_photo_urls'], [PHOTO])
        gallery = (f'<div data-marker="item-view/main-gallery"><img srcset="{PHOTO} 1x, ">'
                   f'<img srcset=" ,, " src="{PHOTO}-2"></div>')
        doc = html(imageUrls=[foreign], images=None) + gallery
        self.assertEqual(avito._detail(doc, 'sale', URL)['avito_photo_urls'], [PHOTO, PHOTO + '-2'])

    def test_partial_embedded_gallery_uses_only_matching_complete_main_gallery(self):
        doc = html(images=[1, 2, 3], realtyLayoutUrls=[PHOTO + "-plan"])
        gallery = ('<div data-marker="item-view/main-gallery">'
                   f'<img src="{PHOTO}-first"><img src="{PHOTO}"></div>')
        row = avito._detail(doc + gallery, "sale", URL)
        self.assertEqual(row["avito_photo_urls"], [PHOTO + "-first", PHOTO, PHOTO + "-plan"])
        mismatch = gallery.replace('src="' + PHOTO + '"', 'src="' + PHOTO + '-smaller"')
        row = avito._detail(doc + mismatch, "sale", URL)
        self.assertEqual(row["avito_photo_urls"], [PHOTO, PHOTO + "-plan"])
        self.assertEqual(row["avito_expected_photos"], 3)

    def test_commercial_area_unit_can_be_in_the_field_label(self):
        doc = ('<h1 itemprop="name">Офис</h1><ul data-marker="item-view/item-params">'
               '<li>Общая площадь, м²: 60,5</li></ul>')
        self.assertEqual(avito._detail(doc, 'sale', URL)['area_m2'], 60.5)
        with self.assertRaises(avito.SourceError):
            avito._detail(doc.replace('м²', 'сот.'), 'sale', URL)

    def test_tomsk_midnight_and_leap_day_without_year(self):
        soup = avito.BeautifulSoup('', 'html.parser')
        observed = datetime(2024, 12, 31, 18, tzinfo=timezone.utc)
        for label, expected in (('сегодня в 00:01', '2025-01-01'), ('вчера', '2024-12-31'),
                                ('29 февраля', '2024-02-29'), ('31 декабря 2025', '2025-12-31')):
            with self.subTest(label=label):
                self.assertEqual(str(avito._publication_date(soup, label, observed)), expected)
        self.assertIsNone(avito._publication_date(soup, '31 апреля', observed))

    def test_tomsk_address_district_is_normalized_before_save(self):
        for street, label, expected in (
            ("Макарова", "р-н Иркутск", "Октябрьский район"),
            ("Макарова", "", "Октябрьский район"),
            ("Мира", "р-н Иркутск", None),
            ("Мира", "р-н Томск", None),
            ("Мира", "р-н Ленинский", "Ленинский район"),
        ):
            with self.subTest(street=street, label=label):
                address = ('<div data-marker="item-view/item-address">'
                           f'<span itemprop="address">г. Томск, ул. {street}, 11</span>'
                           f'<span>{label}</span></div>')
                row = avito._detail(html() + address, "sale", URL)
                self.assertEqual(row["settlement"], "г.Томск")
                self.assertEqual((row["street"], row["house_number"]), (street, "11"))
                self.assertEqual(row["district_or_okrug"], expected)

    def test_expired_card_becomes_confirmed_removed(self):
        from rema_parser.records import STATUS_REMOVED
        row = avito._detail('<h1>Объявление не посмотреть</h1><p>Объявление истекло.</p>', 'rent', URL)
        self.assertEqual(row['check_status'], STATUS_REMOVED)
        self.assertEqual(row['external_id'], '123')
        self.assertEqual(row['operation_kind'], 'rent')

    def test_blocks_and_generic_unavailability_do_not_confirm_expiration(self):
        for value in ('Страница не загрузилась из-за проблем с IP. Пройти проверку',
                      'Объявление не посмотреть. Попробуйте позже', 'HTTP 404'):
            self.assertFalse(avito.expired_page('<h1>'+value+'</h1>'))
        self.assertFalse(avito.expired_page(html()+'<p>Объявление истекло.</p>'))

    def test_explicit_fields_own_photos_and_raw_finish(self):
        row = avito._detail(html(), 'sale', URL)
        self.assertEqual(row['avito_photo_urls'], [PHOTO])
        self.assertEqual(row['source_date'], '19 ноября в 17:40')
        self.assertEqual(row['finish_state'], 'офисная')
        self.assertEqual((row['floor'], row['floors_total']), (1, 5))
        self.assertEqual(row['power_kw'], 15)
        self.assertEqual(row['ceiling_height_m'], 3.2)
        self.assertTrue(row['has_separate_entrance'])
        exported = db_export_row(row)
        self.assertEqual(exported['spec_market_deal.renovation_state_raw'], 'офисная')
        self.assertEqual(exported['spec_market_deal.renovation_state'], 'в хорошем состоянии')

    def test_wrong_item_images_and_recommendations_are_ignored(self):
        self.assertEqual(avito._detail(html(identifier=999), 'sale', URL)['avito_photo_urls'], [])
        for value in ('http://10.img.avito.st/image/1/x', 'https://evil.test/image/1/x',
                      'https://10.img.avito.st.evil.test/image/1/x', 'https://10.img.avito.st/not-image'):
            self.assertIsNone(media._avito_photo_url(value))

    def test_dates_are_anchored_to_observation_and_unknown_is_not_invented(self):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup('', 'html.parser')
        observed = datetime(2026, 1, 2, tzinfo=timezone.utc)
        self.assertEqual(str(avito._publication_date(soup, '31 декабря в 12:00', observed)), '2025-12-31')
        self.assertEqual(str(avito._publication_date(soup, 'вчера в 12:00', observed)), '2026-01-01')
        self.assertIsNone(avito._publication_date(soup, 'не указана', observed))


class AvitoMediaTests(unittest.TestCase):
    def test_photos_retry_and_do_not_erase_screenshot(self):
        from PIL import Image
        data = io.BytesIO()
        Image.new('RGB', (4, 3), 'blue').save(data, format='PNG')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / 'avito/23/123'
            folder.mkdir(parents=True)
            (folder / 'screenshot.png').write_bytes(b'old')
            record = {'external_id': '123', 'url': URL, 'avito_photo_urls': [PHOTO, PHOTO + '-2']}
            with patch.object(media, '_download', side_effect=[io.BytesIO(data.getvalue()), media.MediaError('busy')]):
                with self.assertRaises(media.MediaError): media.capture_avito_photos(None, root, record)
            manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
            self.assertFalse(manifest['photos_complete'])
            with patch.object(media, '_download', return_value=io.BytesIO(data.getvalue())) as download:
                self.assertTrue(media.capture_avito_photos(None, root, record))
                self.assertEqual(download.call_count, 1)
            self.assertEqual((folder / 'screenshot.png').read_bytes(), b'old')
            with Image.open(folder / 'photo-01.webp') as image:
                self.assertEqual(image.format, 'WEBP')
            self.assertTrue(json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))['photos_complete'])

    def test_screenshot_contains_source_date_and_capture_date(self):
        with tempfile.TemporaryDirectory() as temp:
            page = Mock(url=URL)
            page.screenshot.side_effect = lambda **kwargs: Path(kwargs['path']).write_bytes(b'image')
            record = {'external_id': '123', 'url': URL, 'price': 100, 'source_date': '19 ноября в 17:40'}
            version = (datetime(2026, 12, 3, tzinfo=timezone.utc), 10)
            self.assertTrue(media.capture_browser_listing(page, Path(temp), 'avito', record, version))
            self.assertIn('Дата на Авито: 19 ноября в 17:40', page.screenshot.call_args.kwargs['style'])
            self.assertIn('Снимок сохранён:', page.screenshot.call_args.kwargs['style'])
            manifest = json.loads((Path(temp) / 'avito/23/123/manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['screenshots'][-1]['price_history_id'], 10)
            self.assertEqual(manifest['source_date'], record['source_date'])
            self.assertFalse(media.capture_browser_listing(page, Path(temp), 'avito', record, version))

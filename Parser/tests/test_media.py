import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from rema_parser import browser_window, media, ru09


class MediaTests(unittest.TestCase):
    def test_browser_and_http_use_the_same_monthly_rent_evidence(self):
        html = (Path(__file__).parent / 'fixtures/ru09_detail.html').read_text(encoding='utf-8')
        html = html.replace('1 200 руб. за м<sup>2</sup> в год', '54 000 ₽').replace(
            'Свободная продажа.', 'Арендная плата: 54 000 ₽ в месяц.')
        record = ru09._read_card(ru09.new_record('123', 'rent'), html)
        self.assertEqual(record['rent_period'], 'month')
        page = Mock(url=record['url'])
        page.content.return_value = html
        page.goto.return_value = Mock(ok=True, status=200)
        archive = media.MediaArchive(Path('.'), page, None, ())
        self.assertEqual(archive._load_card(record, verify_price=True), html)
        page.content.return_value = html.replace('в месяц', 'в год')
        with self.assertRaisesRegex(media.MediaError, 'период'):
            archive._load_card(record, verify_price=True)

    def test_closed_chromium_restarts_and_keeps_capturing_ru09_offline(self):
        from PIL import Image

        html = (Path(__file__).parent / 'fixtures/ru09_detail.html').read_text(encoding='utf-8')
        html = html.replace('<body>', '<body><table><tr><td class="text">').replace(
            '</body>', '</td></tr></table></body>')
        with tempfile.TemporaryDirectory() as directory, media.open_archive(Path(directory)) as archive:
            launch = archive._restart_page

            def offline_page():
                page = launch()
                page.route('**/*', lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html))
                return page

            archive.page.context.browser.close()
            record = ru09.new_record('123', 'rent')
            record.update(price=1200, price_basis='per_sqm', rent_period='year')
            ru09.finalize(record)
            with patch.object(archive, '_restart_page', side_effect=offline_page) as restart:
                self.assertTrue(archive.capture(record, price_version=(record['checked_at'], 7)))
                self.assertFalse(archive.capture(record, price_version=(record['checked_at'], 7)))
                self.assertTrue(archive.capture_screenshot(ru09.new_record('124')))
                restart.assert_called_once()
            for identifier in ('123', '124'):
                folder = media.listing_folder(directory, 'ru09', identifier)
                self.assertEqual(len(media.read_manifest(folder)['screenshots']), 1)
                with Image.open(folder / 'screenshot.png') as image:
                    image.verify()

    def test_browser_recovery_rechecks_price_before_publication(self):
        from playwright.sync_api import Error

        with tempfile.TemporaryDirectory() as directory:
            record = ru09.new_record('123', 'sale')
            record.update(price=100, price_basis='total')
            pages = [Mock(url=record['url']), Mock(url=record['url'])]
            for page in pages:
                page.goto.return_value = Mock(ok=True, status=200)
                page.is_closed.return_value = False
            restart = Mock(return_value=pages[1])
            archive = media.MediaArchive(Path(directory), pages[0], None, (Error,), restart_page=restart)
            cards = [dict(page_state='ok', price=price, price_basis='total') for price in (100, 200)]
            with patch.object(ru09, 'parse_detail_html', side_effect=cards), \
                    patch.object(media, '_save_screenshot', side_effect=Error('Page crashed')) as save:
                with self.assertRaisesRegex(media.MediaError, 'Цена в Chromium отличается'):
                    archive.capture(record, price_version=(record['checked_at'], 1))
                save.assert_called_once()
            restart.assert_called_once()
            self.assertEqual(list(Path(directory).rglob('*.png')), [])

    def test_browser_recovery_is_bounded_and_does_not_retry_timeouts(self):
        from playwright.sync_api import Error, TimeoutError

        for error, retries in ((Error('Page crashed'), 1), (TimeoutError('timeout'), 0)):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as directory:
                page = Mock()
                page.is_closed.return_value = False
                page.goto.side_effect = error
                restart = Mock(return_value=page)
                archive = media.MediaArchive(Path(directory), page, None, (Error,), restart_page=restart)
                with self.assertRaises(media.MediaError):
                    archive.capture_screenshot(ru09.new_record('123'))
                self.assertEqual(restart.call_count, retries)
                self.assertEqual(page.goto.call_count, retries + 1)

    def test_local_price_snapshots_ignore_metadata_but_keep_price_return(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'history').mkdir()
            record = dict(price=100, checked_at=datetime(2026, 11, 28, tzinfo=timezone.utc),
                          operation_kind='rent', price_basis='total', rent_period=None)
            first = media._screenshot_name(folder, record)
            (folder / 'history' / first).write_bytes(b'first')
            record.update(rent_period='month', source_price_per_m2=5,
                          checked_at=datetime(2026, 11, 29, tzinfo=timezone.utc))
            self.assertEqual(media._screenshot_name(folder, record), first)
            record['price'] = 200
            changed = media._screenshot_name(folder, record)
            self.assertNotEqual(changed, first)
            (folder / 'history' / changed).write_bytes(b'changed')
            record.update(price=100, checked_at=datetime(2026, 11, 30, tzinfo=timezone.utc))
            reverted = media._screenshot_name(folder, record)
            self.assertNotIn(reverted, (first, changed))

    def test_trial_screenshot_cannot_mask_the_current_database_price(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page = Mock(url='https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_123')
            record = dict(external_id='123', url=page.url, price=100, checked_at=ru09.now_dt())
            version = (record['checked_at'], 7)
            folder = media.listing_folder(root, 'avito', '123')
            page.screenshot.side_effect = lambda **kw: Path(kw['path']).write_text(str(record['price']))

            def capture(price, db_version):
                record['price'] = price
                return media.capture_browser_listing(page, root, 'avito', record, db_version)

            self.assertTrue(capture(100, version))
            self.assertTrue(capture(200, None))
            self.assertTrue(capture(100, version))
            self.assertFalse(capture(100, version))
            self.assertEqual((folder / 'screenshot.png').read_text(), '100')
            current = folder / media.read_manifest(folder)['current_snapshot']
            current.unlink()
            self.assertTrue(capture(100, version))
            self.assertFalse(capture(100, version))
            self.assertTrue(capture(200, None))
            record['checked_at'] = datetime(2030, 1, 1, tzinfo=timezone.utc)
            self.assertFalse(capture(200, None))

    def test_unpriced_capture_is_reused_and_empty_screenshot_is_repaired(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page = Mock(url='https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_123')
            record = dict(external_id='123', url=page.url, price=None)
            page.screenshot.side_effect = lambda **kw: Path(kw['path']).write_bytes(b'image')
            self.assertTrue(media.capture_browser_listing(page, root, 'avito', record))
            self.assertFalse(media.capture_browser_listing(page, root, 'avito', record))
            folder = media.listing_folder(root, 'ru09', '123')
            folder.mkdir(parents=True)
            (folder / 'screenshot.png').touch()
            self.assertEqual(media._screenshot_to_capture(folder), folder / 'screenshot.png')

    def test_cian_guest_page_does_not_overwrite_existing_screenshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'cian' / '23' / '123'
            folder.mkdir(parents=True)
            (folder / 'screenshot.png').write_bytes(b'original')
            page = Mock(url='https://tomsk.cian.ru/sale/commercial/123/')
            page.content.return_value = ('<div data-name="UserRelated"></div>'
                '<button data-name="LoginButton">Войти</button>'
                '<script type="application/json">{"isAuthenticated":true}</script>')
            with self.assertRaisesRegex(media.MediaError, 'вход в аккаунт не подтверждён'):
                media.capture_browser_listing(page, root, 'cian', dict(external_id='123', url=page.url))
            page.screenshot.assert_not_called()
            self.assertEqual((folder / 'screenshot.png').read_bytes(), b'original')

    def test_cian_expired_session_during_capture_does_not_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page = Mock(url='https://tomsk.cian.ru/sale/commercial/123/')
            page.content.side_effect = ['<div data-name="UserRelated"></div>',
                                        '<button data-name="LoginButton">Войти</button>']
            page.locator.return_value.evaluate.return_value = 'Обновлено: 30 ноя, 12:00'
            page.screenshot.side_effect = lambda **kw: Path(kw['path']).write_bytes(b'guest')
            with self.assertRaisesRegex(media.MediaError, 'авторизация потеряна'):
                media.capture_browser_listing(page, root, 'cian', dict(external_id='123', url=page.url, price=None))
            self.assertFalse((root / 'cian' / '23' / '123' / 'screenshot.png').exists())

    def test_cian_old_print_is_recaptured_even_when_price_date_and_auth_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'cian' / '23' / '123'
            (folder / 'history').mkdir(parents=True)
            record = dict(external_id='123', url='https://tomsk.cian.ru/sale/commercial/123/', price=100)
            version = (datetime(2026, 11, 29, tzinfo=timezone.utc), 1)
            name = media._screenshot_name(folder, record, version)
            (folder / 'history' / name).write_bytes(b'old-guest')
            (folder / 'screenshot.png').write_bytes(b'old-guest')
            (folder / 'manifest.json').write_text(json.dumps(dict(screenshot_format='cian-print-v2',
                current_snapshot='history/' + name, source_date='Обновлено: 30 ноя, 12:00',
                authenticated=True)), encoding='utf-8')
            page = Mock(url=record['url'])
            page.content.return_value = '<div data-name="UserRelated"></div>'
            page.locator.return_value.evaluate.return_value = 'Обновлено: 30 ноя, 12:00'
            page.screenshot.side_effect = lambda **kw: Path(kw['path']).write_bytes(b'authorized')
            self.assertTrue(media.capture_browser_listing(page, root, 'cian', record, version))
            self.assertEqual((folder / 'screenshot.png').read_bytes(), b'authorized')
            self.assertEqual((folder / 'history' / name).read_bytes(), b'old-guest')
            self.assertTrue(json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))['authenticated'])
            self.assertEqual(json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))['screenshot_format'],
                             'cian-print-v3')
            self.assertFalse(media.capture_browser_listing(page, root, 'cian', record, version))

    def test_cian_header_has_full_capture_date_in_tomsk_without_inventing_source_year(self):
        page = Mock()
        captured = datetime(2026, 12, 31, 20, 5, tzinfo=timezone.utc)
        with patch.object(media, 'now_dt', return_value=captured):
            media._save_cian_print_screenshot(page, Path('unused.png'), 'Обновлено: 29 окт, 10:26')
        style = page.screenshot.call_args.kwargs['style']
        self.assertIn('Обновлено: 29 окт, 10:26', style)
        self.assertIn('Снимок сохранён: 01.01.2027, 03:05 (Томск, UTC+7)', style)
        self.assertNotIn('29 окт 2027', style)

    def test_cian_photos_limit_resume_and_retry_failed_download(self):
        from PIL import Image
        data = io.BytesIO()
        Image.new('RGB', (1400, 900), 'red').save(data, format='JPEG')
        payload = data.getvalue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page = Mock(url='https://tomsk.cian.ru/sale/commercial/123/')
            urls = [f'https://images.cdn-cian.ru/{i}.jpg' for i in range(12)]
            record = dict(external_id='123', url=page.url,
                          cian_photo_urls=['https://evil.test/image.jpg', urls[0], *urls])
            def download(session, url, referer):
                if url == urls[2]:
                    raise media.MediaError('temporary failure')
                return io.BytesIO(payload)
            with patch.object(media, '_download', side_effect=download) as fetch:
                with self.assertRaises(media.MediaError):
                    media.capture_cian_photos(page, root, record)
                self.assertEqual(fetch.call_count, 10)
            folder = root / 'cian' / '23' / '123'
            self.assertEqual(len(list(folder.glob('photo-*.webp'))), 9)
            with patch.object(media, '_download', side_effect=lambda *args: io.BytesIO(payload)) as fetch:
                self.assertTrue(media.capture_cian_photos(page, root, record))
                self.assertEqual(fetch.call_count, 1)
                self.assertFalse(media.capture_cian_photos(page, root, record))
                self.assertEqual(fetch.call_count, 1)
            manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual([p['url'] for p in manifest['photos']], urls[:10])
            with Image.open(folder / 'photo-01.webp') as image:
                self.assertLessEqual(image.width, media.WIDTH)
                self.assertLessEqual(image.height, media.HEIGHT)
            page.url = 'https://tomsk.cian.ru/sale/commercial/456/'
            with self.assertRaises(media.MediaError):
                media.capture_cian_photos(page, root, record)

    def test_cian_photo_failure_still_captures_screenshot_and_reverse(self):
        with patch.object(media, 'capture_cian_photos', side_effect=media.MediaError('photo failed')), \
                patch.object(media, 'capture_browser_listing', return_value=True) as screenshot:
            with self.assertRaises(media.MediaError):
                media.capture_browser_media(Mock(), Path('.'), 'cian', {})
            screenshot.assert_called_once()
        with patch.object(media, 'capture_cian_photos', return_value=True) as photos, \
                patch.object(media, 'capture_browser_listing', side_effect=media.MediaError('screenshot failed')):
            with self.assertRaises(media.MediaError):
                media.capture_browser_media(Mock(), Path('.'), 'cian', {})
            photos.assert_called_once()

    def test_browser_screenshot_tracks_each_price_version_and_retries(self):
        for source in ("avito", "cian"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                record = dict(external_id="123", url="https://example.test/card/123", price=100)
                page = Mock(url=record["url"])
                page.content.return_value = '<div data-name="UserRelated"></div>'
                page.locator.return_value.evaluate.return_value = "Обновлено: 29 ноя, 18:40"
                def save(**options):
                    Path(options["path"]).write_bytes(str(record["price"]).encode())
                page.screenshot.side_effect = save
                observed = datetime(2026, 11, 26, tzinfo=timezone.utc)
                def capture(version):
                    return media.capture_browser_listing(page, root, source, record, (observed, version))
                self.assertTrue(capture(1))
                self.assertFalse(capture(1))
                record["price"] = 80
                page.screenshot.side_effect = OSError("disk busy")
                with self.assertRaises(media.MediaError):
                    capture(2)
                page.screenshot.side_effect = save
                self.assertTrue(capture(2))
                record["price"] = 100
                self.assertTrue(capture(3))
                folder = root / source / '23' / '123'
                self.assertEqual([p.read_bytes() for p in sorted((folder / 'history').glob("screenshot-price-*.png"))],
                                 [b"100", b"80", b"100"])
                self.assertEqual((folder / 'screenshot.png').read_bytes(), b'100')

    def test_cian_print_migrates_existing_image_and_refreshes_site_date(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = dict(external_id="123", url="https://example.test/card/123", price=100)
            page = Mock(url=record["url"])
            page.content.return_value = '<div data-name="UserRelated"></div>'
            page.locator.return_value.evaluate.return_value = "Обновлено: 29 ноя, 18:40"
            observed = datetime(2026, 11, 26, tzinfo=timezone.utc)
            version = (observed, 1)
            folder = root / "cian" / "23" / "123"
            folder.mkdir(parents=True)
            target = folder / media._screenshot_name(folder, record, version)
            target.write_bytes(b"old-screen")
            page.screenshot.side_effect = lambda **kw: Path(kw["path"]).write_bytes(b"print")
            self.assertTrue(media.capture_browser_listing(page, root, "cian", record, version))
            self.assertEqual((folder / 'screenshot.png').read_bytes(), b"print")
            self.assertEqual((folder / 'history' / target.name).read_bytes(), b"old-screen")
            self.assertIn("Обновлено: 29 ноя, 18:40", page.screenshot.call_args.kwargs["style"])
            self.assertEqual(page.emulate_media.call_args_list, [unittest.mock.call(media="print"),
                                                                unittest.mock.call(media="screen")])
            self.assertFalse(media.capture_browser_listing(page, root, "cian", record, version))
            page.locator.return_value.evaluate.return_value = "Обновлено: 30 ноя, 12:00"
            self.assertTrue(media.capture_browser_listing(page, root, "cian", record, version))
            self.assertEqual((folder / 'history' / target.name).read_bytes(), b"old-screen")
            self.assertEqual(json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))['source_date'], 'Обновлено: 30 ноя, 12:00')

    def test_cian_print_requires_site_date_and_restores_media_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            page = Mock(url="https://example.test/card/123")
            page.content.return_value = '<div data-name="UserRelated"></div>'
            record = dict(external_id="123", url=page.url, price=None)
            page.locator.return_value.evaluate.return_value = None
            with self.assertRaises(media.MediaError):
                media.capture_browser_listing(page, Path(directory), "cian", record)
            page.screenshot.assert_not_called()
            page.locator.return_value.evaluate.return_value = "Обновлено: 29 ноя, 18:40"
            page.screenshot.side_effect = OSError("disk busy")
            with self.assertRaises(media.MediaError):
                media.capture_browser_listing(page, Path(directory), "cian", record)
            page.emulate_media.assert_called_with(media="screen")
            self.assertEqual(list(Path(directory).rglob("*.png")), [])

    def test_native_toolbar_is_cropped_before_the_viewport(self):
        from PIL import Image, ImageDraw

        window = Image.new("RGB", (800, 600), "white")
        draw = ImageDraw.Draw(window)
        draw.rectangle((16, 88, 47, 95), fill=(239, 19, 183))
        draw.rectangle((48, 88, 79, 95), fill=(33, 218, 89))
        self.assertEqual(browser_window._viewport_boundary(window), 88)
        self.assertIsNone(browser_window._viewport_boundary(window.crop((0, 0, 800, 88))))

    def test_toolbar_marker_allows_color_changes_and_a_blended_edge(self):
        from PIL import Image, ImageDraw

        window = Image.new("RGB", (800, 280), "white")
        draw = ImageDraw.Draw(window)
        draw.rectangle((19, 93, 52, 104), fill=(231, 27, 177))
        draw.rectangle((53, 93, 55, 104), fill=(130, 115, 140))
        draw.rectangle((56, 93, 91, 104), fill=(42, 208, 99))
        with browser_window._crop_toolbar(window) as toolbar:
            self.assertEqual(toolbar.size, (800, 93))

    def test_print_screenshot_keeps_native_toolbar_and_full_card(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "screenshot.png"
            toolbar = Image.new("RGB", (900, 80), (40, 80, 160))
            card = Image.new("RGB", (900, 2100), (120, 180, 60))
            media._save_print_screenshot(card, toolbar, path)
            with Image.open(path) as image:
                self.assertEqual(image.mode, "RGB")
                self.assertLessEqual(image.width, 2480)
                self.assertLessEqual(image.height, 3508)
                self.assertEqual(image.getpixel((0, 0)), (40, 80, 160))
                self.assertEqual(image.getpixel((0, image.height - 1)), (120, 180, 60))
                self.assertAlmostEqual(image.info["dpi"][0], 300, delta=0.1)
                self.assertAlmostEqual(image.info["dpi"][1], 300, delta=0.1)

    def test_screenshot_backfill_replaces_legacy_viewport_in_bundle(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = media.MediaArchive(root, None, None, ())
            record = ru09.new_record("5221668")
            path = root / "ru09" / "68" / "5221668" / "screenshot.png"
            path.parent.mkdir(parents=True)
            Image.new("RGB", (1024, 768)).save(path)

            def save_full_card(_, target):
                Image.new("RGB", (1500, 2100)).save(target, dpi=(300, 300))

            with patch.object(archive, "_load_card"), patch.object(
                    media, "_save_screenshot", side_effect=save_full_card):
                self.assertTrue(archive.capture_screenshot(record))
                self.assertFalse(archive.capture_screenshot(record))
            with Image.open(path) as image:
                self.assertEqual(image.size, (1500, 2100))

    def test_screenshot_backfill_reuses_complete_archive_and_resumes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = media.MediaArchive(root, None, None, ())
            done, pending = ru09.new_record("5221668"), ru09.new_record("5221669")
            existing = root / "ru09" / "68" / "5221668"
            existing.mkdir(parents=True)
            (existing / "screenshot.png").write_bytes(b"existing")
            with patch.object(archive, "_load_card") as load, patch.object(
                    media, "_save_screenshot", side_effect=lambda _, path: path.write_bytes(b"new")):
                self.assertFalse(archive.capture_screenshot(done))
                self.assertTrue(archive.capture_screenshot(pending))
                self.assertFalse(archive.capture_screenshot(pending))
            load.assert_called_once_with(pending, verify_price=False)
            self.assertEqual((root / "ru09" / "69" / "5221669" / 'screenshot.png').read_bytes(), b"new")

    def test_gallery_uses_first_ten_unique_originals_for_current_listing(self):
        record = ru09.new_record("5221668")
        prefix = "/img/tomsk/realty/5/22/5221668/"
        sources = ["https://example.org" + prefix + "thumb_wrong.png",
                   prefix.replace("5221668", "5221669") + "thumb_wrong.png",
                   prefix + "thumb_0.png"]
        sources.extend(prefix + f"thumb_{index}.png" for index in range(12))
        markup = "".join(f'<div class="realty_detail_photo_div"><img src="{src}"></div>'
                         for src in sources)
        html = (f'<img src="{prefix}thumb_outside.png">'
                f'<div id="realty_gallery_images">{markup}</div>')
        self.assertEqual(media._photo_urls(html, record["url"], record["external_id"]),
                         [ru09.RU09_HOST + prefix + f"{index}.png" for index in range(10)])

    def test_failed_capture_leaves_no_bundle_and_complete_capture_is_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = media.MediaArchive(root, None, None, ())
            record = ru09.new_record("5221668")
            parent = root / "ru09" / "68"

            def write_files(_record, staging, _screenshot, *, verify_price):
                (staging / "manifest.json").write_text("{}", encoding="utf-8")
                (staging / _screenshot).write_bytes(b'new-screen')

            def fail_after_writing(record, staging, screenshot, *, verify_price):
                write_files(record, staging, screenshot, verify_price=verify_price)
                raise OSError("test failure")

            with patch.object(archive, "_capture_files", side_effect=fail_after_writing):
                with self.assertRaises(media.MediaError):
                    archive.capture(record)
            self.assertEqual(list(parent.iterdir()), [])

            with patch.object(archive, "_capture_files", side_effect=write_files) as capture:
                self.assertTrue(archive.capture(record))
                self.assertFalse(archive.capture(record))
                capture.assert_called_once()
            self.assertTrue((parent / "5221668" / "manifest.json").is_file())

    def test_price_screenshots_preserve_legacy_and_retry_missing_versions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = media.MediaArchive(root, None, None, ())
            record = ru09.new_record("5221668")
            folder = root / "ru09" / "68" / "5221668"
            folder.mkdir(parents=True)
            (folder / "manifest.json").write_text("{}", encoding="utf-8")
            original = folder / "screenshot.png"
            original.write_bytes(b"legacy")
            recorded_at = datetime(2026, 11, 23, tzinfo=timezone.utc)
            first = (recorded_at, 1)
            changed = (recorded_at, 2)
            reverted = (recorded_at, 3)

            def write(_, path):
                path.write_bytes(b"new")

            with patch.object(archive, "_load_card", return_value=''), patch.object(
                    media, "_save_screenshot", side_effect=OSError("capture failed")) as save:
                with self.assertRaises(media.MediaError):
                    archive.capture(record, price_version=first)
                self.assertEqual(list(folder.glob("screenshot-price-*.png")), [])
                save.side_effect = write
                self.assertTrue(archive.capture(record, price_version=first))
                self.assertFalse(archive.capture(record, price_version=first))
                self.assertTrue(archive.capture(record, price_version=changed))
                self.assertTrue(archive.capture(record, price_version=reverted))

            self.assertEqual(original.read_bytes(), b"new")
            self.assertEqual((folder / 'history' / 'legacy-screenshot.png').read_bytes(), b'legacy')
            self.assertEqual(len(list((folder / 'history').glob("screenshot-price-*.png"))), 3)
            self.assertIsNone(media._screenshot_to_capture(folder))

    def test_capture_rejects_price_that_changed_before_browser_loaded_card(self):
        with tempfile.TemporaryDirectory() as directory:
            record = ru09.new_record("5221668", "rent")
            record.update(price=1200, price_basis="per_sqm", rent_period="year")
            ru09.finalize(record)
            page = Mock(url=record["url"])
            page.goto.return_value = Mock(ok=True, status=200)
            archive = media.MediaArchive(Path(directory), page, None, ())
            detail = {"page_state": "ok", "price": 1250, "price_basis": "per_sqm", "rent_period": "year"}
            recorded_at = datetime(2026, 11, 23, tzinfo=timezone.utc)

            with patch.object(ru09, "parse_detail_html", return_value=detail), patch.object(
                    media, "_save_screenshot") as save:
                with self.assertRaises(media.MediaError):
                    archive.capture(record, price_version=(recorded_at, 1))
                save.assert_not_called()
            self.assertEqual(list(Path(directory).rglob("*.png")), [])

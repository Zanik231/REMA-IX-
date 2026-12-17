import io
import json
import os
import shutil
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from playwright.sync_api import TimeoutError as BrowserTimeout

from rema_parser import avito, cian_public, cli, media, ru09, runner
from rema_parser.records import SourceError
from scripts import windows_service


def parse(*options):
    with patch.object(sys, "argv", ["rema", *options]):
        return cli.parse_args()


class FullCollectionTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Загрузка BAT требует Windows")
    def test_windows_service_reads_only_parser_settings_from_bat(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ):
            root = Path(directory) / "REMA test"
            (root / "scripts").mkdir(parents=True)
            (root / "config").mkdir()
            shutil.copyfile(windows_service.ROOT / "scripts/env.bat", root / "scripts/env.bat")
            (root / "config/rema_config.bat").write_text(
                '@echo off\nset "DB_NAME=test_service"\nset "DB_HOST=127.0.0.1"\n'
                'set "REMA_SERVICE_INTERVAL_MINUTES=45"\nset "UNRELATED_TEST_VAR=ignored"\n',
                encoding="ascii")
            os.environ.pop("UNRELATED_TEST_VAR", None)
            with patch.object(windows_service, "ROOT", root):
                windows_service.load_config()
            self.assertEqual(os.environ["REMA_DB_NAME"], "test_service")
            self.assertEqual(os.environ["REMA_DB_HOST"], "127.0.0.1")
            self.assertEqual(runner.service_interval(), 45)
            self.assertNotIn("UNRELATED_TEST_VAR", os.environ)

    def test_windows_entry_point_checks_without_collecting_then_runs_service_with_options(self):
        with patch.object(windows_service, "load_config"), patch("scripts.check_full.main", return_value=1), \
                patch.object(cli, "main", return_value=0) as collect, patch.object(sys, "path", sys.path.copy()):
            with patch.object(sys, "argv", ["windows_service.py", "--check"]):
                self.assertEqual(windows_service.main(), 1)
                collect.assert_not_called()
            with patch.object(sys, "argv", ["windows_service.py", "--media-dir", "media"]):
                self.assertEqual(windows_service.main(), 0)
                collect.assert_called_once()
                self.assertEqual(sys.argv[1:], ["--service", "--media-dir", "media"])

    def test_service_cian_check_does_not_shift_the_planned_collection(self):
        # 07:01 Томск = 00:01 UTC.
        with TemporaryDirectory() as directory, patch.object(windows_service, "ROOT", Path(directory)), \
                patch.object(windows_service, "time") as clock, \
                patch.object(cian_public, "open_browser") as browser, \
                patch.dict(os.environ, {"REMA_SERVICE_INTERVAL_MINUTES": "120"}), redirect_stdout(io.StringIO()):
            marker = Path(directory) / "config/cian-resume-at.txt"
            marker.parent.mkdir()
            clock.time.return_value = 1735689600  # 2025-01-01 00:00 UTC
            windows_service.resume_after_update()
            for value in ("invalid", "2024-12-31 23:00:00", "2025-01-01 10:00:00"):
                marker.write_text(value, encoding="utf-8")
                windows_service.resume_after_update()
            browser.assert_not_called()
            clock.sleep.assert_not_called()
            marker.write_text("2025-01-01 07:01:00", encoding="utf-8")
            clock.time.side_effect = [1735689600, 1735689612, 1735689600, 1735689630]
            windows_service.resume_after_update()
            browser.assert_called_once_with(login=True, headless=True, service=True)
            clock.sleep.assert_called_once_with(48)
            browser.side_effect = cian_public.CianLoginError("captcha")
            windows_service.resume_after_update()
            clock.sleep.assert_called_with(30)

    def test_service_ignores_regular_pages_and_enables_live_media(self):
        with patch.dict(os.environ, {"REMA_PAGES": "5", "REMA_SERVICE_INTERVAL_MINUTES": "75"}):
            args = parse("--service")
            self.assertEqual(parse().pages, 5)
        self.assertEqual(args.sources, ("ru09", "avito", "cian"))
        self.assertEqual((args.operation, args.property_type), ("both", "both"))
        self.assertIsNone(args.pages)
        self.assertIsNone(args.limit)
        self.assertTrue(args.media and args.avito_browser and args.cian_login)
        self.assertTrue(args.full and args.headless and args.enrich_descriptions)
        self.assertFalse(args.no_db or args.no_removal_check or args.cian_local_captcha)
        self.assertEqual(args.interval_minutes, 75)
        self.assertFalse(parse("--full").headless)
        self.assertEqual(parse("--full", "--pages", "2").pages, 2)

    def test_reject_conflicting_modes_and_busy_loop(self):
        for options in (("--service", "--no-db"), ("--full", "--ai-only"), ("--full", "--source", "ru09"),
                        ("--full", "--avito-json", "test.json"), ("--full", "--cian-html-dir", "."),
                        ("--full", "--pages", "0")):
            with self.subTest(options=options), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parse(*options)
        with patch.dict(os.environ, {"REMA_SERVICE_INTERVAL_MINUTES": "0"}), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse("--service")

    def test_completion_runs_qwen_matching_and_geocoding_even_after_site_error(self):
        args = parse("--full", "--geocode-limit", "12")
        with patch.dict(os.environ, {"REMA_GEOAPIFY_API_KEY": "test-key"}), \
                patch.object(cli, "_collect", side_effect=[0, 3, 0]) as collect, \
                patch.object(cli, "_enrich_descriptions", return_value=0) as ai, \
                patch.object(cli, "_deduplicate", return_value=0) as dedup, \
                patch.object(cli, "_geocode", return_value=0) as geo:
            self.assertEqual(cli._main(args), 3)
            self.assertEqual([entry.args[0] for entry in collect.call_args_list], list(args.sources))
            ai.assert_called_once()
            dedup.assert_called_once()
            self.assertEqual(geo.call_args.args[1], 12)

    def test_trial_and_disabled_features_do_not_make_optional_requests(self):
        with patch.dict(os.environ, {"REMA_GEOAPIFY_API_KEY": "test-key", "REMA_ENRICH_DURING_COLLECT": "1"}), \
                patch.object(cli, "_collect", return_value=0), patch.object(cli, "_enrich_descriptions") as ai, \
                patch.object(cli, "_deduplicate", return_value=0) as dedup, patch.object(cli, "_geocode") as geo:
            trial = parse("--full", "--no-db", "--pages", "1", "--limit", "1")
            self.assertTrue(trial.media)
            self.assertEqual(cli._main(trial), 0)
            dedup.assert_not_called()
            self.assertEqual(cli._main(parse("--full", "--no-geocode", "--no-enrich-descriptions")), 0)
            ai.assert_not_called()
            geo.assert_not_called()

    def test_service_waits_after_errors_and_stops_on_interrupt(self):
        cycle = Mock(side_effect=[RuntimeError("test"), 6, 0, 130])
        with patch.object(runner.time, "sleep") as sleep, redirect_stderr(io.StringIO()):
            self.assertEqual(runner.run_service(cycle, 2), 0)
        self.assertEqual(sleep.call_args_list, [call(120)] * 3)

    def test_service_leaves_existing_ollama_running(self):
        settings = {"REMA_OLLAMA_URL": "http://127.0.0.1:11434", "REMA_OLLAMA_MODEL": "qwen2.5:7b"}
        with patch.dict(os.environ, settings), patch("rema_parser.description_ai.ollama_session") as client, \
                patch.object(runner.subprocess, "Popen") as start:
            session = client.return_value.__enter__.return_value
            session.get.return_value.json.return_value = {"models": [{"name": "qwen2.5:7b"}]}
            with runner.service_ollama():
                session.get.assert_called_once()
            start.assert_not_called()

    def test_service_starts_and_stops_its_own_ollama_without_passing_database_password(self):
        import requests
        settings = {"REMA_OLLAMA_URL": "http://127.0.0.1:11434", "REMA_SERVICE_OLLAMA_EXE": "ollama.exe",
                    "REMA_DB_PASSWORD": "fake", "DB_PASSWORD": "fake", "PGPASSWORD": "fake"}
        with patch.dict(os.environ, settings), patch("rema_parser.description_ai.ollama_session") as client, \
                patch.object(runner.subprocess, "Popen") as start, patch.object(runner.time, "sleep"):
            session = client.return_value.__enter__.return_value
            response = Mock()
            response.json.return_value = {"models": []}
            session.get.side_effect = [requests.ConnectionError(), response]
            start.return_value.poll.return_value = None
            with runner.service_ollama():
                self.assertEqual(start.call_args.args[0], ["ollama.exe", "serve"])
                env = start.call_args.kwargs["env"]
                self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")
                self.assertFalse({"REMA_DB_PASSWORD", "DB_PASSWORD", "PGPASSWORD"}.intersection(env))
                start.return_value.terminate.assert_not_called()
            start.return_value.terminate.assert_called_once()

    def test_service_respects_shared_lock_directory(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"REMA_LOG_DIR": temp}), \
                patch.object(cli, "_main") as collect:
            with runner.reserve_sources(Path(temp), ["ru09"]):
                self.assertEqual(cli._run_once(parse("--service")), 8)
                collect.assert_not_called()
            self.assertEqual(len(list(Path(temp).glob("collect_*.log"))), 1)

    def test_overlapping_run_skipped_then_new_cycle_gets_own_log(self):
        args = parse("--service")
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"REMA_LOG_DIR": "logs"}), \
                patch.object(cli, "PROJECT_ROOT", Path(temp)), \
                patch.object(cli, "_main", return_value=0) as collect:
            with runner.reserve_sources(Path(temp) / "logs", ["cian"]):
                self.assertEqual(cli._run_once(args), 8)
                collect.assert_not_called()
            self.assertEqual(cli._run_once(args), 0)
            self.assertIsNone(args.log)
            self.assertEqual(len(list((Path(temp) / "logs").glob("collect_*.log"))), 2)

    def test_ru09_passes_page_twenty_and_stops_on_count_or_repeat(self):
        pages = [({str(i): {}}, 21) for i in range(1, 22)]
        with patch.object(ru09, "http_get", return_value=ru09.Fetch("ok", 200, "", None)), \
                patch.object(ru09.time, "sleep"), patch.object(ru09, "parse_listing_page") as parse_page:
            parse_page.side_effect = pages
            cards, complete = ru09.crawl_listing(None)
            self.assertTrue(complete)
            self.assertEqual(len(cards), 21)
            parse_page.side_effect = [pages[0], pages[0]]
            errors = []
            _, complete = ru09.crawl_listing(None, errors=errors)
            self.assertFalse(complete)
            self.assertTrue(errors)

    def test_ru09_unstable_counter_preserves_cards_and_skips_removal_checks(self):
        args = parse('--operation', 'sale', '--property-type', 'commercial')
        db = Mock()
        page = ru09.Fetch('ok', 200, '', None)
        with patch.object(ru09, 'http_get', return_value=page), patch.object(ru09.time, 'sleep'), \
                patch.object(ru09, 'parse_listing_page', side_effect=[({'1': {}}, 3), ({'2': {}}, 2)]), \
                patch.object(ru09, 'process_one', side_effect=lambda ext, *a, **kw: ru09.new_record(ext)):
            records = ru09.collect(args, db)
            self.assertEqual(next(records)['external_id'], '1')
            self.assertEqual(next(records)['external_id'], '2')
            with self.assertRaisesRegex(SourceError, 'счётчик'):
                next(records)
            db.active_external_ids.assert_not_called()

    def test_ru09_malformed_link_and_contradictory_zero_do_not_confirm_end(self):
        html = ('<table class="realty"><tr><td><a href="https://[bad">ошибка</a>'
                '<a href="/realty?subaction=detail&amp;id=123">Офис</a></td></tr></table>'
                '<span class="realty_stat">(Найдено 0)</span>')
        for parser in (ru09.etree, None):
            errors = []
            with self.subTest(fast=parser is not None), patch.object(ru09, 'etree', parser), \
                    patch.object(ru09, 'http_get', return_value=ru09.Fetch('ok', 200, html, None)):
                self.assertEqual(ru09.crawl_listing(None, errors=errors), ({'123': {}}, False))
                self.assertTrue(errors)

    def test_ru09_redirect_does_not_replace_or_deactivate_a_different_card(self):
        url = ru09.RU09_DETAIL_URL.format(id='123')
        with patch.object(ru09, '_session') as session:
            response = session.return_value.get.return_value
            response.history = [Mock(status_code=302)]
            response.encoding = 'utf-8'
            for status, target, expected in (
                (200, ru09.RU09_DETAIL_URL.format(id='456'), 'failed'),
                (404, ru09.RU09_HOST + '/errors/404', 'failed'),
                (410, 'https://example.test/realty?subaction=detail&id=123', 'failed'),
                (200, url + '&from=search', 'ok'),
                (404, url, 'gone'),
            ):
                with self.subTest(status=status, target=target):
                    response.status_code, response.url = status, target
                    self.assertEqual(ru09.http_get(url).kind, expected)

    def test_ru09_limits_pending_work_and_preserves_input_order(self):
        ids = [str(n) for n in range(1, 101)]
        args = parse('--threads', '2', '--ids', ', '.join(ids + ['1']))
        with patch.object(ru09, 'process_one', side_effect=lambda ext, *a, **kw: ru09.new_record(ext)) as get:
            partial = ru09.collect(args, None)
            self.assertEqual(next(partial)['external_id'], '1')
            partial.close()
            self.assertLessEqual(get.call_count, 2 * args.threads)
            self.assertEqual([r['external_id'] for r in ru09.collect(args, None)], ids)

    def test_ru09_rejects_bad_ids_and_threads_before_collection(self):
        for options in (('--ids', ''), ('--ids', '1,,3'), ('--ids', '12&other=3'), ('--ids', '٢'),
                        ('--ids', '1' * 101), ('--threads', '0'), ('--threads', '-1')):
            with self.subTest(options=options), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parse(*options)

    def test_ru09_waits_only_between_requests(self):
        with patch.object(ru09, 'http_get', return_value=ru09.Fetch('ok', 200, '', None)), \
                patch.object(ru09.time, 'sleep') as sleep, patch.object(
                    ru09, 'parse_listing_page', side_effect=[({'1': {}}, 5), ({'2': {}}, 5)]):
            self.assertEqual(ru09.crawl_listing(2, start_page=3), ({'1': {}, '2': {}}, False))
            sleep.assert_called_once_with(ru09.SLEEP_BETWEEN_PAGES)

    def test_avito_and_cian_stop_at_end_and_reject_repeated_pages(self):
        url = "https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost"
        card = '<div data-marker="item"><a data-marker="item-title" href="' + url + '/office_123"></a></div>'
        page = Mock(return_value=(card, url))
        with patch.object(avito.time, "sleep"):
            self.assertEqual(len(list(avito._live_cards(page, url, None))), 1)
            page.return_value = (card + '<a rel="next"></a>', url)
            with self.assertRaises(SourceError):
                list(avito._live_cards(page, url, None))
            args = SimpleNamespace(pages=None)
            listing = '<div data-name="CardComponent"><a href="/sale/commercial/123/"></a></div>'
            page.return_value = (listing, cian_public.BASE)
            self.assertEqual(len(list(cian_public._live_cards(page, args, "sale", "commercial"))), 1)
            page.return_value = (listing + '<a rel="next"></a>', cian_public.BASE)
            with self.assertRaises(SourceError):
                list(cian_public._live_cards(page, args, "sale", "commercial"))

    def test_headless_login_does_not_wait_for_a_manual_sign_in(self):
        page = Mock()
        page.is_closed.return_value = False
        page.content.return_value = '<button data-name="LoginButton">Войти</button>'
        with patch.object(cian_public.time, "monotonic", side_effect=[0, 16]), \
                self.assertRaisesRegex(cian_public.CianAccessError, "Обновите cookies"):
            cian_public._wait_for_login(Mock(), page, 600, False, headless=True)
        page.wait_for_timeout.assert_not_called()

    def test_avito_retries_only_timed_out_navigation_once(self):
        page = Mock()
        page.is_closed.return_value = False
        response = Mock(status=429)
        page.goto.side_effect = [BrowserTimeout("test"), response]
        self.assertIs(avito._navigate(page, "https://www.avito.ru/"), response)
        self.assertEqual(page.goto.call_count, 2)
        page.goto.side_effect = BrowserTimeout("test")
        with self.assertRaises(SourceError):
            avito._navigate(page, "https://www.avito.ru/")
        self.assertEqual(page.goto.call_count, 4)

    def test_ru09_restores_missing_and_empty_files_despite_ready_manifest(self):
        def capture(record, staging, name, *, verify_price):
            if name:
                (staging / name).write_bytes(b"png")
            (staging / "photo-01.webp").write_bytes(b"webp")
            photos = [{"file": "photo-01.webp", "url": "https://example.test/1.jpg"}]
            (staging / "manifest.json").write_text(json.dumps({"photos": photos}), encoding="utf-8")

        with TemporaryDirectory() as temp:
            archive = media.MediaArchive(Path(temp), None, None, ())
            record = ru09.new_record("123")
            folder = Path(temp) / "ru09/23/123"
            with patch.object(archive, "_capture_files", side_effect=capture):
                self.assertTrue(archive.capture(record))
                (folder / "photo-01.webp").unlink()
                self.assertTrue(archive.capture(record))
                self.assertEqual((folder / "photo-01.webp").read_bytes(), b"webp")
                self.assertEqual(len(list((folder / "history").glob("*.png"))), 1)
                (folder / "screenshot.png").write_bytes(b"")
                self.assertTrue(archive.capture(record))
                self.assertFalse(archive.capture(record))

    def test_partial_ru09_gallery_keeps_png_and_retries_only_missing_photo(self):
        from PIL import Image
        image = io.BytesIO()
        Image.new("RGB", (4, 3), "blue").save(image, "JPEG")
        urls = ["https://www.tomsk.ru09.ru/photo1.jpg", "https://www.tomsk.ru09.ru/photo2.jpg"]
        with TemporaryDirectory() as temp:
            archive = media.MediaArchive(Path(temp), None, None, ())
            record = ru09.new_record("123")
            folder = Path(temp) / "ru09/23/123"
            with patch.object(archive, "_load_card", return_value=""), \
                    patch.object(media, "_photo_urls", return_value=urls), \
                    patch.object(media, "_save_screenshot", side_effect=lambda _, p: p.write_bytes(b"png")) as screen, \
                    patch.object(media, "_download", side_effect=[media.MediaError("HTTP 502"),
                                 io.BytesIO(image.getvalue()), io.BytesIO(image.getvalue())]) as download:
                with self.assertRaisesRegex(media.MediaError, "HTTP 502"):
                    archive.capture(record)
                self.assertEqual((folder / "screenshot.png").read_bytes(), b"png")
                self.assertTrue((folder / "photo-02.webp").is_file())
                self.assertFalse(media.read_manifest(folder)["photos_complete"])
                self.assertTrue(archive.capture(record))
                self.assertFalse(archive.capture(record))
                screen.assert_called_once()
                self.assertEqual([x.args[1] for x in download.call_args_list], [*urls, urls[0]])
                self.assertTrue(media.read_manifest(folder)["photos_complete"])
                self.assertFalse(media.read_manifest(folder)["photo_errors"])

    def test_ru09_fallback_only_for_missing_original(self):
        with TemporaryDirectory() as temp, patch.object(media, "_save_photo"), \
                patch.object(media, "_download", side_effect=[media.MediaError("HTTP 404"), io.BytesIO(),
                             media.MediaError("HTTP 410"), media.MediaError("HTTP 404")]):
            url = "https://www.tomsk.ru09.ru/1.jpg"
            args = (None, url, "listing", Path(temp) / "photo-01.webp")
            result = media._download_ru09_photo(*args)
            self.assertEqual(result["original_url"], url)
            self.assertTrue(result["url"].endswith("/thumb_1.jpg"))
            self.assertIsNone(media._download_ru09_photo(*args))

    def test_browser_media_counts_and_errors_are_visible_in_trial(self):
        with TemporaryDirectory() as temp, redirect_stdout(io.StringIO()) as console:
            args = parse("--full", "--no-db", "--log", str(Path(temp) / "test.log"))
            rows = [dict(external_id=str(i), check_status="найдено", _screenshot_page=Mock()) for i in range(3)]
            with patch.object(media, "capture_browser_media", side_effect=[True, False, media.MediaError("test")]):
                self.assertEqual(cli._collect("avito", args, {}, [], candidates=rows), 6)
            self.assertIn("[avito/медиа] обновлено карточек 1, уже в архиве 1, ошибок 1", console.getvalue())

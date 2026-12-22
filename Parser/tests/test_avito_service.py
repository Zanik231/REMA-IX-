import json
import os
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from rema_parser import avito, avito_service_login as login
from rema_parser.records import SourceError, SourcePaused
from scripts import windows_service


URL = "https://www.avito.ru/tomskaya_oblast/kommercheskaya_nedvizhimost/prodam"
DETAIL = "https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_123"
LIST = f'<div data-marker="item"><a href="{DETAIL}" data-marker="item-title">Офис</a></div>'


class ServiceAccessTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "config").mkdir()
        self.target = self.root / "config" / avito.SESSION_FILE
        self.enterContext(patch.object(avito, "PROJECT_ROOT", self.root))
        self.enterContext(patch.object(avito, "_browser_resume_at", 0))
        self.enterContext(patch.dict(os.environ, {"REMA_AVITO_SALE_URL": URL,
            "REMA_AVITO_STORAGE_STATE": "", "REMA_LOG_DIR": "", "REMA_SERVICE_INTERVAL_MINUTES": "120"}))

    def test_interactive_check_requires_real_listing_and_keeps_old_session(self):
        self.target.write_text("unchanged", encoding="utf-8")
        for final, html in [(URL, '<div data-marker="catalog-serp/empty"></div>'),
                            (URL, '<h1>Проверка</h1>'), (URL.replace("tomskaya_oblast", "moskva"), LIST),
                            (URL.replace("www.", "guest@www."), LIST), (URL.replace(".ru/", ".ru:8080/"), LIST)]:
            page = Mock(url=final)
            page.content.return_value = html
            with self.subTest(final=final), patch.object(avito, "_open_browser", return_value=nullcontext((None, page))), \
                    self.assertRaises(SourceError):
                login.confirm_access(self.root)
            self.assertEqual(self.target.read_text(encoding="utf-8"), "unchanged")
            page.context.cookies.assert_not_called()
            self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_confirmed_catalog_replaces_only_browser_session(self):
        old = self.target.with_name("avito-firefox-cookies.json")
        old.write_text("previous", encoding="utf-8")
        self.assertEqual(avito.browser_storage_state(), old)
        page = Mock(url=URL)
        page.goto.return_value.status = 200
        page.content.return_value = LIST
        page.context.cookies.return_value = [
            {"domain": ".avito.ru", "name": "example", "value": "ok"},
            {"domain": "avito.ru.example.org", "name": "foreign", "value": "skip"}]
        avito._browser_limit(429, {}, service=True)
        with patch.object(avito, "_open_browser", return_value=nullcontext((None, page))):
            login.confirm_access(self.root)
        self.assertEqual(avito.browser_storage_state(), self.target)
        self.assertEqual(old.read_text(encoding="utf-8"), "previous")
        self.assertEqual([x["name"] for x in json.loads(self.target.read_text())["cookies"]], ["example"])
        self.assertFalse(avito._pause_path().exists())
        with patch.dict(os.environ, {"REMA_AVITO_STORAGE_STATE": str(old)}):
            self.assertEqual(avito.browser_storage_state(), old)

    def test_server_requested_pause_survives_restart_and_manual_check(self):
        with patch.object(avito.time, "time", return_value=100):
            avito._browser_limit(429, {"retry-after": "12000"}, service=True)
        avito._browser_resume_at = 0
        with patch.object(avito.time, "time", return_value=7300):
            avito.clear_browser_pause()
            for service in (False, True):
                with self.assertRaisesRegex(avito.AvitoRateLimited, "4800 сек"):
                    avito._check_browser_pause(service=service)
        with patch.object(avito.time, "time", return_value=12101):
            avito._check_browser_pause(service=True)
            avito.clear_browser_pause()
            self.assertFalse(avito._pause_path().exists())

    def test_backoff_without_retry_after_is_bounded_and_only_for_service(self):
        for hours in (2, 4, 8, 16, 24, 24):
            with patch.object(avito.time, "time", return_value=1000):
                avito._browser_limit(429, {}, service=True)
                self.assertEqual(avito._read_pause()[0], 1000 + hours * 3600)
                with self.assertRaises(avito.AvitoRateLimited):
                    avito._check_browser_pause(service=True)
                avito._check_browser_pause()

    def test_background_browser_loads_full_chromium_and_stops_at_ip_block(self):
        with patch("playwright.sync_api.sync_playwright") as pw, \
                patch.object(avito, "windows_service_session", return_value=True):
            launch = pw.return_value.__enter__.return_value.chromium.launch
            page = launch.return_value.new_context.return_value.new_page.return_value
            page.goto.return_value.status = 429
            page.goto.return_value.headers = {}
            page.title.return_value = "Доступ ограничен: проблема с IP"
            with avito._open_browser(headless=True, service=True) as (load, _):
                with self.assertRaisesRegex(avito.AvitoRateLimited, "IP сервера"):
                    load(URL, avito.CATALOG_READY)
            launch.assert_called_once_with(headless=False)
            page.wait_for_selector.assert_not_called()
            page.goto.assert_called_once()
            with self.assertRaises(avito.AvitoRateLimited):
                with avito._open_browser(headless=True, service=True):
                    self.fail("Ожидалась пауза до запуска браузера")
            self.assertEqual(launch.call_count, 1)

    def test_only_service_uses_background_desktop_and_limits_navigation_rate(self):
        for service, background, expected in ((True, False, True), (False, True, True), (True, True, False)):
            with self.subTest(service=service, background=background), patch("playwright.sync_api.sync_playwright") as pw, \
                    patch.object(avito, "windows_service_session", return_value=background), \
                    patch.object(avito.time, "monotonic", return_value=100), patch.object(avito.time, "sleep") as pause:
                launch = pw.return_value.__enter__.return_value.chromium.launch
                page = launch.return_value.new_context.return_value.new_page.return_value
                page.goto.return_value.status = 200
                with avito._open_browser(headless=True, service=service) as (load, _):
                    load(URL, avito.CATALOG_READY)
                    load(DETAIL, avito.DETAIL_TITLE)
                launch.assert_called_once_with(headless=expected)
                if service:
                    pause.assert_called_once_with(avito.SERVICE_PAGE_INTERVAL)
                else:
                    pause.assert_not_called()

    def test_service_check_uses_one_card_no_media_or_db(self):
        load = Mock(side_effect=[(LIST, URL), ("test", DETAIL)])
        with patch.object(avito, "_open_browser", return_value=nullcontext((load, None))), \
                patch.object(avito, "_detail", return_value={"external_id": "123", "check_status": avito.STATUS_FOUND}), \
                patch.object(avito, "capture_browser_media") as capture:
            login.check_service_access()
        self.assertEqual(load.call_count, 2)
        capture.assert_not_called()

    def test_service_slows_after_rate_limit_and_paces_retries_too(self):
        from playwright.sync_api import Error

        for attempts, interval in ((0, 5), (1, 10), (5, 15)):
            with self.subTest(attempts=attempts), patch("playwright.sync_api.sync_playwright") as pw, \
                    patch.object(avito.time, "monotonic", return_value=100), patch.object(avito.time, "sleep") as pause:
                avito._save_pause(-1, attempts, False)
                browser = pw.return_value.__enter__.return_value.chromium.launch.return_value
                page = browser.new_context.return_value.new_page.return_value
                page.is_closed.return_value = False
                page.goto.side_effect = [Error("net::ERR_CONNECTION_RESET"), Mock(status=200),
                                         Mock(status=502, headers={}), Mock(status=200)]
                with avito._open_browser(headless=True, service=True) as (load, _):
                    load(URL, avito.CATALOG_READY)
                    load(DETAIL, avito.DETAIL_TITLE)
                self.assertEqual([call.args[0] for call in page.goto.call_args_list], [URL, URL, DETAIL, DETAIL])
                self.assertEqual([call.args[0] for call in pause.call_args_list], [interval] * 3)

    def test_temporary_outage_stops_the_source_after_one_retry(self):
        page = Mock()
        page.goto.return_value = Mock(status=503, headers={})
        with self.assertRaisesRegex(SourcePaused, "HTTP 503"):
            avito._navigate(page, URL, before_navigation=Mock())
        self.assertEqual(page.goto.call_count, 2)

    def test_manual_card_timeout_remains_a_card_error(self):
        from playwright.sync_api import TimeoutError

        page = Mock()
        page.is_closed.return_value = False
        page.goto.side_effect = TimeoutError("timeout")
        with self.assertRaises(SourceError) as error:
            avito._navigate(page, DETAIL)
        self.assertNotIsInstance(error.exception, SourcePaused)
        self.assertEqual(page.goto.call_count, 2)

    def test_browser_disconnect_and_cleanup_preserve_pause(self):
        from playwright.sync_api import Error

        with patch("playwright.sync_api.sync_playwright") as pw:
            browser = pw.return_value.__enter__.return_value.chromium.launch.return_value
            page = browser.new_context.return_value.new_page.return_value
            page.goto.side_effect = Error("Page.goto: Target page, context or browser has been closed")
            browser.close.side_effect = Error("Already disconnected")
            with self.assertRaisesRegex(SourcePaused, "Chromium"):
                with avito._open_browser(headless=True, service=True) as (load, _):
                    load(DETAIL, avito.DETAIL_TITLE)
            page.goto.assert_called_once()

    def test_service_respects_temporary_outage_retry_after_without_retry(self):
        with patch("playwright.sync_api.sync_playwright") as pw, patch.object(avito.time, "time", return_value=100):
            browser = pw.return_value.__enter__.return_value.chromium.launch.return_value
            page = browser.new_context.return_value.new_page.return_value
            page.goto.return_value = Mock(status=503, headers={"Retry-After": "7201"})
            with avito._open_browser(headless=True, service=True) as (load, _):
                with self.assertRaisesRegex(avito.AvitoRateLimited, "HTTP 503"):
                    load(URL, avito.CATALOG_READY)
            page.goto.assert_called_once()
            page.wait_for_timeout.assert_not_called()
            self.assertEqual(avito._read_pause(), (7301, 0, True))

    def test_certificate_error_and_closed_tab_are_not_retried(self):
        from playwright.sync_api import Error, TimeoutError

        for closed, error in ((False, Error("net::ERR_CERT_AUTHORITY_INVALID")), (True, TimeoutError("timeout"))):
            page = Mock()
            page.is_closed.return_value = closed
            page.goto.side_effect = error
            with self.assertRaises(Error):
                avito._navigate(page, URL)
            page.goto.assert_called_once()
            page.wait_for_timeout.assert_not_called()

    def test_blocked_service_probe_preserves_next_run(self):
        (self.root / "config/avito-resume-at.txt").write_text("2025-01-01 07:01:00", encoding="ascii")
        with patch.object(windows_service, "ROOT", self.root), patch.object(windows_service, "time") as clock, \
                patch.object(login, "check_service_access", side_effect=avito.AvitoRateLimited("HTTP 429")) as verify:
            clock.time.side_effect = [1735689600, 1735689612]
            windows_service.resume_after_update()
        verify.assert_called_once()
        clock.sleep.assert_called_once_with(48)

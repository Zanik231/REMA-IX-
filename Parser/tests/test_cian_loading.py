"""Проверки временных сбоев и страниц ограничения доступа Циана."""
import unittest
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from playwright.sync_api import Error, TimeoutError

from rema_parser import cian_public as public
from rema_parser.cian_auth import authenticated_html, login_state
from rema_parser.cian_network import NetworkPause, check_retry_after
from rema_parser.records import SourceError


def response(status, retry_after=None):
    return SimpleNamespace(status=status, headers={} if retry_after is None else {"retry-after": retry_after})


def browser_page(*results):
    page = Mock()
    page.goto.side_effect = results
    page.is_closed.return_value = False
    return page


SIGNED_IN = ('<div data-name="UserRelated"></div>'
             '<script type="application/json">{"user":{"isAuthenticated":true}}</script>')
PARTIAL_CARD = (SIGNED_IN + '<section data-name="AuthRequiredBlock">Войти</section>'
                '<script type="application/json">{"offerData":{"user":{"isAuthenticated":false}}}</script>')
RENT_CARD = public.BASE + "rent/commercial/123/"


@contextmanager
def service_browser(*documents):
    """Реальная логика загрузки с управляемыми ответами Chromium."""
    with tempfile.TemporaryDirectory() as root, patch.object(public, 'PROJECT_ROOT', Path(root)), \
            patch('rema_parser.cian_cookies.read_browser_cookies', return_value=[]), \
            patch('playwright.sync_api.sync_playwright') as pw:
        page = Mock()
        page.is_closed.return_value = False
        page.locator.return_value.inner_text.return_value = "Объявление"
        replies = iter([SIGNED_IN, *documents])

        def navigate(url, **kwargs):
            page.url = url
            page.content.return_value = next(replies)
            return response(200)

        page.goto.side_effect = navigate
        context = pw.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
        context.pages = [page]
        with public.open_browser(login=True, service=True, headless=True) as (load, _):
            yield load, page, Path(root) / 'logs/cian-pages/rent_commercial_123.html'


class CianLoadingTests(unittest.TestCase):
    def test_partial_card_is_not_an_authenticated_screenshot_or_a_global_logout(self):
        self.assertEqual(login_state(PARTIAL_CARD), "partial")
        self.assertFalse(authenticated_html(PARTIAL_CARD))
        self.assertEqual(login_state(PARTIAL_CARD + '<button data-name="LoginButton"></button>'), 'guest')
        self.assertEqual(login_state(PARTIAL_CARD + '<div class="captcha-root"></div>'), 'captcha')
        with service_browser(PARTIAL_CARD, SIGNED_IN) as (load, page, archive):
            self.assertEqual(load(RENT_CARD, public.DETAIL_READY), (SIGNED_IN, RENT_CARD))
            self.assertEqual(page.goto.call_count, 3)  # главная, карточка, один повтор
            self.assertEqual(archive.read_text(encoding="utf-8"), SIGNED_IN)
            self.assertFalse((archive.parent.parent / 'cian-last-page.html').exists())

    def test_repeated_partial_preserves_archive_and_next_card_loads(self):
        with service_browser(PARTIAL_CARD, PARTIAL_CARD, SIGNED_IN) as (load, page, archive):
            archive.parent.mkdir(parents=True)
            archive.write_text('old', encoding="utf-8")
            with self.assertRaisesRegex(SourceError, "Карточка 123") as error:
                load(RENT_CARD, public.DETAIL_READY)
            self.assertNotIsInstance(error.exception, public.CianAccessError)
            self.assertEqual(archive.read_text(encoding="utf-8"), 'old')
            self.assertEqual(load(RENT_CARD.replace("123", "124"), public.DETAIL_READY)[0], SIGNED_IN)

    def test_multiple_partial_cards_stop_collection(self):
        with service_browser(*([PARTIAL_CARD] * 6)) as (load, page, archive):
            for n in ('123', '124'):
                with self.assertRaisesRegex(SourceError, 'Пропущена'):
                    load(RENT_CARD.replace('123', n), public.DETAIL_READY)
            with self.assertRaisesRegex(public.CianAccessError, 'Три карточки'):
                load(RENT_CARD.replace('123', '125'), public.DETAIL_READY)
            self.assertFalse(archive.exists())

    def test_partial_retry_stops_at_verification(self):
        with service_browser(PARTIAL_CARD, '<div class="captcha-root"></div>') as (load, page, archive):
            with self.assertRaises(public.CianAccessError):
                load(RENT_CARD, public.DETAIL_READY)
            self.assertFalse(archive.exists())
            self.assertEqual(page.goto.call_count, 3)

    def test_land_rent_empty_state_still_loads_commercial_land(self):
        banner = '<div data-name="EmptyStateBanner">Нет вариантов по вашему запросу</div>'
        html = '<div data-name="Offers">' + banner + '</div>'
        second = '<article data-name="CardComponent"><a href="/rent/commercial/123/">Аренда</a></article>'
        for invalid in (banner, html.replace('Нет вариантов по вашему запросу', 'Не удалось загрузить')):
            with self.assertRaises(SourceError):
                public.catalog(invalid, public.BASE, 'rent', 'land')
        with patch.dict('os.environ', {'REMA_CIAN_LAND_RENT_URL': ''}):
            load = Mock(side_effect=[(html, public.BASE), (second, public.BASE)])
            rows = list(public._live_cards(load, SimpleNamespace(pages=1), 'rent', 'land'))
            self.assertEqual(rows, [('123', RENT_CARD)])
            self.assertIn('EmptyStateBanner', load.call_args_list[0].args[1])

    def test_single_catalog_error_reported_after_other_land_results_but_access_error_stops(self):
        second = '<article data-name="CardComponent"><a href="/rent/commercial/123/">Аренда</a></article>'
        with patch.dict('os.environ', {'REMA_CIAN_LAND_RENT_URL': ''}):
            load = Mock(side_effect=[SourceError('первая выдача'), (second, public.BASE)])
            rows = public._live_cards(load, SimpleNamespace(pages=1), 'rent', 'land')
            self.assertEqual(next(rows), ('123', RENT_CARD))
            with self.assertRaisesRegex(SourceError, 'первая выдача'):
                next(rows)
            load = Mock(side_effect=public.CianAccessError("HTTP 403"))
            with self.assertRaises(public.CianAccessError):
                list(public._live_cards(load, SimpleNamespace(pages=1), 'rent', 'land'))
            load.assert_called_once()

    def test_browser_mode_and_login_timeout_are_independent(self):
        for service, session_zero, requested, launch_headless in (
                (True, True, True, False), (True, False, True, True),
                (False, True, True, True), (False, False, False, False)):
            with self.subTest(service=service, session_zero=session_zero, headless=requested), \
                    tempfile.TemporaryDirectory() as root, \
                    patch.object(public, 'PROJECT_ROOT', Path(root)), \
                    patch.object(public, '_windows_service_session', return_value=session_zero), \
                    patch('rema_parser.cian_cookies.read_browser_cookies', return_value=[]), \
                    patch('playwright.sync_api.sync_playwright') as pw, \
                    patch.object(public, '_wait_for_login') as wait:
                launch = pw.return_value.__enter__.return_value.chromium.launch_persistent_context
                with public.open_browser(login=True, headless=requested, service=service):
                    self.assertEqual(launch.call_args.kwargs['headless'], launch_headless)
                    self.assertEqual(wait.call_args.kwargs['headless'], requested)
                    self.assertEqual(wait.call_args.kwargs['stable'], service)
                launch.return_value.close.assert_called_once()

    def test_login_does_not_confuse_verification_with_a_signed_in_header(self):
        header = '<div data-name="UserRelated"></div>'
        for marker, expected in (
                ('<div id="id_captcha_frame_div"></div>', 'captcha'),
                ('<js-challenge-loader></js-challenge-loader>', 'checking'),
                ('<title>Доступ ограничен</title>', 'restricted'),
                ('<script type="application/json">{"isAuthenticated":false}</script>', 'guest')):
            with self.subTest(expected=expected):
                self.assertEqual(login_state(header + marker), expected)
                self.assertFalse(authenticated_html(header + marker))
        self.assertEqual(login_state(header, 'https://tomsk.cian.ru/captcha/'), 'captcha')
        self.assertEqual(login_state('<html></html>'), 'unknown')

    def test_transient_user_header_does_not_pass_login_verification(self):
        page = Mock(url=public.BASE)
        page.is_closed.return_value = False
        page.content.side_effect = ['<div data-name="UserRelated"></div>', '<div class="captcha-root"></div>']
        with patch.object(public.time, 'monotonic', side_effect=[0, 1, 16]), \
                self.assertRaises(public.CianLoginError) as error:
            public._wait_for_login(Mock(), page, 600, False, headless=True, stable=True)
        self.assertEqual(error.exception.state, 'captcha')

    def test_disappearing_captcha_frame_does_not_abort_login(self):
        page = Mock(url=public.BASE)
        page.is_closed.return_value = False
        frame = Mock()
        frame.is_detached.return_value = False
        frame.locator.return_value.count.side_effect = Error('Target page, context or browser has been closed')
        page.frames = [frame]
        page.content.return_value = '<script type="application/json">{"isAuthenticated":true}</script>'
        context = Mock(pages=[page])
        self.assertIs(public._wait_for_login(context, page, 10, True), page)
        page.wait_for_timeout.assert_not_called()

    def test_detached_captcha_frame_is_not_queried(self):
        frame = Mock()
        frame.is_detached.return_value = True
        page = Mock(frames=[frame])
        self.assertFalse(public._login_captcha_visible(page))
        frame.locator.assert_not_called()

    def test_navigation_during_login_is_retried_without_reopening_browser(self):
        page = Mock(url=public.BASE)
        page.is_closed.return_value = False
        page.content.side_effect = [Error('Execution context was destroyed, most likely because of a navigation'),
                                   '<script type="application/json">{"isAuthenticated":true}</script>']
        context = Mock(pages=[page])
        self.assertIs(public._wait_for_login(context, page, 10, False), page)
        page.wait_for_timeout.assert_called_once_with(1500)
        page.goto.assert_not_called()

    def test_login_follows_replacement_cian_tab_but_not_external_tab(self):
        closed = Mock()
        closed.is_closed.return_value = True
        replacement = Mock(url=public.BASE)
        replacement.is_closed.return_value = False
        replacement.content.return_value = '<script type="application/json">{"isAuthenticated":true}</script>'
        foreign = Mock(url='https://example.test/')
        foreign.is_closed.return_value = False
        context = Mock(pages=[closed, replacement, foreign])
        self.assertIs(public._wait_for_login(context, closed, 10, False), replacement)
        foreign.content.assert_not_called()

    def test_real_browser_close_is_reported_immediately(self):
        page = Mock()
        page.is_closed.return_value = True
        with self.assertRaisesRegex(public.CianAccessError, 'закрылись во время входа'):
            public._wait_for_login(Mock(pages=[]), page, 10, True)
        page.wait_for_timeout.assert_not_called()

    def test_login_timeout_still_stops(self):
        page = Mock(url=public.BASE)
        page.is_closed.return_value = False
        page.content.return_value = '<html><button data-name="LoginButton">Войти</button></html>'
        with patch.object(public.time, 'monotonic', side_effect=[0, 11]):
            with self.assertRaisesRegex(public.CianAccessError, 'не подтверждён'):
                public._wait_for_login(Mock(pages=[page]), page, 10, False)

    def test_labeled_description_keeps_structured_values_and_false(self):
        row = {"description": "Кадастровый номер: 70:21:000001:12\n"
               "Ограждение: Нет\nРельеф: Ровный\n"
               "Нагрузка на пол: 2 т/м²\nМощность: 99 кВт",
               "power_kw": 15, "object_form": "building"}
        public.description_fields(row, "land")
        self.assertEqual(row["cadastral_number"], "70:21:000001:12")
        self.assertIs(row["land_fenced"], False)
        self.assertEqual(row["land_relief"], "Ровный")
        self.assertEqual(row["floor_load_t_m2"], 2)
        self.assertEqual(row["power_kw"], 15)
        self.assertEqual(row["object_form"], "building")

    def test_form_is_preserved_without_explicit_fact(self):
        row = {"object_form": "building"}
        public._apply_facts(row, {}, "commercial")
        self.assertEqual(row["object_form"], "building")

    def test_success_does_not_retry(self):
        ok = response(200)
        page = browser_page(ok)
        self.assertIs(public._navigate(page, public.BASE), ok)
        page.wait_for_timeout.assert_not_called()

    def test_temporary_server_failure_recovers(self):
        ok = response(200)
        page = browser_page(response(503), ok)
        self.assertIs(public._navigate(page, public.BASE), ok)
        page.wait_for_timeout.assert_called_once_with(2000)

    def test_timeout_and_connection_reset_recover(self):
        for error in (TimeoutError("timeout"), Error("net::ERR_CONNECTION_RESET")):
            with self.subTest(error=str(error)):
                page = browser_page(error, response(200))
                public._navigate(page, public.BASE)
                self.assertEqual(page.goto.call_count, 2)

    def test_retry_limit(self):
        page = browser_page(response(502), response(502), response(502))
        with self.assertRaisesRegex(SourceError, "HTTP 502.*3"):
            public._navigate(page, public.BASE)
        self.assertEqual(page.goto.call_count, 3)
        self.assertEqual([call.args[0] for call in page.wait_for_timeout.call_args_list], [2000, 4000])

    def test_rate_limit_respects_retry_after(self):
        page = browser_page(response(429, "25"), response(200))
        public._navigate(page, public.BASE)
        page.wait_for_timeout.assert_called_once_with(25000)

    def test_service_stops_on_first_429_even_on_initial_login_page(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(public, "PROJECT_ROOT", Path(folder)), \
                patch("rema_parser.cian_cookies.read_browser_cookies", return_value=[]), \
                patch("playwright.sync_api.sync_playwright") as pw, patch.object(public.time, "time", return_value=100):
            page = browser_page(response(429, "9000"))
            launch = pw.return_value.__enter__.return_value.chromium.launch_persistent_context
            launch.return_value.pages = [page]
            with self.assertRaisesRegex(public.CianAccessError, "HTTP 429"):
                with public.open_browser(login=True, service=True, collecting=True, headless=True):
                    self.fail("Ожидалась пауза до начала обхода")
            page.goto.assert_called_once()
            page.wait_for_timeout.assert_not_called()
            with patch.object(public.time, "time", return_value=7300):
                with self.assertRaisesRegex(NetworkPause, "1800 сек"):
                    with public.open_browser(login=True, service=True, collecting=True, headless=True):
                        self.fail("Браузер во время паузы запускаться не должен")
            launch.assert_called_once()
            with patch.object(public.time, "time", return_value=9100):
                check_retry_after(Path(folder))

    def test_corrupt_pause_file_stops_before_browser_start(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(public, "PROJECT_ROOT", Path(folder)), \
                patch("rema_parser.cian_cookies.read_browser_cookies") as cookies:
            logs = Path(folder) / "logs"
            logs.mkdir()
            for value in ("{", '{"until":true}', '{"until":' + "9" * 400 + "}"):
                (logs / "cian-pause.json").write_text(value, encoding="utf-8")
                with self.assertRaisesRegex(NetworkPause, "cian-pause.json"):
                    with public.open_browser(service=True, collecting=True):
                        self.fail("Ожидалась остановка до запуска браузера")
            cookies.assert_not_called()

    def test_service_handles_date_and_unusable_retry_after(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(public, "PROJECT_ROOT", Path(folder)), \
                patch.object(public.time, "time", return_value=1735689600):
            for value in (None, "x" * 100, "9" * 6000):
                page = browser_page(response(429, value))
                with self.assertRaisesRegex(public.CianAccessError, "HTTP 429"):
                    public._navigate(page, public.BASE, service=True)
                page.goto.assert_called_once()
                page.wait_for_timeout.assert_not_called()
            page = browser_page(response(503, "Wed, 01 Jan 2025 00:01:00 GMT"))
            with self.assertRaisesRegex(public.CianAccessError, "HTTP 503"):
                public._navigate(page, public.BASE, service=True)
            page.goto.assert_called_once()
            with self.assertRaisesRegex(NetworkPause, "60 сек"):
                check_retry_after(Path(folder))

    def test_service_stops_after_repeated_transient_failure(self):
        for error in (response(502), Error("net::ERR_CONNECTION_RESET"), TimeoutError("timeout")):
            page = browser_page(error, error, error)
            with self.assertRaises(NetworkPause):
                public._navigate(page, public.BASE, service=True)
            self.assertEqual(page.goto.call_count, 3)

    def test_long_or_date_retry_after_stops_collection(self):
        for value in ("120", "Sun, 29 Nov 2026 12:00:00 GMT"):
            page = browser_page(response(429, value))
            with self.assertRaises(public.CianAccessError):
                public._navigate(page, public.BASE)
            self.assertEqual(page.goto.call_count, 1)
            page.wait_for_timeout.assert_not_called()

    def test_persistent_rate_limit_stops_other_sections(self):
        page = browser_page(response(429), response(429), response(429))
        with self.assertRaises(public.CianAccessError):
            public._navigate(page, public.BASE)
        self.assertEqual(page.goto.call_count, 3)

    def test_permanent_http_errors_are_not_retried(self):
        for status in (403, 404, 410):
            page = browser_page(response(status))
            with self.assertRaises(SourceError):
                public._navigate(page, public.BASE)
            self.assertEqual(page.goto.call_count, 1)

    def test_non_transient_browser_error_is_not_retried(self):
        page = browser_page(Error("net::ERR_CERT_AUTHORITY_INVALID"))
        with self.assertRaises(Error):
            public._navigate(page, public.BASE)
        page.wait_for_timeout.assert_not_called()

    def test_closed_browser_is_not_retried(self):
        page = browser_page(TimeoutError("timeout"))
        page.is_closed.return_value = True
        with self.assertRaises(TimeoutError):
            public._navigate(page, public.BASE)
        page.wait_for_timeout.assert_not_called()

    def test_challenge_markup_is_not_an_empty_catalog(self):
        for html in ('<title>Captcha</title>', '<div class="captcha-root"></div>',
                     '<iframe src="https://cian.ru/captcha/"></iframe>'):
            with self.assertRaisesRegex(SourceError, "CAPTCHA"):
                public.catalog(html, public.BASE, "sale", "commercial")

    def test_captcha_word_in_description_is_not_a_challenge(self):
        public._check_page('<title>Офис</title><p>В офисе работают разработчики CAPTCHA.</p>')


if __name__ == "__main__":
    unittest.main()

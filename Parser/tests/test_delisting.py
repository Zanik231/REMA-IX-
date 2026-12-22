"""Проверки снятия и приоритета новых ID без Chromium, сайтов и рабочей БД."""
from contextlib import nullcontext, redirect_stdout
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rema_parser import avito, cian, cian_public as public
from rema_parser.delisting import ListingReview
from rema_parser.records import SourceError, STATUS_REMOVED
from tests.test_cian import card, fact
from tests.test_cian_loading import PARTIAL_CARD, RENT_CARD, SIGNED_IN, service_browser


class DelistingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch("time.sleep"))
        self.enterContext(patch.object(avito, "PROJECT_ROOT", self.root))
        self.enterContext(patch.object(public, "PROJECT_ROOT", self.root))
        self.enterContext(patch.object(avito, "_browser_resume_at", 0))
        self.enterContext(patch.dict(os.environ, REMA_AVITO_SALE_URL="https://www.avito.ru/tomsk/"
                                     "kommercheskaya_nedvizhimost/prodam", REMA_AVITO_SALE_HTML_DIR="",
                                     REMA_CIAN_SALE_URL="", REMA_CIAN_LAND_SALE_URL=""))
        self.args = SimpleNamespace(full=True, service=True, avito_browser=True, property_type="commercial",
                                    operation="sale", limit=None, pages=None, removal_limit=5, coverage=Mock())
        self.db = Mock()
        self.urls = {"cian": "https://tomsk.cian.ru/sale/commercial/{}/",
                     "avito": "https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_{}"}
        self.gone = {"cian": "<h1>Объявление снято с публикации</h1>",
                     "avito": "<h1>Объявление не посмотреть</h1><p>Объявление истекло.</p>"}

    def collect(self, source, *, active="13", listed="12", missing=None, progress=None):
        self.requests = []
        self.args.coverage.reset_mock()
        url = self.urls[source].format
        self.db.active_listing_urls.return_value = {i: url(i) for i in active}
        def load(href, selector):
            if source == "avito" and selector == avito.CATALOG_READY:
                body = "".join(f'<div data-marker="item"><a data-marker="item-title" href="{url(i)}"></a></div>'
                               for i in listed)
                return body or '<div data-marker="catalog-serp/empty"></div>', href
            if source == "cian" and selector == public.CATALOG_READY:
                body = "".join(f'<article data-name="CardComponent"><a href="{url(i)}"></a></article>'
                               for i in listed)
                return body or '<div data-name="EmptyOffers"></div>', href
            identifier = next(i for i in active + listed if href == url(i))
            self.requests.append(identifier)
            if identifier not in listed:
                if missing:
                    return missing(href)
                return self.gone[source], href
            if source == "avito":
                return '<h1 itemprop="name">Офис, 50 м²</h1>', href
            return card(url=href, facts=fact("Общая площадь", "50 м²")), href
        browser = (avito, "_open_browser") if source == "avito" else (public, "open_browser")
        with patch.object(*browser, return_value=nullcontext((load, Mock()))):
            module = avito if source == "avito" else cian
            return list(module.collect(self.args, self.db, progress=progress))

    def test_new_ids_first_and_explicit_confirmation_only_after_full_catalog(self):
        for source in self.urls:
            with self.subTest(source=source):
                rows = self.collect(source, listed="1425", active="143")
                self.assertEqual(self.requests, list("25143"))
                self.assertEqual(rows[-1]["check_status"], STATUS_REMOVED)
                self.assertEqual(rows[-1]["external_id"], "3")
                self.assertNotIn("_screenshot_page", rows[-1])
                self.args.coverage.observe_section.assert_called_once_with("Коммерческая", "sale", set("1425"))

    def test_progress_ids_count_toward_coverage_and_are_never_missing(self):
        progress = SimpleNamespace(should_skip=lambda identifier: identifier == "1", skipped={"1"})
        for source in self.urls:
            self.collect(source, progress=progress)
            self.assertEqual(self.requests, ["2", "3"])
            self.args.coverage.observe_section.assert_called_once_with("Коммерческая", "sale", set("12"))

    def test_cian_land_searches_share_one_coverage_and_removal_set(self):
        self.args.property_type = "land"
        def load(url, selector):
            if selector == public.CATALOG_READY:
                identifier = "1" if "cat.php" in url else "2"
                return f'<article data-name="CardComponent"><a href="/sale/suburban/{identifier}/"></a></article>', url
            return card(url=url, title="Участок", facts=fact("Площадь участка", "50 м²")), url
        self.db.active_listing_urls.return_value = {"2": "https://tomsk.cian.ru/sale/suburban/2/"}
        with patch.object(public, "open_browser", return_value=nullcontext((load, Mock()))):
            self.assertEqual(len(list(cian.collect(self.args, self.db))), 2)
        self.args.coverage.observe_section.assert_called_once_with("Земля", "sale", {"1", "2"})

    def test_suspect_coverage_or_limited_run_never_rechecks_direct_urls(self):
        for source in self.urls:
            for mode in (dict(limit=1), dict(pages=1), dict(no_removal_check=True),
                         dict(removal_limit=0), dict(no_db=True), dict(full=False), {}):
                with patch.dict(vars(self.args), mode):
                    self.args.coverage.observe_section.return_value = bool(mode)
                    self.collect(source)
                    self.assertNotIn("3", self.requests)

    def test_no_deactivation_from_redirect_wrong_canonical_or_missing_page(self):
        for source, url in self.urls.items():
            def unavailable(_):
                raise SourceError("HTTP 404")
            for missing in (unavailable, lambda _: (self.gone[source], url.format("9")),
                            lambda h: (f'<link rel="canonical" href="{url.format("9")}">' + self.gone[source], h),
                            lambda h: ("<h1>Страница временно недоступна</h1>", h)):
                self.assertEqual(len(self.collect(source, missing=missing)), 2)

    def test_access_restriction_stops_review_immediately(self):
        for source, error in (("avito", avito.AvitoRateLimited), ("cian", public.CianAccessError)):
            with self.assertRaises(error):
                self.collect(source, active="345", missing=Mock(side_effect=error("429")))
            self.assertEqual(self.requests, list("123"))

    def test_untrusted_or_mismatched_database_url_never_requested(self):
        for source, module in (("avito", avito), ("cian", public)):
            load = Mock()
            for url in (None, "http://example.test/1", "https://example.test/1", self.urls[source].format("3")):
                with self.assertRaises(SourceError):
                    module._check_missing(load, "1", url, "commercial", "sale")
            load.assert_not_called()

    def test_hidden_avito_banner_never_confirms_expiration(self):
        for style in ("display: none", "visibility: hidden"):
            self.assertFalse(avito.expired_page(f'<div style="{style}">{self.gone["avito"]}</div>'))

    def test_only_exact_visible_cian_status_outside_recommendations_confirms_removal(self):
        url = self.urls["cian"].format("3")
        for html in ('<div data-name="SimilarOffers"><h1>Объявление удалено</h1></div>',
                     '<article data-name="Description"><h1>Объявление удалено</h1></article>',
                     '<h1 hidden>Объявление в архиве</h1>',
                     '<p>Объявление в архиве</p>', '<h1>Почему объявление удалено?</h1>',
                     card({"id": 3, "category": "officeSale", "status": "active"},
                          title="Объявление удалено", url=url)):
            self.assertFalse(public._check_missing(Mock(return_value=(html, url)), "3", url, "commercial", "sale"))
        with self.assertRaises(public.CianAccessError):
            public._check_missing(Mock(return_value=('<title>Captcha</title>' + self.gone["cian"], url)),
                                  "3", url, "commercial", "sale")

    def test_live_cian_status_respects_partial_login_and_keeps_last_card_archive(self):
        body = SIGNED_IN + self.gone["cian"]
        with service_browser(PARTIAL_CARD, body) as (load, page, archive):
            archive.parent.mkdir(parents=True)
            archive.write_text("active", encoding="utf-8")
            self.assertTrue(public._check_missing(load, "123", RENT_CARD, "commercial", "rent"))
            self.assertEqual(page.goto.call_count, 3)
            self.assertEqual(archive.read_text(encoding="utf-8"), "active")
        with service_browser(body) as (load, page, archive):
            original = page.goto.side_effect
            page.goto.side_effect = lambda url, **kw: original(url.replace("123", "999"), **kw)
            with self.assertRaisesRegex(SourceError, "другую страницу"):
                public._check_missing(load, "123", RENT_CARD, "commercial", "rent")
            self.assertFalse(archive.exists())

    def test_live_cian_dns_error_stops_before_next_card(self):
        from playwright.sync_api import Error
        with service_browser() as (load, page, archive):
            page.goto.side_effect = Error("net::ERR_NAME_NOT_RESOLVED")
            with self.assertRaisesRegex(public.NetworkPause, "ERR_NAME_NOT_RESOLVED"):
                load(RENT_CARD, public.DETAIL_READY)
            self.assertEqual(page.goto.call_count, 2)

    def test_limit_rotates_candidates_and_never_uses_an_id_that_changed_section(self):
        self.args.removal_limit = 1
        check = Mock(return_value=False)
        for _ in range(3):
            review = ListingReview(self.args, self.db)
            review.complete("commercial", "sale", dict.fromkeys("123"), set())
            review.complete("commercial", "rent", {}, {"2"})
            self.assertEqual(list(review.check_missing(self.root, "avito", "Авито", check)), [])
        self.assertEqual([call.args[0] for call in check.call_args_list], ["1", "3", "1"])

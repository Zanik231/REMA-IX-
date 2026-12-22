"""Проверка снятия объявлений, импорта и записи результатов без доступа к сайтам."""
from contextlib import ExitStack
from pathlib import Path
import json
import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rema_parser import avito, cli, description_ai, media, ru09, vat_backfill
from rema_parser.export import db_export_row
from rema_parser.records import STATUS_REMOVED, STATUS_UNAVAILABLE, SourceError
from scripts import refresh_avito_media
from tests.test_avito import URL, html


class CollectionSafetyTests(unittest.TestCase):
    def test_ru09_wrong_html_never_becomes_a_screenshot_or_vat_source(self):
        record = ru09.new_record("123", "rent")
        html = '<link rel="canonical" href="https://www.tomsk.ru09.ru/realty?subaction=detail&amp;id=456">'
        html += (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
        page = Mock(url=record["url"])
        page.goto.return_value = Mock(ok=True, status=200)
        page.content.return_value = html
        with TemporaryDirectory() as folder, patch.object(media, "_save_screenshot") as save:
            archive = media.MediaArchive(Path(folder), page, None, ())
            with self.assertRaisesRegex(media.MediaError, "ID"):
                archive.capture_screenshot(record)
            save.assert_not_called()
        row = dict(source="Ру09", external_obj_id="123", link_url=record["url"],
                   object_view="Коммерческая", operation_kind="rent")
        with patch.object(ru09, "http_get", return_value=ru09.Fetch("ok", 200, html, None)), ExitStack() as stack:
            with self.assertRaisesRegex(SourceError, "ID"):
                vat_backfill.live_record(row, stack, {})

    def test_ru09_only_missing_id_in_complete_section_confirms_http_removal(self):
        db = Mock()
        db.active_external_ids.return_value = {"1", "2"}
        args = SimpleNamespace(operation="sale", property_type="commercial", ids=None, threads=1,
                               pages=1, limit=None, no_removal_check=False, no_details=False)
        for code in (404, 410):
            response = ru09.Fetch("gone", code, None, f"HTTP {code}")
            with self.subTest(code=code), patch.object(ru09, "crawl_listing", return_value=({"1": {}}, True)), \
                    patch.object(ru09, "http_get", return_value=response), patch.object(ru09.time, "sleep"):
                present, missing = list(ru09.collect(args, db))
                self.assertEqual(present["check_status"], STATUS_UNAVAILABLE)
                self.assertIsNone(db_export_row(present)["market_supply.is_active"])
                self.assertIsNone(db_export_row(present)["market_supply.delisted_at"])
                self.assertEqual(missing["check_status"], STATUS_REMOVED)
                self.assertIs(db_export_row(missing)["market_supply.is_active"], False)

    def test_ru09_explicit_removal_and_unavailable_id(self):
        doc = (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
        removed = doc.replace("Опубликовано</td>", "Снято с публикации</td>")
        self.assertEqual(ru09._read_card(ru09.new_record("123"), removed)["check_status"], STATUS_REMOVED)
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"REMA_LOG_DIR": folder}), \
                patch("sys.argv", ["parser", "--ids", "123", "--no-db"]), patch.object(ru09.time, "sleep"), \
                patch.object(ru09, "http_get", return_value=ru09.Fetch("gone", 404, None, "HTTP 404")):
            self.assertEqual(cli.main(), 3)
            audit, = Path(folder).glob("*.vat.jsonl")
            self.assertEqual(json.loads(audit.read_text(encoding="utf-8"))["check_status"], STATUS_UNAVAILABLE)

    def test_ru09_bad_archive_entries_do_not_hide_valid_cards(self):
        with TemporaryDirectory() as folder:
            Path(folder, "1.html").write_bytes(b"\xff")
            Path(folder, "2.html").write_text("<html></html>", encoding="utf-8")
            fixture = Path(__file__).parent / "fixtures/ru09_detail.html"
            Path(folder, "3.html").write_bytes(fixture.read_bytes())
            args = SimpleNamespace(ru09_html_dir=[folder], property_type="both", operation="both", limit=None)
            rows = ru09.collect(args, None)
            self.assertEqual(next(rows)["external_id"], "3")
            with self.assertRaisesRegex(SourceError, "1.html.*2.html"):
                next(rows)

    def test_avito_expiration_requires_a_notice_on_the_same_card(self):
        for body in ("<p>Если объявление истекло, обновите его.</p>",
                     "<aside>Объявление истекло.</aside>",
                     "<p>Если <strong>объявление истекло</strong>, обновите его.</p>",
                     '<div itemprop="description"><span>Объявление истекло.</span></div>',
                     '<div data-marker="recommendations"><p>Объявление истекло.</p></div>',
                     "<div hidden>Объявление истекло.</div>", "<!--Объявление истекло.-->"):
            with self.subTest(body=body):
                self.assertFalse(avito.expired_page(body))
        self.assertTrue(avito.expired_page("<p>Объявление <strong>истекло</strong>.</p>"))
        for tag in ('<link rel="canonical" href="{}">', '<meta property="og:url" content="{}">'):
            for body in ("<p>Объявление истекло.</p>", html()):
                with self.subTest(tag=tag), self.assertRaisesRegex(SourceError, "другой ID"):
                    avito._detail(tag.format(URL.replace("_123", "_456")) + body, "sale", URL)

    def test_avito_refresh_checks_redirect_and_http_status_before_marking_expired(self):
        job = dict(external_obj_id="123", link_url=URL, object_view="Коммерческая", operation_kind="sale")
        with TemporaryDirectory() as folder, patch.object(refresh_avito_media, "ROOT", Path(folder)), \
                patch.object(refresh_avito_media, "jobs", return_value=[job]), \
                patch.object(refresh_avito_media, "sync_playwright") as driver, \
                patch.object(avito, "mark_expired", return_value=1) as mark, \
                patch.object(avito, "browser_storage_state", return_value=None), \
                patch("sys.argv", ["refresh_avito_media", "--delay", "0"]):
            Path(folder, "logs").mkdir()
            browser = driver.return_value.__enter__.return_value.chromium.launch.return_value
            page = browser.new_context.return_value.new_page.return_value
            page.content.return_value = "<p>Объявление истекло.</p>"
            for code, target in ((404, URL.replace("_123", "_456")), (500, URL)):
                page.goto.return_value.status = code
                page.url = target
                self.assertEqual(refresh_avito_media.main(), 3)
                mark.assert_not_called()
            page.goto.return_value.status = 410
            self.assertEqual(refresh_avito_media.main(), 0)
            mark.assert_called_once()

    def test_avito_archived_photos_wait_for_database_acceptance(self):
        dedup = self.enterContext(patch.object(cli, "_deduplicate", return_value=0))
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"REMA_AVITO_SALE_HTML_DIR": folder,
                "REMA_AVITO_SALE_URL": "", "REMA_LOG_DIR": folder}), \
                patch("sys.argv", ["parser", "--source", "avito", "--operation", "sale",
                                   "--property-type", "commercial", "--media-dir", folder]), \
                patch.object(cli, "DbWriter") as writer, patch.object(avito, "capture_avito_photos") as premature, \
                patch.object(media, "capture_avito_photos") as capture:
            Path(folder, "test.html").write_text(html(), encoding="utf-8")
            db = writer.return_value
            db.stats = {"errors": 0}

            def save(row, *, track_price):
                self.assertTrue(track_price)
                row["_skip_media"] = True

            db.save.side_effect = save
            self.assertEqual(cli.main(), 0)
            dedup.assert_called_once()
            db.save.assert_called_once()
            premature.assert_not_called()
            capture.assert_not_called()
            db.save.side_effect = None
            db.save.return_value = None
            self.assertEqual(cli.main(), 0)
            capture.assert_called_once()

    def test_ai_cannot_invert_a_vat_condition(self):
        payload = {"message": {"content": '{"has_nds":{"s":1,"v":true}}'}}
        self.assertEqual(description_ai._read_facts(payload, ["Без НДС"], ["has_nds"]), {})

    def test_vat_backfill_does_not_replace_a_conflict_with_an_old_description(self):
        row = dict(id_supply=1, source="Циан", external_obj_id="123", link_url="https://tomsk.cian.ru/rent/commercial/123/")
        snapshot = {"has_nds": None, "vat_diagnostic": {"status": "conflict"}}
        with TemporaryDirectory() as folder, patch.object(vat_backfill, "PROJECT_ROOT", Path(folder)), \
                patch.object(vat_backfill.psycopg2, "connect"), patch.object(vat_backfill, "inventory", return_value=[]), \
                patch.object(vat_backfill, "select_missing", return_value=[row]), \
                patch.object(vat_backfill, "snapshot_record", return_value=snapshot), \
                patch.object(vat_backfill, "stored_record", return_value={"has_nds": True}) as stored, \
                patch.object(vat_backfill, "fill_missing") as fill, patch("sys.argv", ["vat_backfill", "--apply"]):
            self.assertEqual(vat_backfill.main(), 0)
            stored.assert_not_called()
            fill.assert_not_called()
            report, = Path(folder, "logs").glob("*.jsonl")
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["diagnostic"]["status"], "conflict")

    def test_vat_backfill_rejects_another_card(self):
        row = dict(source="Циан", external_obj_id="123", object_view="Коммерческая",
                   operation_kind="rent", link_url="https://tomsk.cian.ru/rent/commercial/123/")
        other = row["link_url"].replace("123", "456")
        loaders = {"Циан": lambda *_: ('<h1>Офис</h1><div data-testid="price-amount">500 ₽ без НДС</div>', other)}
        with ExitStack() as stack, self.assertRaisesRegex(SourceError, "другая карточка"):
            vat_backfill.live_record(row, stack, loaders)
        row.update(source="Ру09", link_url=ru09.RU09_DETAIL_URL.format(id="456"))
        with ExitStack() as stack, patch.object(ru09, "http_get") as load, self.assertRaises(SourceError):
            vat_backfill.live_record(row, stack, {})
        load.assert_not_called()

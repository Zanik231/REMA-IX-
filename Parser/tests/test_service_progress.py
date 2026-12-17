"""Прерывание и повторный запуск службы без сайтов, БД и рабочего архива."""
from contextlib import nullcontext, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from rema_parser import avito, cian_public, cli, media
from rema_parser.cian_network import NetworkPause
from rema_parser.collection_progress import MAX_AGE, service_progress
from tests.test_cian import card, fact


class ServiceProgressTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.args = cli.parse_args(["--service", "--property-type", "commercial", "--operation", "sale"])
        self.args.log = str(self.root / "collect.log")
        self.args.cian_audit = str(self.root / "fields.json")
        self.config = dict(host="localhost", user="test", database="db", port=5432, password="private")
        self.enterContext(patch.dict(os.environ, {
            "REMA_AVITO_SALE_URL": "https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/prodam",
            "REMA_AVITO_SALE_HTML_DIR": "", "REMA_CIAN_SALE_URL": "",
        }))
        self.enterContext(patch.object(cli, "PROJECT_ROOT", self.root))
        self.enterContext(patch.object(avito, "PROJECT_ROOT", self.root))
        self.enterContext(patch.object(cian_public.time, "sleep"))
        self.enterContext(redirect_stdout(StringIO()))
        self.db = self.enterContext(patch.object(cli, "DbWriter")).return_value
        self.db.stats = {"errors": 0}
        self.capture = self.enterContext(patch.object(media, "capture_browser_media", return_value=False))
        self.path = self.root / "logs/cian-progress.json"
        self.requests = []

    def run_cian(self, pages, *, stop=None, price=5000000):
        self.requests.clear()

        def load(url, selector):
            if selector == cian_public.CATALOG_READY:
                page = int(parse_qs(urlsplit(url).query).get("p", ["1"])[0])
                body = "".join(f'<div data-name="CardComponent"><a href="/sale/commercial/{i}/"></a></div>'
                               for i in pages[page - 1])
                return body + ('<a rel="next"></a>' if page < len(pages) else ""), url
            identifier = int(urlsplit(url).path.split("/")[-2])
            self.requests.append(identifier)
            if identifier == stop:
                raise cian_public.CianAccessError("Проверка доступа")
            amount = f'<div data-testid="price-amount">{price} ₽</div>'
            return card(url=url, facts=fact("Общая площадь", "50 м²"), extra=amount), url

        with patch.object(cian_public, "open_browser", return_value=nullcontext((load, Mock()))):
            return cli._collect("cian", self.args, self.config, [])

    def test_resume_uses_fresh_catalog_and_keeps_pagination_on_fully_saved_page(self):
        self.assertEqual(self.run_cian([[1, 2, 3]], stop=3), 3)
        self.assertEqual(self.requests, [1, 2, 3])
        self.assertEqual(self.run_cian([[4, 2, 1, 3]], stop=3), 3)
        self.assertEqual(self.requests, [4, 3])
        self.assertEqual(self.run_cian([[2, 4], [1, 3, 5]]), 0)
        self.assertEqual(self.requests, [3, 5])
        audit = json.loads(Path(self.args.cian_audit).read_text(encoding="utf-8"))
        self.assertEqual((audit["previously_saved_count"], audit["record_count"]), (3, 2))
        self.assertFalse(self.path.exists())
        self.assertEqual(self.run_cian([[1, 2, 3]]), 0)
        self.assertEqual(self.requests, [1, 2, 3])

    def test_pause_during_photo_and_again_before_browser_retries_unfinished_card(self):
        self.capture.side_effect = [True, NetworkPause("Пауза")]
        self.assertEqual(self.run_cian([[1, 2, 3]]), 3)
        previous = self.path.read_bytes()
        with patch.object(cian_public, "open_browser", side_effect=NetworkPause("Пауза")):
            self.assertEqual(cli._collect("cian", self.args, self.config, []), 3)
        self.assertEqual(self.path.read_bytes(), previous)
        self.capture.side_effect = None
        self.assertEqual(self.run_cian([[1, 2, 3]]), 0)
        self.assertEqual(self.requests, [2, 3])

    def test_failed_or_rejected_cards_are_never_skipped(self):
        def save(row, *, track_price):
            if row["external_id"] == "1":
                row["_skip_media"] = True
            return (row["checked_at"], 1)

        self.db.save.side_effect = save
        self.capture.side_effect = [media.MediaError("Нет фото"), False]
        self.assertEqual(self.run_cian([[1, 2, 3, 4]], stop=4), 3)
        self.db.save.side_effect = self.capture.side_effect = None
        self.assertEqual(self.run_cian([[1, 2, 3, 4]]), 0)
        self.assertEqual(self.requests, [1, 2, 4])

    def test_failed_commit_preserves_last_confirmed_progress(self):
        self.assertEqual(self.run_cian([[1, 2]], stop=2), 3)
        previous = self.path.read_bytes()
        self.db.close.side_effect = RuntimeError("commit")
        with self.assertRaisesRegex(RuntimeError, "commit"):
            self.run_cian([[1, 2, 3]], stop=3)
        self.assertEqual(self.path.read_bytes(), previous)
        self.db.close.side_effect = None
        self.assertEqual(self.run_cian([[1, 2, 3]]), 0)
        self.assertEqual(self.requests, [2, 3])

    def test_avito_stops_on_429_then_resumes_independently_of_cian(self):
        self.assertEqual(self.run_cian([[1, 2]], stop=2), 3)
        previous = self.path.read_bytes()

        def load(url, selector):
            if selector == avito.CATALOG_READY:
                return "".join(f'<div data-marker="item"><a data-marker="item-title" '
                               f'href="/tomsk/kommercheskaya_nedvizhimost/ofis_{i}"></a></div>'
                               for i in (1, 2, 3)), url
            i = int(url.rsplit("_", 1)[1])
            self.requests.append(i)
            if i == 2 and block:
                raise avito.AvitoRateLimited("HTTP 429")
            return '<h1 itemprop="name">Офис, 50 м²</h1>', url

        for block, expected, code in ((True, [1, 2], 3), (False, [2, 3], 0)):
            self.requests.clear()
            with patch.object(avito, "_open_browser", return_value=nullcontext((load, Mock()))):
                self.assertEqual(cli._collect("avito", self.args, self.config, []), code)
            self.assertEqual(self.requests, expected)
        self.assertFalse((self.root / "logs/avito-progress.json").exists())
        self.assertEqual(self.path.read_bytes(), previous)

    def test_bounded_manual_and_export_runs_do_not_touch_progress(self):
        self.assertEqual(self.run_cian([[1, 2]], stop=2), 3)
        previous = self.path.read_bytes()
        for change in (dict(limit=1), dict(pages=1), dict(service=False), dict(export="test")):
            with self.subTest(change=change), patch.multiple(self.args, **change):
                self.assertEqual(self.run_cian([[1]]), 0)
                self.assertEqual(self.requests, [1])
                self.assertEqual(self.path.read_bytes(), previous)

    def test_invalid_or_expired_file_and_changed_settings_start_fresh(self):
        with patch.dict(os.environ, {"REMA_CIAN_SALE_URL": "https://tomsk.cian.ru/cat.php?private=1"}):
            self.assertEqual(self.run_cian([[1, 2]], stop=2), 3)
            state = json.loads(self.path.read_text(encoding="utf-8"))
            self.assertNotIn("private", self.path.read_text(encoding="utf-8"))
            other = service_progress(self.root, "cian", self.args, dict(self.config, database="other"))
            self.assertFalse(other.should_skip("1"))
            with patch("time.time", return_value=state["started"] + MAX_AGE["cian"]):
                self.assertFalse(service_progress(self.root, "cian", self.args, self.config).should_skip("1"))
        self.assertFalse(service_progress(self.root, "cian", self.args, self.config).should_skip("1"))
        self.path.write_bytes(b"{")
        self.assertEqual(self.run_cian([[1, 2]]), 0)
        self.assertEqual(self.requests, [1, 2])

    def test_ctrl_c_keeps_only_finished_cards_and_does_not_extend_deadline(self):
        self.capture.side_effect = [True, KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            self.run_cian([[1, 2]])
        first = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(first["ids"], ["1"])
        self.capture.side_effect = None
        with patch("time.time", return_value=first["started"] + 3600):
            self.assertEqual(self.run_cian([[1, 2, 3]], stop=3), 3)
        second = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(second["ids"], ["1", "2"])
        self.assertEqual(second["started"], first["started"])

    @unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Нужна отдельная тестовая PostgreSQL")
    def test_resumed_collection_commits_and_next_full_scan_tracks_price_change(self):
        import psycopg2
        from psycopg2 import sql
        from rema_parser.database import DbWriter

        schema = "rema_progress_" + uuid4().hex
        self.config = dict(dsn=os.environ["REMA_TEST_DSN"], options="-c search_path=" + schema)
        self.enterContext(patch.object(cli, "DbWriter", DbWriter))
        conn = psycopg2.connect(**self.config)
        self.addCleanup(conn.close)
        self.config.update(user=conn.info.user, database=conn.info.dbname,
                           host=conn.info.host, port=conn.info.port)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            try:
                ddl = Path(__file__).parents[1] / "sql/DB.sql"
                cur.execute(ddl.read_text(encoding="utf-8"))
                self.assertEqual(self.run_cian([[1, 2]], stop=2), 3)
                cur.execute("SELECT external_obj_id, date_last FROM market_supply")
                (identifier, checked), = cur.fetchall()
                self.assertEqual(identifier, "1")
                self.assertEqual(self.run_cian([[1, 2]]), 0)
                cur.execute("SELECT date_last FROM market_supply WHERE external_obj_id='1'")
                self.assertEqual(cur.fetchone()[0], checked)
                self.assertEqual(self.run_cian([[1, 2]], price=6000000), 0)
                cur.execute("SELECT external_obj_id, price_amount FROM market_supply JOIN price_history "
                            "USING (id_supply) ORDER BY external_obj_id, id_history")
                self.assertEqual(cur.fetchall(), [("1", 5000000), ("1", 6000000),
                                                  ("2", 5000000), ("2", 6000000)])
            finally:
                cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

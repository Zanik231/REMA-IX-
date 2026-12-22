"""Автоматические проверки повторных сборов без доступа к площадкам."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from rema_parser import avito, cli, media, ru09
from rema_parser.cian_network import CianNetwork, NetworkPause
from rema_parser.collection_progress import RecentRu09
from rema_parser.collection_quality import CollectionQuality
from rema_parser.records import STATUS_FOUND


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(cli, "PROJECT_ROOT", self.root))
        self.enterContext(patch.object(avito, "PROJECT_ROOT", self.root))
        self.enterContext(patch.dict(os.environ, {"REMA_LOG_DIR": str(self.root / "logs")}))
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.args = cli.parse_args(["--service", "--property-type", "commercial", "--operation", "rent",
                                    "--ru09-recheck-hours", "4"])
        self.config = dict(host="test", database="db", port=123, user="test")

    def test_planned_pause_and_new_failure_have_distinct_statuses(self):
        args = cli.parse_args(["--source", "avito", "--no-db"])
        with patch.object(avito, "_read_pause", return_value=(1e11, 1, True)):
            with self.assertRaises(avito.AvitoRateLimited) as pause:
                avito._check_browser_pause(service=True)
        with patch.object(avito, "collect", side_effect=pause.exception):
            self.assertEqual(cli._run_once(args), 0)
        self.assertIn("[avito/пауза]", self.out.getvalue())
        with patch.object(avito, "collect", side_effect=avito.AvitoRateLimited("HTTP 429")):
            self.assertEqual(cli._run_once(args), 3)

    def test_game_activity_is_a_planned_pause_but_network_check_failure_is_not(self):
        guard = CianNetwork(25565)
        with patch("rema_parser.cian_network._system_tool", return_value=b"TCP 0.0.0.0:25565 1.2.3.4:88 ESTABLISHED"):
            with self.assertRaises(NetworkPause) as active:
                guard.check()
            self.assertTrue(active.exception.planned)
        with patch("rema_parser.cian_network._system_tool", return_value=b""):
            with self.assertRaises(NetworkPause) as failed:
                guard.check()
            self.assertFalse(failed.exception.planned)

    def test_media_failure_wins_over_planned_pause(self):
        def partial():
            yield dict(ru09.new_record("10", "sale"), check_status=STATUS_FOUND, _screenshot_page=object())
            raise NetworkPause("Minecraft", planned=True)
        with patch.object(media, "capture_browser_media", side_effect=media.MediaError("снимок")):
            args = cli.parse_args(["--no-db"])
            self.assertEqual(cli._collect("cian", args, self.config, [], candidates=partial()), 6)

    def test_failed_gallery_does_not_block_queue_or_retry_the_same_card_immediately(self):
        db = self.enterContext(patch.object(cli, "DbWriter")).return_value
        db.stats = {"errors": 0}
        row = dict(ru09.new_record("10", "sale"), check_status=STATUS_FOUND, _screenshot_page=object())
        with patch.object(media, "capture_browser_media", side_effect=media.MediaError("Фото")), \
                patch.object(cli, "retry_photos", return_value=0) as recover:
            self.assertEqual(cli._collect("avito", self.args, self.config, [], candidates=[row]), 6)
            self.assertEqual(recover.call_args.kwargs["exclude"], {"10"})

    def test_recent_ids_expire_and_are_bound_to_db(self):
        with patch("rema_parser.collection_progress.time.time", return_value=1000):
            state = RecentRu09(self.root, self.args, self.config)
            state.saved.add("111")
            state.finish()
        for now, expected in ((999, set()), (1500, {"111"}), (15400, set())):
            with patch("rema_parser.collection_progress.time.time", return_value=now):
                self.assertEqual(RecentRu09(self.root, self.args, self.config).previous, expected)
                self.assertFalse(RecentRu09(self.root, self.args, dict(self.config, database="other")).previous)

    def test_interruption_does_not_defer_a_card_twice(self):
        state = RecentRu09(self.root, self.args, self.config)
        state.saved.add("111")
        state.finish()
        self.assertEqual(RecentRu09(self.root, self.args, self.config).take(), {"111"})
        self.assertFalse(RecentRu09(self.root, self.args, self.config).take())

    def test_repeated_service_scan_only_defers_committed_successes_once(self):
        db = self.enterContext(patch.object(cli, "DbWriter")).return_value
        db.active_external_ids.return_value = {"1", "2", "3", "4", "5"}
        db.stats = {"errors": 0}
        archive = self.enterContext(patch.object(media, "open_archive")).return_value.__enter__.return_value
        archive.capture.side_effect = lambda record, **kw: self._capture(record)
        def parsed(identifier, *args, **kwargs):
            return dict(ru09.new_record(identifier, "rent"), check_status=STATUS_FOUND, area_m2=42,
                        price=None if identifier=="2" else 45000, price_basis="total")
        def save(row, **kwargs):
            row["_skip_media"] = row["external_id"] == "3"
            return (row["checked_at"], 1)
        db.save.side_effect = save
        with patch.object(ru09, "process_one", side_effect=parsed) as read, \
                patch.object(ru09, "crawl_listing", return_value=(dict.fromkeys("12346", {}), True)):
            for expected in ("123456", "23456", "123456"):
                read.reset_mock()
                self.assertEqual(cli._collect("ru09", self.args, self.config, []), 6)
                self.assertEqual(sorted(call.args[0] for call in read.call_args_list), list(expected))
        self.assertIn("без повторного запроса: 1", self.out.getvalue())

    def _capture(self, row):
        if row["external_id"] == "4":
            raise media.MediaError("Фото")
        return False

    def test_quality_drops_flagged_without_poisoning_reference(self):
        log = self.root / "collect.log"
        def report(n, prices, complete=True, partial=False):
            check = CollectionQuality("ru09")
            for i in range(n):
                check.observe(dict(external_id=str(i), object_view="Земля", operation_kind="sale",
                                   check_status=STATUS_FOUND, area_m2=100, price=55000 if i<prices else None,
                                   description="Служебное описание"))
            check.finish(self.root, log, completed=complete, live=True, partial=partial)
            data = log.with_suffix(".ru09.quality.json").read_text(encoding="utf-8")
            self.assertNotIn("Служебное описание", data)
            return json.loads(data)
        self.assertFalse(report(25, 25)["warnings"])
        self.assertFalse(report(5, 0)["warnings"])
        self.assertFalse(report(25, 23, False)["warnings"])
        self.assertTrue(report(25, 23, partial=True)["partial"])
        for _ in range(2):
            result = report(25, 20)
            self.assertEqual(len(result["warnings"]), 1)
            row = result["sections"]["Земля/sale"]
            self.assertEqual(row["previous_percent"]["price"], 100)
            self.assertEqual(row["samples"]["price"], ["20", "21", "22", "23", "24"])

"""Проверки дневного отчёта без сети и рабочей БД."""
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from rema_parser import cli, market
from rema_parser.delisting import ListingReview
from rema_parser.records import TOMSK_TIMEZONE
from rema_parser.collection_quality import anomalies


class MarketTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, 0, 5, tzinfo=TOMSK_TIMEZONE)
        self.offer = dict(id=1, active=True, ext="111", op="rent", price=2400, basis="total", period="month",
                          rate=None, rate_period=None, area=200, status=None, repost=None,
                          date_first=self.now-timedelta(days=49), date_publication=None,
                          date_last=self.now-timedelta(days=7, hours=2))
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))

    def event(self, changes, minutes=0, kind="edit"):
        return dict(changed_at=self.now-timedelta(minutes=minutes), kind=kind, changes=changes)

    def test_multiple_changes_use_correct_price_area_and_time_window(self):
        row = market.prepare(self.offer, [
            self.event({"price": [25000, 2400], "area": [10, 200]}),
            self.event({"price": [26000, 25000]}, 3),
            self.event({"floor": [1, 2]}, 6, "conflict")], self.now)
        self.assertEqual(row["unit"], 12)
        self.assertEqual(row["drop"], [25000, 2400])
        self.assertEqual(row["flags"]["цена за м²"], [2500, 12])
        self.assertEqual(row["flags"]["площадь, м²"], [10, 200])
        self.assertNotIn("conflict", row["tags"])
        self.assertEqual(row["days"], 49)
        self.assertEqual(row["hours"], 170)
        self.assertEqual(len(row["history"]), 3)

    def test_period_changes_reposts_and_placeholders_are_not_price_drops(self):
        row = market.prepare(dict(self.offer, repost="42"), [
            self.event({"price":[28800,2400], "period":["year","month"]}),
            self.event({}, 2, "new")], self.now)
        self.assertEqual(row["tags"], ["edit","repost"])
        self.assertFalse(row["flags"])
        for changes in (dict(period=None), dict(price=1), dict(area=0), dict(basis=None)):
            self.assertIsNone(market.rate_per_m2(dict(self.offer, **changes)))
        self.assertEqual(market.rate_per_m2(dict(self.offer, basis="per_sqm", period="year")), 200)
        self.assertFalse(anomalies(dict(operation_kind="sale", price=150, area_m2=10000,
                                        source_price_per_m2=.01), None))
        self.assertEqual(anomalies(dict(operation_kind="sale", price=1), None), {"условная цена":[None,1]})

    def test_embedded_data_cannot_close_script_or_expose_history_descriptions(self):
        title = '</script><img src=x onerror=alert(1)>'
        row = market.prepare(dict(self.offer, title=title), [self.event({"description":["PRIVATE","text"]})], self.now)
        html = market.render([row], self.now, [])
        self.assertNotIn(title, html)
        self.assertIn(r'\u003c/script>', html)
        self.assertNotIn("PRIVATE", html)
        self.assertEqual(html.count("</script>"), 1)

    def test_report_only_does_not_collect_or_lock_sources(self):
        with patch.object(cli, "PROJECT_ROOT", self.temp), patch.object(cli, "_collect") as collect, \
                patch.object(cli, "reserve_sources") as lock, patch.object(market, "snapshot", return_value=[]) as read, \
                patch.dict(cli.os.environ, REMA_LOG_DIR="logs"):
            self.assertEqual(cli._run_once(cli.parse_args(["--market-report"])), 0)
            read.assert_called_once()
            self.assertTrue((self.temp/"logs/market/index.html").exists())
            collect.assert_not_called()
            lock.assert_not_called()
        for switch in ("--service", "--full", "--no-db", "--retry-photos"):
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                cli.parse_args(["--market-report", switch])

    def test_automatic_market_summary_includes_manual_action_without_source_error_text(self):
        args = cli.parse_args(["--full", "--no-enrich-descriptions", "--no-geocode"])
        args.sources = ("cian",)
        args.log = str(self.temp/"cycle.log")
        with patch.object(cli, "PROJECT_ROOT", self.temp), patch.object(cli, "DbWriter") as writer, \
                patch.object(cli.cian, "collect", side_effect=cli.SourceError("Обновите cookies PRIVATE")), \
                patch.object(cli, "_deduplicate", return_value=0), patch.object(market, "snapshot", return_value=[]):
            writer.return_value.stats = {}
            self.assertEqual(cli._main(args), 3)
        text = (self.temp/"market/summary.txt").read_text(encoding="utf-8")
        self.assertIn("Доступ к сайтам", text)
        self.assertNotIn("PRIVATE", text)

    def test_removal_budget_is_bounded_and_explicit_limit_wins(self):
        with patch("rema_parser.delisting.time.sleep"):
            for count, fixed, expected in [(262,None,27),(600,None,30),(25,None,5),(2,None,2),(90,2,2),(20,0,0)]:
                args = cli.parse_args(["--full"])
                args.removal_limit = fixed
                review = ListingReview(args, Mock())
                review.complete("commercial","sale",{str(i):str(i) for i in range(count)},set())
                check = Mock(return_value=False)
                self.assertEqual(list(review.check_missing(self.temp,"cian","Циан",check)), [])
                self.assertEqual(check.call_count,expected)

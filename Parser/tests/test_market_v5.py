"""Аналитика отчёта, контроль показателей и очередь повторной проверки без сети и БД."""
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rema_parser import market_analysis, market_profiles, release_check
from rema_parser.delisting import ListingReview


NOW = datetime(2026, 12, 21, 12)


def offer(identifier, unit=100_000, **fields):
    row = dict(id=identifier, site="ru09", op="sale", town="Томск", district="Кировский",
               category="Помещения", type="Офис", active=True, hours=12, days=10,
               tags=[], area=100, price=unit*100, unit=unit, basis="total", stale=False)
    row.update(fields)
    return row


class BackupDirectoryTests(unittest.TestCase):
    def test_denied_service_root_and_explicit_directory(self):
        import os
        import tempfile
        from rema_parser.verified_backup import service_directory
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,REMA_BACKUP_DIR=""):
            root = Path(folder).resolve()
            (root/"config").mkdir()
            original = Path.mkdir
            def restricted(path,*args,**kwargs):
                if path == root/"backup"/"daily":
                    raise PermissionError()
                return original(path,*args,**kwargs)
            with patch.object(Path,"mkdir",restricted):
                backup = service_directory(root)
                self.assertEqual(backup,root/"config"/"daily-backups")
                self.assertTrue(backup.is_dir())
            os.environ["REMA_BACKUP_DIR"]=str(root/"custom")
            self.assertEqual(service_directory(root),root/"custom")
            os.environ["REMA_BACKUP_DIR"]="../relative"
            with self.assertRaises(ValueError):
                service_directory(root)


class MarketAnalysisTests(unittest.TestCase):
    def test_week_old_not_in_deals_peers_or_daily_counts(self):
        peers = [offer(i) for i in range(1, 6)]
        current = offer(6, 75_000, hours=167.99)
        old = offer(7, 75_000, hours=168)
        inactive = offer(8, 75_000, active=False)
        duplicate = offer(9, grp=1)
        rows = [*peers, current, old, inactive, duplicate]
        market_analysis.evaluate(rows)
        self.assertIn("deal", current["tags"])
        self.assertEqual(current["peers"], 5)
        self.assertIn("stale", old["tags"])
        for row in (old, inactive):
            self.assertFalse(market_analysis.eligible(row))
            self.assertNotIn("deal", row["tags"])
        with patch.object(market_analysis, "write_json_atomic") as save:
            path = Mock()
            path.read_text.return_value = "{}"
            data = market_analysis.daily_series(rows, NOW, path)
            save.assert_called_once_with(path, data)
        self.assertEqual(data["2026-12-21"]["sale"], dict(count=6, unit=100_000, priced=6))

    def test_fivefold_outliers_do_not_change_median_or_become_deals(self):
        peers = [offer(i) for i in range(1, 6)]
        suspect = [offer(6, 20_000), offer(7, 500_000)]
        deal = offer(8, 80_000)
        rows = [*peers, *suspect, deal]
        market_analysis.evaluate(rows)
        for row in suspect:
            self.assertIn("suspect", row["tags"])
            self.assertIn("check", row["tags"])
            self.assertNotIn("deal", row["tags"])
            self.assertFalse(market_analysis.eligible(row))
            self.assertEqual(row["reference"], 100_000)
        self.assertIn("deal", deal["tags"])
        self.assertEqual(deal["peers"], 5)
        self.assertEqual(deal["gap"], 20)
        path = Mock()
        path.read_text.return_value = "{}"
        with patch.object(market_analysis, "write_json_atomic"):
            series = market_analysis.daily_series(rows, NOW, path)
        self.assertEqual(series["2026-12-21"]["sale"]["priced"], 6)

    def test_duplicate_outliers_are_both_checked_on_every_evaluation(self):
        copies = [offer(6,10_000,grp=6),offer(7,10_000,grp=6)]
        rows = [offer(i) for i in range(1,6)] + copies
        for _ in range(2):
            market_analysis.evaluate(rows)
            for copy in copies:
                self.assertIn("suspect",copy["tags"])
                self.assertEqual(copy["peers"],5)
                self.assertFalse(market_analysis.eligible(copy))

    def test_four_comparable_offers_not_enough_for_outlier_detection(self):
        rows = [offer(i) for i in range(1, 5)]
        target = offer(5, 1_000)
        rows.extend([target, offer(6, area=200), offer(7, op="rent"), offer(8, type="Склад")])
        market_analysis.evaluate(rows)
        self.assertNotIn("price_issue", target)
        self.assertNotIn("deal", target["tags"])

    def test_rate_conflict_and_unverified_price_require_review(self):
        conflict = offer(1, rate=120_000)
        unknown = offer(2, price_state="unverified")
        approved = offer(3, rate=120_000, approved=True)
        market_analysis.evaluate([conflict, unknown, approved])
        self.assertEqual(conflict["price_check"]["expected"], 12_000_000)
        self.assertEqual(conflict["price"], 10_000_000)
        self.assertEqual(conflict["price_check"]["status"], "conflict")
        for row in (conflict, unknown):
            self.assertIn("suspect", row["tags"])
            self.assertFalse(market_analysis.eligible(row))
        self.assertTrue(market_analysis.eligible(approved))
        self.assertNotIn("suspect", approved["tags"])


class MarketProfileTests(unittest.TestCase):
    def test_combined_card_and_exposure_for_distinct_current_objects(self):
        rows = [offer(i, days=i*5) for i in range(1, 5)]
        old = offer(5, days=60, prices=[
            ["21.12", 200, "total", None], ["20.12", 210, "total", None],
            ["19.12", 220, "per_sqm", None], ["18.12", 150, "per_sqm", None]],
            history=[["21.12", "returned", {}], ["20.12", "price", {}]])
        other = offer(6, grp=5, site="Циан", days=70)
        archived = offer(7, days=180, active=False)
        outdated = offer(8, days=190, stale=True)
        market_profiles.profiles([*rows, old, other, archived, outdated])
        for item in (old, other):
            self.assertEqual(item["members"], [5, 6])
            self.assertIn("combined", item["tags"])
            self.assertIn("long", item["tags"])
        self.assertEqual(old["exposure"], {"drops": 1, "returns": 1, "typical": 15})
        for item in (archived, outdated):
            self.assertNotIn("long", item["tags"])

    def test_rent_period_must_match_for_price_drops(self):
        row = offer(1, op="rent", prices=[
            ["21.12", 200, "total", "month"], ["20.12", 2_400, "total", "year"],
            ["19.12", 2_500, "total", None], ["18.12", 3_000, "total", None]])
        market_profiles.profiles([row])
        self.assertEqual(row["exposure"], {"drops": 0, "returns": 0, "typical": None})

    def test_seller_role_respects_evidence_strength(self):
        for kind, hint, count, role, confidence in (
            ("Собственник", "agency", 50, "Собственник", 95),
            (None, "agency", 20, "Вероятно, агентство", 75),
            (None, "owner", 10, "Вероятно, собственник", 70),
            (None, None, 10, "Возможен посредник", 40),
            (None, None, 9, "Не определён", 0),
        ):
            with self.subTest(role=role):
                seller = market_profiles.seller_role(kind, hint, count)
                self.assertEqual((seller["role"], seller["confidence"]), (role, confidence))
                self.assertTrue(seller["basis"])


class ReleaseCheckTests(unittest.TestCase):
    def setUp(self):
        self.state = {}
        self.rows = [offer(i, lat=56.5, lon=84.9) for i in range(20)]

    def check(self, rows, version="first"):
        def save(path, data, **kwargs):
            self.assertEqual(path.name, "quality-monitor.json")
            self.state = data

        with patch.object(release_check, "build_id", return_value=version), \
                patch.object(Path, "read_text", return_value=json.dumps(self.state)), \
                patch.object(release_check, "write_json_atomic", side_effect=save):
            return release_check.check(rows, Path("report"), NOW)

    def test_drop_of_ten_points_persists_until_recovery(self):
        self.assertEqual(self.check(self.rows), [])
        first = self.state["metrics"]
        degraded = [dict(r, lat=None, stale=True) if i < 2 else r for i, r in enumerate(self.rows)]
        alerts = self.check(degraded, "second")
        self.assertTrue(self.state["changed"])
        self.assertEqual(self.state["before_update"], first)
        self.assertEqual(len(alerts), 1)
        self.assertIn("координаты", alerts[0])
        self.assertIn("актуальность", alerts[0])
        self.assertEqual(self.check(degraded, "second"), alerts)
        self.assertEqual(self.state["reference"], first)
        self.assertFalse(self.state["changed"])
        self.assertEqual(self.check(self.rows, "second"), [])

    def test_missing_group_detected_but_small_sample_ignored(self):
        small = [offer(i, site="Циан") for i in range(19)]
        self.check(self.rows + small)
        alerts = self.check([dict(row, active=False) for row in self.rows])
        self.assertEqual(len(alerts), 1)
        self.assertIn("ru09/sale/", alerts[0])
        self.assertIn("число карточек", alerts[0])


class PriorityReviewTests(unittest.TestCase):
    def test_validated_ids_only_after_catalog_with_separate_budgets(self):
        queue = {str(i): i < 9 for i in range(1, 12)}
        db = Mock()
        db.priority_ids.return_value = queue
        review = ListingReview(SimpleNamespace(full=True), db)
        active = {i: "listing/"+i for i in queue}
        del active["1"]
        review.seen.add("2")
        active["3"] = "listing/999"
        active["4"] = "invalid"

        def validate(url):
            _, identifier = url.split("/")
            return identifier, url

        self.assertEqual(list(review.ordered([], active, validate)), [])
        cards = [("12", "listing/12"), ("13", "listing/13")]
        result = list(review.ordered(cards, active, validate))
        expected = [(i, active[i], True) for i in ("5", "6", "7", "9", "10")]
        self.assertEqual(result, expected + [(i, url, False) for i, url in cards])
        self.assertEqual(review.seen, {"2", "5", "6", "7", "9", "10"})

    def test_priority_disabled_for_limited_or_offline_runs(self):
        for options in (dict(full=False), dict(no_db=True), dict(limit=5), dict(pages=2), dict(ids=["1"])):
            with self.subTest(options=options):
                db = Mock()
                review = ListingReview(SimpleNamespace(**{"full": True, **options}), db)
                db.priority_ids.assert_not_called()
                cards = [("1", "listing/1")]
                self.assertEqual(list(review.ordered(cards, {}, None)), [("1", "listing/1", False)])

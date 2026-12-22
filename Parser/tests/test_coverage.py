"""Количество объявлений в выдаче и изменения характеристик."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from rema_parser import cli, ru09
from rema_parser.collection_quality import CollectionQuality, anomalies


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.log = self.root / "collect.log"
        self.output = self.enterContext(redirect_stdout(StringIO()))
        self.args = cli.parse_args(["--service", "--property-type", "commercial", "--operation", "sale",
                                   "--threads", "1"])

    def quality(self, scope="same"):
        return CollectionQuality("ru09", root=self.root, scope=scope)

    def test_zero_and_drop_do_not_lower_reference_or_trigger_mass_removal(self):
        baseline = self.quality()
        self.assertTrue(baseline.observe_section("Коммерческая", "sale", range(100)))
        baseline.finish(self.root, self.log, completed=True, live=True)
        db = Mock()
        db.active_external_ids.return_value = {str(n) for n in range(100)}
        for size in (70, 0, 60):
            check = self.args.coverage = self.quality()
            cards = {str(n): {} for n in range(size)}
            with patch.object(ru09, "crawl_listing", return_value=(cards, True)), \
                    patch.object(ru09, "process_one", return_value={"check_status": ru09.STATUS_SKIPPED}) as read:
                self.assertEqual(len(list(ru09.collect(self.args, db))), size)
                self.assertEqual(read.call_count, size)
            check.finish(self.root, self.log, completed=True, live=True)
            data = json.loads(self.log.with_suffix(".ru09.quality.json").read_text(encoding="utf-8"))
            self.assertTrue(data["warnings"])
            self.assertEqual(data["coverage"]["Коммерческая/sale"]["previous"], 100)
        self.assertTrue(self.quality().observe_section("Коммерческая", "sale", range(71)))
        self.assertTrue(self.quality("other").observe_section("Коммерческая", "sale", []))

    def test_new_and_returning_ru09_ids_first_order_preserved_within_priority(self):
        db = Mock()
        db.active_external_ids.return_value = {"2", "7", "8"}
        self.args.coverage = self.quality()
        def parse(i, *a, **k):
            return dict(external_id=i, check_status=ru09.STATUS_SKIPPED)
        with patch.object(ru09, "crawl_listing", return_value=(dict.fromkeys("72813", {}), True)), \
                patch.object(ru09, "process_one", side_effect=parse):
            result = list(ru09.collect(self.args, db, recent={"8"}))
        self.assertEqual([r["external_id"] for r in result], list("1372"))
        self.assertEqual(self.args.coverage.coverage["Коммерческая/sale"]["count"], 5)

    def test_moved_ru09_ids_are_not_new(self):
        db = Mock()
        db.active_external_ids.return_value = {"2"}
        db.known_ids.return_value = {"2": True, "7": True, "3": False}
        self.args.full = True
        def parse(i, *a, **k):
            return dict(external_id=i, check_status=ru09.STATUS_SKIPPED)
        with patch.object(ru09, "crawl_listing", return_value=(dict.fromkeys("7213", {}), True)), \
                patch.object(ru09, "process_one", side_effect=parse):
            result = list(ru09.collect(self.args, db))
        self.assertEqual([r["external_id"] for r in result], list("1372"))

    def test_normalize_yearly_rates_and_distinguish_price_bases(self):
        rent = dict(operation_kind="rent", area_m2=50, price=50000, price_basis="total", rent_period="month")
        self.assertFalse(anomalies(dict(rent, price=600000, rent_period="year"), rent))
        self.assertFalse(anomalies(dict(rent, price=1000, price_basis="per_sqm"), rent))
        self.assertFalse(anomalies(dict(rent, price=5000000, operation_kind="sale"), rent))
        self.assertFalse(anomalies(dict(rent, price=500000, rent_period=None), rent))
        self.assertFalse(anomalies(dict(rent, source_price_per_m2=12000, source_price_per_m2_rent_period="year"), rent))
        self.assertIn("ставка на сайте и по расчёту", anomalies(
            dict(rent, source_price_per_m2=1500, source_price_per_m2_rent_period="month"), rent))
        self.assertIn("площадь, м²", anomalies(dict(rent, area_m2=65), rent))
        self.assertIn("цена", anomalies(dict(rent, price=25000), rent))

    def test_report_contains_only_values_and_ids(self):
        quality = self.quality()
        previous = dict(operation_kind="sale", price=1000000, area_m2=50)
        record = dict(previous, external_id="123", price=100000, description="закрытые сведения",
                      object_view="Коммерческая", check_status=ru09.STATUS_FOUND)
        quality.observe(record, previous)
        quality.finish(self.root, self.log, completed=True, live=True)
        report = self.log.with_suffix(".ru09.quality.json").read_text(encoding="utf-8")
        self.assertNotIn(record["description"], report)
        item = json.loads(report)["anomalies"][0]
        self.assertEqual(item["changes"]["цена за м²"], [20000, 2000])
        self.assertIn("123", self.output.getvalue())

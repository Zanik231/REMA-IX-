"""Связь назначения с аналогами и автоматические проверки на обезличенных примерах."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rema_parser import market_analysis, page_replay
from rema_parser.collection_quality import CollectionQuality
from rema_parser.records import STATUS_FOUND, VIEW_LAND
from tests.test_market_v5 import offer
from tests.test_price_terms import RU09_CARD, RU09_PRICE


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.folder=self.root/"logs"/"market"

    def test_only_same_purpose_used_for_prices(self):
        def plot(i,tag,price=1000):
            return offer(i,price,category=VIEW_LAND,type="Не указано",title=f"Участок 1 сот. ({tag})")
        plots = [plot(i,"ИЖС") for i in range(1,6)]
        lower, industrial, unclassified = plot(6,"ИЖС",50),plot(7,"промназначения",50),plot(8,"другое",50)
        market_analysis.evaluate(plots+[lower,industrial,unclassified])
        self.assertIn("suspect",lower["tags"])
        self.assertEqual(lower["peers"],5)
        for row in (industrial,unclassified):
            self.assertNotIn("price_issue",row)
            self.assertNotIn("reference",row)

    def test_marker_and_field_are_identified_without_overwriting_baseline(self):
        self.folder.mkdir(parents=True)
        baseline = self.root/"logs"/"avito-quality-baseline.json"
        previous = {"Земля/sale":{"html:item-view/item-price":95,"price":90}}
        baseline.write_text(json.dumps(previous),encoding="utf-8")
        quality=CollectionQuality("avito",root=self.root,scope="test")
        for i in range(20):
            quality.observe(dict(check_status=STATUS_FOUND,object_view=VIEW_LAND,operation_kind="sale",
                                 area_m2=100,external_id=str(i),_layout={"item-view/item-price":False}))
        with redirect_stdout(io.StringIO()):
            quality.finish(self.root,self.root/"logs/run.log",completed=True,live=True)
        report=json.loads((self.folder/"avito-layout.json").read_text(encoding="utf-8"))
        self.assertEqual({i["field"] for i in report["fields"]},{"price","html:item-view/item-price"})
        self.assertEqual(len(report["fields"][0]["examples"]),5)
        self.assertEqual(json.loads(baseline.read_text()),previous)

    def test_auto_replay_after_change_and_generated_regression(self):
        samples=page_replay.Samples(self.folder,"ru09")
        r=dict(check_status=STATUS_FOUND,price=1200,area_m2=75.6,price_basis="per_sqm",rent_period="year")
        samples.observe(RU09_CARD,"commercial","rent",r)
        samples.observe(RU09_CARD,"commercial","rent",r)
        suite=page_replay.test_suite(self.folder)
        self.assertEqual(suite.countTestCases(),1)
        self.assertTrue(unittest.TextTestRunner(stream=io.StringIO()).run(suite).wasSuccessful())
        with patch.object(page_replay,"build_id",return_value="first"):
            self.assertEqual(page_replay.replay(self.folder)["regressions"],0)
            with patch.object(page_replay,"_parse",side_effect=AssertionError):
                self.assertEqual(page_replay.replay(self.folder)["regressions"],0)
        with patch.object(page_replay,"build_id",return_value="second"),patch.object(page_replay,"_parse",return_value={}):
            self.assertEqual(page_replay.replay(self.folder)["regressions"],1)
            suite=page_replay.test_suite(self.folder)
            self.assertFalse(unittest.TextTestRunner(stream=io.StringIO()).run(suite).wasSuccessful())

    def test_recovered_field_becomes_a_regression_check(self):
        samples=page_replay.Samples(self.folder,"ru09")
        sample=RU09_CARD.replace(RU09_PRICE,"75000 внезапная единица")
        row=dict(check_status=STATUS_FOUND,price=None,area_m2=75.6,_price_state="parse_error")
        samples.observe(sample,"commercial","rent",row)
        self.assertEqual(samples.failures[("commercial","rent","price")],1)
        with patch.object(page_replay,"_parse",return_value={"price":75000,"area_m2":75.6}):
            self.assertEqual(page_replay.replay(self.folder,force=True)["recovered"],1)
        self.assertEqual(page_replay.replay(self.folder,force=True)["regressions"],1)

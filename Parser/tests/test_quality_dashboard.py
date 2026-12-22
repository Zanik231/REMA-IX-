"""Пороговые проверки, зависимые оценки, фоновое индексирование и решения оператора."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from rema_parser import archive_audit, photo_matches, release_check, valuation
from tests.test_photo_matches import listing, scene
from tests.test_valuation import NOW, offer


class CoverageTests(unittest.TestCase):
    def test_multiple_independent_lots_are_not_comparable(self):
        from rema_parser import market_analysis
        rows=[offer(i,site="Ру09",price=5000000,flags={},history=[],basis="total",
                    lat=56.4,lon=84.7,prices=[],ext=str(i)) for i in range(12)]
        rows[0]["lots"]=[dict(price=1000000,area=20),dict(price=4000000,area=80)]
        market_analysis.evaluate(rows)
        valuation.enrich(rows,{},NOW)
        self.assertEqual(rows[0]["price"],5000000)
        self.assertIsNone(rows[0]["unit"])
        self.assertIn("check",rows[0]["tags"])
        self.assertNotIn("estimate",rows[0])
        self.assertNotIn(0,rows[1]["estimate"]["ids"])
        self.assertEqual(market_analysis.daily_snapshot(rows)["sale"]["priced"],11)

    def test_constant_low_value_is_not_hidden_by_reference(self):
        rows = [offer(i,site="Ру09",lat=None,lon=None,stale=False,category="Земля",
                      type="Земельный участок",purpose=None) for i in range(25)]
        folder = Path(self.enterContext(TemporaryDirectory()))
        for _ in range(2):
            issue, = release_check.check(rows,folder,NOW)
            self.assertIn("координаты",issue)
            self.assertIn("назначение земли",issue)
            self.assertNotIn("тип помещения",issue)
        self.assertEqual(release_check.coverage(rows[:19]),[])
        for r in rows[:15]:
            r.update(lat=56,lon=84,purpose="ИЖС")
        self.assertEqual(release_check.coverage(rows),[])

    def test_period_excludes_unknown_price_and_short_term(self):
        rows = [offer(i,site="Ру09",op="rent",price=50000,period=None) for i in range(20)]
        rows += [offer(51,site="Ру09",op="rent",price=None),
                 offer(52,site="Ру09",op="rent",price=800,price_state="short_term")]
        for row in rows[:14]:
            row.update(period="month")
        field, = [f for f in release_check.coverage(rows) if f["field"]=="period"]
        self.assertEqual((field["count"],field["valid"],field["percent"]),(20,14,70))


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory())).resolve()

    def compare(self,rows):
        expected = deepcopy(rows)
        valuation.enrich(expected,{},NOW)
        stats={}
        valuation.enrich(rows,{},NOW,directory=self.root,stats=stats)
        self.assertEqual(rows,expected)
        return stats

    def test_prices_change_add_remove_type_and_rent(self):
        rows = [offer(i,unit=50000+i*100) for i in range(9)]
        rows += [offer(i,type="Склад") for i in range(10,18)]
        rows += [offer(i,op="rent",period="month",unit=600) for i in range(18,26)]
        self.assertEqual(self.compare(rows)["computed"],len(rows))
        for r in rows:
            r["hours"]+=2
        with patch.object(valuation,"_prices",side_effect=AssertionError("лишний пересчёт")):
            valuation.enrich(rows,{},NOW,directory=self.root)
        rows[1]["unit"]=100000
        self.assertEqual(self.compare(rows)["computed"],9)
        rows[-1]["unit"]=930
        self.assertEqual(self.compare(rows)["computed"],17)
        rows.pop(0)
        self.assertEqual(self.compare(rows)["computed"],8)
        rows.append(offer(31,grp=33))
        self.assertEqual(self.compare(rows)["computed"],9)
        rows[-1]["type"]="Склад"
        self.assertEqual(self.compare(rows)["computed"],17)
        rows[-1]["hours"]=200
        self.assertEqual(self.compare(rows)["computed"],8)
        (self.root/"valuation-cache.json").write_bytes(b"corrupt")
        self.assertEqual(self.compare(rows)["reused"],0)

    def test_background_queue_cancel_reuse_and_invalidation(self):
        root=self.root/"media"
        rows=[listing(i,root,[scene(0),scene(1)],tags=["new"] if i==101 else []) for i in (101,102)]
        log=self.root/"media-audit.json"
        audit=archive_audit.inventory(root,log)
        cancel=Event()
        cancel.set()
        self.assertEqual(photo_matches.prefetch(root,audit,self.root,20,cancel),0)
        self.assertEqual(photo_matches.enrich(rows,audit,self.root,limit=1)["inspected"],1)
        queued=json.loads((self.root/"photo-queue.json").read_bytes())
        self.assertEqual(queued["paths"],["ru09/01/101/photo-02.webp"])
        archive_audit.prefetch(root,log,20,Event())
        with patch.object(photo_matches,"_signatures",side_effect=AssertionError("повторная обработка")):
            stats=photo_matches.enrich(rows,audit,self.root)
        self.assertEqual((stats["inspected"],stats["pending"],stats["pairs"]),(0,0,1))
        with patch.object(photo_matches,"_pairs",side_effect=AssertionError("лишний пересчёт")):
            photo_matches.enrich(rows[::-1],audit,self.root)
        rows[0]["town"]="Северск"
        self.assertEqual(photo_matches.enrich(rows,audit,self.root)["pairs"],0)
        rows[0]["town"]="Томск"
        listing(101,root,[scene(8),scene(9)])
        self.assertEqual(photo_matches.enrich(rows,archive_audit.inventory(root,log),self.root)["pairs"],0)

    def test_background_rejects_stale_file_and_paths(self):
        root=self.root/"media"
        listing(101,root,[scene(0)])
        audit=archive_audit.inventory(root,self.root/"audit.json")
        key=next(iter(audit["index"]))
        audit["index"][key][2]="0"*64
        audit["index"]["../escape"]=audit["index"][key]
        audit["index"]["ru09/22/101/photo-01.webp"]=audit["index"][key]
        with patch.object(photo_matches,"_signatures",side_effect=AssertionError("invalid input")):
            self.assertEqual(photo_matches.prefetch(root,audit,self.root,10,Event()),0)

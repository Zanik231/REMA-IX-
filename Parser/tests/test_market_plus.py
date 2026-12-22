"""Проверки на искусственных данных без доступа к сайтам или рабочей БД."""
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from PIL import Image
from rema_parser import archive_audit, market_analysis, market, recovery, ru09, cian_cookies
from rema_parser.collection_quality import CollectionQuality, price_state
from rema_parser.records import TOMSK_TIMEZONE, STATUS_FOUND, STATUS_FAILED
from tests.test_ru09_regressions import listing


def offer(i, **kwargs):
    return dict(dict(id=i, ext=str(i), site="Ру09", active=True, op="sale", town="Томск",
                     district="Кировский",category="Коммерческая", type="Склад", area=100, lat=56.46,
                     lon=84.97, tags=[], hours=2, unit=100000), **kwargs)


class MarketPlusTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))

    def test_only_transient_errors_are_retried_and_each_id_is_emitted_once(self):
        count=Counter()
        def run(i):
            count[i]+=1
            if count[i]==1 and i<=3:
                return dict(id=i, check_status=STATUS_FAILED,notes=["HTTP 403" if i==3 else "ReadTimeout"])
            return dict(id=i,check_status=STATUS_FOUND)
        with patch.object(ru09.time,"sleep") as pause:
            rows=list(ru09._adaptive_details({i:i for i in range(1,9)},run,5,True))
        self.assertEqual(len(rows),8)
        self.assertEqual(sorted(r["id"] for r in rows),list(range(1,9)))
        self.assertEqual([r["id"] for r in rows if r["check_status"]==STATUS_FAILED],[3])
        self.assertEqual([count[i] for i in range(1,5)],[2,2,1,1])
        pause.assert_called_once_with(3)

    def test_changed_teaser_forces_new_details(self):
        def signature(text):
            cards={"123":{}}
            ru09._catalog_signals(listing("123",1).replace("Описание",text),cards)
            return cards["123"]["signal"]
        self.assertNotEqual(signature("50 м² за 100 ₽"),signature("50 м² за 120 ₽"))
        self.assertNotEqual(signature("50 м² за 100 ₽"),signature("55 м² за 100 ₽"))
        signals=Mock(signals={},old_signals={"123":signature("50 м² за 100 ₽")})
        db=Mock()
        db.active_external_ids.return_value={"123"}
        from rema_parser.cli import parse_args
        args=parse_args(["--service","--property-type","commercial","--operation","sale"])
        args.ru09_cache=signals
        with patch.object(ru09,"crawl_listing",return_value=({"123":{"signal":signature("50 м² за 120 ₽")}},True)), \
             patch.object(ru09,"process_one",return_value={"check_status":STATUS_FAILED}) as read:
            self.assertEqual(len(list(ru09.collect(args,db,recent={"123"}))),1)
            read.assert_called_once()

    def test_empty_section_blocks_mass_removal_and_reports(self):
        q=CollectionQuality("ru09")
        q.observe_section("Земля","rent",set())
        q.empty_section("Земля","rent",8)
        self.assertTrue(q.coverage["Земля/rent"]["warning"])
        self.assertIn("Земля/rent",q.layout_alerts()[0])

    def test_html_structure_detected_even_when_backup_price_field_is_present(self):
        for state in (True,False,False):
            q=CollectionQuality("cian")
            for i in range(25):
                q.observe(dict(check_status=STATUS_FOUND, external_id=str(i),object_view="Земля",operation_kind="sale",
                               price=2000,area_m2=2,_layout={"PriceInfo":state}))
            q.finish(self.root,None,completed=True,live=True)
            self.assertEqual(bool(q.layout_alerts()), not state)

    def test_wait_for_new_session_respects_site_pause(self):
        with patch.object(recovery.time,"time",return_value=1000):
            recovery.write_json_atomic(self.root/"logs/cian-pause.json",{"until":5000})
            recovery.wait_for_login(self.root,None)
            self.assertFalse(recovery.login_ready(self.root,None))
            self.assertEqual(recovery.pending(self.root)["cian"],5000)
            (self.root/"config").mkdir()
            (self.root/"config/cian-browser-cookies.json").write_text("[]")
            self.assertTrue(recovery.login_ready(self.root,None))
        with patch.object(cian_cookies,"read_browser_cookies",return_value=[
                {"httpOnly":True,"expires":cian_cookies.time.time()+200,"value":"PRIVATE"}]):
            notice=cian_cookies.expiry_notice()
            self.assertTrue(notice)
            self.assertNotIn("PRIVATE",notice)

    def test_price_states_and_old_price_exclusion(self):
        for text, expected in [("Договорная","negotiable"),("по запросу","on_request"),
                               ("Начальная цена","auction_start"),("не указана","absent"),
                               ("250 foo","parse_error")]:
            self.assertEqual(price_state({},text),expected)
            self.assertIsNone(market.rate_per_m2(dict(price_state=expected,price=2000)))
        self.assertEqual(price_state({"price":1}),"unverified")
        self.assertEqual(price_state({"price":1000}),"listed")

    def test_only_comparable_distinct_peers_and_low_price_candidate(self):
        rows=[offer(1,unit=79000)]+[offer(i) for i in range(2,7)]
        rows.extend([offer(11,op="rent",unit=500),offer(14,area=600),offer(15,grp=2),
                     offer(17,flags={"bad":True}),offer(18,district="Другой")])
        market_analysis.evaluate(rows)
        self.assertEqual(rows[0]["peers"],5)
        self.assertEqual(rows[0]["gap"],21)
        self.assertIn("deal",rows[0]["tags"])
        self.assertNotIn("deal",rows[6]["tags"])
        self.assertNotIn("deal",rows[-2]["tags"])

    def test_address_reference_district_outlier_and_score(self):
        rows=[offer(i,lat=56.45+i*.001) for i in range(14)]
        rows += [offer(51,lat=55.4), offer(52,house="1",ref_lat=56.48,ref_lon=84.97,hours=200)]
        market_analysis.evaluate(rows)
        self.assertNotIn("geo_issue",rows[0])
        self.assertIn("района",rows[-2]["geo_issue"])
        self.assertEqual(rows[-1]["score"],60)
        self.assertIn("check",rows[-1]["tags"])

    def test_daily_medians_are_idempotent_and_operations_separate(self):
        now=datetime(2026,12,21,tzinfo=TOMSK_TIMEZONE)
        path=self.root/"trends.json"
        market_analysis.daily_series([offer(1)],now-timedelta(days=370),path)
        market_analysis.daily_series([offer(1)],now,path)
        rows=[offer(1,grp=9),offer(2,grp=9),offer(3,unit=200000),offer(4,op="rent",unit=800)]
        series=market_analysis.daily_series(rows,now,path)
        self.assertEqual(list(series),["2026-12-21"])
        self.assertEqual(series["2026-12-21"]["sale"]["unit"],150000)
        self.assertEqual(series["2026-12-21"]["rent"]["unit"],800)

    def test_archive_cache_corruption_and_two_distinct_images(self):
        import random
        rng=random.Random(42)
        root=self.root/"media"
        index=self.root/"index.json"
        source=[Image.frombytes("L",(18,16),rng.randbytes(288)) for _ in range(2)]
        for ext in ("123","124","125"):
            p=root/"ru09"/ext[-2:]/ext
            p.mkdir(parents=True)
            source[0].save(p/"photo-01.webp",lossless=True)
            if ext!="125":
                source[1].save(p/"photo-02.webp",lossless=True)
        (p/"screenshot.png").write_bytes(b"bad")
        subset=archive_audit.inventory(root,index,1)
        self.assertEqual(subset["pending"],5)
        result=archive_audit.inventory(root,index,0)
        self.assertEqual(len(result["duplicates"]),3)
        self.assertEqual(len(result["broken"]),1)
        self.assertEqual(archive_audit.inventory(root,index,0)["inspected"],0)
        rows=[offer(i) for i in range(123,126)]
        archive_audit.enrich(rows,result)
        self.assertEqual(rows[0]["similar"],[124])
        self.assertNotIn("similar",rows[2])
        self.assertEqual(rows[2]["damaged"],1)
        self.assertEqual((p/"screenshot.png").read_bytes(),b"bad")

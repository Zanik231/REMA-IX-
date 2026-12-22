"""Автономные проверки интерфейса, печати и адресных групп."""
from contextlib import closing
from datetime import datetime
import os
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image
from playwright.sync_api import sync_playwright

from rema_parser import market, market_buildings, offer_pdf
from rema_parser.records import TOMSK_TIMEZONE
from tests.test_market_plus import offer


def example():
    now = datetime(2026,12,22,18,48,tzinfo=TOMSK_TIMEZONE)
    base = dict(house="1/2",street="Новая",region="Томская",zone="Северный",address="Томск, Новая, 1/2",
                checked="22.12.2026",first="02.12.2026",days=20,score=95,history=[],flags={},reasons={},
                title="Тёплый склад",basis="total",floor=0,power=35,prices=[])
    rows = [offer(i, **base) for i in range(1,6)]
    for r in rows:
        r.update(op="rent",period="month",price=150000,unit=1500,insights=dict(signals=dict(heating=True,gates=True)))
    rows[0].update(op="sale",price=10000000,unit=100000,period=None,
                   income=dict(monthly=125000,annual=1500000,payback=6.7,yield_pct=15,ids=[2]),
                   estimate=dict(low=5000000,mid=6000000,high=7800000,premium=66.7,
                                 bargain=[2200000,4000000],ids=[3]),duration=dict(days=60,count=7),
                   pictures=["ru09/01/1/photo-01.webp"])
    rows[2].update(price=150001,unit=1500.01,power=10)
    rows[3].update(insights=dict(signals=dict(heating=True,gates=False)),floor=1)
    rows[4].update(insights=dict(signals=dict(heating=True)),lat=57.8)
    market_buildings.group(rows)
    buildings = {1:[dict(site="Циан",ext="6",op="rent",type="Офис",first="01.01.2026",
                       removed="10.01.2026",area=45,prices=[["02.01.2026",50000,"total","month"]])]}
    indices = {"Коммерческая":{"sale":{"week":dict(date="2026-12-15",unit=33400,count=9,change=12.3)}}}
    return market.render(rows,now,[],indices=indices,buildings=buildings,health=True)


class TestMarketExplorer(unittest.TestCase):
    def test_building_address_is_conservative(self):
        base = dict(region="Область",town="Томск",street="Новая",house="1/2")
        items = [offer(i, **{**base, **changes}) for i,changes in enumerate((
            {},dict(street="ул. Новая"),dict(house="12"),dict(town="Северск"),dict(region="Другая"),
            dict(category="Земля"),dict(house=None),dict(street=None),
            dict(original={"address":"А"},address="Б")),1)]
        market_buildings.group(items)
        self.assertEqual([x.get("building") for x in items],[1,1,3,4,5,None,None,None,None])

    def test_offline_filters_and_details(self):
        html = example()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(offline=True)
            page.set_default_timeout(4000)
            errors = []
            page.on("pageerror",lambda e: errors.append(str(e)))
            page.route("**/*",lambda route:route.fulfill(status=200,content_type="text/html; charset=utf-8",body=html)
                       if route.request.url=="https://report.invalid/" else route.abort())
            try:
                page.goto("https://report.invalid/")
                self.assertFalse(errors)
                self.assertIn("+12,3%",page.inner_text("#indices"))
                page.click("#advanced summary")
                page.fill("#yieldMin","15")
                page.fill("#floorMax","0")
                page.fill("#powerMin","35")
                page.fill("#areaMin","100")
                self.assertEqual(page.evaluate("rows.length"),1)
                page.fill("#yieldMin","16")
                self.assertEqual(page.evaluate("rows.length"),0)
                page.click("#reset")
                page.select_option("#group","building")
                page.click("#stats button")
                self.assertIn("10.01.2026",page.inner_text("#detail"))
                page.click("#closeDialog")
                page.click("#items button.offer")
                self.assertIn("60 дн.",page.inner_text("#detail"))
                self.assertIn("Ориентир для торга",page.inner_text("#detail"))
                page.locator("#detail summary").filter(has_text="Аналоги аренды").click()
                self.assertIn("Ру09 · 2",page.inner_text("#detail"))
                page.click("#detail .track")
                page.click("#closeDialog")
                page.fill("#search","склад с отоплением и воротами до 150 тысяч в месяц")
                self.assertEqual(page.input_value("#op"),"rent")
                self.assertEqual(page.evaluate("rows.map(r=>r.id)"),[2])
                page.click("#items .track")
                page.click("#compareOpen")
                self.assertEqual(page.locator("#detail .compare thead th").count(),3)
                page.click("#closeDialog")
                page.fill("#search","тёплый склад без ворот")
                self.assertEqual(page.evaluate("rows.map(r=>r.id)"),[4])
                page.fill("#search","")
                page.fill("#radiusMax","1")
                self.assertEqual(page.evaluate("rows.length"),0)
                page.evaluate("setCenter(56.46,84.97)")
                self.assertEqual(page.evaluate("rows.map(r=>r.id)"),[2,3,4])
                page.on("dialog",lambda d:d.accept("В радиусе"))
                page.click("#saveFilter")
                page.reload()
                page.select_option("#saved","0")
                self.assertEqual(page.evaluate("rows.map(r=>r.id)"),[2,3,4])
                page.set_viewport_size(dict(width=375,height=800))
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),375)
                self.assertFalse(errors)
            finally:
                browser.close()

    @unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Requires isolated PostgreSQL")
    def test_house_archive_preserves_multiple_prices_excludes_other_houses_and_does_not_duplicate(self):
        import psycopg2
        from psycopg2 import sql
        from rema_parser import property_insights
        schema = "rema_house_" + uuid.uuid4().hex
        cfg = {"dsn":os.environ["REMA_TEST_DSN"], "options":"-c search_path="+schema}
        now = datetime(2026,12,22,18,48,tzinfo=TOMSK_TIMEZONE)
        with closing(psycopg2.connect(**cfg)) as conn:
            try:
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                    cur.execute((Path(__file__).resolve().parents[1]/"sql/DB.sql").read_text(encoding="utf-8"))
                    cur.execute("""
                        INSERT INTO address(id_settlement,street,house_number)
                        VALUES (1,'Новая','1/2'),(1,'ул. Новая','1/2'),(1,'Новая','12');
                        INSERT INTO object_profile(id_type,id_address,total_area) VALUES (4,1,100),(4,2,45),(4,3,111);
                        ALTER TABLE spec_building DROP CONSTRAINT spec_building_profile_unique;
                        INSERT INTO spec_building(id_profile,power_kwt,total_floors) VALUES (1,35,3),(1,55,5);
                        INSERT INTO market_supply(id_profile,id_source,external_obj_id,operation_kind,
                            link_url,description_text,is_active,verification_status,floor_number,
                            date_first,date_last,delisted_at)
                        SELECT i,1,i::text,'sale','test','PRIVATE',i=1,
                            CASE WHEN i=1 THEN 'found' ELSE 'removed_confirmed' END,0,
                            '2026-10-10 12:00+07','2026-11-01 12:00+07',
                            CASE WHEN i=1 THEN NULL ELSE '2026-11-01 12:00+07'::timestamptz END
                            FROM generate_series(1,3) AS i;
                        INSERT INTO price_history(id_supply,price_amount,price_basis) VALUES
                            (2,3600000,'total'),(2,3400000,'total');
                    """)
                context = {}
                rows = market.snapshot(cfg,now,context=context)
                property_insights.enrich(rows,{},None)
                row, = rows
                self.assertEqual((row["power"],row["floor"],row["floors"]),(35,0,3))
                old, = context["buildings"][row["building"]]
                self.assertEqual(old["ext"],"2")
                self.assertEqual([p[1] for p in old["prices"]],[3400000,3600000])
                self.assertNotIn("PRIVATE",market.render(rows,now,[],buildings=context["buildings"]))
            finally:
                conn.rollback()
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))

    def test_offline_pdf_contains_image_and_uses_only_snapshot_data(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root/"logs/market/index.html"
            report.parent.mkdir(parents=True)
            report.write_text(example().replace("function preparePaper","function brokenTemplate"),encoding="utf-8")
            image = root/"media/ru09/01/1/photo-01.webp"
            image.parent.mkdir(parents=True)
            Image.new("RGB",(213,172),"teal").save(image)
            pdf = offer_pdf.export(report,"ru09","1")
            self.assertTrue(pdf.startswith(b"%PDF-"))
            self.assertIn(b"/Subtype /Image",pdf)
            image.unlink()
            self.assertNotIn(b"/Subtype /Image",offer_pdf.export(report,"ru09","1"))
            with self.assertRaises(ValueError):
                offer_pdf.export(report,"cian","1")

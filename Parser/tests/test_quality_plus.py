"""Воспроизводимые тесты подсказок и обучения без изменения реальных объявлений."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid

from rema_parser import market_review, quality_plus as qp
from rema_parser.records import TOMSK_TIMEZONE


def row(i=1, **values):
    return dict(dict(id=i, ext=str(i), site="Ру09", region="Томская", town="Томск", district="Октябрьский",
                     category="Коммерческая", street="Новая", house="4", address="Томск, Новая, 4",
                     active=True, tags=[], hours=9, type="Офис", verification="found", op="rent",
                     period=None, area=100, price=80000, basis="total", lat=None, lon=None), **values)


def parcel(i=1, **values):
    return row(i, **dict(dict(category="Земля", op="sale", type="Земельный участок"),**values))


class QualityPlusTests(unittest.TestCase):
    def test_exact_pin_requires_same_city_unique_zone_and_street_kind(self):
        target = row()
        donor = row(2, site="Авито", zone="Центр",lat=56.4,lon=84.7)
        stats = qp.enrich([target, donor])
        self.assertEqual(stats["geo"],1)
        self.assertEqual(target["suggestions"]["geo"]["ids"],[2])
        self.assertIsNone(target["lat"])
        for bad in (dict(street="Площадь"),dict(region="Другая"),dict(town="Северск"),dict(district="Иной"),
                    dict(geo_issue="сомнение"),dict(stale=True),dict(verification="fetch_failed"),
                    dict(original={"address":"Изменённый"})):
            with self.subTest(bad=bad):
                self.assertEqual(qp.enrich([row(),dict(donor,**bad)])["geo"],0)
        self.assertEqual(qp.enrich([row(),donor,dict(donor,id=3,zone="Другая")])["geo"],0)
        self.assertEqual(qp.enrich([row(),donor,dict(donor,id=3,lat=57)])["geo"],0)
        self.assertEqual(qp.enrich([row(street="ул. Новая"),dict(donor,street="пер. Новая")])["geo"],0)

    def test_interpolation_only_between_nearby_houses_same_parity(self):
        target = row()
        left = row(2,house="2",lat=56.459,lon=84.97)
        right = row(3,house="6",lat=56.461,lon=84.97)
        qp.enrich([target,left,right])
        pin = target["suggestions"]["geo"]
        self.assertEqual((pin["lat"],pin["lon"],pin["ids"]),(56.46,84.97,[2,3]))
        for changes in (dict(house="5"),dict(house="2/1"),dict(house="16"),dict(lat=56.5),dict(lat=56.459),
                        dict(district="Другой")):
            self.assertEqual(qp.enrich([row(),left,dict(right,**changes)])["geo"],0)
        self.assertEqual(qp.enrich([row(house="4б"),left,right])["geo"],0)
        self.assertEqual(qp.enrich([parcel(),left,right])["geo"],0)

    def test_history_and_matching_other_platform(self):
        old = row(prices=[["01.02.2026",80000,"total","year"]])
        other = row(2,site="Циан",period="year")
        for listings in ([deepcopy(old)],[row(),other],[old,other]):
            qp.enrich(listings)
            target = listings[0]
            self.assertEqual(target["rent_hint"]["period"],"year")
            self.assertEqual(target["rent_hint"]["source"],"enhanced")
            self.assertIsNone(target["period"])
            self.assertNotIn("unit",target)
        self.assertEqual(old["rent_hint"]["ids"],[2])
        for bad in (dict(site="Ру09"), dict(house="4/1"),dict(price=79999),dict(area=99),
                    dict(category="Земля"), dict(stale=True), dict(tags=["check"]),dict(floor=1)):
            self.assertEqual(qp.enrich([row(floor=2),dict(other,**bad)])["period"],0)
        for bad in (dict(prices=[["01.02",80000,"per_sqm","month"]]),
                    dict(prices=[["01.02",80001,"total","month"]]),
                    dict(history=[["01.02","edit",{"operation":["sale","rent"]}]]),
                    dict(price_issue="Не проверено"),dict(approved=True)):
            self.assertEqual(qp.enrich([dict(old,**bad)])["period"],0)

    def test_period_disagreement_no_hint_even_after_second_run(self):
        r = row(prices=[["01.02",80000,"total","month"]],tags=["period_hint"],
                rent_hint={"source":"peers","period":"year"})
        for _ in range(2):
            qp.enrich([r])
            self.assertNotIn("rent_hint",r)
            self.assertNotIn("period_hint",r["tags"])
        qp.enrich([r,row(2,site="Циан",period="year")])
        self.assertNotIn("rent_hint",r)

    def test_property_text_is_optional_and_conservative(self):
        r = row(type="Не указано",title="Отапливаемый склад")
        qp.enrich([r])
        self.assertEqual(r["suggestions"]["kind"]["value"],"Склад")
        self.assertEqual(r["type"],"Не указано")
        self.assertEqual(qp._description("Земля","Продаётся земельный участок под ИЖС"),{"ИЖС"})
        self.assertEqual(qp._description("Земля","Возможен перевод в ИЖС"),set())
        for title in ("Офис или магазин", "Не склад", "Квартира под офис", "Рядом магазин", "Возможен офис"):
            self.assertEqual(qp.enrich([row(type="Не указано",title=title)])["kind"],0)
        self.assertEqual(qp.enrich([dict(r,kind_evidence=["Офис"])])["kind"],0)
        self.assertEqual(qp.enrich([parcel(zone="СНТ Яблоко",kind_blocked=True)])["kind"],0)

    def test_land_uses_consistent_close_neighbors_or_zone_but_never_changes_purpose(self):
        target = parcel(lat=56.46,lon=84.97)
        donors = [parcel(i,lat=56.46+i*.001,lon=84.97,purpose="ИЖС") for i in [2,3,4]]
        qp.enrich([target,*donors])
        self.assertEqual(target["suggestions"]["kind"]["ids"],[2,3,4])
        self.assertNotIn("purpose",target)
        for bad in (dict(purpose="ЛПХ"),dict(town="Северск"),dict(lat=56.462),dict(lat=56.47),dict(stale=True)):
            self.assertEqual(qp.enrich([target,*donors[:2],dict(donors[-1],**bad)])["kind"],0)
        conflicting = parcel(5,grp=2,lat=56.461,lon=84.97,purpose="ЛПХ")
        self.assertEqual(qp.enrich([target,*donors,conflicting])["kind"],0)
        r = parcel(zone="СНТ Яблоко")
        qp.enrich([r])
        self.assertEqual(r["suggestions"]["kind"]["value"],"СНТ / ДНП")

    def test_passport_preserves_differences_false_and_zero(self):
        a,b = row(grp=5,entrance=False,floor=0),row(2,grp=5,site="Авито",floor=2,power=20)
        c = row(3,similar=[1],op="sale",grp=5)
        self.assertEqual(qp.enrich([a,b,c])["passports"],1)
        self.assertNotIn("passport",c)
        self.assertEqual(a["passport"]["ids"],[1,2])
        self.assertEqual([x["value"] for x in a["passport"]["fields"] if x["conflict"]],[0,2])
        self.assertEqual(next(x for x in a["passport"]["fields"] if x["key"]=="entrance")["value"],False)
        self.assertNotIn("power",a)

    def test_event_rollup_is_idempotent(self):
        rows = [row(tags=["removed","returned"]),row(2,tags=["removed"],active=False,verification="removed_confirmed"),
                row(3,verification="page_unavailable"),row(4,active=False,verification="possibly_removed",tags=["removed"]),
                row(5,active=False,verification=None,tags=["removed"])]
        for _ in range(2):
            summary = qp.enrich(rows)
            self.assertEqual(sum("removed" in r["tags"] for r in rows),1)
            self.assertEqual((summary["reactivated"],summary["transient"]),(1,3))
            self.assertIn("returned",rows[0]["tags"])

    def test_classifier_learns_only_explicit_examples_excludes_own_and_conflicting(self):
        title = "Холодильный логистический комплекс"
        r = row(title=title,type="Не указано")
        donors = [row(i,decision=i*2,title=title,review_kind="Склад") for i in range(2,5)]
        stats = qp.enrich([r,*donors])
        self.assertEqual(stats["training"],3)
        self.assertEqual(r["suggestions"]["kind"]["value"],"Склад")
        for bad in (dict(decision=0),dict(grp=1),dict(stale=True),dict(review_kind="Офис"),dict(title="Подвал")):
            qp.enrich([r,*donors[:2],dict(donors[2],**bad)])
            self.assertNotIn("suggestions",r)

    def test_previously_corrected_period_trains_only_matching_segment(self):
        r = row()
        donors = [row(i,decision=i,approved=True,original={"period":None},period="month") for i in range(2,7)]
        self.assertEqual(qp.enrich([r,*donors])["training"],5)
        self.assertEqual(r["suggestions"]["period"]["value"],"month")
        for bad in (dict(approved=False),dict(original={"period":"month"}),dict(district="Иной"),dict(period="year")):
            qp.enrich([r,*donors[:4],dict(donors[4],**bad)])
            self.assertNotIn("suggestions",r)

    def test_review_label_validated_in_its_own_segment(self):
        for obj, good, bad in [(row(),"Офис","СНТ / ДНП"), (parcel(),"ИЖС","Офис")]:
            self.assertEqual(market_review.validate(obj,{"review_kind":good}),{"review_kind":good})
            self.assertEqual(market_review.version(obj),market_review.version(dict(obj,review_kind=good)))
            for value in (bad,None,"",42,["Офис"]):
                with self.assertRaises(ValueError):
                    market_review.validate(obj,{"review_kind":value})

    @unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Requires isolated PostgreSQL")
    def test_confirmed_label_does_not_approve_price_and_can_be_undone(self):
        import psycopg2
        from psycopg2 import sql
        from psycopg2.extras import RealDictCursor
        from rema_parser import market
        schema = "rema_quality_" + uuid.uuid4().hex
        cfg = {"dsn":os.environ["REMA_TEST_DSN"], "options":"-c search_path="+schema}
        now = datetime.now(TOMSK_TIMEZONE)
        with closing(psycopg2.connect(**cfg)) as conn, TemporaryDirectory() as tmp:
            try:
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                    cur.execute((Path(__file__).resolve().parents[1]/"sql/DB.sql").read_text(encoding="utf-8"))
                    cur.execute("""
                        INSERT INTO address(id_settlement,street,house_number) VALUES(1,'Новая','1/2');
                        INSERT INTO object_profile(id_type,id_address,total_area) VALUES (4,1,100);
                        INSERT INTO market_supply(id_profile,id_source,external_obj_id,operation_kind,
                                link_url,description_text,is_active,verification_status,title)
                        VALUES (1,1,'10','sale','test','Продается склад. PRIVATE',true,'found','Холодильный логистический комплекс');
                        INSERT INTO price_history(id_supply,price_amount,price_basis) VALUES(1,1000000,'total');
                    """)
                with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                    unresolved = row(type="Не указано")
                    qp.attach(cur,[unresolved])
                    self.assertEqual(unresolved["kind_evidence"],["Склад"])
                    self.assertNotIn("PRIVATE",str(unresolved))
                root = Path(tmp)/"decision.json"
                def submit(values):
                    r, = market.snapshot(cfg,now)
                    item = {key:r[key] for key in ("id","site","ext","decision","revision")}
                    root.write_text(json.dumps({"format":"rema-reviews-v1","items":[dict(item,values=values)]}),encoding="utf-8")
                    return market_review.apply(cfg,filename=root)[0]
                first = submit({"review_kind":"Склад"})
                r, = market.snapshot(cfg,now)
                self.assertNotIn("PRIVATE",str(r))
                self.assertEqual(r["review_kind"],"Склад")
                self.assertEqual(r["type"],"Офис")
                self.assertFalse(r.get("approved"))
                self.assertEqual(qp.enrich([r])["training"],1)
                with self.assertRaises(ValueError):
                    submit({"review_kind":"ИЖС"})
                market_review.apply(cfg,undo=first)
                original, = market.snapshot(cfg,now)
                self.assertFalse(original.get("review_kind"))
                self.assertEqual(qp.enrich([original])["training"],0)
                submit({"area":101})
                reviewed, = market.snapshot(cfg,now)
                self.assertEqual(reviewed["area"],101)
                self.assertTrue(reviewed["approved"])
            finally:
                conn.rollback()
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))

"""Новые правила точности. Локальные примеры, без БД и подключений к площадкам."""
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rema_parser import accuracy, parcel_evidence as pe, quality_plus as qp, rent_evidence
from tests.test_quality_plus import row, parcel

NUMBER = "70:01:123456:789"
RING = [[84.97,56.4],[84.97,56.4002],[84.9704,56.4002],[84.9704,56.4],[84.97,56.4]]


def shape(**extra):
    return {"type":"Feature","properties":{"cadastral_number":NUMBER,"land_vri":"ИЖС"},
            "geometry":{"type":"Polygon","coordinates":[RING]},**extra}


def save(folder,*features):
    path = Path(folder)/"parcels.geojson"
    path.write_text(json.dumps({"type":"FeatureCollection","features":features}),encoding="utf-8")
    return path


class RentTests(unittest.TestCase):
    def infer(self,text="",**updates):
        r = dict(operation_kind="rent",price=60000,area_m2=60,price_basis="total",description=text)
        r.update(updates)
        return rent_evidence.infer(r)[0]

    def test_expanded_terms(self):
        for phrase in ("Размер арендной платы равна 60 000 ₽ за один месяц",
                       "Ежемесячная стоимость аренды — 60 тыс. руб.",
                       "Сдам помещение площадью 60 м² — 1000 ₽/м² каждый месяц",
                       "Аренда 60 м2: 60 000 руб./мес.",
                       "Офис №1 — 60 кв. м. — 60 тыс. руб. в месяц"):
            self.assertEqual(self.infer(phrase),"month",phrase)
        self.assertEqual(self.infer(_rent_conditions=["Частота оплаты: 1 раз в год"]),"year")

    def test_do_not_guess(self):
        for phrase in ("Срок аренды: один месяц", "От 60 м² — 60 000 ₽/месяц",
                       "50 м²: 60 000 ₽ в месяц", "60 м²: 60 000 ₽",
                       "Залог за помещение 60 м² — 60 000 ₽/мес.",
                       "Офис 60 м2 — 40 000 ₽/месяц", "Склад 60 м²: 1 200 ₽/м² в месяц",
                       "Аренда 60 м² — 60 000 ₽ в месяц. В выходные за час",
                       "Аренда 60 м² — 60 000 ₽ в месяц\nАренда 60 м² — 60 000 ₽ в год"):
            self.assertIsNone(self.infer(phrase),phrase)
        self.assertIsNone(self.infer("Офис 60 м2 — 60 000 ₽ в месяц",operation_kind="sale"))

    def test_building_period_is_only_a_hint(self):
        target = row(rate=800)
        peers = [row(i,area=area,period="month",unit=800,price=area*800,score=95,site="Циан")
                 for i,area in enumerate((80,90,110),2)]
        qp.enrich([target,*peers])
        self.assertEqual(target["rent_hint"]["method"],"building")
        self.assertEqual(target["suggestions"]["period"]["value"],"month")
        self.assertIsNone(target["period"])
        for bad in (dict(stale=True),dict(house="42"),dict(unit=80),dict(area=90),dict(score=50),
                    dict(grp=1),dict(geo_issue="err"),dict(tags=["check"])):
            qp.enrich([target,*peers[:2],dict(peers[2],**bad)])
            self.assertNotIn("rent_hint",target,bad)
        target.update(rate=9600,price=960000)
        qp.enrich([target,*peers])
        self.assertEqual(target["rent_hint"]["period"],"year")
        target.update(prices=[["01.02",960000,"total","month"]])
        qp.enrich([target,*peers])
        self.assertNotIn("rent_hint",target)

    def test_unknown_method_known(self):
        r = row(rent_hint={"source":"description_rate","period":"month"})
        qp.enrich([r])
        self.assertEqual(r["rent_hint"]["method"],"description")


class ParcelTests(unittest.TestCase):
    def test_coordinates_requires_own_caption(self):
        for value in ("56.54321, 84.87654","56,54321; 84,87654","56.54321 84.87654"):
            target = parcel()
            pe.collect(target,dict(description_text="Координаты участка: "+value),defaultdict(list))
            self.assertEqual(qp.enrich([target])["precision"]["parcel"],1)
            hint = target["suggestions"]["geo"]
            self.assertEqual((hint["lat"],hint["lon"]),(56.54321,84.87654))
            self.assertEqual(hint["method"],"coordinates")
            self.assertIsNone(target["lat"])
        for desc in ("Координаты въезда: 56.45678,84.45678", "Координаты: 84.45678,56.45678",
                     "Координаты: 56.1234,84.5678\nКоординаты: 56.2345,84.6789",
                     "Координаты: 56.1234,84.5678\n70:01:123456:789, 70:01:123456:790"):
            r = parcel()
            pe.collect(r,dict(description_text=desc),defaultdict(list))
            self.assertEqual(qp.enrich([r])["precision"]["parcel"],0,desc)

    def test_file_ambiguity_and_bad_shapes(self):
        with TemporaryDirectory() as root:
            self.assertIn(NUMBER,pe.reference({NUMBER},save(root,shape())))
            for item in (shape(geometry=None),shape(geometry={"type":"Polygon","coordinates":[RING[:-1]]}),
                         shape(geometry={"type":"Polygon","coordinates":[RING,RING]}),
                         shape(properties={"cadastral_number":NUMBER,"land_vri":"ЛПХ"}),
                         shape(geometry={"type":"Polygon","coordinates":[[[84,56],[84,56],[84,56],[84,56]]]})):
                self.assertEqual(pe.reference({NUMBER},save(root,shape(),item)),{})
            self.assertEqual(pe.reference({NUMBER},save(root,{})),{})

    def test_sample_file_and_secret_text(self):
        class Cursor:
            def execute(self,*args):
                pass
            def __iter__(self):
                return iter([dict(id_supply=1,cadastre=NUMBER,land_vri=None,
                                  description_text="PRIVATE\nКадастровый номер участка: "+NUMBER)])
        with TemporaryDirectory() as folder, patch.dict("os.environ",{"REMA_PARCEL_GEOJSON":str(save(folder,shape()))}):
            r=parcel(area=550)
            qp.attach(Cursor(),[r])
            qp.enrich([r])
            self.assertNotIn(NUMBER,str(r))
            self.assertNotIn("PRIVATE",str(r))
            self.assertEqual(r["suggestions"]["geo"]["method"],"parcel_map")
            self.assertEqual(r["suggestions"]["kind"]["value"],"ИЖС")
            self.assertIsNone(r["lat"])
            self.assertNotIn("purpose",r)
            bad = parcel(area=55)
            qp.attach(Cursor(),[bad])
            qp.enrich([bad])
            self.assertTrue(bad["parcel_warning"])
            self.assertNotIn("suggestions",bad)

    def test_use_consensus_or_conflict(self):
        r = parcel(cad_group=1)
        pe.collect(r,dict(description_text="ВРИ — для ведения садоводства."),defaultdict(list))
        other = parcel(2,site="Циан",purpose="СНТ / ДНП",cad_group=1)
        qp.enrich([r,other])
        self.assertEqual(r["suggestions"]["kind"]["ids"],[2])
        qp.enrich([r,dict(other,purpose="ЛПХ")])
        self.assertNotIn("suggestions",r)
        self.assertTrue(r["use_dispute"])
        for phrase in ("Возможен перевод в ИЖС","Соседи — ЛПХ","ВРИ — ИЖС или ЛПХ","Напротив СНТ"):
            self.assertEqual(pe.described_use(phrase),set())

    def test_land_pin_from_other_source_only_with_provenance(self):
        a,b = parcel(cad_group=1),parcel(2,site="Циан",cad_group=1,lat=56.48,lon=84.7,geo_provider="cadastre_csv")
        qp.enrich([a,b])
        self.assertEqual(a["suggestions"]["geo"]["method"],"cadastre")
        for bad in (dict(site="Ру09"), dict(house="35"), dict(stale=True), dict(geo_provider="local_exact"),
                    dict(cad_group=4),dict(area=200),dict(geo_issue="conflict")):
            qp.enrich([a,dict(b,**bad)])
            self.assertNotIn("suggestions",a,bad)

    def test_town_pin_not_used_as_building(self):
        donor = row(2,lat=56.48,lon=84.8,ref_lat=56.48,ref_lon=84.8)
        accuracy.observe(donor,dict(geocode_result=dict(response=dict(
            results=[dict(result_type="city",lat=56.48,lon=84.8)]))),defaultdict(list))
        a = row()
        qp.enrich([a,donor])
        self.assertEqual(donor["geo_precision"],"settlement")
        self.assertIn("geo_approx",donor["tags"])
        self.assertNotIn("suggestions",a)


class ConflictTests(unittest.TestCase):
    def test_lot_boundaries(self):
        text = "1) Офис 20,5 м² — 1000 ₽/м² в месяц; 2) склад 50 м2: 40 тыс. руб. в месяц"
        lots = accuracy.lots(text,"rent")
        self.assertEqual([x["area"] for x in lots],[20.5,50])
        self.assertEqual([x["basis"] for x in lots],["per_sqm","total"])
        self.assertEqual(accuracy.lots(text,"sale"),[])
        self.assertEqual(accuracy.lots("40 м² — 500 ₽; 40 м² — 400 ₽","rent"),[])
        self.assertEqual(accuracy.lots("40 м² и 50 м²; 40 тыс. руб.; 50 тыс. руб.","rent"),[])
        self.assertEqual(accuracy.lots("40 м² — 20 000 ₽; ремонт 50 м² — 30 000 ₽","rent"),[])
        sale = accuracy.lots("Продам 10 соток — 1 млн ₽. Участок 9 соток — 750 тыс. руб.","sale")
        self.assertEqual([x["area"] for x in sale],[1000,900])
        r = row(rent_hint={"period":"month","source":"peers"},lots=lots,tags=["period_hint"])
        qp.enrich([r])
        self.assertIn("multi_lot",r["tags"])
        self.assertNotIn("rent_hint",r)
        self.assertEqual(r["price"],80000)

    def test_comparable_price_and_fields(self):
        a = row(grp=1,period="month",floor=0,floors=4,entrance=True)
        b = row(2,grp=1,period="year",floor=2,floors=6,site="Авито",entrance=False,basis="per_sqm",price=9600)
        rows = [a,b]
        self.assertEqual(qp.enrich(rows)["precision"]["conflicts"],2)
        self.assertEqual({d["field"] for d in a["site_conflicts"]},{"floor","floors","entrance"})
        copy = deepcopy(rows)
        qp.enrich(rows)
        self.assertEqual(rows,copy)
        b["price"]=12000
        qp.enrich(rows)
        diff = next(d for d in a["site_conflicts"] if d["field"]=="total")
        self.assertEqual(diff,dict(field="total",id=2,own=80000,other=100000))
        for bad in (dict(stale=True),dict(op="sale"),dict(site="Ру09"),dict(grp=2),dict(hours=168)):
            qp.enrich([a,dict(b,**bad)])
            self.assertNotIn("site_conflicts",a,bad)
        qp.enrich([a,dict(b,area=120)])
        self.assertIn("area",{v["field"] for v in a["site_conflicts"]})
        self.assertNotIn("total",{v["field"] for v in a["site_conflicts"]})

    def test_building_cadastre_does_not_merge_units(self):
        a = row(cad_group=1,period="month",floor=0,price=30000)
        b = row(2,cad_group=1,period="month",floor=1,site="Авито",price=40000)
        qp.enrich([a,b])
        self.assertNotIn("site_conflicts",a)
        qp.enrich([a,dict(b,floor=0,type="Склад")])
        self.assertEqual({d["field"] for d in a["site_conflicts"]},{"type","total"})

    def test_geo_metadata_only_with_matching_point(self):
        a = row(lat=56.4,lon=84.7,ref_lat=56.4,ref_lon=84.7,geo_provider="local_exact")
        self.assertEqual(accuracy.geocoder_kind(a,dict(geocode_status="confirmed")),"building")
        self.assertIsNone(accuracy.geocoder_kind(dict(a,ref_lat=56.3),dict(geocode_status="confirmed")))
        self.assertEqual(accuracy.precision(dict(a,geo_issue="err")),"disputed")
        self.assertEqual(accuracy.precision(dict(a,original={"lat":None,"lon":None})),"manual")
        self.assertEqual(accuracy.precision(dict(a,geo_provider=None)),"unverified")

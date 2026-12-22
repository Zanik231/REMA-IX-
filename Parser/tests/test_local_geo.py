"""Точные совпадения домов, границы районов и защита от переноса сомнительных точек."""
from collections import defaultdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

from rema_parser import local_geo
from tests.test_geocoding import payload


def address(i=1, **values):
    return dict(dict(id=i, region="Томская область", district="Кировский район", town="г.Томск",
                     street="Тимакова", house="31/1", lat=None, lon=None, geocode_status=None), **values)


def confirmed(i=1, lon=84.9, **values):
    return address(i, lat=56.5, lon=lon, geocode_status="confirmed",
                   geocode_result={"provider":"geoapify", "response":payload(lon=lon)}, **values)


def plan(*rows, gar=None):
    groups = defaultdict(list)
    for row in rows:
        key = local_geo._address(row)
        if key:
            groups[key[0]].append((row,key[1]))
    return list(local_geo._plan(groups,gar or {}))


def offer(i, lat, **values):
    return dict(dict(id=i, lat=lat, lon=84.97, active=True, category="Коммерческая",
                     region="Томская область", town="г. Томск", district="Кировский район"), **values)


class LocalGeoTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, REMA_DISTRICT_GEOJSON=""))

    def test_exact_address_requires_trusted_building(self):
        src = confirmed()
        dst = address(2, street=" тимакова ", town="город Томск", house="31 / 1")
        key, pin, provenance = plan(src,dst)[0]
        self.assertEqual((key,pin,provenance["source_address_id"]), (2,(56.5,84.9),1))
        self.assertEqual(provenance["provider"], "local_exact")
        for changed in (dict(geocode_status=None),dict(lon=85),dict(geocode_result=None),
                        dict(geocode_result={"provider":"local_exact","response":payload()})):
            self.assertFalse(plan(dict(src,**changed),dst))
        self.assertFalse(plan(src,dst,confirmed(3,85)))

    def test_district_zone_street_type_and_number_must_not_collide(self):
        for changed in (dict(zone="СНТ Сосна"),dict(region="Другой край"),dict(street="пер. Тимакова"),
                        dict(house=None),dict(house="31"),dict(house="31 1"),dict(district="Другой район"),
                        dict(town="д. Томск"),dict(lat=56,lon=85),dict(geocode_status="review")):
            with self.subTest(changed=changed):
                self.assertFalse(plan(confirmed(),address(2,**changed)))

    def test_gar_unifies_explicit_and_implicit_street_types_only_at_same_house(self):
        src=confirmed()
        key=local_geo._address(src)[0][:3]
        dst=address(2,street="ул. Тимакова")
        self.assertFalse(plan(src,dst))
        self.assertEqual(plan(src,dst,gar={key:(19,"ул")})[0][2]["gar_street_id"],19)
        self.assertFalse(plan(src,dst,gar={key:(20,"пер")}))
        self.assertFalse(plan(src,address(2),gar={key:(None,None)}))
        self.assertFalse(plan(src,dict(dst,house="1"),gar={key:(19,"ул")}))

    def test_city_outlier_excludes_land_villages_and_enclaves(self):
        seed=[offer(i,56.45+i*.001) for i in range(14)]
        remote=[offer(100,55.0),offer(101,54.0,category="Земля"),offer(102,54.0,town="с. Сосна"),
                offer(103,54.0,zone="пос. Апрель"),offer(104,53.0),offer(105,53.001),offer(106,53.002),
                offer(107,52.4,zone="Апрель")]
        local_geo.location_checks(seed+remote)
        self.assertEqual([r["id"] for r in seed+remote if "geo_issue" in r],[100])

    def test_geojson_multipolygon_hole_and_border(self):
        def square(x,y,size):
            return [[x,y],[x+size,y],[x+size,y+size],[x,y+size],[x,y]]
        with TemporaryDirectory() as work:
            path=Path(work)/"districts.geojson"
            props={"region":"Томская область","town":"Томск","district":"Кировский"}
            geometry={"type":"MultiPolygon","coordinates":[[square(84,56,1),square(84.9,56.1,.09)],
                                                           [square(84,50,1)]]}
            path.write_text(json.dumps({"type":"FeatureCollection","features":[
                {"type":"Feature","properties":props,"geometry":geometry}]}),encoding="utf-8")
            rows=[offer(1,56.3),offer(2,56.11),offer(3,50.4),offer(4,51),offer(5,55.5),
                  offer(6,55.5,region="Другой регион")]
            with patch.dict(os.environ,REMA_DISTRICT_GEOJSON=str(path)):
                local_geo.location_checks(rows)
                self.assertEqual([r["id"] for r in rows if "geo_issue" in r],[2,5])
                path.write_text("invalid",encoding="utf-8")
                self.assertFalse(local_geo._boundaries())


@unittest.skipUnless(os.getenv('REMA_TEST_DSN'), 'Set REMA_TEST_DSN for isolated PostgreSQL tests')
class LocalGeoDatabaseTests(unittest.TestCase):
    def test_database_gar_house_and_provenance(self):
        import psycopg2
        from psycopg2 import sql
        from psycopg2.extras import Json
        from contextlib import closing
        schema = 'rema_geo_local_' + uuid.uuid4().hex
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': '-c search_path=' + schema}
        folder = Path(__file__).resolve().parents[1] / "sql"
        with closing(psycopg2.connect(**config)) as conn:
            try:
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                    cur.execute((folder/"DB.sql").read_text(encoding="utf-8"))
                    cur.execute((folder/"add_address_review.sql").read_text(encoding="utf-8"))
                    for row in [(1,None,1,"Томская","обл"),(2,1,5,"Томск","г"),(3,2,8,"Тимакова","ул")]:
                        cur.execute("INSERT INTO gar_object VALUES (%s,%s,%s,%s,%s,%s)",
                                    (row[0],str(uuid.uuid4()),*row[1:]))
                    cur.execute("""INSERT INTO address(id_settlement,street,house_number,latitude,longitude,
                                   geocode_status,geocode_result)
                                   VALUES (1,'Тимакова','31/1',56.5,84.9,'confirmed',%s)""",
                                (Json(confirmed()['geocode_result']),))
                    cur.execute("""INSERT INTO address(id_settlement,street,house_number) VALUES
                                (1,'ул. Тимакова','31 / 1'), (1,'Тимакова','31'), (1,'Тимакова','31/1')""")
                    cur.execute("""INSERT INTO object_profile(id_type,id_address,total_area,latitude,longitude)
                                VALUES(4,2,70,NULL,NULL),(4,2,50,56.51,84.91),(10,4,500,NULL,NULL)""")
                self.assertEqual(local_geo.complete(config),1)
                self.assertEqual(local_geo.complete(config),0)
                with conn,conn.cursor() as cur:
                    cur.execute("SELECT id_address,geocode_result FROM address WHERE geocode_status='confirmed' ORDER BY id_address")
                    rows=cur.fetchall()
                    self.assertEqual([i for i,_ in rows],[1,2])
                    self.assertEqual(rows[1][1]["gar_street_id"],3)
                    self.assertEqual(rows[1][1]["source_address_id"],1)
                    cur.execute("SELECT latitude::float8,longitude::float8 FROM object_profile ORDER BY id_profile")
                    self.assertEqual(cur.fetchall(),[(56.5,84.9),(56.51,84.91),(None,None)])
            finally:
                conn.rollback()
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))

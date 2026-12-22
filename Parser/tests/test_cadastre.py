"""Номера, неоднозначные координаты, точечное обновление и версии кадастровых данных."""
from contextlib import closing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

from rema_parser import cadastre
from rema_parser.records import VIEW_COMMERCIAL, VIEW_LAND
from tests.test_local_geo import confirmed

NUMBER = "70:21:010001:123"
POINT = (56.5,84.9)
HEADER = "cadastral_number,category,latitude,longitude\n"


def entry(**values):
    return {**confirmed(), "own_lat":None, "own_lon":None, "blocked":False,
            "category":VIEW_COMMERCIAL, "number":NUMBER, "zone":None, **values}


def target(**values):
    return entry(id=2,lat=None,lon=None,geocode_status=None,geocode_result=None,**values)


class CadastreTests(unittest.TestCase):
    def test_strict_number_and_pin(self):
        self.assertEqual(cadastre._number(NUMBER),NUMBER)
        for value in (None, "", "70:21:1:123", NUMBER+", другой", NUMBER+" "+NUMBER,
                      "00:00:000001:123", "70:21:010001:0","70:21:010001:١"):
            self.assertIsNone(cadastre._number(value),value)
        for pin in ((0,0),("nan",84.9),(56.5,181),(84.9,56.5),(None,84),(40,12)):
            self.assertIsNone(cadastre._pin(NUMBER,*pin),pin)
        self.assertEqual(cadastre._pin(NUMBER,"56,50","84,90"),POINT)

    def test_verified_building_and_no_raw_or_transitive_donors(self):
        valid = cadastre._select(NUMBER,[entry(),target()],set())
        self.assertEqual(valid,(POINT,"cadastre_confirmed"))
        for changes in (dict(geocode_status=None),dict(geocode_result={"provider":"local_exact"}),
                        dict(lon=84.10),dict(category=VIEW_LAND),dict(blocked=True),
                        dict(street="пер. Тимакова"),dict(own_lat=56.59,own_lon=84.8)):
            self.assertFalse(cadastre._select(NUMBER,[entry(**changes),target()],set()),changes)
        self.assertFalse(cadastre._select(NUMBER,[entry(category=VIEW_LAND),target(category=VIEW_LAND)],set()))
        for changes in (dict(town="г. Северск"),dict(region="Другой"),dict(house="31"),
                        dict(street="пер. Тимакова"),dict(blocked=True)):
            self.assertFalse(cadastre._select(NUMBER,[entry(),target(**changes)],set()),changes)

    def test_csv_conflicts_and_scope(self):
        stats = {"invalid":0}
        with TemporaryDirectory() as root:
            path = Path(root)/"test.csv"
            path.write_text(HEADER+f"{NUMBER},Земля,56.5,84.9\n{NUMBER},Земля,56.55,84.9\n"
                            "bad,Земля,56.5,84.9\n",encoding="utf-8-sig")
            entries = cadastre._reference(path,stats)[NUMBER]
            self.assertEqual(stats["invalid"],1)
            plot = target(category=VIEW_LAND)
            self.assertIsNone(cadastre._select(NUMBER,[plot],entries))
            path.write_text(HEADER.replace(",",";")+f"{NUMBER};Земля;56,5;84,9\n",encoding="utf-8")
            entries = cadastre._reference(path,stats)[NUMBER]
            self.assertIsNone(cadastre._select(NUMBER,[target()],entries))
            self.assertEqual(cadastre._select(NUMBER,[plot],entries),(POINT,"cadastre_csv"))
            path.write_text("invalid\n",encoding="utf-8")
            with self.assertRaises(ValueError):
                cadastre._reference(path,stats)

    def test_revision_invalidated_by_changed_source(self):
        stamp = cadastre._revision([entry(),target()])
        self.assertNotEqual(stamp,cadastre._revision([entry(blocked=True),target()]))
        self.assertNotEqual(stamp,cadastre._revision([entry(),target(number="70:21:010001:124")]))


@unittest.skipUnless(os.getenv("REMA_TEST_DSN"),"Set REMA_TEST_DSN for isolated PostgreSQL tests")
class CadastreDatabaseTests(unittest.TestCase):
    def test_cache_is_specific_to_profile_and_current_source(self):
        import psycopg2
        from psycopg2 import sql
        from psycopg2.extras import Json,RealDictCursor
        schema = "rema_cad_" + uuid.uuid4().hex
        config = {"dsn":os.environ["REMA_TEST_DSN"], "options":"-c search_path="+schema}
        sql_folder = Path(__file__).resolve().parents[1]/"sql"
        with TemporaryDirectory() as tmp, closing(psycopg2.connect(**config)) as conn:
            ref = Path(tmp)/"cadastre.csv"
            ref.write_text(HEADER+"70:21:010001:124,Земля,56.4123,84.977\n",encoding="utf-8")
            with patch.dict(os.environ, REMA_CADASTRE_CSV=str(ref)):
                def read():
                    rows = [dict(id=i, active=True, lat=None, lon=None) for i in (2,3,4)]
                    with conn,conn.cursor(cursor_factory=RealDictCursor) as cur:
                        cadastre.attach(cur,rows)
                    return rows

                try:
                    with conn,conn.cursor() as cur:
                        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                        cur.execute((sql_folder/"DB.sql").read_text(encoding="utf-8"))
                        cur.execute((sql_folder/"add_address_review.sql").read_text(encoding="utf-8"))
                        cur.execute("""INSERT INTO address(id_settlement,street,house_number,latitude,longitude,
                            geocode_status,geocode_result) VALUES (1,'Тимакова','31/1',56.5,84.9,'confirmed',%s)""",
                                    (Json(confirmed()["geocode_result"]),))
                        cur.execute("INSERT INTO address(id_settlement) VALUES (1)")
                        cur.execute("""INSERT INTO object_profile(id_type,id_address,total_area,cadastral_number)
                            VALUES(4,1,100,%s),(4,2,100,%s),(10,2,900,'70:21:010001:124'),(10,2,900,NULL)""",
                                    (NUMBER,NUMBER))
                        cur.execute("""INSERT INTO market_supply(id_profile,id_source,external_obj_id,link_url)
                            SELECT id_profile,1,id_profile::text,'test' FROM object_profile ORDER BY object_profile.id_profile""")
                    self.assertTrue(all(r["lat"] is None for r in read()))
                    self.assertEqual(cadastre.complete(config),dict(csv=1,confirmed=1,invalid=0,conflicts=0))
                    self.assertEqual(cadastre.complete(config)["csv"],1)
                    a,b,c = read()
                    self.assertEqual((a["lat"],a["lon"],a["geo_provider"]),(*POINT,"cadastre_confirmed"))
                    self.assertEqual((b["lat"],b["lon"],b["geo_provider"]),(56.4123,84.977,"cadastre_csv"))
                    self.assertIsNone(c["lat"])
                    with conn,conn.cursor() as cur:
                        cur.execute("SELECT count(latitude) FROM object_profile")
                        self.assertEqual(cur.fetchone()[0],0)
                        cur.execute("SELECT latitude FROM address WHERE id_address=2")
                        self.assertIsNone(cur.fetchone()[0])
                        cur.execute("UPDATE address SET geocode_status='review' WHERE id_address=1")
                        cur.execute("UPDATE object_profile SET cadastral_number='70:21:010001:125' WHERE id_profile=3")
                    self.assertTrue(all(r["lat"] is None for r in read()))
                    self.assertEqual(cadastre.complete(config)["confirmed"],0)
                    with conn,conn.cursor() as cur:
                        cur.execute("SELECT count(*) FROM profile_cadastre_pin")
                        self.assertEqual(cur.fetchone()[0],0)
                finally:
                    conn.rollback()
                    with conn,conn.cursor() as cur:
                        cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))

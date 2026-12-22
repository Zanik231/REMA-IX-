from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import os
import unittest
import uuid

from rema_parser import investment, market
from rema_parser.records import TOMSK_TIMEZONE
from tests.test_market_plus import offer

NOW = datetime(2026,12,22,18,tzinfo=TOMSK_TIMEZONE)


def listing(i=1, **changes):
    defaults = dict(days=20,region="Томская",score=100,unit=100,area=100,
                    estimate=dict(low=8000,mid=10000,high=12000,ids=[]))
    return offer(i,**{**defaults,**changes})


class InvestmentTests(unittest.TestCase):
    def test_price_hike_and_drop_across_repost_preserve_pre_hike_baseline(self):
        row = listing(prices=[["22.12.2026 10:00",10000,"total",None],
                              ["20.12.2026 10:00",110,"per_sqm",None]],
                      previous_prices=[["10.12.2026 10:00",10000,"total",None,"001"]])
        investment.enrich([row])
        self.assertIn("rebound",row["tags"])
        self.assertNotIn("real_drop",row["tags"])
        self.assertEqual(row["price_path"]["ext"],"001")
        self.assertEqual(row["price_path"]["rebound"]["days"],2)
        row["history"]=[["21.12.2026 11:10","edit",{"area":[200,100]}]]
        investment.enrich([row])
        self.assertNotIn("rebound",row["tags"])
        self.assertNotIn("price_path",row)

    def test_year_to_month_and_bad_prices(self):
        row=listing(op="rent",prices=[["22.12.2026 10:00",120000,"total","year"],
                                      ["20.12.2026 10:00",125,"per_sqm","month"]])
        self.assertEqual(investment.price_path(row)["percent"],20)
        row["prices"][1][-1]=None
        self.assertIsNone(investment.price_path(row))
        row["prices"][1][-1]="month"
        row["price_issue"]="conflict"
        self.assertIsNone(investment.price_path(row))

    def test_noncomparable_and_duplicated_competitors_excluded(self):
        row=listing(1)
        rows=[row]+[listing(i,days=30,unit=110) for i in range(2,7)]
        rows.extend([listing(7,grp=2),listing(8,stale=True),listing(9,area=500),
                     listing(10,tags=["check"]),listing(11,op="rent")])
        investment.enrich(rows)
        self.assertEqual(row["liquidity"],dict(score=100,days=30,count=5))
        investment.enrich(rows[:5])
        self.assertNotIn("liquidity",row)

    def test_forecast_does_not_move_with_future_data_or_double_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/"scores.json"
            row=listing(duration={"days":48})
            result=investment.evaluate_forecasts([row],NOW,file)
            self.assertEqual(result["pending"],1)
            row["estimate"].update(low=18000,mid=20000,high=22000)
            row["unit"]=200
            investment.evaluate_forecasts([row],NOW+timedelta(days=10),file)
            for _ in range(2):
                result=investment.evaluate_forecasts([row],NOW+timedelta(days=30),file)
                self.assertEqual(result["sale"],dict(count=1,error=50,coverage=0))
            row.update(active=False,verification="removed_confirmed")
            result=investment.evaluate_forecasts([row],NOW+timedelta(days=50),file)
            self.assertEqual(result["duration"]["error"],2)
            self.assertEqual(result["pending"],0)
            self.assertEqual(result["durations"],0)

    def test_no_validation_on_reclassified_or_stale_quote(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/"scores.json"
            investment.evaluate_forecasts([listing(i) for i in range(1,5)],NOW,file)
            result=investment.evaluate_forecasts([listing(area=101),listing(2,hours=100),
                        listing(3,tags=["returned"]),listing(4,history=[["02.01.2027 10:00","returned",{}]])],
                        NOW+timedelta(days=30),file)
            self.assertNotIn("sale",result)

    def test_intermediate_missing_price_is_a_boundary(self):
        row=listing(prices=[["22.12.2026 10:00",10000,"total",None]],
                    previous_prices=[["20.12.2026 10:00",None,"total",None,"3"],
                                     ["19.12.2026 10:00",20000,"total",None,"3"]])
        self.assertIsNone(investment.price_path(row))

    @unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Requires isolated PostgreSQL")
    def test_repost_chain_in_postgres(self):
        import psycopg2
        from psycopg2 import sql
        schema="invest_"+uuid.uuid4().hex
        cfg={"dsn":os.environ["REMA_TEST_DSN"],"options":"-c search_path="+schema}
        folder=Path(__file__).resolve().parents[1]/"sql"
        with closing(psycopg2.connect(**cfg)) as conn:
            try:
                with conn,conn.cursor() as cur:
                    cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                    cur.execute((folder/"DB.sql").read_text(encoding="utf-8"))
                    cur.execute((folder/"add_market_history.sql").read_text(encoding="utf-8"))
                    cur.execute((folder/"add_price_review.sql").read_text(encoding="utf-8"))
                    cur.execute("""
                        INSERT INTO address(id_settlement) VALUES (1);
                        INSERT INTO object_profile(id_type,id_address,total_area) VALUES (4,1,100);
                        INSERT INTO market_supply(id_profile,id_source,external_obj_id,operation_kind,link_url,
                                              is_active,date_first,date_last,verification_status)
                        SELECT 1,1,i::text,'sale','test',i=3,'2026-12-01 10:00+07'::timestamptz+i*interval '1 day',
                               '2026-12-22 13:00+07','found' FROM generate_series(1,3) AS i;
                        INSERT INTO price_history(id_supply,date_recording,price_basis,price_amount)
                            SELECT id_supply,date_first,'total',2000000-id_supply*100000 FROM market_supply;
                        INSERT INTO listing_repost(id_supply,previous_id,reason) VALUES (2,1,'test'),(3,2,'test');
                    """)
                ctx={}
                row,=market.snapshot(cfg,NOW,context=ctx)
                self.assertEqual([x[-1] for x in row["previous_prices"]],["2","1"])
                self.assertEqual(investment.price_path(row)["start"],1900000)
            finally:
                conn.rollback()
                with conn,conn.cursor() as cur:
                    cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))

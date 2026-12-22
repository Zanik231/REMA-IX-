"""Оценка предложения, аналоги, окупаемость, горизонт снятия и сегментные индексы."""

from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import unittest
import uuid

from rema_parser import valuation
from rema_parser.records import TOMSK_TIMEZONE, VIEW_COMMERCIAL, VIEW_LAND


NOW = datetime(2026, 12, 22, 18, tzinfo=TOMSK_TIMEZONE)


def offer(identifier, **kwargs):
    row = dict(id=identifier, active=True, op="sale", category=VIEW_COMMERCIAL,
               type="Офис", area=100, unit=50_000, score=100, tags=[], hours=0, days=10,
               region="Томская область", town="г.Томск", district="Октябрьский район")
    row.update(kwargs)
    return row


def removed(identifier, days, **kwargs):
    return offer(identifier, days=days, active=False, verification="removed_confirmed", **kwargs)


class ValuationTests(unittest.TestCase):
    def test_quartiles_asking_and_bargain_use_whole_area(self):
        target = offer(1, area=120, unit=60_000, price=60_000, basis="per_sqm")
        peers = [offer(i, unit=value) for i, value in enumerate(
            [40_000, 45_000, 50_000, 55_000, 80_000], start=2)]
        valuation.enrich([target, *peers], {}, NOW)
        self.assertEqual(target["estimate"], dict(low=5_400_000, mid=6_000_000, high=6_600_000,
                         ids=[2, 3, 4, 5, 6], premium=20.0, bargain=[600_000, 1_200_000]))
        self.assertEqual(target["price"], 60_000)
        target["unit"] = 59_999
        valuation.enrich([target, *peers], {}, NOW)
        self.assertNotIn("bargain", target["estimate"])
        target["unit"] = 60_000
        peers[3]["unit"] = 62_000
        valuation.enrich([target, *peers], {}, NOW)
        self.assertNotIn("premium", target["estimate"])

    def test_rejects_spread_and_removed_unknown_or_bad_peers(self):
        target = offer(1)
        peers = [offer(i) for i in range(2, 6)]
        excluded = [dict(stale=True), dict(hours=168), dict(active=False), dict(score=79),
                    dict(price_issue="Ставка"), dict(tags=["check"]), dict(price_state="auction_start"),
                    dict(verification="fetch_failed"), dict(region="Другой"), dict(town="Другой"),
                    dict(address="Новый", original={"address":"Старый"}),
                    dict(district="Другой"), dict(type="Склад"), dict(area=151), dict(area=66),
                    dict(area=-1), dict(unit=float("nan")), dict(unit=None), dict(geo_issue="Ошибка")]
        valuation.enrich([target, *peers, *[offer(i, **k) for i, k in enumerate(excluded, 6)]], {}, NOW)
        self.assertNotIn("estimate", target)
        valuation.enrich([target, *peers, offer(6, area=67)], {}, NOW)
        self.assertIn("estimate", target)
        peers[1]["unit"] = 160_000
        valuation.enrich([target, *peers, offer(6, unit=200_000)], {}, NOW)
        self.assertNotIn("estimate", target)

    def test_only_one_per_group_and_twelve_closest(self):
        target = offer(1, grp=1)
        peers = [offer(i, area=100 + i) for i in range(5, 17)]
        valuation.enrich([target, offer(2, grp=1), offer(3, grp=3, hours=4),
                          offer(4, grp=3), *peers], {}, NOW)
        self.assertEqual(target["estimate"]["ids"], [4, *range(5, 16)])

    def test_land_uses_purpose_and_square_metres_for_amounts(self):
        rows = [offer(i, category=VIEW_LAND, purpose="ИЖС", area=800, unit=1_000)
                for i in range(1, 7)]
        rows.append(offer(7, category=VIEW_LAND, purpose="ЛПХ", area=800))
        valuation.enrich(rows, {}, NOW)
        self.assertEqual(rows[0]["estimate"]["mid"], 800_000)
        self.assertNotIn(7, rows[0]["estimate"]["ids"])
        rows[1]["purpose"] = None
        valuation.enrich(rows, {}, NOW)
        self.assertFalse(any("estimate" in r for r in rows))

    def test_monthly_rents_and_gross_income_require_comparable_period(self):
        target = offer(1)
        peers = [offer(i, op="rent", unit=500, period="month") for i in range(2, 6)]
        # unit для годовой ставки в отчёте уже приведён к месяцу.
        peers.extend([offer(6, op="rent", unit=500, period="year"),
                      offer(7, op="rent", unit=900, period=None)])
        valuation.enrich([target, *peers], {}, NOW)
        self.assertEqual(target["income"], dict(monthly=50_000, annual=600_000,
                         ids=[2, 3, 4, 5, 6], yield_pct=12.0, payback=8.3))
        self.assertEqual(peers[-1]["estimate"]["mid"], 50_000)
        self.assertNotIn("premium", peers[-1]["estimate"])
        self.assertIsNone(peers[-1]["period"])
        self.assertNotIn("estimate", target)
        for tag in [dict(unit=None), dict(tags=["check"]), dict(active=False), dict(stale=True)]:
            sale = offer(1, **tag)
            valuation.enrich([sale, *peers], {}, NOW)
            self.assertNotIn("income", sale)
        peers[0]["period"] = "day"
        valuation.enrich([target, *peers], {}, NOW)
        self.assertNotIn("income", target)


class DurationTests(unittest.TestCase):
    def setUp(self):
        self.target = offer(1, days=20)
        self.subjects = [removed(i, days) for i, days in enumerate([25, 30, 40, 50, 60], 2)]

    def test_conditional_median_removal_does_not_count_older_expired_or_duplicates(self):
        rows = [self.target, *self.subjects, removed(7, 10), removed(8, 29, grp=2),
                removed(9, 44, exposure=dict(returns=1)), removed(10, 50, op="rent"),
                offer(11, active=False, days=26), removed(12, 30, area=200)]
        valuation.enrich(rows, {}, NOW)
        self.assertEqual(self.target["duration"], dict(days=20, count=5))
        self.target["days"] = 25
        valuation.enrich(rows, {}, NOW)
        self.assertNotIn("duration", self.target)

    def test_still_listed_peers_are_censored_and_median_may_be_unobserved(self):
        rows = [self.target, *self.subjects, *[offer(i, days=80) for i in range(10, 13)]]
        valuation.enrich(rows, {}, NOW)
        self.assertEqual(self.target["duration"], dict(days=30, count=5))
        valuation.enrich([*rows, *[offer(i, days=90) for i in range(13, 16)]], {}, NOW)
        self.assertNotIn("duration", self.target)

    def test_database_history_takes_precedence_and_respects_first_observation(self):
        key = list(valuation._segment(self.target))
        history = [[key, i, 110, 0, 40] for i in range(20, 25)]
        rows = [self.target, *self.subjects]
        valuation.enrich(rows, {}, NOW, history)
        self.assertEqual(self.target["duration"], dict(days=20, count=5))
        for entry in history:
            entry[3] = 38
        valuation.enrich(rows, {}, NOW, history)
        self.assertNotIn("duration", self.target)
        for entry in history:
            entry[3] = 0
        valuation.enrich([*rows, offer(22)], {}, NOW, history)
        self.assertNotIn("duration", self.target)

    def test_bad_dates_changed_operation_and_sparse_risk_set_are_not_predictions(self):
        rows = [self.target, *self.subjects]
        self.subjects[0]["history"] = [["", "edit", {"operation":["rent", "sale"]}]]
        valuation.enrich(rows, {}, NOW)
        self.assertNotIn("duration", self.target)
        self.subjects[0].update(history=[], checked="—")
        valuation.enrich(rows, {}, NOW)
        self.assertNotIn("duration", self.target)
        # У четырёх объектов наблюдение началось позже единственного первого снятия.
        key = list(valuation._segment(self.target))
        observations = [[key, 10, 100, 0, 30]] + [[key, i, 100, 35, 40] for i in range(11, 15)]
        valuation.enrich([self.target], {}, NOW, observations)
        self.assertNotIn("duration", self.target)


class IndexTests(unittest.TestCase):
    def test_calendar_periods_leap_day_short_month_and_prior_two_days(self):
        today = datetime(2024, 2, 29).date()
        def snapshot(rate):
            return dict(by_category={VIEW_LAND:dict(sale=dict(priced=15, unit=rate))})
        trends = {"2024-02-29":snapshot(100_000), "2024-02-22":snapshot(80_000),
                  "2024-01-27":snapshot(125_000), "2023-11-29":snapshot(100_000),
                  "2023-02-28":snapshot(50_000)}
        values = valuation.indices(trends, today)
        results = values[VIEW_LAND]["sale"]
        self.assertEqual(results["week"], dict(date="2024-02-22", unit=80_000, count=15, change=25))
        self.assertEqual(results["month"]["change"], -20)
        self.assertEqual(results["quarter"]["change"], 0)
        self.assertEqual(results["year"]["change"], 100)
        self.assertFalse(values[VIEW_LAND]["rent"])
        self.assertFalse(values[VIEW_COMMERCIAL]["sale"])

    def test_no_blending_old_mixed_indexes_sparse_or_future_observations(self):
        def snapshot(count):
            return dict(by_category={VIEW_COMMERCIAL:dict(rent=dict(unit=200, priced=count))})
        trends = {"2026-12-22":snapshot(8), "2026-12-16":snapshot(8), "2026-12-15":snapshot(4),
                  "2026-12-12":snapshot(8), "2026-11-22":dict(rent=dict(unit=300, priced=20))}
        self.assertFalse(valuation.indices(trends, NOW.date())[VIEW_COMMERCIAL]["rent"])
        trends.update({"2026-12-22":snapshot(4), "2026-12-15":snapshot(8)})
        self.assertFalse(valuation.indices(trends, NOW.date())[VIEW_COMMERCIAL]["rent"])


@unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Нужна отдельная тестовая PostgreSQL")
class HistoryTests(unittest.TestCase):
    def test_database_history_is_typed_deduplicated_and_contains_no_description(self):
        import psycopg2
        from psycopg2 import sql
        from psycopg2.extras import RealDictCursor
        folder = Path(__file__).resolve().parents[1] / "sql"
        schema = "rema_valuation_" + uuid.uuid4().hex
        with closing(psycopg2.connect(os.environ["REMA_TEST_DSN"], options="-c search_path=" + schema)) as conn:
            try:
                with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                    cur.execute((folder / "DB.sql").read_text(encoding="utf-8"))
                    cur.execute("INSERT INTO address(id_settlement) VALUES (2)")
                    cur.execute("INSERT INTO object_profile(id_type,id_address,total_area) VALUES (4,1,100),(11,1,900)")
                    # До уникальности id_profile парсер обновлял первую строку spec_land.
                    cur.execute("ALTER TABLE spec_land DROP CONSTRAINT spec_land_profile_unique")
                    cur.execute("INSERT INTO spec_land(id_profile,id_vri) VALUES (2,3),(2,1)")
                    cur.execute("""
                        INSERT INTO market_supply(id_profile,id_source,external_obj_id,operation_kind,
                            link_url,description_text,is_active,verification_status,
                            date_first,date_publication,delisted_at)
                        SELECT CASE WHEN i=2 THEN 2 ELSE 1 END,1,i::text,'sale','test','PRIVATE',
                            false,'removed_confirmed','2026-10-10 12:00+07','2026-10-01 12:00+07',
                            '2026-11-01 12:00+07' FROM generate_series(1,6) AS i
                    """)
                    cur.execute("UPDATE market_supply SET dedup_group_id=1 WHERE id_supply=3")
                    cur.execute("UPDATE market_supply SET operation_kind='rent' WHERE id_supply=4")
                    cur.execute("UPDATE market_supply SET verification_status='not_verified' WHERE id_supply=5")
                    self.assertEqual(len(valuation.history(cur, NOW, changes=False)), 3)
                    cur.execute((folder / "add_market_history.sql").read_text(encoding="utf-8"))
                    cur.execute("INSERT INTO listing_change(id_supply,kind) VALUES (6,'returned')")
                    result = valuation.history(cur, NOW)
                    self.assertNotIn("PRIVATE", json.dumps(result))
                    self.assertEqual(len(result), 2)
                    self.assertEqual(result[0][0][-1], "Офис")
                    self.assertEqual(result[1][0][-1], "ИЖС")
                    self.assertEqual(result[1][1:], [2, 900, 9, 31])
            finally:
                conn.rollback()
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))

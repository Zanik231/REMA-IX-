"""Независимые сегменты рынка, подтверждение и проверка периода ru09."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rema_parser import market, market_analysis, ru09
from rema_parser.records import VIEW_COMMERCIAL, VIEW_LAND, RU09_SOURCE
from tests.test_price_terms import RU09_CARD, RU09_PRICE


def listing(key, category=VIEW_COMMERCIAL, op="rent", **changes):
    r = dict(id=key,site="Циан",op=op,area=100,price=60000,period="month" if op=="rent" else None,
             basis="total",unit=600,category=category,address="Томск, Садовая, 1",house="1",lat=56.48,lon=84.97,
             town="Томск",district="Кировский",type="Офис",active=True,hours=1,days=3,tags=[])
    r.update(changes)
    return r


def unknown(key=1, **values):
    return listing(key,site=RU09_SOURCE,period=None,unit=None,rate=600,**values)


class RentEvidenceTests(unittest.TestCase):
    def examine(self, description="", **changes):
        item = dict(operation_kind="rent",area_raw="60",area_unit_raw="м2",price=60000,
                    price_basis="total",source_price_per_m2=1000,description=description)
        item.update(changes)
        return ru09.finalize(item)

    def test_explicit_rate_and_units(self):
        for phrase in ("Арендная ставка: 1 000 руб./м² в месяц", "Цена за 1 кв.м. в месяц: 1000 ₽",
                       "Ставка аренды за м²: 1000 ₽/мес.", "Стоимость аренды составляет 1000 руб. за м2 в месяц",
                       "В частном доме. Аренда: 1 тыс. руб. за м² ежемесячно"):
            with self.subTest(phrase=phrase):
                row = self.examine(phrase)
                self.assertEqual(row.get("rent_period"),"month")
                self.assertEqual(row["_rent_period_source"],"description_rate")
                self.assertEqual(row["source_price_per_m2_rent_period"],"month")
                self.assertEqual(row["_price_check"]["status"],"matched")
        plot = self.examine("Ставка за сотку в год: 6000 ₽",area_raw="10",area_unit_raw="соток",
                            object_view=VIEW_LAND,source_price_per_m2=60)
        self.assertEqual(plot["rent_period"],"year")
        self.assertEqual(plot["source_price_per_m2_rent_period"],"year")

    def test_disagreeing_totals_short_terms_and_unlabelled_numbers_are_ignored(self):
        for phrase in ("Залог: 60000 ₽/месяц", "Аренда 60000 ₽. Договор на 1 год",
                       "Ставка: 1200 ₽/м² в месяц", "Стоимость аренды 60000 ₽/месяц за м²",
                       "Коммунальные платежи: 60 000 ₽ в месяц", "Аренда: 60 000 ₽/месяц. Есть тариф за час",
                       "Цена: 60000 ₽ в месяц\nАрендная плата: 60000 ₽ в год",
                       "Цена за м²: 60000 ₽ в месяц", "Цена 60000 ₽", "Ставка 1000 ₽/м²"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(self.examine(phrase).get("rent_period"))
        self.assertIsNone(self.examine("Ставка: 1000 ₽/м² в месяц",source_price_per_m2=500).get("rent_period"))
        self.assertIsNone(self.examine("Ставка: 1000 ₽/м² в месяц",operation_kind="sale").get("rent_period"))

    def test_direct_period_wins_and_unknown_independent_rate_stays_unknown(self):
        body = RU09_CARD.replace(RU09_PRICE + "</div>", "45 000 руб./мес.</div>"
                                  '<div class="realty_detail_price">999 руб./м²</div>')
        separate = ru09._read_card(ru09.new_record("123","rent"),body)
        self.assertEqual(separate["rent_period"],"month")
        self.assertIsNone(separate["source_price_per_m2_rent_period"])
        row = self.examine("Аренда: 60000 ₽ в месяц",rent_period="year",source_price_per_m2=500)
        self.assertEqual(row["rent_period"],"year")
        self.assertIsNone(row["source_price_per_m2_rent_period"])
        self.assertEqual(self.examine("Стоимость 60000 ₽/мес.",source_price_per_m2=500)["rent_period"],"month")
        self.assertIsNone(self.examine("Стоимость 60000 ₽/мес.",source_price_per_m2=500)["source_price_per_m2_rent_period"])

    def test_period_from_conditions_not_contract_term(self):
        for key,value,expected in (("Периодичность платежей","Каждый месяц","month"),
                                   ("Период оплаты","Раз в год","year"),("Срок договора","Год",None)):
            conditions = ('<table class="realty_detail_additional_block"><tr><td><strong>Условия</strong></td></tr>'
                          f'<tr><td>{key}:</td><td>{value}</td></tr></table>')
            html = RU09_CARD.replace(RU09_PRICE,"75 600 руб.").replace("</body>",conditions+"</body>")
            for engine in (ru09.etree,None):
                with patch.object(ru09,"etree",engine):
                    row = ru09._read_card(ru09.new_record("123","rent"),html)
                self.assertEqual(row.get("rent_period"),expected)
                self.assertNotIn("_rent_conditions",row)


class SegmentTests(unittest.TestCase):
    def test_four_series_legacy_dates_and_deduplication(self):
        rows = [listing(1,grp=1),listing(2,grp=1,unit=500),listing(3,VIEW_LAND,unit=1.234567,grp=1),
                listing(4,op="sale",unit=70000),listing(5,VIEW_LAND,"sale",unit=1400),
                listing(6,VIEW_LAND,"sale",unit=3000,stale=True),unknown(7)]
        with TemporaryDirectory() as root:
            path = Path(root)/"trends.json"
            old = {"sale":{"unit":111}}
            path.write_text(json.dumps({"2026-12-20":old}))
            series = market_analysis.daily_series(rows,datetime(2026,12,21),path)
            self.assertEqual(series["2026-12-20"],old)
        day = series["2026-12-21"]
        self.assertIsNone(day["sale"]["unit"])
        self.assertIsNone(day["rent"]["unit"])
        commercial, land = (day["by_category"][key] for key in (VIEW_COMMERCIAL,VIEW_LAND))
        self.assertEqual(commercial["rent"],dict(count=2,priced=1,unit=600))
        self.assertEqual(land["rent"],dict(count=1,priced=1,unit=123.46))
        self.assertEqual(land["sale"]["unit"],140000)
        self.assertEqual(commercial["sale"]["unit"],70000)
        self.assertEqual(rows[2]["unit"],1.234567)

    def test_duplicate_hint_requires_fresh_matching_quote_and_address(self):
        for change in ({},{"price":50000},{"address":"Другой дом"},{"hours":168},{"area":101},
                       {"op":"sale"},{"category":VIEW_LAND},{"site":RU09_SOURCE}):
            candidate=unknown(grp=1)
            rows = [candidate,listing(2,grp=1,**change)]
            market_analysis.evaluate(rows)
            self.assertEqual("period_hint" in candidate["tags"],not change,change)
            self.assertIn("missing_period",candidate["tags"])
            self.assertIsNone(candidate["unit"])
            self.assertIsNone(candidate["period"])
        record=unknown(grp=1)
        market_analysis.evaluate([record,listing(2,grp=1),listing(3,grp=1,period="year",unit=50)])
        self.assertNotIn("rent_hint",record)

    def test_peer_hints_are_not_used_as_prices_or_as_evidence_for_other_rows(self):
        known=[listing(i) for i in range(10,17)]
        a,b,c=unknown(),unknown(2,price=720000),unknown(3,category=VIEW_LAND)
        b["rate"]=7200
        rows=[*known,a,b,c]
        for _ in range(2):
            market_analysis.evaluate(rows)
            self.assertEqual(a["rent_hint"]["period"],"month")
            self.assertEqual(b["rent_hint"]["period"],"year")
            self.assertNotIn("rent_hint",c)
            self.assertEqual(a["tags"].count("period_hint"),1)
            self.assertIsNone(market.rate_per_m2(a))
            self.assertEqual(market_analysis.daily_snapshot(rows)["rent"]["priced"],7)
        market_analysis.evaluate(rows[1:])
        self.assertNotIn("rent_hint",a)
        self.assertNotIn("rent_hint",b)

    def test_short_rent_and_missing_price_do_not_get_prompts(self):
        rows=[listing(1,price=None,unit=None,period=None,price_state="short_term"),
              listing(2,price=1,unit=None,period=None,price_state="unverified")]
        market_analysis.evaluate(rows)
        for row in rows:
            self.assertNotIn("missing_period",row["tags"])

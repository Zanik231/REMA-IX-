"""Проверки на локальных карточках и точных полях источников."""
import unittest
from unittest.mock import patch

from rema_parser import avito, ru09
from rema_parser.records import area_to_m2, parse_price_block, price_consistency
from tests.test_avito import URL
from tests.test_price_terms import RU09_CARD, RU09_PRICE, price_rows


class PriceTests(unittest.TestCase):
    def test_short_rent_is_separate_from_parse_errors(self):
        from rema_parser.collection_quality import price_state
        for label in ("900 руб. за час","500 ₽/сутки","1000 ₽ в неделю"):
            body = RU09_CARD.replace(RU09_PRICE,label)
            row = ru09._read_card(ru09.new_record("123","rent"),body)
            self.assertEqual(row["_price_state"],"short_term",label)
            self.assertIsNone(row.get("price"))
        self.assertEqual(price_state({"operation_kind":"sale"}, "900 руб. за час"),"parse_error")

    def test_empty_section_accounted_for_elsewhere_never_marks_missing(self):
        from unittest.mock import Mock
        from types import SimpleNamespace
        for missing in (False,True):
            db, coverage = Mock(),Mock()
            db.active_external_ids.side_effect=[set(),{"1","2"} if missing else {"1"}]
            args=SimpleNamespace(operation="rent",ids=None,limit=None,pages=None,no_removal_check=False,
                                 coverage=coverage,no_details=False,threads=1)
            with patch.object(ru09,"property_kinds",return_value=list(ru09.PROPERTY_VIEWS)[:2]), \
                    patch.object(ru09,"crawl_listing",side_effect=[({"1":"card"},True),({},True)]), \
                    patch.object(ru09,"_adaptive_details",return_value=[]) as details:
                list(ru09.collect(args,db))
            self.assertEqual(set(details.call_args.args[0]),{"1"})
            self.assertEqual(coverage.empty_section.called,missing)

    def test_scales_and_units(self):
        self.assertEqual(area_to_m2(1.25, "гектара"), 12500)
        for text, value, period in (
            ("2,5 миллиона рублей за гектар в год", 250, "year"),
            ("45 тысяч рублей за 1 сотку", 450, None),
            ("1,5 млн ₽/га/мес.", 150, "month"),
        ):
            self.assertEqual(parse_price_block(text), dict(price=value, price_basis="per_sqm", rent_period=period))
        for text in ("1,5 млн", "1 млн тысяч рублей", "45 тыс. ₽ за 2 сотки"):
            self.assertEqual(parse_price_block(text), {}, text)
        for source, row in price_rows("75,6 тыс. руб. в месяц"):
            self.assertEqual(row["price"], 75600, source)

    def test_price_consistency(self):
        data = dict(price=60000, price_basis="total", operation_kind="rent", area_m2=60,
                    source_price_per_m2=12000, source_price_per_m2_rent_period="year")
        self.assertIsNone(price_consistency(data))
        data["rent_period"] = "month"
        self.assertEqual(price_consistency(data)["status"], "matched")
        data["source_price_per_m2"] = 5000
        self.assertEqual(price_consistency(data), dict(status="conflict", total=60000, expected=25000,
                                                       rate=5000, period="month"))
        self.assertEqual(data["price"], 60000)
        data["price_basis"] = "per_sqm"
        self.assertIsNone(price_consistency(data))

    def test_ru09_terms(self):
        conditions = ('<table class="realty_detail_additional_block"><tr><td><strong>Условия</strong></td></tr>'
                      '<tr><td>Период оплаты: ежемесячно</td></tr></table>')
        body = RU09_CARD.replace(RU09_PRICE, "75 600 руб.").replace("</body>", conditions + "</body>")
        for engine in (ru09.etree, None):
            with patch.object(ru09, "etree", engine):
                row = ru09._read_card(ru09.new_record("123"), body)
            self.assertEqual(row["rent_period"], "month")
            self.assertEqual(row["_rent_period_source"], "conditions")
            self.assertNotIn("_rent_conditions", row)

    def test_ru09_rates_in_following_elements(self):
        for label, amount, basis in (
            ("<span>за 1 сотку в месяц</span>", 756, "per_sqm"),
            ('<div class="realty_detail_price">1 тыс. руб. за м² в месяц</div>', 75600, "total"),
            ("в сутки", None, None),
        ):
            body = RU09_CARD.replace(RU09_PRICE + "</div>", "75,6 тыс. руб.</div>" + label)
            for engine in (ru09.etree, None):
                with patch.object(ru09, "etree", engine):
                    row = ru09._read_card(ru09.new_record("123"), body)
                self.assertEqual((row.get("price"), row.get("price_basis")), (amount, basis))
                if amount:
                    self.assertEqual(row.get("rent_period"), "month")

    def test_ru09_independent_confirmation(self):
        data = dict(operation_kind="rent", price=60000, price_basis="total", area_raw="60", area_unit_raw="м2")
        for rate, expected in ((12000, "month"), (1000, "year"), (5000, None)):
            row = ru09.finalize(dict(data, source_price_per_m2=rate, source_price_per_m2_rent_period="year"))
            self.assertEqual(row.get("rent_period"), expected)
            if expected:
                self.assertEqual(row["_rent_period_source"], "rate")
                self.assertEqual(row["_price_check"]["status"], "matched")
        for note, expected in (("Арендная плата: 60 тыс. руб. в месяц", "month"),
                               ("Ежемесячный платёж: 60 тыс. руб.", "month"),
                               ("Залог: 60 тыс. руб. в месяц", None),
                               ("Арендная плата: 50 тыс. руб. в месяц", None)):
            self.assertEqual(ru09.finalize(dict(data, description=note)).get("rent_period"), expected, note)


class AvitoTypeTests(unittest.TestCase):
    def test_type_evidence(self):
        for title, description, expected, source in (
            ("Аренда офиса", "", "Офис", "title"),
            ("Объект", "Сдаётся тёплый склад в центре.", "Склад", "description"),
            ("Объект", "Подойдёт под офис или склад", None, None),
            ("Склад или офис", "", None, None),
            ("Продам склад", "", None, None),
        ):
            page = f'<h1 itemprop="name">{title}, 60 м²</h1><div itemprop="description">{description}</div>'
            row = avito._detail(page, "rent", URL)
            self.assertEqual(row["object_type"], expected, title)
            self.assertEqual(row.get("_object_type_source"), source)
            self.assertIsNone(row.get("object_type_raw"))

    def test_priority_and_land(self):
        row = avito._detail('<h1 itemprop="name">Аренда офиса 125,5 м²</h1>', "rent", URL)
        self.assertEqual((row["object_type"], row["area_m2"]), ("Офис", 125.5))
        page = ('<h1 itemprop="name">Офис, 60 м²</h1><ul data-marker="item-view/item-params">'
                '<li>Тип объекта: Торговое помещение</li></ul>')
        row = avito._detail(page, "rent", URL)
        self.assertEqual(row["object_type"], "Торговля")
        self.assertEqual(row["object_type_raw"], "Торговое помещение")
        row = avito._detail('<h1 itemprop="name">Участок 12,5 сот. (ИЖС)</h1>', "sale",
                            "https://www.avito.ru/tomsk/zemelnye_uchastki/uchastok_123", kind="land")
        self.assertEqual(row["object_type"], "Земельный участок")
        self.assertEqual(row["area_m2"], 1250)
        self.assertEqual(row["land_vri"], "ИЖС")

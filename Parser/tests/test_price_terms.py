"""Цена и НДС из отдельных блоков карточки, без запросов к площадкам."""
from pathlib import Path
import unittest
from unittest.mock import patch

from rema_parser import avito, cian, cian_public, ru09
from rema_parser.records import parse_price, parse_price_block
from rema_parser.vat import apply_vat, parse_vat
from tests.test_cian import card, fact, offer


class PriceTermsTests(unittest.TestCase):
    def test_explicit_ruble_units_and_period_in_either_order(self):
        examples = (
            ("1,25 млн ₽", 1250000, "total", None),
            ("1 200 ₽ плюс НДС", 1200, "total", None),
            ("850 ₽/м² не включая НДС", 850, "per_sqm", None),
            ("2,5 млн. руб. без НДС", 2500000, "total", None),
            ("85\u202f000 ₽/мес. с НДС 20%", 85000, "total", "month"),
            ("55 тыс. ₽ в месяц + НДС", 55000, "total", "month"),
            ("65 000 ₽/мес., НДС 5% включён", 65000, "total", "month"),
            ("1 200 руб./мес./м²", 1200, "per_sqm", "month"),
            ("1 200 руб. за месяц за кв. м", 1200, "per_sqm", "month"),
            ("15 000 ₽/м²/год, НДС включён", 15000, "per_sqm", "year"),
            ("3 млн руб. за гектар в год", 300, "per_sqm", "year"),
            ("12 тыс. руб. в мес. за сотку", 120, "per_sqm", "month"),
        )
        for value, amount, basis, period in examples:
            with self.subTest(value=value):
                self.assertEqual(parse_price(value), dict(price=amount, price_basis=basis, rent_period=period))

    def test_unknown_units_or_invalid_main_price_do_not_promote_secondary_rate(self):
        for value in ("1,5 млн", "20 тыс. $", "100 ₽ посуточно", "700 ₽/мес./год",
                      "1 000 ₽/м²/м²", "1 000 ₽ + НДС и залог", "1 000 ₽/сутки с НДС",
                      "от 50 000 ₽ (1 000 ₽/м²)", "10–15 млн ₽ (200 ₽/м²)",
                      "1 000 $ (500 ₽/м²)", "9" * 306 + " млн ₽"):
            with self.subTest(value=value):
                self.assertEqual(parse_price_block(value), {})

    def test_ru09_total_and_annual_rate_survive_tax_label(self):
        html = (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
        for price in ("85 000 ₽/мес. с НДС (12 000 ₽/м²/год)",
                      "85 000 ₽/мес. (с НДС) (12 000 ₽/м²/год)"):
            body = html.replace("1 200 руб. за м<sup>2</sup> в год", price).replace("НДС включен.", "Без НДС.")
            for engine in (ru09.etree, None):
                with self.subTest(price=price, engine=engine), patch.object(ru09, "etree", engine):
                    row = ru09._read_card(ru09.new_record("123"), body)
                    self.assertEqual((row["price"], row["price_basis"], row["rent_period"]), (85000, "total", "month"))
                    self.assertEqual((row["source_price_per_m2"], row["source_price_per_m2_rent_period"]), (12000, "year"))
                    self.assertIs(row["has_nds"], True)
                    self.assertEqual(row["vat_diagnostic"]["source"], "price")

    def test_ru09_sale_section_excludes_tenants_vat_when_navigation_is_missing(self):
        html = (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
        html = html.replace("НДС включен.", "Арендатор платит 200 000 руб. + НДС.")
        no_nav = html.replace('class="navigation"', 'class="other"')
        row = ru09._read_card(ru09.new_record("123", "sale"), no_nav)
        self.assertIsNone(row.get("has_nds"))
        self.assertEqual(row["vat_diagnostic"]["status"], "unrecognized")
        # Навигация в самой карточке имеет приоритет над разделом выдачи.
        row = ru09._read_card(ru09.new_record("123", "sale"), html)
        self.assertEqual(row["operation_kind"], "rent")
        self.assertIs(row["has_nds"], False)

    def test_avito_split_amount_period_and_vat(self):
        html = """<h1 itemprop="name">Офис, 75 м²</h1>
            <span data-marker="item-view/item-price">60 000 ₽</span>
            <span>в месяц + НДС</span><div itemprop="description">С НДС</div>"""
        row = avito._detail(html, "rent", "https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_123")
        self.assertEqual((row["price"], row["rent_period"]), (60000, "month"))
        self.assertIs(row["has_nds"], False)
        self.assertEqual(row["vat_diagnostic"]["source"], "price")

    def test_avito_adjacent_description_is_not_a_unit_or_a_price_label(self):
        html = """<h1 itemprop="name">Офис, 75 м²</h1>
            <span data-marker="item-view/item-price">60 000 ₽</span>
            <div itemprop="description"><span>в год</span> без НДС</div>"""
        row = avito._detail(html, "rent", "https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_123")
        self.assertIsNone(row["rent_period"])
        self.assertIs(row["has_nds"], False)
        self.assertEqual(row["vat_diagnostic"]["source"], "description")

    def test_cian_matching_total_keeps_explicit_structured_period(self):
        for label, price, period in (("45 000 ₽ без НДС", 45000, "month"), ("45 000 ₽/год", 45000, "year"),
                                     ("50 000 ₽", 50000, None), ("45 000 ₽/м²", 45000, None)):
            with self.subTest(label=label):
                row = cian_public.detail(card(offer(), extra=f'<span data-testid="price-amount">{label}</span>'), "rent")
                self.assertEqual(row.get("rent_period"), period)
                self.assertEqual(row["price"], price)

    def test_vat_negations_and_uncertainty(self):
        for text, value in (("Ставка включает в себя НДС!", True), ("Цена с учётом НДС", True),
                            ("Цена не включает НДС", False), ("Платежи не включают в себя НДС", False),
                            ("Не включая НДС", False), ("Цена без учёта НДС", False),
                            ("Аренда + НДС 5%", False), ("Возможна оплата с НДС", None),
                            ("НДС 5% включён", True), ("НДС 20 % не включён", False),
                            ("Ставка+НДС", False), ("Цена без НДС, возможен торг", False),
                            ("Не с НДС", None), ("НДС 5%", None), ("Без НДС или с НДС", None)):
            with self.subTest(text=text):
                self.assertIs(parse_vat(text), value)

    def test_conflict_inside_one_field_stops_fallback_to_description(self):
        row = {"description": "Ставка с НДС"}
        apply_vat(row, [("налог", "С НДС; без НДС")])
        self.assertIsNone(row["has_nds"])
        self.assertEqual(row["vat_diagnostic"]["status"], "conflict")

    def test_cian_json_and_public_vat_agree_on_conflict_and_priority(self):
        data = offer(bargainTerms={"vatType": "included", "vatIncluded": False},
                     fullUrl="https://tomsk.cian.ru/rent/commercial/123/")
        for row in (cian._record(data, "rent"), cian_public.detail(card(data), "rent")):
            self.assertIsNone(row["has_nds"])
            self.assertEqual(row["vat_diagnostic"]["status"], "conflict")
        explicit = cian_public.detail(card(data, facts=fact("Налог", "Цена не включает НДС")), "rent")
        self.assertIs(explicit["has_nds"], False)

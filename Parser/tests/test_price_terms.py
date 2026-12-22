"""Цена и НДС из отдельных блоков карточки, без запросов к площадкам."""
from pathlib import Path
import unittest
from unittest.mock import patch

from rema_parser import avito, cian, cian_public, ru09
from rema_parser.records import _number_and_unit, parse_price, parse_price_block
from rema_parser.vat import apply_vat, parse_vat
from tests.test_avito import URL as AVITO_URL
from tests.test_cian import card, fact, offer


RU09_CARD = (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
RU09_PRICE = "1 200 руб. за м<sup>2</sup> в год"


def price_rows(price):
    body = RU09_CARD.replace(RU09_PRICE, price)
    for engine in (ru09.etree, None):
        with patch.object(ru09, "etree", engine):
            row = ru09._read_card(ru09.new_record("123"), body)
        yield f"ru09 fast={bool(engine)}", row
    html = f'<h1 itemprop="name">Офис, 75 м²</h1><span data-marker="item-view/item-price">{price}</span>'
    yield "avito", avito._detail(html, "rent", AVITO_URL)
    yield "cian", cian_public.detail(card(offer(), extra=f'<span data-testid="price-amount">{price}</span>'), "rent")


class PriceTermsTests(unittest.TestCase):
    def test_grouped_numbers_are_validated_before_removing_spaces(self):
        self.assertEqual(_number_and_unit("1\u202f250, 5 м²"), (1250.5, "м²"))
        self.assertEqual(parse_price("1\xa0200\u202f000 ₽")["price"], 1_200_000)
        for area in ("75 60 м²", "75,6 75 м²"):
            self.assertIsNone(_number_and_unit(area)[0])
        for value in ("1 20 000 ₽", "90 000 70 000 ₽", "10 000 000 000 000 ₽"):
            self.assertEqual(parse_price(value), {}, value)

    def test_parentheses_qualify_the_amount_or_give_a_separate_rate(self):
        for value in ("1 200 ₽ (за м² в месяц)", "1 200 ₽/мес. (за 1 кв. м)",
                      "1 200 ₽ / кв.м. (в месяц)", "1 200 ₽ (без НДС) за м² в месяц",
                      "1 200 ₽ с НДС (за 1 кв м в месяц)", "1 200 ₽ (за м² с НДС) в месяц",
                      "1 200 ₽ (за м²) (в месяц)", "1 200 ₽ (за м²) в месяц с НДС"):
            with self.subTest(value=value):
                self.assertEqual(parse_price_block(value), dict(price=1200, price_basis="per_sqm", rent_period="month"))
        self.assertEqual(parse_price_block("300 000 ₽ (за 1 га в год)"),
                         dict(price=30, price_basis="per_sqm", rent_period="year"))
        self.assertEqual(parse_price_block("90 000 ₽ (в месяц) (с НДС) (14 400 ₽/м²/год)"),
                         dict(price=90000, price_basis="total", rent_period="month",
                              source_price_per_m2=14400, source_price_per_m2_rent_period="year"))
        for label in ("торг возможен", "без комиссии", "коммунальные платежи включены"):
            self.assertEqual(parse_price_block(f"70 000 ₽ ({label})"), parse_price("70 000 ₽"))
        self.assertEqual(parse_price_block("70 000 ₽ (1 000 ₽/м²).")["source_price_per_m2"], 1000)
        for value in ("1 200 ₽ (за сутки)", "1 200 ₽/мес. (в год)", "1 200 ₽ (за 2 м²)",
                      "1 200 ₽ (за м²", "10 000 ₽ (500 ₽/м²) (600 ₽/м²)", "1 200 ₽ (1 000 ₽)", "12 (500) руб."):
            self.assertEqual(parse_price_block(value), {}, value)

    def test_old_amount_and_tax_are_excluded_from_all_three_sources(self):
        for old in ("<s>90 000</s>", "<del>90 000 ₽ без НДС</del>", "<strike>90 000 ₽</strike>"):
            price = old + " <b>70 000 ₽/мес. с НДС</b>"
            for name, row in price_rows(price):
                with self.subTest(source=name, old=old):
                    self.assertEqual((row.get("price"), row.get("rent_period")), (70000, "month"))
                    self.assertIs(row.get("has_nds"), True)
                    self.assertEqual(row["vat_diagnostic"]["source"], "price")

    def test_parenthesized_rate_is_not_divided_by_area_a_second_time(self):
        for name, row in price_rows("1 200 ₽ (за м<sup>2</sup> в месяц)"):
            with self.subTest(source=name):
                self.assertEqual((row.get("price"), row.get("price_basis"), row.get("rent_period")),
                                 (1200, "per_sqm", "month"))
                self.assertIsNone(row["price_per_m2"])
                self.assertEqual(row["source_price_per_m2"], 1200)

    def test_ru09_label_after_price_and_crossed_out_wrapper(self):
        old = '<s><div class="realty_detail_price">90 000 ₽/мес. с НДС</div></s>'
        for label in ("(за м²) в месяц", "(за м<sup>2</sup> в месяц)", "<span>(за м²)</span> (в месяц)"):
            body = RU09_CARD.replace(f'<div class="realty_detail_price inline">{RU09_PRICE}</div>',
                                     old + f'<div class="realty_detail_price">1 200 ₽</div>{label} (без НДС)')
            for engine in (ru09.etree, None):
                with self.subTest(label=label, engine=engine), patch.object(ru09, "etree", engine):
                    row = ru09._read_card(ru09.new_record("123"), body)
                    self.assertEqual((row["price"], row["price_basis"], row["rent_period"]), (1200, "per_sqm", "month"))
                    self.assertIs(row["has_nds"], False)

    def test_avito_split_area_and_period_in_either_order(self):
        for label in ("<span>за м<sup>2</sup></span><span>в месяц</span>",
                      "<span>в месяц</span><span>за м²</span>", "за м² <span>в месяц</span>"):
            html = ('<h1 itemprop="name">Офис, 75 м²</h1>'
                    '<span data-marker="item-view/item-price">1 200 ₽</span>' + label + '<span>+ НДС</span>')
            with self.subTest(label=label):
                row = avito._detail(html, "rent", AVITO_URL)
                self.assertEqual((row["price"], row["price_basis"], row["rent_period"]), (1200, "per_sqm", "month"))
                self.assertIs(row["has_nds"], False)

    def test_short_rent_period_after_amount_cannot_be_dropped(self):
        for label in ("/сутки", "за час", "(в неделю)", "посуточно"):
            avito_html = ('<h1 itemprop="name">Офис, 75 м²</h1>'
                          f'<span data-marker="item-view/item-price">1 200 ₽</span><span>{label}</span>')
            cian_html = ('<div data-name="PriceInfo"><span data-testid="price-amount">1 200 ₽</span>'
                         f'<span>{label}</span></div>')
            with self.subTest(label=label):
                self.assertIsNone(avito._detail(avito_html, "rent", AVITO_URL).get("price"))
                self.assertIsNone(cian_public.detail(card(offer(bargainTerms={}), extra=cian_html), "rent").get("price"))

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
        for price in ("85 000 ₽/мес. с НДС (12 000 ₽/м²/год)",
                      "85 000 ₽/мес. (с НДС) (12 000 ₽/м²/год)"):
            body = RU09_CARD.replace(RU09_PRICE, price).replace("НДС включен.", "Без НДС.")
            for engine in (ru09.etree, None):
                with self.subTest(price=price, engine=engine), patch.object(ru09, "etree", engine):
                    row = ru09._read_card(ru09.new_record("123"), body)
                    self.assertEqual((row["price"], row["price_basis"], row["rent_period"]), (85000, "total", "month"))
                    self.assertEqual((row["source_price_per_m2"], row["source_price_per_m2_rent_period"]), (12000, "year"))
                    self.assertIs(row["has_nds"], True)
                    self.assertEqual(row["vat_diagnostic"]["source"], "price")

    def test_ru09_sale_section_excludes_tenants_vat_when_navigation_is_missing(self):
        html = RU09_CARD.replace("НДС включен.", "Арендатор платит 200 000 руб. + НДС.")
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

"""Локальные карточки Циана в форматах JSON и HTML."""
import json
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from rema_parser import cian, cian_public as public
from rema_parser.records import SourceError
from tests.test_cian import card, fact, offer


URL = "https://tomsk.cian.ru/rent/commercial/123/"


def state(data):
    return '<script type="application/json">' + json.dumps(data, ensure_ascii=False) + '</script>'


class CianRegressionTests(unittest.TestCase):
    def test_building_area_must_not_replace_the_offered_unit(self):
        item = offer(totalArea=34.7, fullUrl=URL, building={"totalArea": 1000})
        for facts in (fact("Площадь", "34,7 м²"), "", fact("Площади", "30 – 34,7 м²")):
            row = public.detail(card(item, facts=facts + fact("Общая площадь", "1 000 м²")), "rent")
            self.assertEqual(row["area_m2"], 34.7)
        data = {"offer": item, "sidebar": [{"title": "Общая площадь", "value": "1000 м²"}]}
        self.assertEqual(cian._record(data, "rent")["area_m2"], 34.7)
        row = public.detail(card(facts=fact("Площадь", "404 м²") + fact("Общая площадь", "2500 м²")), "rent")
        self.assertEqual(row["area_m2"], 404)

    def test_address_review_sees_html_when_json_has_no_address(self):
        extra = '<div data-name="AddressContainer">Томск, ул. Мира, 12</div>'
        row = public.detail(card(offer(geo={}), extra=extra), "rent")
        status, _, evidence = row["_address_review"]
        self.assertEqual(status, "partial")
        self.assertEqual(evidence["address_raw"], "Томск, ул. Мира, 12")
        self.assertEqual((row["street"], row["house_number"]), ("Мира", "12"))

    def test_public_card_merges_facts_before_processing_description_once(self):
        data = {"offer": offer(fullUrl=URL, description="С НДС. Охрана: Да",
                               features=[{"features": [{"label": "Налог", "value": "Без НДС"}]}]),
                "factoids": [{"title": "Охрана", "value": False}]}
        with patch.object(public, "description_fields", wraps=public.description_fields) as parse:
            row = public.detail(card(extra=state(data)), "rent")
            parse.assert_called_once()
        for result in (row, cian._record(data, "rent")):
            self.assertIs(result["has_nds"], False)
            self.assertIs(result["has_security"], False)
            self.assertEqual(result["cian_explicit_facts"], {"налог": "Без НДС", "охрана": "Нет"})

    def test_flat_json_is_read_once_and_nested_offer_remains_preferred(self):
        flat = offer(totalArea=82)
        for data, expected in ((flat, 82), ([flat, {"offer": offer()}], 75)):
            with self.subTest(expected=expected), patch.object(public, "_json_values", wraps=public._json_values) as read:
                row = public.detail(card(extra=state(data)), "rent")
                self.assertEqual(row["area_m2"], expected)
                read.assert_called_once()

    def test_land_area_from_description_keeps_its_own_unit(self):
        url = "https://tomsk.cian.ru/sale/suburban/123/"
        item = dict(id=123, fullUrl=url, category="landSale", description="Площадь участка: 1.5 га")
        rows = (public.detail(card(item, url=url), "sale", kind="land"), cian._record(item, "sale", kind="land"))
        for row in rows:
            self.assertEqual((row["area_m2"], row["area_unit_raw"]), (15000, "га"))
        item["landArea"] = 10
        self.assertEqual(public.detail(card(item, url=url), "sale", kind="land")["area_m2"], 1000)

    def test_monthly_total_does_not_replace_explicit_annual_rate(self):
        terms = {"priceRur": 12000, "priceType": "squareMeter", "period": "year"}
        item = offer(fullUrl=URL, bargainTerms=terms)
        html = card(item, extra='<span data-testid="price-amount">75 000 ₽ в месяц</span>')
        for row in (public.detail(html, "rent"), cian._record(dict(item, priceTotalPerMonthRur=75000), "rent")):
            self.assertEqual((row["price"], row["price_per_m2"], row["rent_period"]), (75000, 1000, "month"))
            self.assertEqual((row["source_price_per_m2"], row["source_price_per_m2_rent_period"]), (12000, "year"))

    def test_rate_without_period_only_inherits_period_of_matching_rate(self):
        item = offer(pricePerUnitAreaPerYearRur=7200)
        for label, expected in (("7 200 ₽", "year"), ("6 000 ₽", None), ("7 200 ₽/мес.", "month")):
            with self.subTest(label=label):
                row = public.detail(card(item, facts=fact("Цена за метр", label)), "rent")
                self.assertEqual(row["source_price_per_m2_rent_period"], expected)

    def test_split_price_and_numeric_metadata_keep_visible_currency_and_period(self):
        for amount in ('<span itemprop="price" content="45000">45 000 ₽</span>',
                       '<span data-testid="price-amount">45 000 ₽</span>'):
            html = card(offer(bargainTerms={}), extra=f'<div data-name="PriceInfo">{amount} в месяц</div>')
            row = public.detail(html, "rent")
            self.assertEqual((row.get("price"), row.get("rent_period")), (45000, "month"))
        for label, expected in (("45 000 ₽/год", "year"), ("45 000 ₽/м²/год", None), ("50 000 ₽/год", None)):
            with self.subTest(label=label):
                extra = state({"offer": offer(bargainTerms={}), "offerPrice": label})
                row = public.detail(card(extra=extra + '<span data-testid="price-amount">45 000 ₽</span>'), "rent")
                self.assertEqual(row.get("rent_period"), expected)

    def test_recommendations_cannot_change_the_current_offer(self):
        for marker in ('data-name="CardComponent"', 'data-name="CommercialOfferCard"',
                       'data-name="Recommendations"', 'data-name="SimilarOffers"', 'data-testid="recommendations"'):
            other = f"""<article {marker}>
                <span data-testid="price-amount">1 000 ₽/мес. с НДС</span>
                <dl>{fact("Площадь", "99 м²")}{fact("Этаж", "9 из 10")}</dl>
                <a href="tel:79000000000">Позвонить</a><div itemprop="description">Чужое описание</div>
                <time itemprop="datePublished" datetime="2020-01-01"></time></article>"""
            with self.subTest(marker=marker):
                row = public.detail(card(offer(), extra=other), "rent")
                self.assertEqual((row["price"], row["area_m2"], row["floor"], row["floors_total"]), (45000, 75, 2, 5))
                for key in ("seller_phone", "date_published", "description", "has_nds"):
                    self.assertIsNone(row.get(key), key)

    def test_only_the_containing_price_block_can_supply_the_area_unit(self):
        extra = """<div data-name="PriceInfo">1 200 ₽/год без НДС</div>
            <div data-name="PriceInfo"><span data-testid="price-amount">1 200 ₽</span>
            <span>за м<sup>2</sup></span><span>в месяц с НДС</span>
            <div>Другие валюты: 18 $</div></div>"""
        row = public.detail(card(offer(), extra=extra), "rent")
        self.assertEqual((row["price"], row["price_basis"], row["rent_period"]), (1200, "per_sqm", "month"))
        self.assertEqual(row["source_price_per_m2"], 1200)
        self.assertIsNone(row["price_per_m2"])
        self.assertIs(row["has_nds"], True)

    def test_parenthesized_rate_respects_explicit_rate_and_its_own_period(self):
        extra = """<div data-name="PriceInfo"><span data-testid="price-amount">75 000 ₽/мес.</span>
            <span>(12 000 ₽ за м² в год)</span></div>"""
        for facts, expected in (("", (12000, "year")), (fact("Цена за метр", "1 010 ₽/мес."), (1010, "month"))):
            with self.subTest(facts=facts):
                row = public.detail(card(offer(), facts=facts, extra=extra), "rent")
                self.assertEqual((row["price"], row["rent_period"], row["price_per_m2"]), (75000, "month", 1000))
                self.assertEqual((row["source_price_per_m2"], row["source_price_per_m2_rent_period"]), expected)

    def test_crossed_out_prices_and_vat_are_ignored_without_changing_the_archive(self):
        extra = """<del><span data-testid="price-amount">90 000 ₽ с НДС</span></del>
            <div data-name="PriceInfo"><s>85 000 ₽ с НДС</s>
            <span data-testid="price-amount"><strike>80 000 ₽ с НДС</strike>75 000 ₽</span> в месяц без НДС</div>
            <div data-name="Description">Офис <del>с ремонтом</del></div>
            <aside data-name="SimilarOffers">Другие объявления</aside>"""
        soup = BeautifulSoup(card(offer(), extra=extra), "html.parser")
        before = str(soup)
        row = public.detail(soup, "rent")
        self.assertEqual((row["price"], row["rent_period"]), (75000, "month"))
        self.assertIs(row["has_nds"], False)
        self.assertEqual(row["description"], "Офис с ремонтом")
        self.assertEqual(str(soup), before)

    def test_empty_label_does_not_steal_the_next_value(self):
        row = public.detail(card(offer(), facts="<dt>Охрана</dt><dt>Вход</dt><dd>Нет</dd>"), "rent")
        self.assertIsNone(row.get("has_security"))

    def test_malformed_optional_blocks_and_empty_facts_cannot_erase_values(self):
        item = offer(ceilingHeight=3.5, electricityPower=25, inputType={}, building={
            "houseMaterialType": "brick", "ceilingHeight": "уточняйте", "heatingType": ["central"]},
            features=1, sidebar=True)
        data = {"offer": item, "features": [{"features": 1}],
                "factoids": [{"title": "Охрана", "value": " "}, {"title": "Парковка", "value": {}}]}
        labels = fact("Охрана", "Нет") + fact("Выделенная мощность", "кВт")
        row = public.detail(card(facts=labels, extra=state(data)), "rent")
        self.assertEqual((row["wall_material"], row["ceiling_height_m"], row["power_kw"]), ("Кирпич", 3.5, 25))
        self.assertIs(row["has_security"], False)
        self.assertNotIn("парковка", row["cian_explicit_facts"])

    def test_publication_date_in_tomsk_agrees_with_epoch(self):
        stamp = "2026-03-16T19:00:00Z"
        row = public.detail(card(offer(publicationDate=stamp)), "rent")
        self.assertEqual(str(row["date_published"]), "2026-03-17")
        self.assertEqual(row["date_published"], public._date(1773687600))
        self.assertEqual(str(public._date("2026-03-16")), "2026-03-16")

    def test_agent_rejects_mismatched_offer_id_and_non_public_urls(self):
        for url in (URL.replace("123", "999"), URL.replace("://", "://user@"), URL.replace(".ru/", ".ru:8000/")):
            with self.subTest(url=url), self.assertRaises(SourceError):
                cian._record(offer(fullUrl=url), "rent")

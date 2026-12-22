"""Повторный разбор обезличенных мини-страниц."""
import unittest
from unittest.mock import patch

from rema_parser.page_sample import extract, parse
from rema_parser.records import SourceError
from tests.test_cian import card, fact, offer
from tests.test_price_terms import RU09_CARD, RU09_PRICE


class PageSampleTests(unittest.TestCase):
    def replay(self, source, html, kind="commercial", operation="rent"):
        sample = extract(source,html,kind,operation)
        for hidden in ("https:", "href=", "src=", "onclick=", "<script", "999999", "+7", "1234567890",
                       "@", "продавец", "тайна", "томск", "ленина", "почта", "кадастровый", "светлана"):
            self.assertNotIn(hidden,sample.casefold())
        with patch("requests.sessions.Session.request",side_effect=AssertionError("сетевая операция")):
            row = parse(source,sample,kind,operation)
        self.assertEqual(row["external_id"],"123")
        self.assertEqual(row["operation_kind"],operation)
        self.assertFalse(row.get("description"))
        self.assertFalse(row.get("seller_name"))
        return row

    def test_ru09_skip_ads_and_address(self):
        row = self.replay("ru09",RU09_CARD)
        self.assertEqual((row["price"],row["price_basis"],row["area_m2"],row["rent_period"]),
                         (1200,"per_sqm",75.6,"year"))
        html = RU09_CARD.replace(RU09_PRICE,"<del>999999 руб.</del> 70 тыс. ₽/мес.")
        self.assertEqual(self.replay("ru09",html)["price"],70000)

    def test_ru09_land(self):
        html = ('<table><tr class="realty_detail_attr"><td>Площадь участка</td><td>12 сот.</td></tr></table>'
                '<div class="realty_detail_price">1 млн руб.</div>')
        row = self.replay("ru09",html,"land","sale")
        self.assertEqual((row["area_m2"],row["price"]),(1200,1000000))

    def test_avito_title_and_units(self):
        html = ('<h1 itemprop="name">Участок 12,5 сот. (СНТ, ДНП)</h1>'
                '<div data-marker="item-view/item-description">Светлана, звонить +71234567890</div>'
                '<span data-marker="item-view/item-price" onclick="тайна()">1 000 ₽</span>'
                '<span>за сотку в год</span><a href="https://example.test/">продавец</a>')
        row = self.replay("avito",html,"land")
        self.assertEqual((row["price"],row["area_m2"],row["rent_period"]),(10,1250,"year"))

    def test_avito_filter_and_stale_price(self):
        html = ('<h1 itemprop="name">Тайна</h1>'
                '<ul data-marker="item-view/item-params"><li>Площадь: 75 м²</li>'
                '<li>Кадастровый номер: 70:21:123456:4</li><li>Почта: priv@example.test</li></ul>'
                '<del data-marker="item-view/item-price">999999 ₽</del>'
                '<span data-marker="item-view/item-price">1 500 ₽/м²/мес.</span>')
        row = self.replay("avito",html)
        self.assertEqual((row["price"],row["area_m2"],row["rent_period"]),(1500,75,"month"))

    def test_cian_no_original_id_or_hydration_attributes(self):
        data = offer(id=999999,description="тайна",agent={"name":"Светлана"},
                     bargainTerms={"currency":"rub","price":43000,"paymentPeriod":"month",
                                   "account":"1234567890"})
        html = card(data,title="Ленина 8",url="https://tomsk.cian.ru/rent/commercial/999999/")
        row = self.replay("cian",html)
        self.assertEqual((row["price"],row["area_m2"],row["rent_period"]),(43000,75,"month"))

    def test_cian_visible_price_and_land(self):
        data = {"id":123,"category":"commercialLandSale","land":{"area":2,"areaUnitType":"hectare"}}
        html = card(data,extra='<div data-name="PriceInfo"><span data-testid="price-amount">4 млн ₽</span></div>',
                    facts=fact("Цена за сотку","20 000 ₽"),url="https://tomsk.cian.ru/sale/commercial/123/")
        row = self.replay("cian",html,"land","sale")
        self.assertEqual((row["area_m2"],row["price"],row["source_price_per_m2"]),(20000,4000000,200))

    def test_fallbacks_and_injections(self):
        for text in ("+7 (123) 456 78 90", "8 123 456 78 90", "1234567890 ₽", "тайна@example.com",
                     "<span>Томск, Ленина 1</span>", "https://example.test", "тайна", "90 руб. почта"):
            with self.subTest(text=text):
                row = self.replay("ru09",RU09_CARD.replace(RU09_PRICE,text))
                self.assertIsNone(row.get("price"))
        with self.assertRaises(SourceError):
            parse("avito",extract("avito","<html></html>","commercial","sale"),"commercial","sale")
        with self.assertRaises(ValueError):
            extract("other","<html></html>","land","sale")

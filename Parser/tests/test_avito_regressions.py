"""Контроль извлечения полей из сохранённых карточек Авито, без сети."""
from datetime import datetime, timezone
import unittest

from rema_parser import avito
from tests.test_avito import URL, html


def price_block(amount="8 500 000", suffix="за всё"):
    return f"""<div><div data-marker="item-view/item-price-container">
        <span data-marker="item-view/item-price">{amount}<span> ₽ </span></span>
        <span>{suffix}</span></div><div></div></div>"""


class AvitoRegressionTests(unittest.TestCase):
    def test_expired_recommended_item_cannot_confirm_removal(self):
        body = '<h1>Страница временно недоступна</h1><article data-marker="item"><p>Объявление истекло</p></article>'
        self.assertFalse(avito.expired_page(body))
        self.assertTrue(avito.expired_page("<p>Объявление истекло</p>"))

    def test_publication_date_uses_tomsk_calendar_day(self):
        body = html() + '<time datetime="2026-03-16T19:00:00Z"></time>'
        self.assertEqual(str(avito._detail(body, 'sale', URL)['date_published']), '2026-03-17')

    def test_sidebar_rate_is_separate_from_computed_rate(self):
        main = html().replace('60 м²', '60,5 м²') + price_block() + '<p>Позвонить</p>'
        rate = '<div><p><span>140 496 ₽ за м<sup>2</sup></span></p></div>'
        for sidebar in (price_block() + rate, price_block().replace('<div></div>', rate)):
            with self.subTest(sidebar=sidebar):
                row = avito._detail(main + sidebar, 'sale', URL)
                self.assertEqual(row['price'], 8_500_000)
                self.assertEqual(row['price_per_m2'], 140_495.87)
                self.assertEqual(row['source_price_per_m2'], 140_496)

    def test_sidebar_rate_preserves_its_own_rent_period(self):
        body = (html() + price_block("60 000", "в месяц")
                + '<div><span>12 000 ₽ за м² в год</span></div>')
        row = avito._detail(body, 'rent', URL)
        self.assertEqual((row['price'], row['rent_period']), (60_000, 'month'))
        self.assertEqual((row['source_price_per_m2'], row['source_price_per_m2_rent_period']),
                         (12_000, 'year'))

    def test_other_prices_cannot_supply_a_rate(self):
        for extra in (
            '<div itemprop="description">500 ₽/м²</div>',
            '<div data-marker="recommendations"><span>500 ₽/м²</span></div>',
            price_block('1 000') + '<div>500 ₽/м²</div>',
            '<div data-marker="recommendations">' + price_block() + '<div>500 ₽/м²</div></div>',
        ):
            with self.subTest(extra=extra):
                row = avito._detail(html() + price_block() + extra, 'sale', URL)
                self.assertIsNone(row['source_price_per_m2'])

    def test_adjacent_recommendation_is_neither_a_rate_nor_a_suffix(self):
        amount = '<span data-marker="item-view/item-price">60 000 ₽</span>'
        for label in ('в год + НДС', '500 ₽/м²', 'за м²'):
            with self.subTest(label=label):
                row = avito._detail(html() + amount + f'<div data-marker="recommendations">{label}</div>',
                                    'rent', URL)
                self.assertEqual(row['price_basis'], 'total')
                self.assertIsNone(row['source_price_per_m2'])
                self.assertIsNone(row['rent_period'])
                self.assertIsNone(row['has_nds'])

    def test_adjacent_other_fields_cannot_supply_a_rate(self):
        price = '<div><span data-marker="item-view/item-price">60 000 ₽</span></div>'
        for attrs in ('data-marker="item-view/item-params"', 'itemprop="address"'):
            with self.subTest(attrs=attrs):
                body = html() + price + f'<div {attrs}><div>500 ₽ за м²</div></div>'
                row = avito._detail(body, 'rent', URL)
                self.assertEqual(row['price'], 60000)
                self.assertIsNone(row['source_price_per_m2'])

    def test_type_from_last_breadcrumb_only_when_known_and_same_listing(self):
        path = [{'name': 'Продам'}, {'name': 'Торговое помещение'}]
        row = avito._detail(html(breadcrumbs=path), 'sale', URL)
        self.assertEqual((row['object_type_raw'], row['object_type']), ('Торговое помещение', 'Торговля'))
        for body in (html(identifier=456, breadcrumbs=path), html(breadcrumbs=path[:-1]),
                     html(breadcrumbs={'name': 'Склад'})):
            self.assertIsNone(avito._detail(body.replace("Офис,", "Объект,"), 'sale', URL)['object_type'])
        explicit = '<ul data-marker="item-view/item-params"><li>Тип помещения: Склад</li></ul>'
        self.assertEqual(avito._detail(html(breadcrumbs=path) + explicit, 'sale', URL)['object_type'], 'Склад')

    def test_exact_title_type_requires_matching_area_and_operation(self):
        self.assertEqual(avito._detail(html(), "sale", URL)["object_type"], "Офис")
        self.assertEqual(avito.title_type("Продам торговое помещение, 60.5 м²", "sale", 60.5), "Торговля")
        self.assertIsNone(avito.title_type("Офис, 75 м²", "rent", 60))
        self.assertIsNone(avito.title_type("Сдам офис, 60 м²", "sale", 60))
        self.assertIsNone(avito.title_type("Склад или офис", "rent", 60))

    def test_recommendations_do_not_override_own_fields(self):
        unrelated = """<div data-marker="recommendations">
            <time datetime="2001-01-01"></time><span data-marker="item-price">999 ₽</span>
            <div itemprop="description">Без НДС</div>
            <div itemprop="address">Томск, ул. Кирова, 1</div></div>"""
        own = """<div data-marker="item-view/item-description">С НДС</div>
            <div id="item-view-address"><span>Томск, ул. Мира, 10</span></div>"""
        row = avito._detail(unrelated + html() + own + price_block(), 'sale', URL,
                            checked_at=datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(str(row['date_published']), '2026-11-19')
        self.assertEqual(row['price'], 8_500_000)
        self.assertEqual(row['description'], 'С НДС')
        self.assertTrue(row['has_nds'])
        self.assertEqual(row['address_raw'], 'Томск, ул. Мира, 10')

    def test_first_unrelated_map_does_not_hide_own_pin(self):
        def pin(identifier, lat, lon):
            return (f'<div data-marker="item-map-wrapper" data-item-id="{identifier}" '
                    f'data-map-lat="{lat}" data-map-lon="{lon}"></div>')
        body = html() + pin(456, 56, 83) + pin(123, 123, 84) + pin(123, 56.5, 84.9)
        row = avito._detail(body, 'sale', URL)
        self.assertEqual((row['latitude'], row['longitude']), (56.5, 84.9))

    def test_area_rounded_to_zero_or_overflowed_cannot_reach_storage(self):
        url = 'https://www.avito.ru/tomsk/zemelnye_uchastki/uchastok_123'
        for area in ('0,001 м²', '9' * 308 + ' га'):
            with self.subTest(area=area), self.assertRaises(avito.SourceError):
                avito._detail(f'<h1 itemprop="name">Участок, {area}</h1>', 'sale', url, kind='land')


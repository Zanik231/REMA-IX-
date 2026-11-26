import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from rema_parser import cian, cian_public as public
from rema_parser.records import SourceError


def card(offer=None, facts="", extra="", title="Офис 75 м²", url="https://tomsk.cian.ru/rent/commercial/123/"):
    state = '' if offer is None else '<script>window._cianConfig.push(' + json.dumps({
        "key": "offer", "value": {"offer": offer}}, ensure_ascii=False) + ');</script>'
    return f'<html><link rel="canonical" href="{url}"><h1>{title}</h1>{state}<dl>{facts}</dl>{extra}</html>'


def fact(label, value):
    return f'<dt>{label}</dt><dd>{value}</dd>'


def offer(**changes):
    result = {"id": 123, "category": "officeRent", "totalArea": "75", "floorNumber": 2,
              "building": {"floorsCount": 5, "buildYear": 2001},
              "bargainTerms": {"price": 45000, "currency": "rur", "paymentPeriod": "month"},
              "geo": {"address": [{"type": "region", "name": "Томская область"},
                                  {"type": "location", "name": "Томск"},
                                  {"type": "street", "name": "Мира"},
                                  {"type": "house", "name": "12/1"}],
                      "coordinates": {"lat": 56.5, "lng": 84.9}}}
    result.update(changes)
    return result


class CianTests(unittest.TestCase):
    def test_structured_card_preserves_price_address_and_building(self):
        row = public.detail(card(offer()), 'rent')
        expected = dict(external_id='123', source='Циан', floor=2, floors_total=5,
                        building_year=2001, area_m2=75, price=45000, price_per_m2=600,
                        rent_period='month', settlement='Томск', street='Мира',
                        house_number='12/1', latitude=56.5, longitude=84.9)
        for key, value in expected.items():
            self.assertEqual(row[key], value, key)

    def test_explicit_facts_and_false_values(self):
        facts = ''.join(fact(key, value) for key, value in {
            'Высота потолков': '3,2 м', 'Выделенная мощность': '15 кВт',
            'Нагрузка на пол': '2 т/м²', 'Охрана': 'Нет', 'Вход': 'Отдельный',
            'НДС': 'Без НДС', 'Материал стен': 'Кирпич', 'Ремонт': 'Косметический ремонт',
            'Кадастровый номер': '70:21:010002:123', 'Отопление': 'Центральное',
            'Парковка': 'Наземная', 'МАП': '50 000 ₽', 'Тип сделки': 'Прямая аренда',
            'Дата публикации': '2026-11-20',
        }.items())
        row = public.detail(card(offer(), facts, '<div data-name="Description">Без изменения текста.</div>'), 'rent')
        expected = dict(ceiling_height_m=3.2, power_kw=15, floor_load_t_m2=2,
                        has_security=False, has_separate_entrance=True, has_nds=False,
                        wall_material='Кирпич', finish_state='в хорошем состоянии',
                        monthly_income=50000, cadastral_number='70:21:010002:123')
        for key, value in expected.items():
            self.assertEqual(row[key], value, key)
        self.assertEqual(str(row['date_published']), '2026-11-20')
        self.assertEqual(row['engineering'], 'отопление: Центральное')
        self.assertEqual(row['description'], 'Без изменения текста.')

    def test_dom_card_without_state(self):
        row = public.detail(card(facts=fact('Общая площадь', '75 м²') + fact('Этаж', '2 из 5'),
                                 extra='<div data-testid="price-amount">45 000 ₽/мес.</div>'), 'rent')
        self.assertEqual((row['area_m2'], row['floor'], row['floors_total'], row['price']), (75, 2, 5, 45000))

    def test_no_inference_from_description(self):
        row = public.detail(card(offer(), extra='<div data-name="Description">Охрана, 100 кВт, потолки 6 м</div>'), 'rent')
        self.assertIsNone(row.get('has_security'))
        self.assertIsNone(row.get('power_kw'))
        self.assertIsNone(row.get('ceiling_height_m'))

    def test_unknown_units_not_guessed(self):
        row = public.detail(card(offer(), fact('Высота потолков', '320 см') + fact('Выделенная мощность', '380 В')), 'rent')
        self.assertIsNone(row.get('ceiling_height_m'))
        self.assertIsNone(row.get('power_kw'))

    def test_unknown_currency_and_period_not_guessed(self):
        row = public.detail(card(offer(bargainTerms={"price": 100, "currency": "usd"})), 'rent')
        self.assertIsNone(row.get('price'))
        row = public.detail(card(offer(bargainTerms={"price": 100, "currency": "rub"})), 'rent')
        self.assertIsNone(row.get('rent_period'))

    def test_annual_sqm_price(self):
        row = public.detail(card(offer(bargainTerms={"priceRur": 1200, "priceType": "forMeter", "paymentPeriod": "year"})), 'rent')
        self.assertEqual((row['source_price_per_m2'], row['price_basis'], row['rent_period']), (1200, 'per_sqm', 'year'))
        self.assertIsNone(row['price_per_m2'])

    def test_land_hectares(self):
        url = 'https://tomsk.cian.ru/sale/suburban/123/'
        row = public.detail(card({"id": 123, "category": "landSale", "landArea": 10},
                                 facts=fact('Площадь участка', '1,5 га'), url=url, title='Участок 1,5 га'), 'sale', kind='land')
        self.assertEqual((row['area_m2'], row['area_unit_raw']), (15000, 'га'))

    def test_residential_offer_not_land(self):
        row = public.detail(card({"id": 123, "category": "houseSale", "totalArea": 80},
                                 url='https://tomsk.cian.ru/sale/suburban/123/'), 'sale', kind='land')
        self.assertIsNone(row)

    def test_missing_area_retained_for_audit(self):
        row = public.detail(card(offer(totalArea=None)), 'rent')
        self.assertIsNone(row['area_m2'])
        self.assertTrue(row['notes'])

    def test_script_wrapper_with_js_keys(self):
        html = card().replace('</html>', '<script>window._cianConfig.push({key: "offer", value: ' +
                               json.dumps({"offer": offer()}) + '});</script></html>')
        self.assertEqual(public.detail(html, 'rent')['area_m2'], 75)

    def test_recommendation_not_used(self):
        html = card(offer(id=999, totalArea=999))
        with self.assertRaises(SourceError):
            public.detail(html, 'rent')

    def test_captcha_not_empty_success(self):
        for html in ('<js-challenge-loader/>', '<h1>Пожалуйста, пройдите проверку</h1>'):
            with self.assertRaisesRegex(SourceError, 'CAPTCHA'):
                public.catalog(html, public.BASE, 'rent', 'commercial')
            with self.assertRaises(SourceError):
                public.detail(html, 'rent')

    def test_urls_reject_external_hosts_and_credentials(self):
        for url in ('https://cian.ru.evil.test/', 'https://cian.ru@evil.test/', 'http://cian.ru/',
                    'https://user:pass@cian.ru/', 'https://cian.ru:8443/'):
            with self.assertRaises(SourceError):
                public._url(url)

    def test_redirect_to_another_card_rejected(self):
        with self.assertRaises(SourceError):
            public.detail(card(offer()), 'rent', url='https://tomsk.cian.ru/rent/commercial/999/')

    def test_catalog_limits_links_to_cards_and_paginates(self):
        html = ('<a href="/rent/commercial/999/">Recommendation</a>'
                '<article data-name="CardComponent"><a href="/rent/commercial/123/">Office</a></article>'
                '<div data-name="Pagination"><a href="?p=2">2</a></div>')
        links, more = public.catalog(html, public.BASE, 'rent', 'commercial')
        self.assertEqual(links, [('123', 'https://tomsk.cian.ru/rent/commercial/123/')])
        self.assertTrue(more)

    def test_empty_and_unknown_catalog_differ(self):
        self.assertEqual(public.catalog('<div data-name="EmptyOffers"/>', public.BASE, 'rent', 'land'), ([], False))
        with self.assertRaises(SourceError):
            public.catalog('<h1>Войдите</h1>', public.BASE, 'rent', 'commercial')

    def test_query_pagination_and_host(self):
        with patch.dict('os.environ', {'REMA_CIAN_SALE_URL': public.BASE + 'cat.php?deal_type=sale&p=9'}):
            self.assertTrue(public.search_url('commercial', 'sale', 2).endswith('deal_type=sale&p=2'))

    def test_repeat_page_fails(self):
        html = '<article data-name="CardComponent"><a href="/rent/commercial/123/">O</a></article><a rel="next"/>'
        load = lambda url, selector: (html, url)
        with patch.object(public.time, 'sleep'):
            generator = public._live_cards(load, SimpleNamespace(pages=2), 'rent', 'commercial')
            next(generator)
            with self.assertRaisesRegex(SourceError, 'повторил'):
                next(generator)

    def test_audit_retains_missing_false_and_partial_failure(self):
        def records():
            yield public.detail(card(offer(), fact('Охрана', 'Нет')), 'rent')
            raise SourceError('test failure')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audit.json'
            with self.assertRaises(SourceError):
                list(public.audit_records(records(), path))
            report = json.loads(path.read_text(encoding='utf-8'))
            self.assertFalse(report['complete'])
            self.assertEqual(report['record_count'], 1)
            self.assertEqual(report['fields']['has_security'], {'present': 1, 'missing': 0})
            self.assertEqual(report['fields']['power_kw'], {'present': 0, 'missing': 1})

    def test_default_collect_never_requires_agent_cookie(self):
        with patch.object(public, 'collect_public', return_value=iter(())) as collect:
            with tempfile.TemporaryDirectory() as directory:
                args = SimpleNamespace(cian_agent_api=False, cian_audit=str(Path(directory) / 'audit.json'))
                with patch.object(cian, '_cookie', side_effect=AssertionError('Cookie requested')):
                    self.assertEqual(list(cian.collect(args, None)), [])
            collect.assert_called_once()

    def test_saved_html_collection(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'card.html').write_text(card(offer()), encoding='utf-8')
            args = SimpleNamespace(cian_html_dir=directory, property_type='both', operation='both', pages=1, limit=1)
            self.assertEqual(len(list(public.collect_public(args))), 1)

    def test_modern_public_state_and_auth_notice(self):
        data = {"offer": offer(category="freeAppointmentObjectRent",
                               bargainTerms={"price": 900, "currency": "rur", "priceType": "squareMeter", "paymentPeriod": "monthly"},
                               phones=[{"countryCode": "+7", "number": "9000000000"}]),
                "agent": {"accountType": "agency", "companyName": "Тестовое агентство"},
                "features": [{"title": "Об объекте", "features": [
                    {"label": "Высота потолков", "value": "3 м"},
                    {"label": "Вход", "value": "Отдельный с улицы"}]}],
                "sidebar": [{"title": "Цена за метр", "value": "10 800 ₽ в год"}],
                "offerPrice": "67 500 ₽/мес.",
                "nestedScript": "window._cianConfig = {};"}
        state = json.dumps([{"key": "defaultState", "value": {"offerData": data}}], ensure_ascii=False)
        html = card(extra="<script>window._cianConfig = {}; window._cianConfig['frontend-offer-card'] = [].concat(" +
                    state + ');</script><section data-name="AuthRequiredBlock">Войти</section>')
        row = public.detail(html, 'rent')
        self.assertTrue(row['cian_auth_required'])
        self.assertEqual(row['seller_name'], 'Тестовое агентство')
        self.assertEqual(row['seller_phone'], '79000000000')
        self.assertEqual(row['object_type'], 'Нежилое')
        self.assertEqual(row['rent_period'], 'month')
        self.assertEqual((row['price'], row['price_basis']), (67500, 'total'))
        self.assertEqual(row['source_price_per_m2_rent_period'], 'year')
        self.assertEqual(row['source_price_per_m2'], 10800)
        self.assertEqual(row['ceiling_height_m'], 3)
        self.assertTrue(row['has_separate_entrance'])

    def test_modern_dom_fields_with_icons_and_dividers(self):
        html = card(extra='<div data-name="ObjectFactoidsItem"><div><img></div><div>'
                    '<span>Площадь</span><span>75 м²</span></div></div>'
                    '<li data-name="AdditionalFeatureItem"><span>Год постройки</span><span>2001</span></li>'
                    '<div data-name="OfferFactItem"><span>Налог</span><div></div><span>НДС не облагается</span></div>'
                    '<div data-name="PriceInfo"><div data-testid="price-amount">45000 ₽/мес.</div>'
                    '<div>Другие валюты: 500 $</div></div>')
        row = public.detail(html, 'rent')
        self.assertEqual(row['area_m2'], 75)
        self.assertEqual(row['price'], 45000)
        self.assertEqual(row['building_year'], 2001)
        self.assertFalse(row['has_nds'])

    def test_commercial_land_area_and_source_rate_units(self):
        data = {"id": 123, "category": "commercialLandSale", "land": {"area": 0.01, "areaUnitType": "hectare"},
                "bargainTerms": {"price": 100000, "currency": "rur"}, "pricePerUnitAreaRur": 10000000}
        html = card(data, fact('Цена за гектар', '10 000 000 ₽'), url='https://tomsk.cian.ru/sale/commercial/123/')
        row = public.detail(html, 'sale', kind='land')
        self.assertEqual(row['area_m2'], 100)
        self.assertEqual(row['source_price_per_m2'], 1000)
        self.assertIsNone(public.detail(html, 'sale', kind='commercial'))

    def test_land_rental_empty_banner(self):
        self.assertEqual(public.catalog('<div data-name="EmptyListingBanner"/>', public.BASE, 'rent', 'land'), ([], False))


if __name__ == '__main__':
    unittest.main()

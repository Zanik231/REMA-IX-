from datetime import datetime, timezone
import json
import unittest

from bs4 import BeautifulSoup
from scripts.repair_cian_fields import plan_row


class CianFieldRepairTests(unittest.TestCase):
    def fixture(self, *, logistics='парковка: Наземная Наземная', house='61с1'):
        row = dict(id_supply=1, id_profile=2, id_address=3, id_building=4, id_market_deal=5,
                   external_obj_id='123', operation_kind='rent', link_url='https://tomsk.cian.ru/rent/commercial/123/',
                   date_last=datetime(2026, 11, 29, tzinfo=timezone.utc), id_settlement=6,
                   microdistrict_or_zone=None, street='61с1 На карте', house_number=house,
                   latitude=None, longitude=None, logistics_markers=logistics,
                   engineering_infrastructure='отопление: Центральное', has_nds=True, renovation_state=None)
        offer = dict(id=123, category='officeRent', totalArea='75', floorNumber=1, conditionType='office',
                     geo={'address': [dict(type='street', name='Пушкина'), dict(type='house', name='61с1')]},
                     building=dict(heatingType='central', ventilationType='forced'))
        features = [dict(label='Парковка', value='Наземная\nНаземная'),
                    dict(label='Отопление', value='Центральное'), dict(label='Налог', value='НДС не включён')]
        state = dict(offer=offer, features=[dict(features=features)])
        soup = BeautifulSoup('<h1>Офис</h1><script type="application/json">' + json.dumps(state) + '</script>', 'lxml')
        return row, soup

    def test_plan_repairs_only_source_confirmed_fields(self):
        row, soup = self.fixture()
        plan = plan_row(row, soup)
        self.assertEqual(plan['changes']['street'], dict(old='61с1 На карте', new='Пушкина'))
        self.assertEqual(plan['changes']['logistics_markers']['new'], 'парковка: Наземная')
        self.assertIn('Вентиляция: принудительная', plan['changes']['engineering_infrastructure']['new'])
        self.assertIs(plan['changes']['has_nds']['new'], False)
        self.assertEqual(plan['changes']['renovation_state']['new'], 'office')
        self.assertEqual(plan['id_address'], 3)

    def test_manual_logistics_and_different_house_are_preserved(self):
        row, soup = self.fixture(logistics='Парковка перед отдельным входом, 5 мест', house='99')
        plan = plan_row(row, soup)
        self.assertNotIn('street', plan['changes'])
        self.assertNotIn('logistics_markers', plan['changes'])

    def test_already_correct_address_is_preserved(self):
        row, soup = self.fixture()
        row['street'] = 'Пушкина'
        self.assertNotIn('street', plan_row(row, soup)['changes'])

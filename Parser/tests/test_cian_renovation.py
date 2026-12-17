import unittest

from rema_parser.description_ai import missing_fields
from rema_parser.export import db_export_row
from rema_parser.records import STATUS_FOUND
from rema_parser.renovation import normalize_renovation_state
from test_cian import card, fact, offer
from rema_parser import cian_public


class CianRenovationTests(unittest.TestCase):
    def test_displayed_finish_survives_parser_and_export(self):
        for label in ('Отделка', 'Состояние отделки', 'Состояние', 'Ремонт'):
            for value in ('Офисная отделка', 'Требуется капитальный ремонт',
                          'Частичная чистовая отделка', 'Без отделки'):
                with self.subTest(label=label, value=value):
                    row = cian_public.detail(card(offer(conditionType='office'),
                                                 facts=fact(label, value)), 'rent')
                    self.assertEqual(row['finish_state'], value)
                    exported = db_export_row(row)
                    self.assertEqual(exported['spec_market_deal.renovation_state_raw'], value)
                    self.assertEqual(exported['spec_market_deal.renovation_state'], normalize_renovation_state(value))

    def test_api_codes_are_preserved_including_unknown_codes(self):
        for fields, expected in (({'conditionType': 'office'}, 'office'),
                                 ({'repairType': 'cosmetic'}, 'cosmetic'),
                                 ({'conditionType': 'futureValue'}, 'futureValue'),
                                 ({'conditionType': '', 'repairType': 'no'}, 'no')):
            with self.subTest(fields=fields):
                row = cian_public.detail(card(offer(**fields)), 'rent')
                self.assertEqual(row['finish_state'], expected)
                exported = db_export_row(row)
                self.assertEqual(exported['spec_market_deal.renovation_state_raw'], expected)
                self.assertEqual(exported['spec_market_deal.renovation_state'], normalize_renovation_state(expected))

    def test_normalization_is_shared_and_unknowns_are_not_guessed(self):
        for source in ('Циан', 'Ру09', 'Авито'):
            for value, expected in (('Офисная отделка', 'в хорошем состоянии'),
                                    ('Типовой ремонт', 'в хорошем состоянии'),
                                    ('Требуется капитальный ремонт', 'требуется ремонт'),
                                    ('Без отделки', 'черновая отделка'),
                                    ('В отличном состоянии.', 'в отличном состоянии'),
                                    ('Новый неизвестный вариант', None), (None, None)):
                with self.subTest(source=source, value=value):
                    self.assertEqual(normalize_renovation_state(value, source), expected)

    def test_missing_finish_is_not_inferred_from_description(self):
        row = cian_public.detail(card(offer(), extra='<div data-name="Description">'
                                     'В отличном состоянии, дизайнерский ремонт.</div>'), 'rent')
        self.assertIsNone(row.get('finish_state'))
        self.assertNotIn('finish_state', missing_fields(row))
        self.assertNotIn('finish_type', missing_fields(row))

    def test_other_sources_keep_normalization(self):
        self.assertEqual(normalize_renovation_state('Косметический ремонт', 'Ру09'),
                         'в хорошем состоянии')
        row = {'source': 'Ру09', 'check_status': STATUS_FOUND,
               'finish_state': 'Косметический ремонт'}
        self.assertEqual(db_export_row(row)['spec_market_deal.renovation_state'], 'в хорошем состоянии')
        self.assertIn('finish_state', missing_fields({'source': 'Ру09'}))

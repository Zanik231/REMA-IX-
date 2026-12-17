import copy
import io
import os
import unittest
import uuid
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

import requests

from rema_parser.geocoding import Geoapify, classify, geocode_addresses
from rema_parser.cli import main, parse_args
from rema_parser.settings import PROJECT_ROOT


def payload(**changes):
    result = {'lat': 56.5, 'lon': 84.9, 'country_code': 'ru',
              'state': 'Томская область', 'city': 'Томск', 'street': 'улица Тимакова',
              'result_type': 'building', 'housenumber': '31/1',
              'rank': {'confidence': 1, 'confidence_building_level': 1}}
    result.update(changes)
    return {'results': [result]}


class GeocodingTests(unittest.TestCase):
    def test_confident_house_in_different_locality_is_rejected(self):
        expected = ('Томская область', 'г.Томск', 'Тимакова')
        for change in ({'city': 'Северск'}, {'state': 'Омская область'}, {'street': 'Мира'},
                       {'iso3166_2': 'RU-OMS'}, {'city': None}):
            self.assertEqual(classify(payload(**change), '31/1', expected=expected), ('review', None))
        self.assertEqual(classify(payload(iso3166_2='RU-TOM', state='TO'), '31/1',
                                  expected=expected)[0], 'confirmed')

    def test_confident_building_matches_house(self):
        self.assertEqual(classify(payload(), '31 / 1'), ('confirmed', (56.5, 84.9)))

    def test_full_match_without_optional_building_confidence(self):
        rank = {'confidence': 1, 'confidence_city_level': 1,
                'confidence_street_level': 1, 'match_type': 'full_match'}
        self.assertEqual(classify(payload(rank=rank), '31/1'), ('confirmed', (56.5, 84.9)))
        rank['confidence_street_level'] = 0.7
        self.assertEqual(classify(payload(rank=rank), '31/1'), ('review', None))

    def test_uncertain_street_wrong_house_and_invalid_coordinates_need_review(self):
        for changes in ({'housenumber': '31'}, {'result_type': 'street'},
                        {'country_code': 'kz'}, {'lat': 91}, {'lon': 'NaN'},
                        {'rank': {'confidence': 0.5, 'confidence_building_level': 1}},
                        {'rank': {'confidence': 1}}, {'housenumber': None}):
            with self.subTest(changes=changes):
                self.assertEqual(classify(payload(**changes), '31/1'), ('review', None))

    def test_two_matching_houses_are_ambiguous(self):
        data = payload()
        second = copy.deepcopy(data['results'][0])
        second['lon'] = 85
        data['results'].append(second)
        self.assertEqual(classify(data, '31/1'), ('review', None))

    def test_empty_response_and_malformed_json_are_distinct(self):
        self.assertEqual(classify({'results': []}, '1'), ('not_found', None))
        for data in ([], {}, {'results': None}, {'results': [None]}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                classify(data, '1')

    def test_http_error_and_network_error_never_reveal_key(self):
        session = MagicMock()
        client = Geoapify(session, 'secret-test-key')
        session.get.side_effect = requests.ConnectionError('URL?apiKey=secret-test-key')
        with self.assertRaises(ValueError) as caught:
            client.search('Россия, Томск, Мира, 1')
        self.assertNotIn('secret-test-key', str(caught.exception))
        session.get.side_effect = None
        session.get.return_value.status_code = 429
        with patch('rema_parser.geocoding.time.sleep'), self.assertRaisesRegex(ValueError, 'HTTP 429'):
            client.search('Россия, Томск, Мира, 1')

    def test_successful_requests_are_throttled_and_country_is_restricted(self):
        session = MagicMock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = payload()
        client = Geoapify(session, 'test-key')
        with patch('rema_parser.geocoding.time.monotonic', side_effect=[10, 10.5, 11.1]), \
                patch('rema_parser.geocoding.time.sleep') as sleep:
            client.search('address one')
            client.search('address two')
        self.assertAlmostEqual(sleep.call_args.args[0], 0.6)
        self.assertEqual(session.get.call_args.kwargs['params']['filter'], 'countrycode:ru')

    def test_missing_key_fails_before_database_connection(self):
        with patch.dict(os.environ, {'REMA_GEOAPIFY_API_KEY': ''}), \
                patch('psycopg2.connect') as connect, self.assertRaisesRegex(ValueError, 'API_KEY'):
            geocode_addresses({})
        connect.assert_not_called()

    def run_geocoding(self, *, cached=False, changed=False):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        candidate = (42, '31/1', None, None, 'Россия, Томск, Тимакова, 31/1', None, None,
                     'Томская область', 'г.Томск', 'Тимакова')
        current = list(candidate)
        if changed:
            current[2] = 55  # Другой процесс сохранил точку во время HTTP-запроса.
        cur.fetchall.return_value = [candidate]
        cur.fetchone.side_effect = [(True,), ({'response': payload()},) if cached else None, current]
        with patch.dict(os.environ, {'REMA_GEOAPIFY_API_KEY': 'test'}), \
                patch('psycopg2.connect', return_value=conn), \
                patch('rema_parser.geocoding.ensure_geocoding'), \
                patch.object(Geoapify, 'search', return_value=payload()) as search, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(geocode_addresses({}, 20), 0)
        return cur, search

    def test_fills_address_and_empty_profiles(self):
        cur, search = self.run_geocoding()
        search.assert_called_once()
        updates = [call.args for call in cur.execute.call_args_list if call.args[0].startswith('UPDATE')]
        self.assertEqual(len(updates), 3)
        self.assertEqual(updates[1][1], (56.5, 84.9, 42))
        self.assertIn('latitude IS NULL AND longitude IS NULL', updates[2][0])

    def test_duplicate_query_uses_database_cache(self):
        _, search = self.run_geocoding(cached=True)
        search.assert_not_called()

    def test_coordinate_saved_during_http_is_not_overwritten(self):
        cur, _ = self.run_geocoding(changed=True)
        self.assertFalse(any(call.args[0].startswith('UPDATE') for call in cur.execute.call_args_list))

    def test_cli_uses_geocoder_without_collection(self):
        with patch('sys.argv', ['rema', '--geocode-only', '--geocode-limit', '20']), \
                patch('rema_parser.geocoding.geocode_addresses', return_value=0) as run, \
                patch('rema_parser.cli._collect') as collect:
            self.assertEqual(main(), 0)
        self.assertEqual(run.call_args.args[1], 20)
        collect.assert_not_called()

    def test_cli_rejects_incompatible_mode_and_invalid_limit(self):
        for arguments in (['--geocode-only', '--no-db'], ['--geocode-only', '--ai-only'],
                          ['--geocode-only', '--geocode-limit', '0']):
            with self.subTest(arguments=arguments), patch('sys.argv', ['rema', *arguments]), \
                    patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                parse_args()


@unittest.skipUnless(os.getenv('REMA_TEST_DSN'), 'Set REMA_TEST_DSN for PostgreSQL geocoding tests')
class GeocodingDatabaseTests(unittest.TestCase):
    def test_migration_persistence_and_negative_cache(self):
        import psycopg2
        from psycopg2 import sql

        schema = 'rema_geocode_test_' + uuid.uuid4().hex
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': '-c search_path=' + schema}
        conn = psycopg2.connect(**config)
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
                cur.execute((PROJECT_ROOT / 'sql/DB.sql').read_text(encoding='utf-8'))
                # Имитируем БД до добавления метаданных геокодирования.
                cur.execute('ALTER TABLE address DROP COLUMN geocode_query, '
                            'DROP COLUMN geocode_status, DROP COLUMN geocode_result, DROP COLUMN geocoded_at')
                for house in ('31/1', '999'):
                    cur.execute("INSERT INTO address (id_settlement,street,house_number) "
                                "VALUES (1,'Тимакова',%s)", (house,))
                cur.execute("INSERT INTO object_view (name) VALUES ('geocode-test') RETURNING id_view")
                view = cur.fetchone()[0]
                cur.execute("INSERT INTO object_type (name,id_view) VALUES ('test',%s) RETURNING id_type", (view,))
                object_type = cur.fetchone()[0]
                cur.execute('INSERT INTO object_profile (id_type,id_address,total_area) '
                            'SELECT %s,id_address,100 FROM address', (object_type,))
            with patch.dict(os.environ, {'REMA_GEOAPIFY_API_KEY': 'test'}), \
                    patch.object(Geoapify, 'search', side_effect=[payload(), {'results': []}]) as search, \
                    redirect_stdout(io.StringIO()):
                geocode_addresses(config, 20)
                geocode_addresses(config, 20)
                self.assertEqual(search.call_count, 2)
            with conn, conn.cursor() as cur:
                cur.execute('SELECT geocode_status,latitude::float8,longitude::float8 '
                            'FROM address ORDER BY id_address')
                self.assertEqual(cur.fetchall(), [('confirmed', 56.5, 84.9), ('not_found', None, None)])
                cur.execute('SELECT latitude::float8,longitude::float8 FROM object_profile ORDER BY id_profile')
                self.assertEqual(cur.fetchall(), [(56.5, 84.9), (None, None)])
        finally:
            conn.rollback()
            with conn, conn.cursor() as cur:
                cur.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
            conn.close()

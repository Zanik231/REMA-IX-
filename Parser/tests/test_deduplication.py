import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rema_parser.deduplication import address_key, deduplicate, find_groups, find_pairs, match_reason
from rema_parser.database import DbWriter
from tests import test_parser as helpers


DESCRIPTION = ('Продается просторное помещение для размещения офиса и работы сотрудников. '
               'Удобный отдельный вход со стороны улицы, большие окна, доступ в любое время. '
               'Рядом остановка общественного транспорта и парковка для посетителей.')


def offer(id=1, source='Циан', **changes):
    return dict(dict(id=id, source=source, operation='sale', view='Коммерческая',
                     type='Офис', form='premises', area=100, cadastral=None, floor=1,
                     region='Томская область', locality='Томск', street='Ленина', house='1/2',
                     description=DESCRIPTION), **changes)


class MatchingTests(unittest.TestCase):
    def test_repost_one_to_one_after_removal_on_same_site_only(self):
        from datetime import date, timedelta
        from rema_parser.deduplication import find_reposts
        today = date.today()
        old = offer(first=today-timedelta(days=60), removed=today-timedelta(days=5), active=False)
        new = offer(2, first=today, removed=None, active=True)
        self.assertEqual([r[:2] for r in find_reposts([new, old])], [(1, 2)])
        self.assertFalse(find_reposts([old, new, dict(new, id=3)]))
        self.assertFalse(find_reposts([old, dict(new, source='Авито')]))
        self.assertFalse(find_reposts([dict(old, active=True), new]))
        self.assertFalse(find_reposts([old, dict(new, first=today+timedelta(days=181))]))

    def test_area_filter_matches_exhaustive_search_at_both_tolerance_boundaries(self):
        from itertools import combinations
        from collections import Counter

        areas = [(10, '10.10'), (10, '10.11'), ('100.20', 100), ('100.2001', 100),
                 (500, '499.001'), (500, '499.002'), (501, 500), (501, '499.99')]
        rows = [offer(2*i+j, source, area=pair[j], house=str(i))
                for i, pair in enumerate(areas) for j, source in enumerate(('Циан', 'Ру09'))]
        rows.extend([offer(100, 'Ру09', area=10, house='0'), offer(101, 'Ру09', area='NaN', house='0')])
        matches = [(a['id'], b['id'], reason) for a, b in combinations(rows, 2) if (reason := match_reason(a, b))]
        degree = Counter(i for a, b, _ in matches for i in (a, b))
        expected = [(a, b, reason) for a, b, reason in matches if degree[a] == degree[b] == 1]
        self.assertTrue(expected)
        self.assertEqual(find_pairs(reversed(rows)), expected)

    def test_many_units_at_one_address_skip_impossible_comparisons(self):
        rows = [offer(2*i+j, source, area=50+2*i)
                for i in range(50) for j, source in enumerate(('Циан', 'Ру09'))]
        with patch("rema_parser.deduplication.match_reason", wraps=match_reason) as compare:
            self.assertEqual(len(find_pairs(rows)), 50)
        self.assertEqual(compare.call_count, 50)

    def test_full_address_floor_and_substantial_description_match(self):
        a, b = offer(), offer(2, 'Ру09', locality='г. Томск', street='ул. Ленина', area=100.1)
        self.assertEqual(find_pairs([a, b]), [(1, 2, 'address_description')])
        self.assertEqual(find_pairs([b, a]), [(1, 2, 'address_description')])

    def test_shared_cadastral_can_match_different_address_spellings(self):
        a = offer(cadastral='70:21:010001:123')
        b = offer(2, 'Ру09', cadastral='70:21:10001:123', street=None, description=None)
        self.assertEqual(match_reason(a, b), 'cadastral')

    def test_address_price_and_agency_alone_do_not_identify_a_room(self):
        for changes in ({'description': None}, {'description': 'Офис в центре'},
                        {'floor': None}, {'house': '12'}, {'area': 103}, {'floor': 2},
                        {'operation': 'rent'}, {'view': 'Земля'}, {'form': 'building'},
                        {'region': None}, {'locality': 'Не указан'}, {'type': 'Склад'}):
            with self.subTest(changes=changes):
                self.assertIsNone(match_reason(offer(), offer(2, 'Ру09', **changes)))
        self.assertNotEqual(address_key(offer()), address_key(offer(house='12')))

    def test_conflicting_cadastral_and_description_numbers_veto_matching(self):
        self.assertIsNone(match_reason(offer(cadastral='70:21:1:1'),
                                      offer(2, 'Ру09', cadastral='70:21:1:2')))
        self.assertIsNone(match_reason(offer(description=DESCRIPTION + ' Кабинет 12.'),
                                      offer(2, 'Ру09', description=DESCRIPTION + ' Кабинет 13.')))

    def test_same_source_and_ambiguous_candidates_stay_separate(self):
        self.assertEqual(find_pairs([offer(), offer(2)]), [])
        self.assertEqual(find_pairs([offer(), offer(2, 'Ру09'), offer(3, 'Ру09')]), [])

    def test_three_sites_require_direct_consensus(self):
        rows = [offer(), offer(2, 'Авито'), offer(3, 'Ру09')]
        self.assertEqual(find_groups(reversed(rows)), [((1, 2, 3), 'address_description')])
        self.assertEqual(find_pairs(rows[:2]), [(1, 2, 'address_description')])
        self.assertEqual(find_pairs(rows[1:]), [(2, 3, 'address_description')])
        self.assertEqual(find_groups(rows + [offer(4, 'Авито')]), [])
        # A и C имеют разные номера, B без номера совпадает с обоими по описанию.
        rows[0]['cadastral'] = '70:21:010001:123'
        rows[2]['cadastral'] = '70:21:010001:124'
        self.assertEqual(find_groups(rows), [])

    def test_unknown_and_nonfinite_areas_do_not_match(self):
        for value in (None, 0, -1, 'NaN', 'Infinity', 'bad'):
            self.assertIsNone(match_reason(offer(area=value), offer(2, 'Ру09')))


class CommandTests(unittest.TestCase):
    def setUp(self):
        logs = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"REMA_LOG_DIR": logs}))

    def test_dry_run_does_not_collect(self):
        from rema_parser import cli
        with patch('sys.argv', ['parser', '--dedup-dry-run']), \
                patch.object(cli, '_collect') as collect, \
                patch.object(cli, '_deduplicate', return_value=0) as dedup:
            self.assertEqual(cli.main(), 0)
        collect.assert_not_called()
        self.assertTrue(dedup.call_args.kwargs['dry_run'])

    def test_collection_runs_matching_after_both_sources(self):
        from rema_parser import cli
        calls = []
        with patch('sys.argv', ['parser', '--source', 'ru09-cian', '--no-enrich-descriptions']), \
                patch.object(cli, '_collect', side_effect=lambda name, *a: calls.append(name) or 0), \
                patch.object(cli, '_deduplicate', side_effect=lambda *a: calls.append('dedup') or 0):
            self.assertEqual(cli.main(), 0)
        self.assertEqual(calls, ['ru09', 'cian', 'dedup'])

    def test_no_db_never_changes_links(self):
        from rema_parser import cli
        with patch('sys.argv', ['parser', '--no-db']), \
                patch.object(cli, '_collect', return_value=0), \
                patch.object(cli, '_deduplicate') as dedup:
            self.assertEqual(cli.main(), 0)
        dedup.assert_not_called()


@unittest.skipUnless(os.getenv('REMA_TEST_DSN'), 'Set REMA_TEST_DSN')
class DedupDatabaseTests(unittest.TestCase):
    setUp = helpers.DatabaseTests.setUp
    tearDown = helpers.DatabaseTests.tearDown
    scalar = helpers.DatabaseTests.scalar

    def test_avito_joins_and_leaves_existing_pair_without_loss(self):
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        for source in ('Авито', 'Циан', 'Ру09'):
            writer = DbWriter(config, source_name=source)
            try:
                writer.save(helpers.record('123', cadastral_number='70:21:010001:123'))
            finally:
                writer.close()
        self.assertEqual(len(deduplicate(config)[0][0]), 3)
        self.assertEqual(self.scalar('SELECT count(dedup_group_id) FROM market_supply'), 3)
        self.writer.cur.execute("UPDATE object_profile SET total_area=total_area+10 WHERE id_profile="
                                "(SELECT id_profile FROM market_supply JOIN source_platform USING(id_source) "
                                "WHERE name='Авито')")
        self.writer.commit()
        self.assertEqual(len(deduplicate(config)[0][0]), 2)
        self.assertEqual(self.scalar('SELECT count(dedup_group_id) FROM market_supply'), 2)
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'), 3)

    def test_existing_schema_migration_and_repeated_run(self):
        self.writer.cur.execute('ALTER TABLE market_supply DROP COLUMN dedup_group_id, DROP COLUMN dedup_reason')
        self.writer.commit()
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        self.assertEqual(deduplicate(config), [])
        self.assertEqual(deduplicate(config), [])
        self.assertEqual(self.scalar('SELECT count(dedup_group_id) FROM market_supply'), 0)

    def test_links_preserve_offers_prices_and_profiles_and_recompute(self):
        number = '70:21:010001:123'
        self.writer.save(helpers.record('ru09-one', cadastral_number=number))
        self.writer.commit()
        config = {'dsn': os.environ['REMA_TEST_DSN'], 'options': f'-c search_path={self.schema_name}'}
        with_writer = DbWriter(config, source_name='Циан')
        try:
            with_writer.save(helpers.record('cian-one', cadastral_number=number))
        finally:
            with_writer.close()
        self.assertEqual(self.scalar('SELECT count(cadastral_number) FROM object_profile'), 2)
        self.assertEqual(len(deduplicate(config, dry_run=True)), 1)
        self.assertEqual(self.scalar('SELECT count(dedup_group_id) FROM market_supply'), 0)
        self.writer.commit()
        self.assertEqual(len(deduplicate(config)), 1)
        self.assertEqual(self.scalar('SELECT count(DISTINCT dedup_group_id) FROM market_supply'), 1)
        versions = self.scalar('SELECT array_agg(ctid ORDER BY id_supply) FROM market_supply')
        self.writer.commit()
        self.assertEqual(len(deduplicate(config)), 1)
        self.assertEqual(self.scalar('SELECT array_agg(ctid ORDER BY id_supply) FROM market_supply'), versions)
        self.assertEqual(self.scalar('SELECT count(*) FROM market_supply'), 2)
        self.assertEqual(self.scalar('SELECT count(*) FROM object_profile'), 2)
        self.assertEqual(self.scalar('SELECT count(*) FROM price_history'), 2)
        self.writer.cur.execute("UPDATE object_profile SET total_area=total_area+100 WHERE id_profile=(SELECT max(id_profile) FROM object_profile)")
        self.writer.commit()
        self.assertEqual(deduplicate(config), [])
        self.assertEqual(self.scalar('SELECT count(dedup_group_id) FROM market_supply'), 0)

import unittest

from app.services.listings import build_catalog, build_listings, collapse_duplicates, normalize_rows


def row(id, source, **changes):
    return dict(dict(id=str(id), source=source, dedupGroupId='1', active=True,
                     sourceUrl=f'https://example.com/{id}', operation='sale',
                     objectView='Коммерческая', objectType='Офис', area=100,
                     dateChecked='2026-11-30 10:00:00+07', history=[
                         {'date': '2026-11-30', 'amount': id * 1000, 'basis': 'total'}]), **changes)


class CatalogueDedupTests(unittest.TestCase):
    def test_one_card_retains_both_links_prices_and_separate_histories(self):
        items = build_catalog(normalize_rows([row(1, 'Ру09'), row(2, 'Циан')]), 'commercial')
        self.assertEqual(len(items), 1)
        self.assertEqual(len(items[0]['sourceOffers']), 2)
        self.assertEqual([s['price'] for s in items[0]['sourceOffers']], [1000, 2000])
        self.assertEqual(items[0]['price'], 2000)
        self.assertEqual(len(items[0]['history']), 1)

    def test_filters_precede_dedup_and_pagination_counts_objects(self):
        rows = normalize_rows([row(1, 'Ру09'), row(2, 'Циан'), row(3, 'Авито')])
        page = build_listings(rows, {'pageSize': 1}, 'commercial')
        self.assertEqual((page['total'], page['pages']), (2, 2))
        page = build_listings(rows, {'maxPrice': 1500}, 'commercial')
        self.assertEqual(page['total'], 1)
        self.assertEqual(page['items'][0]['id'], '1')

    def test_inactive_offer_does_not_hide_active_partner(self):
        items = build_catalog(normalize_rows([row(1, 'Ру09', active=False), row(2, 'Циан')]), 'commercial')
        self.assertEqual([i['id'] for i in items], ['2'])

    def test_legacy_rows_and_other_sources_stay_separate(self):
        rows = normalize_rows([row(1, 'Ру09', dedupGroupId=None), row(2, 'Циан', dedupGroupId=None), row(3, 'Авито')])
        self.assertEqual(len(collapse_duplicates(rows)), 3)

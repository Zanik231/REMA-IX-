from datetime import datetime, timezone
import unittest
from unittest.mock import MagicMock

from rema_parser.vat_backfill import fill_missing, stored_record


class VatBackfillTests(unittest.TestCase):
    def test_ru09_only_downloads_unknown_rows_and_keeps_order_after_an_error(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from rema_parser import vat_backfill

        args = SimpleNamespace(live=True, threads=2, delay=0)
        rows = [self.row(id_supply=i, description_text=text)
                for i, text in enumerate(("Без НДС", "", "Цена с НДС", ""))]
        rows.append(self.row(id_supply=4, source="Циан"))

        def fetch(row, *_):
            if row["id_supply"] == 1:
                raise vat_backfill.SourceError("HTTP 500")
            return {"has_nds": False}

        with patch.object(vat_backfill, "live_record", side_effect=fetch) as live:
            results = list(vat_backfill._prepare_rows(rows, args))
        self.assertCountEqual([c.args[0]["id_supply"] for c in live.call_args_list], [1, 3])
        self.assertEqual([row for row, _ in results], rows)
        self.assertIsNone(results[-1][1])
        with self.assertRaisesRegex(vat_backfill.SourceError, "500"):
            results[1][1].result()
        self.assertEqual([results[i][1].result()["has_nds"] for i in (0, 2, 3)], [False, True, False])

    def test_stopping_early_does_not_schedule_the_entire_ru09_archive(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from rema_parser import vat_backfill

        args = SimpleNamespace(live=True, threads=2, delay=0)
        rows = (self.row(id_supply=i, description_text="") for i in range(1000))
        with patch.object(vat_backfill, "live_record", return_value={"has_nds": True}) as live:
            prepared = vat_backfill._prepare_rows(rows, args)
            self.assertTrue(next(prepared)[1].result()["has_nds"])
            prepared.close()
        self.assertLessEqual(live.call_count, 2 * args.threads)
        self.assertEqual(next(rows)["id_supply"], 2 * args.threads)

    def test_batch_closes_previous_browser_before_opening_next_source(self):
        from contextlib import contextmanager, redirect_stdout
        from io import StringIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from rema_parser import vat_backfill

        rows = [self.row(id_supply=index, source=source)
                for index, source in enumerate(('Циан', 'Циан', 'Авито', 'Авито'), 1)]
        active, events = [], []

        @contextmanager
        def browser(source):
            if active:
                raise RuntimeError('A Playwright sync context is already active')
            active.append(source)
            events.append(('open', source))
            try:
                yield
            finally:
                active.pop()
                events.append(('close', source))

        def load(row, stack, loaders, wait_seconds):
            source = row['source']
            if source not in loaders:
                stack.enter_context(browser(source))
                loaders[source] = object()
            return {'has_nds': source == 'Циан'}

        with TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            with patch.object(vat_backfill, 'PROJECT_ROOT', Path(folder)), \
                 patch.object(vat_backfill.psycopg2, 'connect'), \
                 patch.object(vat_backfill, 'inventory', return_value=[]), \
                 patch.object(vat_backfill, 'select_missing', return_value=rows), \
                 patch.object(vat_backfill, 'snapshot_record', return_value=None), \
                 patch.object(vat_backfill, 'stored_record', return_value={'has_nds': None}), \
                 patch.object(vat_backfill, 'live_record', side_effect=load), \
                 patch.object(vat_backfill, 'fill_missing', return_value=True) as fill, \
                 patch('sys.argv', ['vat_backfill', '--apply', '--live', '--delay', '0']):
                result = vat_backfill.main()
        self.assertEqual(result, 0)
        self.assertEqual(events, [('open', 'Циан'), ('close', 'Циан'),
                                  ('open', 'Авито'), ('close', 'Авито')])
        self.assertEqual([call.args[2] for call in fill.call_args_list], [True, True, False, False])
        self.assertEqual(active, [])

    def row(self, **changes):
        row = dict(id_supply=1, source='Ру09', external_obj_id='123',
                   link_url='https://www.tomsk.ru09.ru/realty?subaction=detail&id=123',
                   operation_kind='rent', date_last=datetime(2026, 12, 2, tzinfo=timezone.utc),
                   description_text='Стоимость аренды включает НДС.')
        row.update(changes)
        return row

    def test_sale_does_not_inherit_tenants_vat(self):
        row = self.row(operation_kind='sale', description_text='Продается ГАБ. Арендатор платит 200000 руб. + НДС.')
        record = stored_record(row)
        self.assertIsNone(record['has_nds'])
        self.assertEqual(record['vat_diagnostic']['status'], 'unrecognized')

    def test_rent_and_direct_sale_conditions_are_recognized(self):
        self.assertIs(stored_record(self.row())['has_nds'], True)
        self.assertIs(stored_record(self.row(operation_kind='sale', description_text='Стоимость продажи без НДС.'))['has_nds'], False)

    def test_existing_value_and_concurrent_collection_are_not_overwritten(self):
        row = self.row()
        for current, known in (((row['link_url'], 'rent', row['date_last']), (1,)),
                               ((row['link_url'], 'sale', row['date_last']), None)):
            conn = MagicMock()
            cur = conn.cursor.return_value.__enter__.return_value
            cur.fetchone.side_effect = [current, known]
            self.assertFalse(fill_missing(conn, row, False))
            self.assertFalse(any(call.args[0].startswith(('UPDATE', 'INSERT')) for call in cur.execute.call_args_list))

    def test_unknown_is_never_written(self):
        conn = MagicMock()
        self.assertFalse(fill_missing(conn, self.row(), None))
        conn.cursor.assert_not_called()

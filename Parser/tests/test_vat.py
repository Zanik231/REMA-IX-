from pathlib import Path
import unittest

from rema_parser import avito, cian, cian_public, ru09
from rema_parser.vat import apply_vat, parse_vat


class VatTests(unittest.TestCase):
    def test_absence_stays_in_audit_but_only_ambiguous_values_warn(self):
        from rema_parser.vat import log
        row = dict(url="https://example.test/1")
        with self.assertNoLogs(log, level="WARNING"):
            apply_vat(row)
        self.assertEqual(row["vat_diagnostic"]["status"], "not_specified")
        with self.assertLogs(log, level="WARNING") as messages:
            apply_vat(row, [("ндс", "По договору")])
        self.assertIn(row["url"], messages.output[0])

    def test_main_collection_saves_vat_and_audits_without_export(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        from tempfile import TemporaryDirectory
        from unittest.mock import MagicMock, patch
        from rema_parser import cli
        from test_cian import card, offer, fact
        rows = [cian_public.detail(card(offer(), facts=fact('Налог', value)), 'rent')
                for value in ('НДС включён', 'НДС не облагается', 'По договору')]
        db = MagicMock()
        db.stats = {'errors': 0}
        with TemporaryDirectory() as folder:
            with patch('sys.argv', ['parser', '--source', 'cian', '--log', str(Path(folder) / 'collect.log')]):
                args = cli.parse_args()
            console = StringIO()
            with patch.object(cli, 'DbWriter', return_value=db), redirect_stdout(console):
                result = cli._collect('cian', args, dict(user='test', host='localhost', port=5432, database='test'), [], candidates=rows)
            reports = list(Path(folder).glob('*.vat.jsonl'))
            self.assertEqual(len(reports), 1)
            audit = [json.loads(line) for line in reports[0].read_text(encoding='utf-8').splitlines()]
        self.assertEqual(result, 0)
        self.assertEqual([call.args[0]['has_nds'] for call in db.save.call_args_list], [True, False, None])
        self.assertEqual([row['has_nds'] for row in audit], [True, False, None])
        self.assertEqual(audit[2]['diagnostic']['status'], 'unrecognized')
        self.assertIn('[cian/НДС] Итог:', console.getvalue())
        db.close.assert_called_once()

    def test_main_exports_preserve_true_false_and_unknown(self):
        import csv
        import json
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile
        from xml.etree import ElementTree
        from rema_parser.export import export_records, EXPORT_FIELDS
        from rema_parser.records import new_listing, STATUS_FOUND
        rows = []
        for index, value in enumerate((True, False, None)):
            row = new_listing('Циан', index, f'https://tomsk.cian.ru/sale/commercial/{index}/', 'sale')
            row.update(check_status=STATUS_FOUND, has_nds=value)
            rows.append(row)
        column = 'spec_market_deal.has_nds'
        with TemporaryDirectory() as folder:
            prefix = Path(folder) / 'collect'
            export_records(rows, prefix)
            data = json.loads(prefix.with_suffix('.json').read_text(encoding='utf-8'))
            self.assertEqual([row[column] for row in data], [True, False, None])
            with prefix.with_suffix('.csv').open(encoding='utf-8-sig', newline='') as stream:
                self.assertEqual([row[column] for row in csv.DictReader(stream, delimiter=';')], ['True', 'False', ''])
            with ZipFile(prefix.with_suffix('.xlsx')) as archive:
                sheet = ElementTree.fromstring(archive.read('xl/worksheets/sheet1.xml'))
            namespace = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            index = EXPORT_FIELDS.index(column)
            cells = [row.findall('s:c', namespace)[index] for row in sheet.findall('s:sheetData/s:row', namespace)[1:]]
            self.assertEqual([cell.findtext('s:v', namespaces=namespace) for cell in cells], ['1', '0', None])
            self.assertEqual([cell.get('t') for cell in cells], ['b', 'b', None])

    def test_export_keeps_false_and_reason_for_unloaded_card(self):
        import json
        import tempfile
        from rema_parser.export import export_records
        from rema_parser.records import new_listing
        row = new_listing('Авито', '123', 'https://www.avito.ru/test_123', 'sale')
        apply_vat(row, [('has_nds', False)])
        failed = new_listing('Циан', '456', 'https://tomsk.cian.ru/sale/commercial/456/', 'sale')
        failed['notes'].append('HTTP 429')
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder) / 'sample'
            export_records([row, failed], prefix)
            report = json.loads(Path(f'{prefix}.vat.json').read_text(encoding='utf-8'))
        self.assertIs(report[0]['has_nds'], False)
        self.assertEqual(report[0]['diagnostic']['status'], 'parsed')
        self.assertEqual(report[1]['diagnostic']['status'], 'not_checked')
        self.assertIn('HTTP 429', report[1]['notes'])

    def test_explicit_wording_and_negation(self):
        for text in ('С НДС', 'НДС включён', 'В том числе НДС 20%', 'в т.ч. НДС', 'включая НДС',
                     'НДС входит в стоимость', 'НДС в цену входит'):
            with self.subTest(text=text):
                self.assertIs(parse_vat(text), True)
        for text in ('Без НДС', 'НДС не включен', 'не включён НДС', 'НДС не облагается',
                     'не облагается НДС', '+ НДС', 'НДС оплачивается отдельно',
                     'НДС в стоимость не входит', 'НДС не входит в цену',
                     'НДС в арендную плату не включён'):
            with self.subTest(text=text):
                self.assertIs(parse_vat(text), False)
        for text in ('НДС по договору', 'НДС 20%', 'Возможна работа с НДС или без НДС', 'Цена договорная',
                     'Не работаем с НДС', 'Возможна оплата с НДС'):
            self.assertIsNone(parse_vat(text))

    def test_false_boolean_and_precedence(self):
        row = {'description': 'Цена с НДС'}
        apply_vat(row, [('vatIncluded', False)])
        self.assertIs(row['has_nds'], False)
        self.assertEqual(row['vat_diagnostic']['source'], 'vatIncluded')

    def test_reasons_and_conflicting_fields(self):
        for fields, description, restricted, status in (
            ([], '', False, 'not_specified'),
            ([('ндс', 'По договору')], '', False, 'unrecognized'),
            ([], '', True, 'access_restricted'),
            ([('ндс', 'Без НДС'), ('налог', 'НДС включён')], '', False, 'conflict'),
        ):
            row = {'description': description}
            apply_vat(row, fields, restricted=restricted)
            self.assertIsNone(row['has_nds'])
            self.assertEqual(row['vat_diagnostic']['status'], status)
            self.assertTrue(row['notes'])

    def test_ru09_description_and_explicit_field_in_both_html_engines(self):
        from unittest.mock import patch
        html = (Path(__file__).parent / 'fixtures/ru09_detail.html').read_text(encoding='utf-8')
        self.assertIs(ru09.parse_detail_html(html)['has_nds'], True)
        html = html.replace('</body>', '<table><tr class="realty_detail_attr"><td>НДС</td><td>Без НДС</td></tr></table></body>')
        row = ru09.parse_detail_html(html)
        self.assertIs(row['has_nds'], False)
        with patch.object(ru09, 'etree', None):
            self.assertEqual(ru09.parse_detail_html(html), row)

    def test_avito_html_and_json(self):
        url = 'https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/ofis_123'
        html = '<h1 itemprop="name">Офис, 75 м²</h1><div data-marker="item-view/item-params"><ul><li>НДС: Без НДС</li></ul></div>'
        row = avito._detail(html, 'sale', url)
        self.assertIs(row['has_nds'], False)
        row = avito._json_record(dict(url=url, title='Офис', area=75, area_unit='м²', has_nds=False), kind='commercial', operation='sale')
        self.assertIs(row['has_nds'], False)
        html = '<h1 itemprop="name">Офис, 75 м²</h1><div itemprop="description">Цена включает НДС.</div>'
        self.assertIs(avito._detail(html, 'sale', url)['has_nds'], True)

    def test_cian_public_and_agent_boolean_and_description(self):
        from test_cian import card, offer, fact
        row = cian_public.detail(card(offer(bargainTerms={'price': 100, 'vatIncluded': False})), 'rent')
        self.assertIs(row['has_nds'], False)
        row = cian_public.detail(card(offer(), facts=fact('НДС', 'В том числе НДС')), 'rent')
        self.assertIs(row['has_nds'], True)
        row = cian._record(offer(description='Без НДС', fullUrl='https://tomsk.cian.ru/rent/commercial/123/'), 'rent')
        self.assertIs(row['has_nds'], False)

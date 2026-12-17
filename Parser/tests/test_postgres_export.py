import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch
from xml.etree import ElementTree
import zipfile

from rema_parser.export import EXPORT_FIELDS
from rema_parser.postgres_export import TABLES, read_listings, read_snapshot, write_snapshot
from rema_parser.settings import PROJECT_ROOT


class SnapshotFileTests(unittest.TestCase):
    def test_streamed_sheet_preserves_layout_identifiers_and_valid_xml(self):
        from rema_parser.export import export_xlsx_sheets
        fields = ["id", "amount", "title", "large"]
        rows = [{"id": 123, "amount": 12.5, "title": "A\x0b & <B>\n", "large": 12345678901234567}]
        sheets = [("Пустой", fields, []), ("Данные", fields, rows)]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "check.xlsx"
            export_xlsx_sheets(iter(sheets), path, table_layout=True, text_columns={"id"})
            with zipfile.ZipFile(path) as archive:
                first, second = [ElementTree.fromstring(archive.read(f"xl/worksheets/sheet{i}.xml")) for i in (1, 2)]
        self.assertEqual(first.find("{*}autoFilter").get("ref"), "A1:D1")
        self.assertEqual(second.find("{*}autoFilter").get("ref"), "A1:D2")
        self.assertEqual(second.find(".//{*}pane").get("state"), "frozen")
        cells = second.findall("{*}sheetData/{*}row")[1].findall("{*}c")
        self.assertEqual([cell.get("t") for cell in cells], ["inlineStr", None, "inlineStr", "inlineStr"])
        self.assertEqual(["".join(cell.itertext()) for cell in cells],
                         ["123", "12.5", "A\ufffd & <B>\n", "12345678901234567"])
        self.assertIn("\x0b", rows[0]["title"])

    def snapshot(self):
        table = {'columns': ['id_supply', 'title', 'amount', 'missing'],
                 'rows': [{'id_supply': 12345678901234567, 'title': '=1+1',
                           'amount': '1234567890123.45', 'missing': None}]}
        return {'metadata': {'schema': 'test'}, 'objects': table, 'tables': {'market_supply': table}}

    def test_new_folder_preserves_prior_exports_and_values(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'exports').mkdir()
            prior = root / 'exports/sample.json'
            prior.write_text('previous', encoding='utf-8')
            with patch('rema_parser.postgres_export.PROJECT_ROOT', root):
                output = write_snapshot(self.snapshot(), 'postgresql/new')
                with self.assertRaises(FileExistsError):
                    write_snapshot(self.snapshot(), 'postgresql/new')
            self.assertEqual(prior.read_text(encoding='utf-8'), 'previous')
            saved = json.loads((output / 'database.json').read_text(encoding='utf-8'))
            self.assertEqual(saved, self.snapshot())
            with zipfile.ZipFile(output / 'database.xlsx') as archive:
                self.assertIsNone(archive.testzip())
                for name in archive.namelist():
                    if name.endswith('.xml') or name.endswith('.rels'):
                        ElementTree.fromstring(archive.read(name))
                sheet = archive.read('xl/worksheets/sheet1.xml').decode('utf-8')
                self.assertIn('12345678901234567', sheet)
                self.assertIn('1234567890123.45', sheet)
                self.assertNotIn('<f>', sheet)
                self.assertIn('=1+1', sheet)
                self.assertIn('sheet2.xml', archive.namelist()[-1])

    def test_excel_limits_leave_complete_json_and_csv(self):
        data = self.snapshot()
        data['objects']['rows'][0]['title'] = 'я' * 32768
        with tempfile.TemporaryDirectory() as temp:
            output = write_snapshot(data, Path(temp) / 'new')
            manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
            self.assertIsNone(manifest['xlsx'])
            saved = json.loads((output / 'database.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['objects']['rows'][0]['title'], 'я' * 32768)
            self.assertTrue((output / 'csv/objects.csv').exists())


@unittest.skipUnless(os.getenv('REMA_TEST_DSN'), 'Set REMA_TEST_DSN for database export tests')
class DatabaseExportTests(unittest.TestCase):
    def test_snapshot_includes_all_columns_history_and_empty_tables(self):
        import psycopg2
        from psycopg2 import sql
        from rema_parser.database import DbWriter
        from rema_parser import parsing
        schema = 'rema_export_test_' + uuid.uuid4().hex
        conn = psycopg2.connect(os.environ['REMA_TEST_DSN'])
        conn.autocommit = True
        writer = None
        try:
            with conn.cursor() as cur:
                cur.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
                cur.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
                cur.execute((PROJECT_ROOT / 'sql/DB.sql').read_text(encoding='utf-8'))
            writer = DbWriter({'dsn': os.environ['REMA_TEST_DSN'], 'options': '-c search_path=' + schema})
            rec = parsing.new_record('export-test', 'rent')
            rec.update(check_status=parsing.STATUS_FOUND, area_raw=100, area_unit_raw='м2',
                       object_type_raw='Офис', price=1000, price_basis='total', rent_period=None,
                       street='Мира', house_number='19/1', description='Исходное описание',
                       latitude=56.5, longitude=84.9, date_published='2026-12-01',
                       engineering='телефон, интернет', object_form='building', has_security=True)
            rec = parsing.finalize(rec)
            writer.save(rec)
            writer.save(dict(rec, price=2000, source_price_per_m2=19.5,
                             source_price_per_m2_rent_period='month', notes=[]))
            # Выгрузка также читает старые схемы, где возможны дубликаты спецификаций.
            writer.cur.execute('ALTER TABLE spec_building DROP CONSTRAINT spec_building_profile_unique')
            writer.cur.execute('INSERT INTO spec_building (id_profile, total_floors) '
                               'SELECT id_profile, 99 FROM object_profile')
            writer.commit()
            snapshot = read_snapshot({'dsn': os.environ['REMA_TEST_DSN']}, schema)
            self.assertEqual(set(snapshot['tables']), set(TABLES))
            self.assertEqual(len(snapshot['objects']['rows']), 1)
            self.assertEqual(len(snapshot['tables']['spec_building']['rows']), 2)
            self.assertEqual(len(snapshot['tables']['price_history']['rows']), 2)
            row = snapshot['objects']['rows'][0]
            self.assertEqual(row['price_history.price_amount'], '2000.00')
            self.assertEqual(row['price_history.source_price_per_m2'], '19.50')
            self.assertEqual(row['address.house_number'], '19/1')
            self.assertEqual(row['address.latitude'], '56.500000')
            self.assertEqual(row['address.longitude'], '84.900000')
            self.assertEqual(row['market_supply.description_text'], 'Исходное описание')
            self.assertEqual(row['spec_building.engineering_infrastructure'], 'телефон, интернет')
            self.assertEqual(row['object_profile.object_form'], 'building')
            self.assertTrue(row['spec_building.is_has_security'])
            self.assertIn('market_supply.date_first', row)
            self.assertEqual(snapshot['tables']['object_rooms']['rows'], [])
            listings = read_listings({'dsn': os.environ['REMA_TEST_DSN']}, schema)
            self.assertEqual(len(listings), 1)
            self.assertEqual(list(listings[0]), EXPORT_FIELDS)
            self.assertEqual(listings[0]['price_history.price_amount'], 2000)
            self.assertEqual(listings[0]['market_supply.date_publication'], '2026-12-01T00:00:00+07:00')
            self.assertEqual(listings[0]['price_history.source_price_per_m2'], 19.5)
            self.assertEqual(listings[0]['address.house_number'], '19/1')
            self.assertEqual(listings[0]['address.latitude'], 56.5)
            self.assertEqual(listings[0]['address.longitude'], 84.9)
            self.assertIsNone(listings[0]['settlement.name'])
            with conn.cursor() as cur:
                cur.execute('SELECT count(*) FROM information_schema.columns WHERE table_schema=%s '
                            'AND table_name = ANY(%s)', (schema, list(TABLES)))
                self.assertEqual(sum(len(t['columns']) for t in snapshot['tables'].values()), cur.fetchone()[0])
                cur.execute('SELECT count(*) FROM price_history')
                self.assertEqual(cur.fetchone()[0], 2)
        finally:
            if writer:
                writer.close()
            with conn.cursor() as cur:
                cur.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
            conn.close()

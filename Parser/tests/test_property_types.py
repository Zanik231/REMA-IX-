import importlib.util
from pathlib import Path
import unittest

from rema_parser import cian_public, avito, parsing
from rema_parser.export import db_export_row
from rema_parser.property_types import normalize_object_type, PROPERTY_TYPES
from rema_parser.records import normalize_listing, STATUS_FOUND

ROOT = Path(__file__).resolve().parents[2]


class PropertyTypesTests(unittest.TestCase):
    def test_all_aliases_in_parser_and_export(self):
        for item in PROPERTY_TYPES:
            for alias in [item['name'], *item['aliases']]:
                with self.subTest(alias=alias):
                    raw = '  ' + alias.upper().replace(' ', '  ') + '  '
                    for source in ('Циан', 'Ру09', 'Авито'):
                        rec = normalize_listing(dict(object_type_raw=raw, source=source, check_status=STATUS_FOUND))
                        self.assertEqual(rec['object_type'], item['name'])
                        self.assertEqual(db_export_row(rec)['object_type.name'], item['name'])
                    self.assertEqual(normalize_object_type(item['name']), item['name'])

    def test_land_and_unknown_values_preserved(self):
        for value in ('База', 'Земли населённых пунктов', 'Неизвестная категория'):
            self.assertEqual(normalize_object_type(value, 'Земля'), value)
        self.assertEqual(normalize_object_type('Торгово-офисные'), 'Торгово-офисные')
        self.assertIsNone(normalize_object_type(None))

    def test_source_detail_parsers(self):
        template = (ROOT / 'Parser/tests/fixtures/ru09_detail.html').read_text(encoding='utf-8')
        for raw, expected in [('Бытовые услуги', 'Нежилое'), ('Залы', 'Нежилое'),
                              ('Автосервис', 'Производство'), ('Гараж', 'Производство'),
                              ('База', 'Производство'), ('Общепит', 'Торговля')]:
            with self.subTest(raw=raw):
                ru09 = parsing.finalize(parsing.parse_detail_html(template.replace('Офисное</td>', raw + '</td>')))
                self.assertEqual(ru09['object_type'], expected)
                html = f'<html><h1>Помещение 50 м²</h1><dl><dt>Тип помещения</dt><dd>{raw}</dd><dt>Общая площадь</dt><dd>50 м²</dd></dl></html>'
                rec = cian_public.detail(html, 'rent', url='https://tomsk.cian.ru/rent/commercial/123/')
                self.assertEqual(rec['object_type'], expected)
                html = f'<h1 itemprop="name">Помещение</h1><ul data-marker="item-view/item-params"><li>Тип помещения: {raw}</li><li>Площадь: 50 м²</li></ul>'
                rec = avito._detail(html, 'sale', url='https://www.avito.ru/tomsk/kommercheskaya_nedvizhimost/pomeschenie_123')
                self.assertEqual(rec['object_type'], expected)

    def test_generated_files_are_current(self):
        path = ROOT / 'Parser/scripts/sync_property_types.py'
        spec = importlib.util.spec_from_file_location('sync_property_types', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for path, content in module.generated_files():
            self.assertEqual(path.read_text(encoding='utf-8'), content, str(path))


if __name__ == '__main__':
    unittest.main()

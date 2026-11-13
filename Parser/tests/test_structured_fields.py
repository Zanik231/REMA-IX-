from pathlib import Path
import unittest
from unittest.mock import patch

from rema_parser import parsing
from rema_parser.settings import PROJECT_ROOT


class StructuredFieldsTests(unittest.TestCase):
    def html(self):
        return (PROJECT_ROOT / 'tests/fixtures/ru09_detail.html').read_text(encoding='utf-8')

    def test_description_is_saved_without_inference(self):
        rec = parsing.parse_detail_html(self.html())
        self.assertIn('100 кВт', rec['description'])
        self.assertNotIn('power_kw', rec)
        self.assertNotIn('has_security', rec)
        self.assertNotIn('engineering', rec)
        self.assertNotIn('cadastral_number', rec)
        self.assertEqual(rec['page_state'], 'ok')

    def test_explicit_features_only_and_fallback_agrees(self):
        html = self.html().replace('</body>', '''
            <table class="realty_detail_additional_block"><tbody><tr><td>
            Есть пластиковые окна, телефон, интернет, охрана.
            </td></tr></tbody></table></body>''')
        rec = parsing.parse_detail_html(html)
        self.assertTrue(rec['has_security'])
        self.assertEqual(rec['engineering'], 'телефон, интернет')
        with patch.object(parsing, 'etree', None):
            self.assertEqual(parsing.parse_detail_html(html), rec)

    def test_form_requires_explicit_building_type(self):
        self.assertNotIn('object_form', parsing.parse_detail_html(self.html()))
        html = self.html().replace('Офисное</td>', 'Здание</td>')
        self.assertEqual(parsing.parse_detail_html(html)['object_form'], 'building')

    def test_description_and_unlabelled_text_do_not_become_features(self):
        html = self.html().replace('</body>', '''
            <p>Есть охрана, газ.</p>
            <table class="realty_detail_additional_block"><tr><td><strong>Условия</strong></td></tr>
            <tr><td>Есть охрана, газ.</td></tr></table></body>''')
        rec = parsing.parse_detail_html(html)
        self.assertNotIn('has_security', rec)
        self.assertNotIn('engineering', rec)

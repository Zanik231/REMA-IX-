import concurrent.futures
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rema_parser import parsing
from rema_parser.performance import Measurements
from rema_parser.settings import PROJECT_ROOT


class PerformanceTests(unittest.TestCase):
    def test_compact_and_full_detail_parsers_agree(self):
        html = (PROJECT_ROOT / 'tests/fixtures/ru09_detail.html').read_text(encoding='utf-8')
        html = html.replace('<body>', '<body><table><tr><td><div>Реклама</div>')
        html = html.replace('</body>', '</td></tr></table></body>')
        compact = parsing.parse_detail_html(html)
        with patch.object(parsing, 'etree', None):
            self.assertEqual(parsing.parse_detail_html(html), compact)
        self.assertEqual(compact['date_published'].isoformat(), '2026-11-01')

    def test_listing_fast_and_fallback_paths_agree(self):
        html = '''<table class="realty"><tr><td>
            <a href="/realty?subaction=detail&amp;id=123">Карточка</a>
            <table class="realty"><tr><td><a href="/realty?subaction=detail&amp;id=456">Ещё</a></td></tr></table>
            </td></tr></table><span class="realty_stat">(Найдено <b>2</b>)</span>
            <a href="/realty?subaction=detail&amp;id=999">Реклама</a>'''
        fast = parsing.parse_listing_page(html)
        with patch.object(parsing, 'etree', None):
            self.assertEqual(parsing.parse_listing_page(html), fast)
        self.assertEqual(fast, ({'123': {}, '456': {}}, 2))

    def test_failed_http_has_no_delay_after_last_attempt(self):
        import requests
        session = unittest.mock.Mock()
        session.get.side_effect = requests.Timeout('timeout')
        with patch.object(parsing, '_session', return_value=session), patch.object(parsing.time, 'sleep') as sleep:
            result = parsing.http_get('https://example.test/')
        self.assertEqual(result.kind, 'failed')
        self.assertEqual(session.get.call_count, parsing.RETRY_ATTEMPTS)
        self.assertEqual(sleep.call_count, parsing.RETRY_ATTEMPTS - 1)
        session.get.side_effect = None
        session.get.return_value.status_code = 429
        with patch.object(parsing, '_session', return_value=session), patch.object(parsing.time, 'sleep') as sleep:
            self.assertEqual(parsing.http_get('https://example.test/').kind, 'failed')
        self.assertEqual(sleep.call_count, parsing.RETRY_ATTEMPTS - 1)

    def test_measurements_are_thread_safe_and_count_errors(self):
        metrics = Measurements()
        metrics.reset(enabled=True)
        def work(index):
            with metrics.time('parse'):
                return index
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(work, range(100)))
        with self.assertRaises(ValueError), metrics.time('error'):
            raise ValueError('expected')
        report = metrics.snapshot()
        self.assertEqual(report['stages']['parse']['count'], 100)
        self.assertEqual(report['stages']['error']['count'], 1)
        metrics.reset()
        with metrics.time('disabled'):
            pass
        self.assertEqual(metrics.snapshot()['stages'], {})

    def test_cli_writes_profile_without_database(self):
        from rema_parser import cli
        rec = parsing.new_record('123', 'sale')
        rec['check_status'] = parsing.STATUS_FOUND
        with tempfile.TemporaryDirectory() as temp:
            with patch('sys.argv', ['parser', '--ids', '123', '--no-db', '--profile', 'profile.json']), \
                    patch.dict(os.environ, {'REMA_LOG_DIR': temp}), \
                    patch.object(cli, 'PROJECT_ROOT', Path(temp)), \
                    patch.object(parsing, 'process_one', return_value=rec), \
                    patch.object(cli, 'DbWriter') as db:
                self.assertEqual(cli.main(), 0)
            report = json.loads((Path(temp) / 'profile.json').read_text(encoding='utf-8'))
        db.assert_not_called()
        self.assertGreaterEqual(report['wall_seconds'], 0)


if __name__ == '__main__':
    unittest.main()

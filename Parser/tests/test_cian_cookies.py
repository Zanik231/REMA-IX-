import json
from contextlib import redirect_stderr
from io import StringIO
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from rema_parser import cian_cookies
from rema_parser.records import SourceError


class CianCookieTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.path_patch = patch.object(cian_cookies, 'PROJECT_ROOT', self.root)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        self.env_patch = patch.dict(os.environ, {'REMA_CIAN_COOKIES_FILE': ''})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def write(self, value):
        path = self.root / 'cookies.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return str(path)

    def test_optional_default_and_explicit_missing_file(self):
        self.assertEqual(cian_cookies.read_browser_cookies(), [])
        with self.assertRaises(SourceError):
            cian_cookies.read_browser_cookies('missing.json')

    def test_browser_export_filters_domains_and_normalizes_attributes(self):
        cookies = cian_cookies.read_browser_cookies(self.write([
            dict(name='session', value='private', domain='.cian.ru', path='/', httpOnly=True,
                 expirationDate=time.time() + 3600, sameSite='no_restriction', hostOnly=False),
            dict(name='foreign', value='private', domain='.example.com'),
            dict(name='expired', value='private', domain='.cian.ru', expires=1),
        ]))
        self.assertEqual(len(cookies), 1)
        self.assertEqual(cookies[0]['sameSite'], 'None')
        self.assertTrue(cookies[0]['secure'])
        self.assertTrue(cookies[0]['httpOnly'])
        self.assertNotIn('hostOnly', cookies[0])

    def test_playwright_state_and_cookie_header(self):
        state = dict(cookies=[dict(name='session', value='a=b', domain='tomsk.cian.ru',
                                  path='/', expires=-1, sameSite='Lax')], origins=[])
        cookies = cian_cookies.read_browser_cookies(self.write(state))
        self.assertEqual(cookies[0]['value'], 'a=b')
        self.assertNotIn('expires', cookies[0])
        cookies = cian_cookies.read_browser_cookies(self.write('Cookie: session=a=b; second=two'))
        self.assertEqual([c['value'] for c in cookies], ['a=b', 'two'])
        self.assertTrue(all(c['domain'] == '.cian.ru' for c in cookies))

    def test_bad_file_does_not_expose_values(self):
        for value in ('private-secret', '{private-secret', 'session=private-secret\nother=x',
                      [dict(name='session', value='private-secret\n', domain='.cian.ru')],
                      [dict(name='session', value='private-secret', domain='cian.ru.evil.test')],
                      [dict(name='session', value='private-secret', domain='.cian.ru', expires=float('nan'))]):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(SourceError) as error:
                    cian_cookies.read_browser_cookies(self.write(value))
                self.assertNotIn('private-secret', str(error.exception))

    def test_environment_selects_file(self):
        filename = self.write('session=example')
        with patch.dict(os.environ, {'REMA_CIAN_COOKIES_FILE': filename}):
            self.assertEqual(cian_cookies.read_browser_cookies()[0]['name'], 'session')

    def test_default_text_cookie_file_is_loaded(self):
        folder = self.root / 'config'
        folder.mkdir()
        (folder / 'cian-browser-cookies.txt').write_text('session=example', encoding='utf-8')
        self.assertEqual(cian_cookies.read_browser_cookies()[0]['value'], 'example')

    def test_cli_accepts_live_cookie_import_and_rejects_other_modes(self):
        from rema_parser.cli import parse_args
        with patch('sys.argv', ['parser', '--source', 'ru09-cian', '--cian-login',
                                '--cian-local-captcha', '--cian-cookies', 'cookies.txt', '--media']):
            args = parse_args()
            self.assertEqual(args.cian_cookies, 'cookies.txt')
            self.assertEqual(args.sources, ('ru09', 'cian'))
        for options in (['--source', 'ru09'], ['--source', 'cian', '--cian-agent-api'],
                        ['--source', 'cian', '--cian-html-dir', 'archive']):
            with patch('sys.argv', ['parser', *options, '--cian-cookies', 'cookies.txt']), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit):
                    parse_args()

import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path, PureWindowsPath
from unittest.mock import Mock, patch

from playwright.sync_api import Error

from rema_parser import cian_cookies, cian_service_login as login
from rema_parser.records import SourceError


def browser_session(value, url=login.BASE):
    browser = Mock()
    context = browser.new_context.return_value
    page = context.new_page.return_value
    page.url = url
    page.goto.return_value.status = 200
    page.is_closed.return_value = False
    page.content.return_value = '<div data-name="UserRelated"></div>'
    context.cookies.return_value = [
        dict(name='example', value=value, domain='.cian.ru', path='/', httpOnly=True, secure=True),
        dict(name='other', value='unrelated', domain='example.test'),
    ]
    return browser


class CianServiceLoginTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'REMAParser.xml').touch()
        (self.root / 'scripts').mkdir()
        (self.root / 'scripts/windows_service.py').touch()
        self.config = self.root / 'config'
        self.config.mkdir()
        self.target = self.config / login.SESSION_FILE
        self.txt = self.target.with_suffix('.txt')
        self.txt.write_text('old=example', encoding='utf-8')
        self.chromium = Mock()
        self.first = browser_session('interactive-example')
        self.second = browser_session('verified-example')
        self.chromium.launch.side_effect = [self.first, self.second]
        self.output = StringIO()
        capture = redirect_stdout(self.output)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def test_only_the_service_installation_on_the_project_server_is_supported(self):
        self.assertEqual(login.service_root(login.SERVER.lower(), 'C:/any'),
                         PureWindowsPath('C:/Program Files/REMAParser'))
        self.assertEqual(login.service_root('other', login.SHARED_PROJECT),
                         PureWindowsPath(rf'\\{login.SERVER}\C$\Program Files\REMAParser'))
        for root in (r'\\other\SharedFiles\REMA\Parser', 'D:/REMA/Parser'):
            with self.assertRaises(SourceError):
                login.service_root('other', root)

    def test_fresh_window_then_independent_check_and_service_import(self):
        login.update_login(self.chromium, self.root)
        self.assertEqual([call.kwargs['headless'] for call in self.chromium.launch.call_args_list],
                         [False, False])
        self.chromium.launch_persistent_context.assert_not_called()
        for browser in (self.first, self.second):
            context = browser.new_context.return_value
            context.cookies.assert_called_once_with(login.BASE)
            browser.close.assert_called_once()
        self.first.new_context.return_value.add_cookies.assert_not_called()
        supplied = self.second.new_context.return_value.add_cookies.call_args.args[0]
        self.assertEqual([item['value'] for item in supplied], ['interactive-example'])
        with patch.object(cian_cookies, 'PROJECT_ROOT', self.root), \
                patch.dict(os.environ, {'REMA_CIAN_COOKIES_FILE': ''}):
            result = cian_cookies.read_browser_cookies()
        self.assertEqual([item['value'] for item in result], ['verified-example'])
        self.assertTrue(result[0]['httpOnly'])
        self.assertEqual(json.loads(self.target.read_text(encoding='utf-8')), result)
        self.assertEqual(self.txt.read_text(encoding='utf-8'), 'old=example')
        self.assertNotIn('example', self.output.getvalue())
        self.assertEqual(set(self.config.iterdir()), {self.target, self.txt})

    def test_failed_check_keeps_old_json_and_cleans_up(self):
        self.target.write_bytes(b'old')
        rejected = login.CianAccessError('private-example')
        with patch.object(login, '_wait_for_login', side_effect=[
                self.first.new_context.return_value.new_page.return_value, rejected]), \
                self.assertRaisesRegex(SourceError, 'повторный вход'):
            login.update_login(self.chromium, self.root)
        self.assertEqual(self.target.read_bytes(), b'old')
        self.assertEqual(set(self.config.iterdir()), {self.target, self.txt})
        self.assertNotIn('private-example', self.output.getvalue())

    def test_server_error_during_verification_preserves_previous_login(self):
        self.target.write_bytes(b'old')
        self.second.new_context.return_value.new_page.return_value.goto.return_value.status = 429
        with self.assertRaisesRegex(SourceError, 'HTTP 429'):
            login.update_login(self.chromium, self.root)
        self.assertEqual(self.target.read_bytes(), b'old')
        self.assertEqual(set(self.config.iterdir()), {self.target, self.txt})

    def test_browser_check_offers_one_manual_step_and_requires_an_authenticated_page(self):
        manual = browser_session('manually-confirmed')
        self.chromium.launch.side_effect = [self.first, manual]
        page = manual.new_context.return_value.new_page.return_value
        page.content.side_effect = ['<div class="captcha-root"></div>',
                                    '<div data-name="UserRelated"></div>',
                                    '<div data-name="UserRelated"></div>']
        with patch('rema_parser.cian_public.time.monotonic', side_effect=[0, 1, 0, 1, 2]):
            login.update_login(self.chromium, self.root)
        self.assertEqual([call.kwargs['headless'] for call in self.chromium.launch.call_args_list],
                         [False, False])
        self.assertEqual(json.loads(self.target.read_text(encoding='utf-8'))[0]['value'], 'manually-confirmed')
        self.assertIn('Пройдите проверку сайта', self.output.getvalue())

    def test_guest_after_manual_check_does_not_replace_the_session(self):
        self.target.write_bytes(b'old')
        manual = browser_session('guest')
        self.chromium.launch.side_effect = [self.first, manual]
        manual.new_context.return_value.new_page.return_value.content.return_value = (
            '<button data-name="LoginButton">Войти</button>')
        with patch('rema_parser.cian_public.time.monotonic', side_effect=[0, 1, 0, 1]), \
                self.assertRaisesRegex(SourceError, 'гостевую'):
            login.update_login(self.chromium, self.root)
        self.assertEqual(self.target.read_bytes(), b'old')
        self.assertEqual(set(self.config.iterdir()), {self.target, self.txt})

    def test_unknown_page_or_guest_does_not_trigger_extra_login(self):
        for state in ('guest', 'unknown', 'restricted'):
            with self.subTest(state=state), patch.object(
                    login, '_sign_in', side_effect=[[], login.CianLoginError(state)]) as run:
                with self.assertRaises(SourceError):
                    login.update_login(self.chromium, self.root)
                self.assertEqual(run.call_count, 2)
                self.assertFalse(self.target.exists())

    def test_successful_login_replaces_existing_json(self):
        self.target.write_bytes(b'old')
        login.update_login(self.chromium, self.root)
        self.assertEqual(json.loads(self.target.read_text(encoding='utf-8'))[0]['value'], 'verified-example')
        self.assertEqual(set(self.config.iterdir()), {self.target, self.txt})

    def test_closed_window_or_foreign_page_cannot_publish(self):
        with patch.object(login, '_wait_for_login', side_effect=login.CianAccessError('closed')), \
                self.assertRaisesRegex(SourceError, 'Окно закрыто'):
            login.update_login(self.chromium, self.root)
        self.chromium.launch.side_effect = [browser_session('example', 'https://cian.ru.example.test/')]
        with self.assertRaises(SourceError):
            login.update_login(self.chromium, self.root)
        self.assertEqual(list(self.config.iterdir()), [self.txt])

    def test_no_access_fails_before_interactive_login(self):
        with patch.object(login, 'NamedTemporaryFile', side_effect=PermissionError), \
                self.assertRaises(PermissionError):
            login.update_login(self.chromium, self.root)
        self.chromium.launch.assert_not_called()

    def test_concurrent_update_is_preserved(self):
        with login._destination(self.root) as publish:
            self.target.write_bytes(b'another-login')
            with self.assertRaisesRegex(SourceError, 'другом окне'):
                publish([])
        self.assertEqual(self.target.read_bytes(), b'another-login')
        self.assertEqual(set(self.config.iterdir()), {self.target, self.txt})

    def test_replace_failure_keeps_old_json(self):
        self.target.write_bytes(b'old')
        with patch.object(login.os, 'replace', side_effect=PermissionError), self.assertRaises(PermissionError):
            login.update_login(self.chromium, self.root)
        self.assertEqual(self.target.read_bytes(), b'old')
        self.assertEqual(set(self.config.iterdir()), {self.target, self.txt})

    def test_diagnostics_do_not_visit_the_site_or_save_a_session(self):
        login.update_login(self.chromium, self.root, check_only=True)
        self.first.new_page.return_value.goto.assert_not_called()
        self.first.new_context.assert_not_called()
        self.assertEqual(list(self.config.iterdir()), [self.txt])

    def test_server_check_reads_current_json_without_exporting_or_replacing_it(self):
        state = json.dumps([dict(name='latest', value='fake-value', domain='.cian.ru')])
        self.target.write_text(state, encoding='utf-8')
        with patch.object(login.socket, 'gethostname', return_value=login.SERVER):
            login.check_server_login(self.chromium, self.root)
        self.assertFalse(self.chromium.launch.call_args.kwargs['headless'])
        context = self.first.new_context.return_value
        self.assertEqual(context.add_cookies.call_args.args[0][0]['name'], 'latest')
        context.cookies.assert_not_called()
        self.assertEqual(self.target.read_text(encoding='utf-8'), state)
        self.assertNotIn('fake-value', self.output.getvalue())

    def test_server_check_stops_at_captcha_without_prompting_or_publishing(self):
        page = self.first.new_context.return_value.new_page.return_value
        page.content.return_value = '<div class="captcha-root"></div>'
        with patch.object(login.socket, 'gethostname', return_value=login.SERVER), \
                patch('rema_parser.cian_public.time.monotonic', side_effect=[0, 16]), \
                self.assertRaises(login.CianLoginError) as error:
            login.check_server_login(self.chromium, self.root)
        self.assertEqual(error.exception.state, 'captcha')
        page.wait_for_timeout.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_resume_uses_server_session_and_allows_login_on_guest_page(self):
        page = self.first.new_context.return_value.new_page.return_value
        page.content.side_effect = ['<button data-name="LoginButton"></button>'] * 2 + [
            '<div data-name="UserRelated"></div>'] * 2
        with patch.object(login.socket, 'gethostname', return_value=login.SERVER):
            login.update_login(self.chromium, self.root, resume=True)
        supplied = self.first.new_context.return_value.add_cookies.call_args.args[0]
        self.assertEqual([item['name'] for item in supplied], ['old'])
        self.assertEqual(json.loads(self.target.read_text(encoding='utf-8'))[0]['value'], 'verified-example')
        self.assertNotIn('example', self.output.getvalue())

    def test_server_check_rejects_workstation_before_reading_session(self):
        with patch.object(login.socket, 'gethostname', return_value='workstation'), \
                patch.object(login, 'read_browser_cookies') as read, self.assertRaises(SourceError):
            login.check_server_login(self.chromium, self.root)
        read.assert_not_called()
        self.chromium.launch.assert_not_called()

    def test_browser_errors_are_redacted(self):
        with patch.object(login, 'service_root', return_value=self.root), \
                patch('playwright.sync_api.sync_playwright'), \
                patch.object(login, '_sign_in', side_effect=Error('private-example')):
            self.assertNotEqual(login.main([]), 0)
        self.assertNotIn('private-example', self.output.getvalue())
        self.assertEqual(list(self.config.iterdir()), [self.txt])

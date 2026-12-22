from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import MagicMock, patch
import sys

from rema_parser import cli, description_ai
from rema_parser.records import VIEW_COMMERCIAL


class CollectionProgressTests(unittest.TestCase):
    def run_queue(self, done, finish_during_request=False):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(True,), (1, 'Офис.', ['power_kw']), (2, 'Склад.', ['power_kw']), None]
        def extract(*args, **kwargs):
            if finish_during_request:
                done.set()
            return {}, None
        with patch('psycopg2.connect', return_value=conn), \
                patch('rema_parser.database.ensure_address_coordinates'), \
                patch('rema_parser.database.ensure_source_price_columns'), \
                patch.object(description_ai, 'ensure_queue'), \
                patch.object(description_ai, 'schema_options', return_value={}), \
                patch.object(description_ai, '_requeue_land_fields'), \
                patch.object(description_ai, '_current_fields', return_value=dict(external_obj_id='123', object_view=VIEW_COMMERCIAL)), \
                patch.object(description_ai, 'missing_fields', return_value=['power_kw']), \
                patch.object(description_ai, 'extract_with_recheck', side_effect=extract) as infer:
            self.assertEqual(description_ai.process_queue({}, collection_done=done), 0)
        return infer.call_count

    def test_collection_completion_finishes_current_job_and_keeps_backlog(self):
        self.assertEqual(self.run_queue(Event(), finish_during_request=True), 1)

    def test_completion_before_final_poll_processes_one_final_job(self):
        done = Event()
        done.set()
        self.assertEqual(self.run_queue(done), 1)

    def test_standalone_ai_worker_can_drain_queue(self):
        self.assertEqual(self.run_queue(None), 2)

    def test_second_ai_worker_does_not_process_same_queue(self):
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (False,)
        with patch('psycopg2.connect', return_value=conn), \
                patch.object(description_ai, 'extract_with_recheck') as infer:
            self.assertEqual(description_ai.process_queue({}), 0)
        infer.assert_not_called()

    def test_log_keeps_console_stdout_and_stderr_visible(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"REMA_LOG_DIR": directory}):
            logfile = Path(directory) / 'run.log'
            console = StringIO()
            def collect(args):
                print('Прогресс сбора', flush=True)
                print('Сообщение stderr', file=sys.stderr, flush=True)
                return 0
            with patch('sys.argv', ['parser', '--no-db', '--log', str(logfile)]), \
                    redirect_stdout(console), patch.object(cli, '_main', side_effect=collect):
                self.assertEqual(cli.main(), 0)
            self.assertIn('Прогресс сбора', console.getvalue())
            text = logfile.read_text(encoding='utf-8')
            self.assertIn('Прогресс сбора', text)
            self.assertIn('Сообщение stderr', text)

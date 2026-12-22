"""Планирование только с временными журналами и подменёнными сетевыми вызовами."""
from contextlib import redirect_stdout
from datetime import timedelta
from io import StringIO
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from rema_parser import avito, cli, recovery, ru09, runner
from rema_parser.collection_progress import write_json_atomic
from rema_parser.records import SourceError
from scripts.service_control import ServiceControl, collection_options, tomsk, valid_request


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(cli, "PROJECT_ROOT", self.root))
        self.enterContext(patch.dict(os.environ, REMA_LOG_DIR=str(self.root / "logs")))
        self.output = self.enterContext(redirect_stdout(StringIO()))
        self.args = cli.parse_args(["--service"])
        self.db = self.enterContext(patch.object(cli, "DbWriter")).return_value
        self.db.stats = {"errors": 0}
        self.config = dict(host="test", database="db", port=123, user="test")
        self.control = ServiceControl(self.root)

    def test_dns_failure_schedules_only_failed_source_with_increasing_delays(self):
        with patch.object(time, "time", return_value=1000), patch.object(
                ru09, "collect", side_effect=SourceError("NameResolutionError")):
            self.assertEqual(cli._collect("ru09", self.args, self.config, []), 3)
            self.assertEqual(recovery.pending(self.root), {"ru09": 1300})
            self.assertIsNone(recovery.take_due(self.root, recovery.pending(self.root)))
        self.assertIn("[ru09/сеть]", self.output.getvalue())
        with patch.object(time, "time", return_value=1300):
            job = recovery.take_due(self.root, recovery.pending(self.root))
            self.assertEqual(job["sources"], ["ru09"])
            self.assertFalse(recovery.pending(self.root))
            opts = collection_options(self.args, job, self.root / "a.log")
            self.assertEqual(opts.sources, ("ru09",))
            self.assertFalse(opts.enrich_descriptions)
            self.assertTrue(opts.no_geocode)
            with patch.object(recovery.socket, "getaddrinfo", side_effect=socket.gaierror()), \
                    patch.object(cli, "_collect") as collect, patch.object(cli, "_deduplicate") as dedup:
                self.assertEqual(cli._main(opts), 3)
                collect.assert_not_called()
                dedup.assert_not_called()
            self.assertEqual(recovery.pending(self.root), {"ru09": 1900})
        with patch.object(time, "time", return_value=1900), patch.object(recovery.socket, "getaddrinfo"), \
                patch.object(ru09, "collect", return_value=iter([])), patch.object(cli, "_deduplicate", return_value=0):
            self.assertEqual(cli._run_once(opts), 0)
            self.assertFalse(recovery.pending(self.root))
            self.assertIn("[REMA] Повтор площадок", (self.root / "a.log").read_text(encoding="utf-8"))

    def test_backoff_stops_growing_at_one_hour_and_success_resets_it(self):
        with patch.object(time, "time", return_value=500):
            for delay in (5, 10, 20, 40, 60, 60):
                recovery.record_result(self.root, "cian", offline=True)
                self.assertEqual(recovery.pending(self.root), {"cian": 500 + delay * 60})
            recovery.record_result(self.root, "cian")
            self.assertFalse(recovery.pending(self.root))
            recovery.record_result(self.root, "cian", offline=True)
            self.assertEqual(recovery.pending(self.root), {"cian": 800})

    def test_no_retry_for_login_or_markup_and_no_earlier_than_site_delay(self):
        for error in (SourceError("Не распознана разметка"), avito.AvitoRateLimited("CAPTCHA")):
            with patch.object(avito, "collect", side_effect=error):
                self.assertEqual(cli._collect("avito", self.args, self.config, []), 3)
            self.assertFalse(recovery.pending(self.root))
        path = self.root / "logs/avito-pause.json"
        with patch.object(time, "time", return_value=1000), patch.object(
                avito, "collect", side_effect=avito.AvitoRateLimited("Осталось 300 сек.", planned=True)):
            write_json_atomic(path, dict(until=1300.7, attempts=1, requested=True))
            self.assertEqual(cli._collect("avito", self.args, self.config, []), 0)
            jobs = recovery.pending(self.root)
            self.assertEqual(jobs, {"avito": 1301})
        with patch.object(time, "time", return_value=1350):
            write_json_atomic(path, dict(until=3000, attempts=1, requested=True))
            self.assertIsNone(recovery.take_due(self.root, jobs))
            self.assertEqual(recovery.pending(self.root), {"avito": 3000})
            self.assertTrue(path.is_file())

    def test_scheduled_repeat_survives_restart_and_does_not_move_full_deadline(self):
        due = tomsk() + timedelta(minutes=80)
        self.control.finish(due, 0)
        for source in ("cian", "avito"):
            write_json_atomic(self.root / f"logs/{source}-recovery.json", dict(due=1, attempt=0))
        control = ServiceControl(self.root)
        request = control.wait(control.restore(120))
        self.assertFalse(valid_request(dict(request, ticket="x"), "x"))
        self.assertEqual(request["sources"], ["avito", "cian"])
        with patch.object(control, "wait", side_effect=[request, KeyboardInterrupt]):
            collect = Mock(return_value=0)
            self.assertEqual(runner.run_service(collect, 120, control), 0)
        self.assertEqual(control.state["due"], due.isoformat())
        self.assertEqual(control.state["mode"], "recovery")
        self.assertTrue(Path(collect.call_args.args[0]["log"]).name.startswith("recovery_"))
        self.assertFalse(recovery.pending(self.root))

    def test_cli_service_resumes_only_scheduled_site(self):
        calls = []
        def run(request):
            calls.append(request)
            if request:
                return 130
            write_json_atomic(self.root / "logs/cian-recovery.json", dict(due=1, attempt=0))
            return 0
        self.assertEqual(runner.run_service(run, 120, recovery_root=self.root), 0)
        self.assertEqual(calls[0], None)
        self.assertEqual(calls[1]["sources"], ["cian"])

    def test_stop_after_three_consecutive_dns_errors_not_after_single_failure(self):
        def records():
            for i in range(10):
                yield dict(ru09.new_record(str(i), "sale"), check_status=ru09.STATUS_FAILED,
                           notes=["getaddrinfo failed"])
        with patch.object(ru09, "collect", return_value=records()):
            self.assertEqual(cli._collect("ru09", self.args, self.config, []), 3)
        self.assertEqual(self.db.save.call_count, 3)
        self.assertIn("ru09", recovery.pending(self.root))

    def test_cleanup_preview_has_no_collection_side_effects(self):
        opts = cli.parse_args(["--preview-log-cleanup", "--log-retention-days", "60"])
        with patch.object(cli, "cleanup_logs") as cleanup, patch.object(cli, "_main") as main:
            self.assertEqual(cli._run_once(opts), 0)
        main.assert_not_called()
        cleanup.assert_called_once_with(self.root / "logs", 60, dry_run=True)
        self.assertFalse((self.root / "logs").exists())

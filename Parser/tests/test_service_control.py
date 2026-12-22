import json
import os
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from rema_parser import cli, runner
from scripts.service_control import ServiceControl, collection_options, tomsk, valid_request


class ServiceControlTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with patch("sys.argv", ["parser", "--service", "--media-dir", "media"]):
            self.opts = cli.parse_args()
        self.logs = self.root / "shared/logs"
        env = patch.dict(os.environ, REMA_LOG_DIR=str(self.logs))
        env.start()
        self.addCleanup(env.stop)
        self.due = tomsk() + timedelta(minutes=5)
        self.control = ServiceControl(self.root)
        self.control.finish(self.due, 0)
        self.command = dict(ticket=self.control.state["ticket"], id="a"*32, mode="trial", source="ru09",
                            operation="rent", kind="land", pages="3", limit="1")

    def options(self, job):
        return collection_options(self.opts, job["request"], Path(job["log"]))

    def send(self, **changes):
        request = dict(self.command, **changes)
        self.control.request.write_text(json.dumps(request), encoding="utf-8")
        return request

    def test_selected_trial_does_not_change_service_options_or_touch_database(self):
        self.send()
        opts = self.options(self.control.begin(self.control.wait(self.due), self.due))
        self.assertTrue(opts.no_db and opts.headless and opts.service and opts.no_removal_check)
        self.assertFalse(opts.enrich_descriptions or opts.full)
        self.assertEqual((opts.sources, opts.operation, opts.property_type, opts.pages, opts.limit),
                         (("ru09",), "rent", "land", 3, 1))
        self.assertEqual(Path(opts.log).parent, self.logs)
        self.assertEqual(Path(opts.export).parent, Path(opts.media_dir).parent)
        self.assertEqual(Path(opts.export).parent.parent, self.logs.parent / "exports/desktop")
        self.assertTrue(self.opts.full and not self.opts.no_db and not self.opts.log)
        self.assertFalse(self.control.request.exists())
        self.control.finish(self.due, 0)
        self.send()
        self.assertIsNone(self.control.take())

    def test_manual_full_rechecks_ru09_without_affecting_schedule(self):
        self.opts.ru09_recheck_hours = 4
        self.assertEqual(collection_options(self.opts, {"mode": "full"}, "a.log").ru09_recheck_hours, 0)
        self.assertEqual(collection_options(self.opts, None, "b.log").ru09_recheck_hours, 4)

    def test_request_is_restricted_and_expires(self):
        for changed in ({"mode": "cmd"}, {"log": "bad"}, {"source": "../../"}, {"limit": -1},
                        {"id": 8}, {"ticket": "old"}, {"pages": "9999"}, {"kind": "other"}):
            self.send(**changed)
            self.assertIsNone(self.control.take())
        self.send()
        os.utime(self.control.request, (1, 1))
        self.assertIsNone(self.control.take())
        self.control.request.write_bytes(b"{")
        self.assertIsNone(self.control.take())
        self.assertFalse(valid_request(self.command, None))

    def test_schedule_survives_restart_and_old_command_expires(self):
        self.send()
        self.assertEqual(self.control.restore(120), self.due)
        self.assertIsNone(self.control.take())
        self.control.finish(tomsk() - timedelta(seconds=1), 0)
        self.assertIsNone(self.control.restore(120))

    def test_writes_use_service_archive_without_removal_check(self):
        request = self.send(mode="write", source="all", limit="all")
        opts = self.options(self.control.begin(request, self.due))
        self.assertEqual(opts.sources, self.opts.sources)
        self.assertEqual(opts.media_dir, self.opts.media_dir)
        self.assertFalse(opts.no_db or opts.full or opts.limit or opts.export)
        self.assertTrue(opts.no_removal_check)
        self.assertEqual(self.control.restore(120), self.due)
        self.assertEqual(self.control.state["code"], 130)

    def test_manual_keeps_deadline_full_resets_it(self):
        for full in (False, True):
            with self.subTest(full=full):
                self.control.finish(self.due, 0)
                item = dict(self.command, ticket=self.control.state["ticket"])
                if full:
                    item = dict(id=item["id"], ticket=item["ticket"], mode="full")
                self.assertTrue(valid_request(item, item["ticket"]))
                with patch.object(self.control, "wait", side_effect=[item, KeyboardInterrupt]) as waiting:
                    collect = Mock(return_value=6)
                    runner.run_service(collect, 120, self.control)
                self.assertEqual(self.options(collect.call_args.args[0]).full, full)
                self.assertEqual(waiting.call_args_list[0].args[0], self.due)
                self.assertEqual(waiting.call_args_list[1].args[0] == self.due, not full)
                self.assertEqual(self.control.state["code"], 6)
                self.assertEqual(self.control.state["id"], item["id"])

    def test_stop_handshake_blocks_new_commands_and_resumes(self):
        item = dict(id=self.command["id"], ticket=self.command["ticket"], mode="hold")
        self.control.request.write_text(json.dumps(item), encoding="utf-8")
        with patch("scripts.service_control.time.sleep", side_effect=[None, KeyboardInterrupt]) as sleep:
            with self.assertRaises(KeyboardInterrupt):
                self.control.wait(self.due)
        self.assertEqual(sleep.call_args_list[0].args, (60,))
        self.assertEqual(self.control.state["phase"], "idle")
        self.assertNotEqual(self.control.state["ticket"], item["ticket"])

    def test_busy_full_request_keeps_automatic_deadline(self):
        item = dict(id=self.command["id"], ticket=self.command["ticket"], mode="full")
        with patch.object(self.control, "wait", side_effect=[item, KeyboardInterrupt]):
            runner.run_service(Mock(return_value=8), 120, self.control)
        self.assertEqual(self.control.state["due"], self.due.isoformat())
        self.assertEqual(self.control.state["code"], 8)

    def test_scheduled_collection_without_requests(self):
        self.control.status.unlink()
        collect = Mock(return_value=130)
        self.assertEqual(runner.run_service(collect, 120, self.control), 0)
        self.assertEqual(self.control.state["mode"], "schedule")
        self.assertTrue(self.options(collect.call_args.args[0]).full)

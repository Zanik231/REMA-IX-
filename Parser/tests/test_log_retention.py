"""Проверки очистки только в отдельных временных каталогах."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from rema_parser import log_retention as retention
from rema_parser.records import TOMSK_TIMEZONE


class LogRetentionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.now = datetime(2026, 12, 20, 12, 0, tzinfo=TOMSK_TIMEZONE)
        self.enterContext(patch.object(retention.time, "time", return_value=self.now.timestamp()))
        self.old = (self.now - timedelta(days=200)).timestamp()

    def write(self, path, text):
        path.write_text(text, encoding="utf-8")
        os.utime(path, (self.old, self.old))
        return path

    def run_log(self, age, kind="collect"):
        stamp = (self.now - timedelta(days=age)).strftime(retention.STAMP)
        log = self.root / f"{kind}_{stamp}.log"
        return self.write(log, f"[REMA] Журнал: {log}\nПроверка.\nРезультат: ru09=0\n")

    def history(self, kind="collect"):
        for i in range(retention.KEEP_LAST):
            self.run_log(100 + i, kind)
        return self.run_log(140, kind)

    def test_preview_and_cleanup_keep_last_per_type_and_preserve_unrelated_files(self):
        logs = [self.history(kind) for kind in ("collect", "server", "recovery")]
        vat = self.write(logs[0].with_suffix(".ru09.0a11bc93.vat.jsonl"),
                         '{"source": "Ру09", "has_nds": false, "check_status": "найдено"}\n')
        audit = self.write(logs[1].with_suffix(".cian.json"), '{"missing_meaning": "Ошибка", "records": []}')
        quality = self.write(logs[2].with_suffix(".avito.quality.json"), '{"source": "avito", "sections": {}}')
        candidates = set(logs + [vat, audit, quality])
        for suffix in (".pdf", ".log.bak", ".ru09.XX.vat.jsonl", ".price.png", ".zip", ".unknown.json"):
            self.write(logs[0].with_suffix(suffix), "посторонний файл")
        for name in ("avito-pause.json", "ru09-recent.json", "collect_ru09.lock", "cian-progress.json",
                     "collect_2026-03-01_09-10-12_123456.avito.0afc215b.vat.jsonl", "collect_invalid.log"):
            self.write(self.root / name, "сохранить")
        sub = self.root / "desktop"
        sub.mkdir()
        nested = self.write(sub / logs[0].name, logs[0].read_text(encoding="utf-8"))
        before = set(self.root.iterdir())
        self.assertEqual(retention.cleanup_logs(self.root, 90, dry_run=True), 6)
        self.assertIn(vat.name, self.out.getvalue())
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(retention.cleanup_logs(self.root, 90), 6)
        self.assertEqual(set(self.root.iterdir()), before - candidates)
        self.assertTrue(nested.exists())
        self.assertEqual(retention.cleanup_logs(self.root, 90), 0)

    def test_timestamps_and_contents_must_confirm_old_completed_run(self):
        log = self.history()
        self.write(log, f"[REMA] Журнал: {log}\nСбор продолжается.")
        self.write(self.run_log(143), "Пользовательские заметки\nРезультат: ru09=0")
        updated = self.run_log(144)
        os.utime(updated, (self.now.timestamp(), self.now.timestamp()))
        audit = self.run_log(145).with_suffix(".cian.json")
        self.write(audit, "Заметки")
        for i in range(6):
            self.run_log(1 + i)
        # После добавления свежих запусков старые пять журналов могут быть удалены.
        self.assertEqual(retention.cleanup_logs(self.root, 90), retention.KEEP_LAST)
        self.assertEqual(retention.cleanup_logs(self.root, 90), 0)
        self.assertEqual(len(list(self.root.glob("*.log"))), 10)

    def test_disabled_invalid_duration_and_links(self):
        log = self.history()
        self.assertEqual(retention.cleanup_logs(self.root, 0), 0)
        for bad in (-1, True, 2.5):
            with self.assertRaises(ValueError):
                retention.cleanup_logs(self.root, bad)
        # У тестовой учётной записи может не быть прав на создание ссылок.
        original = Path.lstat
        for mode, links, attrs in ((stat.S_IFREG, 2, 0), (stat.S_IFLNK, 1, 0),
                                   (stat.S_IFREG, 1, stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            linked = SimpleNamespace(st_mode=mode, st_nlink=links, st_file_attributes=attrs, st_mtime=self.old)
            with patch.object(Path, "lstat", lambda p: linked if p == log else original(p)):
                self.assertEqual(retention.cleanup_logs(self.root, 90), 0)
            self.assertTrue(log.exists())

    def test_file_changed_between_scan_and_deletion_is_kept(self):
        target = self.history()
        recognize = retention._recognized
        def edit(path, size):
            valid = recognize(path, size)
            self.write(path, "Другой файл")
            return valid
        with patch.object(retention, "_recognized", side_effect=edit):
            self.assertEqual(retention.cleanup_logs(self.root, 90), 0)
        self.assertEqual(target.read_text(encoding="utf-8"), "Другой файл")

    def test_locked_file_does_not_prevent_other_runs(self):
        log = self.history()
        other = self.run_log(160)
        unlink = Path.unlink
        def locked(path):
            if path == log:
                raise PermissionError
            unlink(path)
        with patch.object(Path, "unlink", locked):
            self.assertEqual(retention.cleanup_logs(self.root, 90), 1)
        self.assertIn("PermissionError", self.out.getvalue())
        self.assertTrue(log.exists())
        self.assertFalse(other.exists())

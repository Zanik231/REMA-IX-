"""Вывод CLI и журнал приложения Windows на локальных карточках."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rema_parser import avito, cian, cli, media, ru09
from rema_parser.records import STATUS_FOUND, SourcePaused, new_listing


def ru09_record(identifier, *args, **kwargs):
    return dict(ru09.new_record(identifier, "sale"), check_status=STATUS_FOUND)


class CollectionOutputTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.log = self.folder / "collect.log"
        self.enterContext(patch.dict(os.environ, {"REMA_LOG_DIR": str(self.folder), "REMA_AUTO_LOG": "0"}))

    def collect(self, *args, code=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = cli._run_once(cli.parse_args(["--no-db", *args]))
        self.assertEqual(result, code)
        return out.getvalue(), err.getvalue()

    def test_vat_evidence_only_in_report_and_summary_only_in_log(self):
        body = (Path(__file__).parent / "fixtures/ru09_detail.html").read_text(encoding="utf-8")
        body = body.replace("НДС включен.", "НДС по договору. Текст объявления.")
        (self.folder / "123.html").write_text(body, encoding="utf-8")
        prefix = self.folder / "sample"
        out, err = self.collect("--ru09-html-dir", str(self.folder), "--log", str(self.log),
                                "--export", str(prefix))
        log = self.log.read_text(encoding="utf-8")
        self.assertIn("Результат: ru09=0", out)
        self.assertIn("[Выгрузка]", out)
        self.assertNotIn("НДС", out + err)
        self.assertNotIn(".vat.", out + err)
        self.assertNotIn("Текст объявления", out + err + log)
        self.assertIn("[ru09/НДС] Итог:", log)
        self.assertIn("не определён: 1", log)
        audit, = self.folder.glob("*.vat.jsonl")
        self.assertIn(audit.name, log)
        entry = json.loads(audit.read_text(encoding="utf-8"))
        self.assertEqual(entry["diagnostic"]["status"], "unrecognized")
        self.assertIn("Текст объявления", entry["diagnostic"]["evidence"][0]["text"])
        self.assertEqual(json.loads(prefix.with_suffix(".vat.json").read_text(encoding="utf-8")), [entry])

    def test_verbose_without_log_is_local_to_this_run(self):
        args = ("--ids", "123")
        with patch.object(ru09, "http_get", return_value=ru09.Fetch("gone", 404, None, "HTTP 404")), \
                patch.object(ru09.time, "sleep"):
            verbose, _ = self.collect(*args, "--verbose", code=3)
            brief, err = self.collect(*args, code=3)
        self.assertIn("[ru09/НДС] Итог:", verbose)
        self.assertNotIn("НДС", brief + err)
        self.assertIn("страница недоступна", brief)
        self.assertEqual(len(list(self.folder.glob("*.vat.jsonl"))), 2)

    def test_pause_visible_without_empty_report(self):
        with patch.object(avito, "collect", side_effect=SourcePaused("HTTP 429. Пауза.")):
            out, _ = self.collect("--source", "avito", "--log", str(self.log), code=3)
        for text in (out, self.log.read_text(encoding="utf-8")):
            self.assertIn("HTTP 429", text)
            self.assertIn("Результат: avito=3", text)
            self.assertNotIn("НДС", text)
        self.assertFalse(list(self.folder.glob("*.vat.jsonl")))

    def test_browser_progress_keeps_each_card_in_desktop_log_and_errors_on_screen(self):
        for site in (cian, avito):
            with self.subTest(site=site.SOURCE_NAME):
                source = site.__name__.split(".")[-1]
                rows = [dict(new_listing(site.SOURCE_NAME, i, "", "sale"), check_status=STATUS_FOUND,
                             _screenshot_page=object()) for i in range(1, 12)]
                with patch.object(site, "collect", return_value=iter(rows)), \
                        patch.object(media, "capture_browser_media",
                                     side_effect=[True, media.MediaError("Ошибка снимка")] + [False] * 9):
                    out, _ = self.collect("--source", source, "--log", str(self.log), code=6)
                log = self.log.read_text(encoding="utf-8")
                for text in (out, log):
                    self.assertIn(f"[{source}] Карточка 1, ID 1", text)
                    self.assertIn(f"[{source}] Карточка 10, ID 10", text)
                    self.assertIn(f"[{source}/медиа] 2: Ошибка снимка", text)
                self.assertEqual(out.count(f"[{source}] Карточка "), 2)
                self.assertEqual(log.count(f"[{source}] Карточка "), 11)

    def test_ru09_keeps_final_count_and_intermediate_log_progress(self):
        ids = ",".join(str(i) for i in range(1, 103))
        with patch.object(ru09, "process_one", side_effect=ru09_record):
            out, _ = self.collect("--ids", ids, "--log", str(self.log))
        self.assertIn("обработано 100/102", out)
        self.assertIn("обработано 102/102", out)
        self.assertNotIn("обработано 25/102", out)
        self.assertIn("обработано 25/102", self.log.read_text(encoding="utf-8"))

    def test_paginated_search_keeps_end_of_section_and_verbose_has_no_duplicates(self):
        args = ("--operation", "sale", "--property-type", "commercial", "--pages", "2")
        for verbose in (False, True):
            logfile = self.folder / f"{verbose}.log"
            pages = [({str(i): {}}, 2) for i in (1, 2)]
            with self.subTest(verbose=verbose), patch.object(ru09.time, "sleep"), \
                    patch.object(ru09, "http_get", return_value=ru09.Fetch("ok", 200, "", None)), \
                    patch.object(ru09, "parse_listing_page", side_effect=pages), \
                    patch.object(ru09, "process_one", side_effect=ru09_record):
                out, _ = self.collect(*args, "--log", str(logfile), *(["--verbose"] if verbose else []))
            log = logfile.read_text(encoding="utf-8")
            self.assertEqual(out.count("[ru09] стр.1:"), int(verbose))
            self.assertEqual(out.count("[ru09] стр.2:"), 1)
            self.assertEqual(log.count("[ru09] стр."), 2)
            self.assertEqual(log.count("[ru09/НДС] Итог:"), 1)
            if verbose:
                self.assertEqual(out, log)

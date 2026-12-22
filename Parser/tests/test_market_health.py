from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

from rema_parser import market_health as health
from rema_parser.records import TOMSK_TIMEZONE


NOW = datetime(2026, 12, 22, 16, tzinfo=TOMSK_TIMEZONE)


class HealthTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root/"logs/market"
        self.directory.mkdir(parents=True)
        env = patch.dict(os.environ, REMA_DAILY_BACKUP="1", REMA_BACKUP_DIR="", REMA_TELEGRAM_ENABLED="")
        env.start()
        self.addCleanup(env.stop)

    def test_offline_snapshot_queues_and_untrusted_input(self):
        folder = self.root/"media/.photo-queue/avito"
        folder.mkdir(parents=True)
        (folder/"10.json").write_text("{}")
        (folder/"pause.json").write_text(json.dumps({"until":int(NOW.timestamp())+20}))
        plan = dict(steps=dict(ru09=dict(processed=128, status="complete", reason=""),
                               cian=dict(processed=12, status="partial", reason="проверка доступа <secret>")))
        (self.directory/"collection-plan.json").write_text(json.dumps(plan))
        notices = ("Авито · плановая пауза", "проверьте резервное копирование (PermissionError)", "private")
        rows = [dict(site="Авито", active=True, stale=True, price_issue="test"), dict(site="Авито", active=False)]
        with patch.object(health, "_probe") as probe:
            self.assertTrue(health.refresh(None, self.directory, notices, rows=rows, root=self.root, now=NOW))
            probe.assert_not_called()
        page = (self.directory/"health.html").read_text(encoding="utf-8")
        for text in ("Активных 1 · без проверки 7 дней 1", "Плановая пауза", "Проверка доступа", "В снимке 1",
                     "Пауза — Авито", "Проверить доступ", "обработано 128", "Без подключения"):
            self.assertIn(text, page)
        for text in ("<secret>", "private", "PermissionError"):
            self.assertNotIn(text, page)

    def test_corrupted_plan_and_database_failure_are_local(self):
        (self.directory/"collection-plan.json").write_text('{"steps": [1]}')
        with patch.object(health, "_probe", side_effect=ValueError("secret")), \
                patch.dict(os.environ, REMA_TELEGRAM_ENABLED="1"):
            (self.directory/"telegram-status.json").write_text('{"status":"unknown"}')
            page = health.render({"password":"secret"}, self.directory, root=self.root)
        self.assertIn("Ошибка чтения", page)
        self.assertIn("Нет подтверждения", page)
        self.assertNotIn("secret", page)

    def test_restore_marker_validity_and_age(self):
        folder = self.root/"config/daily-backups"
        folder.mkdir(parents=True)
        (folder/"rema_2026-99-99.dump").write_bytes(b"bad")
        dump = folder/"rema_2026-12-22.dump"
        dump.write_bytes(b"sample")
        marker = dump.with_suffix(".verified.json")
        self.assertEqual(health._backup(self.root, NOW, ())[0], "warn")
        marker.write_text(json.dumps(dict(day="2026-12-22", mtime=dump.stat().st_mtime_ns,
                                          size=dump.stat().st_size, listings=123, prices=345)))
        self.assertEqual(health._backup(self.root, NOW, ())[0], "ok")
        self.assertEqual(health._backup(self.root, NOW.replace(day=24), ())[0], "warn")
        dump.write_bytes(b"changed")
        self.assertEqual(health._backup(self.root, NOW, ())[0], "warn")
        with patch.dict(os.environ, REMA_DAILY_BACKUP="0"):
            self.assertEqual(health._backup(self.root, NOW, ())[0], "wait")

    @unittest.skipUnless(os.getenv("REMA_TEST_DSN"), "Set REMA_TEST_DSN for isolated PostgreSQL tests")
    def test_postgres_active_counts_and_optional_queues(self):
        import psycopg2
        from psycopg2 import sql
        schema = "rema_health_" + uuid.uuid4().hex
        cfg = {"dsn":os.environ["REMA_TEST_DSN"], "options":"-c search_path="+schema}
        with closing(psycopg2.connect(**cfg)) as conn:
            try:
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                    cur.execute("""CREATE TABLE source_platform(id_source int, name text);
                                CREATE TABLE market_supply(id_supply int, id_source int,
                                                            is_active boolean, date_last timestamptz);
                                INSERT INTO source_platform VALUES (1,'Авито');
                                INSERT INTO market_supply VALUES
                                    (1,1,true,now()),(2,1,true,now()-interval '10 days'),(3,1,false,now())""")
                state = health._probe(cfg)
                self.assertEqual(state["counts"], {"Авито":(2,1)})
                self.assertEqual((state["total"], state["active"]), (3,2))
                self.assertIsNone(state["review"])
                self.assertIsNone(state["jobs"])
                with conn, conn.cursor() as cur:
                    cur.execute("""CREATE TABLE listing_priority(id_supply int);
                                CREATE TABLE description_ai_job(id_supply int, completed_at timestamptz);
                                INSERT INTO listing_priority VALUES (1),(3);
                                INSERT INTO description_ai_job VALUES (1,now()),(2,null),(3,null)""")
                state = health._probe(cfg)
                self.assertEqual((state["review"], state["jobs"]), (1,1))
            finally:
                conn.rollback()
                with conn, conn.cursor() as cur:
                    cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))

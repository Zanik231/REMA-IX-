"""Отдельная проверка пересоздания БД: нужна тестовая роль с CREATEDB."""
import os
import unittest
from unittest.mock import patch
import uuid

from rema_parser.settings import PROJECT_ROOT
from scripts.db_admin import initialize


@unittest.skipUnless(os.getenv('REMA_TEST_ADMIN_DSN'), 'Set REMA_TEST_ADMIN_DSN for database reset tests')
class AdminTests(unittest.TestCase):
    def test_create_preserve_reset_and_atomic_failure(self):
        import psycopg2
        from psycopg2 import sql
        config = psycopg2.extensions.parse_dsn(os.environ['REMA_TEST_ADMIN_DSN'])
        config.pop('dbname', None)
        config['database'] = 'REMA_test_' + uuid.uuid4().hex
        admin = psycopg2.connect(**dict(config, database='postgres'))
        admin.autocommit = True
        try:
            initialize(config)
            conn = psycopg2.connect(**config)
            conn.autocommit = True
            try:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO region (name) VALUES ('Keep me')")
                    initialize(config)
                    cur.execute("SELECT count(*) FROM region WHERE name='Keep me'")
                    self.assertEqual(cur.fetchone()[0], 1)
                    schema = (PROJECT_ROOT / 'sql/DB.sql').read_text(encoding='utf-8')
                    broken = schema.replace('COMMIT;', 'SELECT missing_column FROM region; COMMIT;')
                    with patch('pathlib.Path.read_text', return_value=broken):
                        with self.assertRaises(psycopg2.Error):
                            initialize(config, recreate=True)
                    cur.execute("SELECT count(*) FROM region WHERE name='Keep me'")
                    self.assertEqual(cur.fetchone()[0], 1, 'Failed reset must preserve original data')
                    initialize(config, recreate=True)
                    cur.execute("SELECT count(*) FROM region WHERE name='Keep me'")
                    self.assertEqual(cur.fetchone()[0], 0)
                    cur.execute('SELECT count(*) FROM market_supply')
                    self.assertEqual(cur.fetchone()[0], 0)
            finally:
                conn.close()
        finally:
            with admin.cursor() as cur:
                cur.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(config['database'])))
            admin.close()

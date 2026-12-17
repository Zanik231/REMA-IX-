import json
from contextlib import closing
import os
from pathlib import Path
import sys
import unittest
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'Parser'))
sys.path.insert(0, str(root / 'Parser/tests'))
import psycopg2
from psycopg2.extensions import make_dsn
from rema_parser.settings import DB_CONFIG
from scripts.normalize_renovation import migrate

name = json.loads((root / 'outputs/renovation-testdb.json').read_text(encoding='utf-8'))['database']
assert name.startswith('rema_renovation_test_') and name != DB_CONFIG['database']
config = dict(DB_CONFIG, database=name)
os.environ['REMA_TEST_DSN'] = make_dsn(**config)
suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(module) for module in
    ('test_parser', 'test_cian_renovation', 'test_postgres_export', 'test_cian_field_repair'))
result = unittest.TextTestRunner(verbosity=1).run(suite)
if not result.wasSuccessful():
    sys.exit(1)
with closing(psycopg2.connect(**config)) as conn:
    report = migrate(conn, apply=True)
    assert migrate(conn, apply=True)['changed'] == 0
(root / 'outputs/renovation-test-result.json').write_text(
    json.dumps({'tests': result.testsRun, 'success': True, 'restoredCloneMigration': report}, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(report, ensure_ascii=False))

import json
import os
from pathlib import Path
import sys
import unittest
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'Parser'))
sys.path.insert(0, str(root / 'Parser/tests'))
from psycopg2.extensions import make_dsn
from rema_parser.settings import DB_CONFIG
name = json.loads((root / 'outputs/renovation-testdb.json').read_text(encoding='utf-8'))['database']
assert name.startswith('rema_renovation_test_') and name != DB_CONFIG['database']
os.environ['REMA_TEST_DSN'] = make_dsn(**dict(DB_CONFIG, database=name))
suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(module) for module in
    ('test_avito', 'test_avito_screenshot_layout', 'test_media', 'test_cian_photo_backfill', 'test_cian_screenshot_layout', 'test_parser', 'test_cian_renovation'))
result = unittest.TextTestRunner(verbosity=1).run(suite)
if not result.wasSuccessful(): sys.exit(1)
(root / 'outputs/avito-test-result.json').write_text(json.dumps({'tests': result.testsRun, 'success': True}), encoding='utf-8')

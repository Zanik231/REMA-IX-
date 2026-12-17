"""Create and validate a PostgreSQL custom-format backup before deployment."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'Parser'))
from rema_parser.settings import DB_CONFIG
import psycopg2

stamp = datetime.now(timezone(timedelta(hours=7))).strftime('%Y%m%d_%H%M%S')
backup_dir = root / 'Parser' / 'backup'
backup_dir.mkdir(exist_ok=True)
dump_path = backup_dir / f'before_full_for_dev_v2_{stamp}.dump'
partial = dump_path.with_suffix('.dump.partial')
pg_bin = Path(r'C:\Program Files\PostgreSQL\18\bin')
env = os.environ.copy()
env['PGPASSWORD'] = DB_CONFIG['password']
env['PGCLIENTENCODING'] = 'UTF8'
args = ['--host', str(DB_CONFIG['host']), '--port', str(DB_CONFIG['port']),
        '--username', DB_CONFIG['user'], '--dbname', DB_CONFIG['database']]
print('Creating database backup:', dump_path, flush=True)
subprocess.run([str(pg_bin/'pg_dump.exe'), *args, '--format=custom', '--file', str(partial)],
               env=env, check=True, timeout=600)
listing = subprocess.check_output([str(pg_bin/'pg_restore.exe'), '--list', str(partial)], env=env)
assert b'TABLE DATA' in listing, 'Archive has no table data entries'
partial.replace(dump_path)
dump_path.with_suffix('.list.txt').write_bytes(listing)
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute('SELECT current_database(), version()')
        database, version = cur.fetchone()
        counts = {}
        for table in ('market_supply','object_profile','users','subscriptions','payment_orders'):
            cur.execute(f'SELECT count(*) FROM public.{table}')
            counts[table] = cur.fetchone()[0]
sha = hashlib.file_digest(dump_path.open('rb'), 'sha256').hexdigest()
report = {'path':str(dump_path),'size':dump_path.stat().st_size,'sha256':sha,
          'database':database,'version':version,'nearBackupRowCounts':counts,
          'validation':'pg_dump succeeded; pg_restore --list succeeded',
          'createdAt':datetime.now(timezone(timedelta(hours=7))).isoformat()}
dump_path.with_suffix('.manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
(root/'outputs'/'release2-database-backup.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False),flush=True)

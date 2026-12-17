import json
import os
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'Parser'))
from rema_parser.settings import DB_CONFIG
import psycopg2
from psycopg2 import sql

manifest=json.loads((root/'outputs/renovation-database-backup.json').read_text(encoding='utf-8'))
name='rema_renovation_test_'+datetime.now(timezone(timedelta(hours=7))).strftime('%Y%m%d_%H%M%S')
assert re.fullmatch(r'rema_renovation_test_\d{8}_\d{6}',name)
admin={**DB_CONFIG,'database':'postgres'}
conn=psycopg2.connect(**admin)
conn.autocommit=True
try:
    with conn.cursor() as cur:
        cur.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
finally:
    conn.close()
report={'database':name,'sourceBackup':manifest['path'],'restored':False}
target=root/'outputs/renovation-testdb.json'
target.write_text(json.dumps(report,indent=2),encoding='utf-8')
env=os.environ.copy()
env['PGPASSWORD']=DB_CONFIG['password']
args=[r'C:\Program Files\PostgreSQL\18\bin\pg_restore.exe',
      '--host',str(DB_CONFIG['host']),'--port',str(DB_CONFIG['port']),
      '--username',DB_CONFIG['user'],'--dbname',name,'--no-owner','--no-privileges','--exit-on-error',manifest['path']]
subprocess.run(args,env=env,check=True,timeout=600)
report['restored']=True
target.write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))


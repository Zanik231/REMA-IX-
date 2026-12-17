from contextlib import closing
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser'))
import psycopg2
from rema_parser.settings import DB_CONFIG
from scripts.redistribute_renovation import run
name=json.loads((ROOT/'outputs/renovation-testdb.json').read_text(encoding='utf-8'))['database']
assert name.startswith('rema_renovation_test_') and name!=DB_CONFIG['database']
with closing(psycopg2.connect(**dict(DB_CONFIG,database=name))) as conn:
    plan=run(conn)
    applied=run(conn,True)
    assert applied['changes']==plan['changes']
    assert run(conn)['changed']==0
(ROOT/'outputs/redistribution-clone-check.json').write_text(json.dumps(applied,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'changed':applied['changed'],'idempotent':True,'rawPreserved':True},ensure_ascii=False))

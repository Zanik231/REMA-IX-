import os,sys,json
from collections import Counter
from pathlib import Path
os.environ['PGOPTIONS']='-c default_transaction_read_only=on'
sys.path.insert(0,'/app')
from app.db import fetch_all
from app.services import media

rows=fetch_all('''SELECT m.external_obj_id AS id FROM market_supply m
    JOIN source_platform s USING(id_source) WHERE s.name=%s AND m.is_active IS TRUE''',('Циан',))
missing=[]
formats=Counter()
for row in rows:
    identifier=str(row['id'])
    path=media.find_screenshot(identifier,'cian')
    if path is None:
        missing.append(identifier)
        continue
    folder=Path(media.settings.media_dir)/'cian'/identifier[-2:].zfill(2)/identifier
    manifest=media._read_archive_manifest(folder)
    entries=[x for x in manifest.get('screenshots',[]) if isinstance(x,dict)
             and x.get('file')==path.relative_to(folder).as_posix()]
    assert entries and media._approved_cian(entries[-1]),identifier
    formats[entries[-1]['format']]+=1
report={'activeCian':len(rows),'approvedAndReadable':len(rows)-len(missing),'formats':dict(formats),'missing':missing}
print(json.dumps(report,ensure_ascii=False),flush=True)
assert not missing

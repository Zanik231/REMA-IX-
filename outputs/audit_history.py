import os,sys,json
from pathlib import Path
os.environ['PGOPTIONS']='-c default_transaction_read_only=on'
sys.path.insert(0,'/app')
from app.repositories.listings import fetch_listing_rows
from app.services.listings import normalize_row
from app.services.media import find_screenshot,normalize_media_source
from app.config import settings
rows=fetch_listing_rows()
examples=[]
for row in rows:
    history=normalize_row(row)['history']
    repeated=any((a['price'],a['unit'])==(b['price'],b['unit']) for a,b in zip(history,history[1:]))
    if not repeated or len(examples)>=5: continue
    identifier=str(row['externalId'])
    source=normalize_media_source(row['source'])
    folder=Path(settings.media_dir)/source/identifier[-2:].zfill(2)/identifier
    try: manifest=json.loads((folder/'manifest.json').read_text())
    except (OSError,ValueError): manifest={}
    examples.append({'id':row['id'],'externalId':identifier,'source':source,'history':row['history'][:6],
                     'screenshot':str(find_screenshot(identifier,source)),
                     'manifestSnapshots':[{k:x.get(k) for k in ('file','price_history_id','price_recorded_at','captured_at','price')} for x in manifest.get('screenshots',[])][-4:]})
print(json.dumps({'examples':examples,'rows':len(rows)},ensure_ascii=False,default=str,indent=2))

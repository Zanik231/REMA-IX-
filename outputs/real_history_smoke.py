import os,sys,json
sys.path.insert(0,'/app')
from fastapi.testclient import TestClient
import app.main as main
from app.repositories.listings import fetch_listing_rows
from app.services.listings import normalize_row
main.apply_migrations=lambda:None
row=next(x for x in fetch_listing_rows() if str(x['id'])=='1783')
item=normalize_row(row)
assert len(row['history'])==2 and len(item['history'])==1
with TestClient(main.app) as client:
    matches=[]
    for url in item['history'][0]['screenshotCandidates']:
        head=client.head(url)
        if head.status_code==200:
            result=client.get(url)
            assert result.status_code==200 and result.content.startswith(b'\x89PNG')
            assert len(result.content)==int(head.headers['content-length'])
            matches.append({'url':url,'bytes':len(result.content),'capturedAt':head.headers.get('x-screenshot-captured-at')})
    assert matches,'No real versioned screenshot found'
print(json.dumps({'id':item['id'],'rawHistoryEntries':len(row['history']),
                  'displayedHistoryEntries':len(item['history']),'screenshots':matches},ensure_ascii=False))

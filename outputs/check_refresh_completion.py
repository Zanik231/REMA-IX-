from collections import Counter
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser'))
import psycopg2
import requests
from rema_parser.settings import DB_CONFIG
from rema_parser.renovation import RENOVATION_STATES
from rema_parser.media_store import listing_folder,read_manifest
report={}
with psycopg2.connect(**DB_CONFIG) as conn:
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute('SELECT renovation_state,count(*) FROM spec_market_deal GROUP BY renovation_state')
        distribution=cur.fetchall()
        assert all(value is None or value in RENOVATION_STATES for value,_ in distribution)
        report['renovation']=[dict(value=value,count=count) for value,count in distribution]
        cur.execute('''SELECT s.external_obj_id FROM market_supply s JOIN source_platform src USING(id_source)
            WHERE src.name='Авито' AND s.is_active''')
        identifiers=[row[0] for row in cur]
photos=screenshots=0
for identifier in identifiers:
    folder=listing_folder(ROOT/'Parser/media','avito',identifier)
    manifest=read_manifest(folder)
    photos+=int(any(isinstance(x,dict) and x.get('file') and (folder/x['file']).is_file()
                    for x in manifest.get('photos') or []))
    screenshots+=int((folder/'screenshot.png').is_file())
report['avito']=dict(active=len(identifiers),withPhotos=photos,withScreenshots=screenshots)
health=requests.get('http://172.28.0.10/api/health',timeout=15)
health.raise_for_status()
report['health']=health.json()
(ROOT/'outputs/refresh-completion.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))

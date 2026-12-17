import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Parser'))
import requests
from rema_parser.media_store import listing_folder,read_manifest
from rema_parser.media import AVITO_SCREENSHOT_FORMAT
first=(ROOT/'outputs/avito-cookie-refresh.log').read_text(encoding='utf-8-sig').splitlines()[0]
assert first.startswith('Report: ')
report=json.loads(Path(first.removeprefix('Report: ')).read_text(encoding='utf-8'))
saved=[x for x in report['items'] if x.get('result')=='saved']
photos=0
for entry in saved:
    folder=listing_folder(ROOT/'Parser/media','avito',entry['id'])
    manifest=read_manifest(folder)
    assert manifest.get('screenshot_format')==AVITO_SCREENSHOT_FORMAT
    assert (folder/'screenshot.png').is_file()
    for photo in manifest.get('photos') or []:
        path=folder/photo['file']
        assert path.is_file() and path.stat().st_size>0
        photos+=1
base='http://172.28.0.10'
health=requests.get(base+'/api/health',timeout=15)
health.raise_for_status()
checks=[]
for entry in saved[:1]+saved[-1:]:
    response=requests.get(base+'/api/listing-photos',params={'id':entry['id'],'source':'avito'},timeout=20)
    response.raise_for_status()
    urls=response.json()
    assert urls
    for url in urls[:1]:
        assert url.startswith('/media/avito/')
        image=requests.get(base+url,timeout=15)
        image.raise_for_status()
        assert image.headers.get('Content-Type','').startswith('image/')
    screenshot=requests.get(base+'/api/listing-screenshot',params={'id':entry['id'],'source':'avito'},timeout=20)
    screenshot.raise_for_status()
    assert screenshot.headers.get('Content-Type','').startswith('image/')
    checks.append(entry['id'])
result={k:v for k,v in report.items() if k!='items'}
result.update(photos=photos,websiteCheckedIds=checks,health=health.json(),cookieValuesLogged=False)
(ROOT/'outputs/avito-cookie-refresh-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False))

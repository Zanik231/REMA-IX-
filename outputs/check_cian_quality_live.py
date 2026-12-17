import sys,json,hashlib
sys.path.insert(0,'/app')
from fastapi.testclient import TestClient
from app.main import app
from app.services import media
from pathlib import Path

client=TestClient(app)
identifier='296009319'
selected=media.find_screenshot(identifier,'cian')
try:
    folder=Path(media.settings.media_dir)/'cian'/identifier[-2:]/identifier
    print(json.dumps({'manifestReadable':(folder/'manifest.json').read_text()[:120]},ensure_ascii=False),flush=True)
except Exception as error:
    print('MANIFEST_ERROR '+repr(error),flush=True)
import inspect
print(json.dumps({'selected':str(selected),'implementation':inspect.getsource(media.find_screenshot)},ensure_ascii=False),flush=True)
assert selected is not None and selected.name!='screenshot.png'
response=client.get('/api/listing-screenshot?id='+identifier+'&source=cian')
assert response.status_code==200 and response.content.startswith(b'\x89PNG')
assert hashlib.sha256(response.content).digest()==hashlib.sha256(selected.read_bytes()).digest()
missing=None
for path in (Path(media.settings.media_dir)/'cian').glob('*/*/manifest.json'):
    manifest=media._read_archive_manifest(path.parent)
    if media.find_screenshot(path.parent.name,'cian') is None and (path.parent/'screenshot.png').is_file():
        check=client.head('/api/listing-screenshot?id='+path.parent.name+'&source=cian')
        if check.status_code==404:
            missing=path.parent.name
            break
assert missing is not None
print(json.dumps({'approvedScreenshotId':identifier,'selectedArchive':str(selected),
                  'pngBytes':len(response.content),'legacyScreenshotBlocked':missing},ensure_ascii=False))

import json,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'Parser'))
from rema_parser.cian_public import open_browser
from rema_parser.cian_auth import authenticated_html
result={}
try:
    with open_browser(wait_seconds=1,login=True,local_captcha=False) as (load,page):
        result={'authenticated':authenticated_html(page.content()),'url':page.url}
except Exception as error:
    result={'authenticated':False,'error':str(error).splitlines()[0]}
(root/'outputs/cian-session-probe.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False))

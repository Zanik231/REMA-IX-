import json
from pathlib import Path
from bs4 import BeautifulSoup
root = Path(__file__).resolve().parents[1]
path = next((root / 'Parser/avito_html').rglob('*.htm'))
soup = BeautifulSoup(path.read_text(encoding='utf-8-sig'), 'html.parser')
report = {'path': str(path), 'params': [], 'dates': [], 'gallery': [], 'itemKeys': []}
report['params'] = [n.get_text(' ',strip=True) for n in soup.select('[data-marker="item-view/item-params"] li')]
for n in soup.select('[data-marker],time,meta[itemprop="datePosted"],meta[itemprop="datePublished"]'):
    marker = n.get('data-marker','')
    if any(x in marker.lower() for x in ('date','gallery','image-frame','photo')) or n.name in ('time','meta'):
        value = dict(tag=n.name,marker=marker,text=n.get_text(' ',strip=True)[:140],
            attrs={k:v for k,v in n.attrs.items() if k in ('src','srcset','datetime','content','itemprop')})
        report['dates' if 'date' in marker.lower() or n.name in ('time','meta') else 'gallery'].append(value)
prefix = 'window.__staticRouterHydrationData = JSON.parse('
for script in soup.find_all('script'):
    text = (script.string or '').lstrip()
    if not text.startswith(prefix): continue
    serialized,_ = json.JSONDecoder().raw_decode(text[len(prefix):].lstrip())
    data = json.loads(serialized)
    item = data['loaderData']['catalog-or-main-or-item']['buyerItem']['item']
    report['itemKeys'] = list(item)
    report['itemData'] = {k:v for k,v in item.items() if any(x in k.lower() for x in ('image','photo','date','param','character','location','address'))}
(root / 'outputs/avito-html-structure.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')

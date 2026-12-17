from pathlib import Path
from collections import Counter
import hashlib,json

root=Path(__file__).resolve().parents[1]/'Parser/media/cian'
counts=Counter()
examples=[]
for path in root.glob('*/*/manifest.json'):
    try: data=json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError): continue
    entries=[x for x in data.get('screenshots',[]) if isinstance(x,dict)]
    good=[x for x in entries if x.get('format')=='cian-print-v3' and x.get('authenticated') is True and (path.parent/x.get('file','')).is_file()]
    key=(data.get('screenshot_format','unknown'),str(data.get('authenticated')),bool(good))
    counts[key]+=1
    if len(examples)<8 or (good and not any(e.get('good') for e in examples)):
        current=path.parent/'screenshot.png'
        selected=path.parent/str(data.get('current_snapshot',''))
        report={'id':path.parent.name,'format':data.get('screenshot_format'),'authenticated':data.get('authenticated'),
                'current_snapshot':data.get('current_snapshot'),'good':good[-2:],
                'entries':[{k:x.get(k) for k in ('file','format','authenticated','captured_at','price_history_id')} for x in entries[-3:]]}
        if good and current.is_file():
            report['current_matches_good']=hashlib.sha256(current.read_bytes()).digest()==hashlib.sha256((path.parent/good[-1]['file']).read_bytes()).digest()
        examples.append(report)
report={'counts':[{'format':k[0],'authenticated':k[1],'hasApprovedSnapshot':k[2],'count':v} for k,v in counts.items()], 'examples':examples}
out=Path(__file__).resolve().parent/'cian-archive-audit.json'
out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,indent=2))

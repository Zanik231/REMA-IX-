from pathlib import Path
import hashlib,json,difflib
root=Path(__file__).resolve().parents[1]
old=root/'landscope-full-for-dev'
new=root/'landscope-full-for-dev (2)'
def files(folder):
    return {p.relative_to(folder).as_posix():p for p in folder.rglob('*') if p.is_file()
            and not any(x in p.parts for x in ('__pycache__','.pytest_cache','.git','node_modules'))
            and p.suffix!='.pyc'}
a,b=files(old),files(new)
changed=[k for k in sorted(a.keys()&b.keys()) if hashlib.sha256(a[k].read_bytes()).digest()!=hashlib.sha256(b[k].read_bytes()).digest()]
report={'added':sorted(b.keys()-a.keys()),'removed':sorted(a.keys()-b.keys()),'changed':changed}
(root/'outputs/release2-file-changes.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
diff=[]
for key in changed:
    if a[key].suffix.lower() in ('.py','.js','.json','.sql','.html','.css','.yml','.txt','.md','.ps1','.cmd'):
        diff.extend(difflib.unified_diff(a[key].read_text(encoding='utf-8-sig').splitlines(True),b[key].read_text(encoding='utf-8-sig').splitlines(True),fromfile='old/'+key,tofile='new/'+key))
(root/'outputs/release2-changes.patch').write_text(''.join(diff),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,indent=2))

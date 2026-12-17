import difflib
import json
import re
from pathlib import Path
import shutil
root=Path(__file__).resolve().parents[1]
base=root/'landscope-full-for-dev (2)/frontend'
incoming=root/'outputs/release3-input/landscope-full-for-dev (3)/landscope-full-for-dev (2)/frontend'
live=root/'outputs/release3-live-code/frontend'
target=root/'outputs/release3-merged/frontend'
shutil.copytree(live,target,dirs_exist_ok=True)
changes=[]
for path in incoming.rglob('*'):
    if not path.is_file(): continue
    relative=path.relative_to(incoming)
    old=base/relative
    if old.is_file() and old.read_bytes()==path.read_bytes(): continue
    dest=target/relative
    if not old.is_file():
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(path,dest)
        continue
    before=old.read_text(encoding='utf-8-sig').splitlines(keepends=True)
    after=path.read_text(encoding='utf-8-sig').splitlines(keepends=True)
    current=dest.read_text(encoding='utf-8-sig')
    for tag,i,j,k,l in reversed(difflib.SequenceMatcher(None,before,after,autojunk=False).get_opcodes()):
        if tag=='equal': continue
        old_block=''.join(before[i:j]); new_block=''.join(after[k:l])
        if old_block:
            if current.count(old_block)==0 and '?v=' in old_block and len(before[i:j])==1:
                # Keep newer deployed cache versions; changed assets receive a
                # fresh release version below.
                continue
            if current.count(old_block)>1:
                previous=''.join(before[max(0,i-2):i])
                following=''.join(before[j:j+2])
                contextual=previous+old_block+following
                assert current.count(contextual)==1,(str(relative),tag,i,j,'ambiguous contextual block')
                current=current.replace(contextual,previous+new_block+following,1)
                continue
            assert current.count(old_block)==1,(str(relative),tag,i,j,'context not unique')
            current=current.replace(old_block,new_block,1)
        else:
            previous=''.join(before[max(0,i-3):i])
            following=''.join(before[i:i+3])
            if following and current.count(following)==1:
                current=current.replace(following,new_block+following,1)
            else:
                assert previous and current.count(previous)==1,(str(relative),'insertion context')
                current=current.replace(previous,previous+new_block,1)
    dest.write_text(current,encoding='utf-8')
    changes.append(str(relative))
changed_assets={str(p.relative_to(target)).replace('\\','/') for p in target.rglob('*')
                if p.is_file() and (live/p.relative_to(target)).is_file()
                and p.read_bytes()!=(live/p.relative_to(target)).read_bytes()}
for path in target.rglob('*.html'):
    text=path.read_text(encoding='utf-8-sig')
    def bump(match):
        asset=match.group(1).lstrip('/')
        return match.group(1)+'?v=20261203r3' if asset in changed_assets else match.group(0)
    path.write_text(re.sub(r'(/[^"\s<>]+\.(?:js|css))\?v=[^"\s<>]+',bump,text),encoding='utf-8')
print(json.dumps({'mergedFiles':changes,'preservedLiveFixes':True},ensure_ascii=False))

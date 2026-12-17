#!/bin/sh
set -eu
umask 077
. "$HOME/landscope-releases/release3-plan.env"
live=/opt/landscope-backend
test "$STAGE" = "$HOME/landscope-releases/$RELEASE_ID"
test -f "$BACKUP/site-before.tgz"
tar -czf "$BACKUP/frontend-immediately-before.tgz" -C "$live" frontend
rollback() {
    trap - EXIT INT TERM
    tar -xzf "$BACKUP/frontend-immediately-before.tgz" -C "$live"
    exit 1
}
trap rollback EXIT INT TERM
python3 - "$live" "$STAGE" <<'PY'
import hashlib,json,os,shutil,sys,tempfile
from pathlib import Path
live,stage=map(Path,sys.argv[1:])
baseline=json.loads(Path('/tmp/release3-live-hashes.json').read_text())
changed=[]
for path in (stage/'frontend').rglob('*'):
    if not path.is_file(): continue
    rel=path.relative_to(stage).as_posix()
    target=live/rel
    if target.is_file() and target.read_bytes()==path.read_bytes(): continue
    actual=hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else None
    assert actual==baseline.get(rel),('Concurrent site change; publish stopped',rel)
    changed.append((path,target,rel))
for path,target,rel in changed:
    target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.release3-',dir=target.parent)
    os.close(fd)
    try:
        shutil.copy2(path,tmp)
        os.chmod(tmp,0o644)
        os.replace(tmp,target)
    finally:
        Path(tmp).unlink(missing_ok=True)
print(json.dumps({'publishedFiles':[rel for _,_,rel in changed]},ensure_ascii=False))
PY
curl -fsS http://127.0.0.1/api/health
python3 - "$STAGE" <<'PY'
import hashlib,json,sys,urllib.request,urllib.error
from pathlib import Path
stage=Path(sys.argv[1])
paths=['index.html','login.html','profile.html','land.html','js/catalog.js','js/login.js','js/section-menu.js','css/catalog-layout.css']
for path in paths:
    actual=urllib.request.urlopen('http://127.0.0.1/'+path,timeout=10).read()
    assert actual==(stage/'frontend'/path).read_bytes(),path
try:
    status=urllib.request.urlopen('http://127.0.0.1/api/catalog/commercial',timeout=10).status
except urllib.error.HTTPError as error: status=error.code
assert status==401,status
print(json.dumps({'staticFilesVerified':len(paths),'unauthenticatedCatalogStatus':status}))
PY
printf '%s\n' "$RELEASE_ID" > "$live/DEPLOYED_FRONTEND_RELEASE"
trap - EXIT INT TERM
docker stop landscope-release3-front-test >/dev/null
printf '\nPUBLISHED %s\nBACKUP %s\n' "$RELEASE_ID" "$BACKUP"

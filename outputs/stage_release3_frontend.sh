#!/bin/sh
set -eu
umask 077
release="frontend-v3-$(TZ=Asia/Tomsk date +%Y%m%d-%H%M%S)"
live=/opt/landscope-backend
stage="$HOME/landscope-releases/$release"
backup="$HOME/landscope-backups/$release"
mkdir -p "$stage" "$backup"
tar -czf "$backup/site-before.tgz" -C "$live" .
tar -xzf /tmp/release3-frontend.tgz --no-same-owner -C "$stage"
chmod -R u+rwX,go+rX "$stage/frontend"
cp "$live/docker/nginx.conf" "$stage/nginx-live-reference.conf" 2>/dev/null || true
python3 - "$live" "$stage" <<'PY'
from pathlib import Path
import hashlib,json,sys
live,stage=map(Path,sys.argv[1:])
changes=[]
for path in (stage/'frontend').rglob('*'):
    if not path.is_file(): continue
    relative=path.relative_to(stage)
    old=live/relative
    if not old.is_file() or hashlib.sha256(path.read_bytes()).digest()!=hashlib.sha256(old.read_bytes()).digest():
        changes.append(str(relative))
print(json.dumps({'changedLiveFiles':changes},ensure_ascii=False))
(stage/'changed-files.json').write_text(json.dumps(changes))
PY
docker run -d --rm --name landscope-release3-front-test -p 18081:80 \
    -v "$stage/frontend:/usr/share/nginx/html:ro" nginx:alpine >/dev/null
printf 'RELEASE_ID=%s\nSTAGE=%s\nBACKUP=%s\n' "$release" "$stage" "$backup" > "$HOME/landscope-releases/release3-plan.env"
curl -fsS http://127.0.0.1/api/health
printf '\nSTAGED %s\n' "$release"

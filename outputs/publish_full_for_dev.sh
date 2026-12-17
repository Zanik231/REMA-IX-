#!/bin/sh
set -eu
umask 077
. "$HOME/landscope-releases/current-plan.env"
live=/opt/landscope-backend
test -f "$STAGE/CANDIDATE_READY"
test -f "$BACKUP/site-before.tgz"
test "$STAGE" = "$HOME/landscope-releases/$RELEASE_ID"
test "$BACKUP" = "$HOME/landscope-backups/$RELEASE_ID"
command -v rsync >/dev/null
mkdir -p "$BACKUP/restore"
tar -xzf "$BACKUP/site-before.tgz" -C "$BACKUP/restore"

rollback() {
    trap - EXIT INT TERM
    printf '\nDEPLOYMENT_FAILED restoring previous release\n'
    rsync -a --delete --exclude=local-data/ "$BACKUP/restore/backend/" "$live/backend/"
    rsync -a --delete "$BACKUP/restore/frontend/" "$live/frontend/"
    cp "$BACKUP/restore/docker-compose.server.yml" "$live/docker-compose.server.yml"
    docker tag "$OLD_IMAGE_ID" landscope-backend-backend:latest
    docker compose -f "$live/docker-compose.server.yml" up -d --no-build --force-recreate backend nginx
    exit 1
}
trap rollback EXIT INT TERM

printf '\n--- Publish %s ---\n' "$RELEASE_ID"
rsync -a --delete --exclude=local-data/ "$STAGE/backend/" "$live/backend/"
rsync -a --delete "$STAGE/frontend/" "$live/frontend/"
mkdir -p "$live/Parser/rema_parser"
cp "$STAGE/Parser/rema_parser/property_types.json" "$live/Parser/rema_parser/property_types.json"
cp "$STAGE/docker-compose.server.yml" "$live/docker-compose.server.yml"
docker tag "$IMAGE" landscope-backend-backend:latest
docker compose -f "$live/docker-compose.server.yml" up -d --no-build --force-recreate backend nginx

printf '\n--- Verify running site ---\n'
ready=no
for attempt in $(seq 1 35); do
    if curl -fsS --max-time 5 http://127.0.0.1/api/health > "$BACKUP/health-after.json" 2>/dev/null; then ready=yes; break; fi
    sleep 1
done
test "$ready" = yes
python3 - "$STAGE" "$BACKUP" <<'PY'
import hashlib,json,sys,urllib.request,urllib.error
from pathlib import Path
stage,backup=map(Path,sys.argv[1:])
health=json.loads((backup/'health-after.json').read_text())
assert health['status']=='ok' and health['database']=='connected',health
paths=['index.html','login.html','profile.html','land.html','js/catalog.js','js/profile.js','css/catalog.css','data/property_types.json']
for path in paths:
    content=urllib.request.urlopen('http://127.0.0.1/'+path,timeout=10).read()
    assert hashlib.sha256(content).digest()==hashlib.sha256((stage/'frontend'/path).read_bytes()).digest(),path
request=urllib.request.Request('http://127.0.0.1/api/catalog/commercial')
try:
    response=urllib.request.urlopen(request,timeout=10)
    auth_status=response.status
except urllib.error.HTTPError as error:
    auth_status=error.code
assert auth_status==401,('Protected catalogue must require authentication',auth_status)
print(json.dumps({'health':health,'verifiedFiles':paths,'unauthenticatedCatalogueStatus':auth_status},ensure_ascii=False))
PY
docker compose -f "$live/docker-compose.server.yml" ps
printf '%s\n' "$RELEASE_ID" > "$live/DEPLOYED_RELEASE"
trap - EXIT INT TERM
printf '\nDEPLOYED %s\nBACKUP %s\n' "$RELEASE_ID" "$BACKUP"

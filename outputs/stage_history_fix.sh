#!/bin/sh
set -eu
umask 077
release="history-fix-$(TZ=Asia/Tomsk date +%Y%m%d-%H%M%S)"
live=/opt/landscope-backend
stage="$HOME/landscope-releases/$release"
backup="$HOME/landscope-backups/$release"
image="landscope-candidate:$release"
mkdir -p "$stage" "$backup"
printf '\n--- Backup %s ---\n' "$backup"
tar -czf "$backup/site-before.tgz" -C "$live" .
old_image=$(docker inspect --format '{{.Image}}' landscope-backend-backend-1)
docker tag "$old_image" "landscope-rollback:$release"
printf '%s\n' "$old_image" > "$backup/old-image-id.txt"
tar -xzf /tmp/landscope-history-fix.tgz --no-same-owner -C "$stage"
cp "$live/.env" "$stage/.env"
cp -a "$live/docker" "$stage/docker"
for migration in "$live"/backend/migrations/*.sql; do
    target="$stage/backend/migrations/$(basename "$migration")"
    if [ ! -f "$target" ]; then cp "$migration" "$target"; fi
done
chmod -R u+rwX,go+rX "$stage/frontend" "$stage/backend" "$stage/docker"
chmod 600 "$stage/.env"
docker compose -f "$stage/docker-compose.server.yml" config --quiet
docker build -t "$image" "$stage/backend"
docker run --rm "$image" python -m compileall -q /app/app /app/tests
printf '\n--- Read-only production data smoke ---\n'
docker run --rm --env-file "$live/.env" -e PGOPTIONS='-c default_transaction_read_only=on' -e VERIFY_RELEASE2_FIELDS=1 \
    -v /opt/landscope-media:/app/media:ro -v /tmp/codex-deploy-smoke.py:/tmp/deploy-smoke.py:ro \
    "$image" python /tmp/deploy-smoke.py
python3 - "$stage" <<'PY'
import json,secrets,subprocess,sys
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
stage=Path(sys.argv[1])
testdb=json.loads(Path('/tmp/release2-testdb.json').read_text())
assert testdb['restored']
assert testdb['database'].startswith('rema_release2_test_')
info=json.loads(subprocess.check_output(['docker','inspect','landscope-backend-backend-1'],text=True))[0]
env=dict(x.split('=',1) for x in info['Config']['Env'] if '=' in x)
url=urlsplit(env['DATABASE_URL'])
test_url=urlunsplit((url.scheme,url.netloc,'/'+testdb['database'],url.query,url.fragment))
values={'DATABASE_URL':test_url,'MEDIA_DIR':'/tmp/test-media','CORRECTIONS_FILE':'/tmp/test-corrections.json',
        'SMTP_ENABLED':'false','SMTP_USER':'','SMTP_PASSWORD':'','ADMIN_NOTIFY_EMAIL':'',
        'AUTH_DEV_RETURN_LINKS':'true','AUTH_REQUIRED_FOR_DATA':'false',
        'LANDSCOPE_ADMIN_TOKEN':secrets.token_hex(24),'JWT_SECRET':secrets.token_hex(32),
        'APP_PUBLIC_URL':'http://localhost','YOOKASSA_SHOP_ID':'','YOOKASSA_SECRET_KEY':''}
path=stage/'.env.test'
path.write_text(''.join(f'{k}={v}\n' for k,v in values.items()))
path.chmod(0o600)
print('Restored database selected for integration tests:',testdb['database'])
PY
printf '\n--- Full tests on restored database ---\n'
docker run --rm --env-file "$stage/.env.test" "$image" python -m pytest -q /app/tests
printf '\n--- Real archived price version ---\n'
docker run --rm --env-file "$live/.env" -e PGOPTIONS='-c default_transaction_read_only=on' \
    -v /opt/landscope-media:/app/media:ro -v /tmp/real_history_smoke.py:/tmp/real_history_smoke.py:ro \
    "$image" python /tmp/real_history_smoke.py
printf 'RELEASE_ID=%s\nSTAGE=%s\nBACKUP=%s\nIMAGE=%s\nOLD_IMAGE_ID=%s\n' \
    "$release" "$stage" "$backup" "$image" "$old_image" > "$HOME/landscope-releases/current-plan.env"
touch "$stage/CANDIDATE_READY"
printf '\nCANDIDATE_READY %s\n' "$release"


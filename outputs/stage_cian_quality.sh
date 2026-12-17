#!/bin/sh
set -eu
umask 077
release="cian-quality-$(TZ=Asia/Tomsk date +%Y%m%d-%H%M%S)"
live=/opt/landscope-backend
stage="$HOME/landscope-releases/$release"
backup="$HOME/landscope-backups/$release"
image="landscope-candidate:$release"
mkdir -p "$stage" "$backup"
tar -czf "$backup/site-before.tgz" -C "$live" .
old_image=$(docker inspect --format '{{.Image}}' landscope-backend-backend-1)
docker tag "$old_image" "landscope-rollback:$release"
printf '%s\n' "$old_image" > "$backup/old-image-id.txt"
tar -xzf /tmp/landscope-cian-quality.tgz --no-same-owner -C "$stage"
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
docker run --rm "$image" python -m compileall -q /app/app
docker run --rm -e SMTP_ENABLED=false "$image" python -m pytest -q /app/tests/test_history_media.py
docker run --rm --env-file "$live/.env" -e PGOPTIONS='-c default_transaction_read_only=on' -e VERIFY_RELEASE2_FIELDS=1 \
    -v /opt/landscope-media:/app/media:ro -v /tmp/codex-deploy-smoke.py:/tmp/deploy-smoke.py:ro \
    "$image" python /tmp/deploy-smoke.py
printf 'RELEASE_ID=%s\nSTAGE=%s\nBACKUP=%s\nIMAGE=%s\nOLD_IMAGE_ID=%s\n' \
    "$release" "$stage" "$backup" "$image" "$old_image" > "$HOME/landscope-releases/current-plan.env"
touch "$stage/CANDIDATE_READY"
sh /tmp/codex-publish-cian-quality.sh

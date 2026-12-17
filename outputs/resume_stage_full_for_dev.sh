#!/bin/sh
set -eu
umask 077
release=full-for-dev-20261203-030059
stage="$HOME/landscope-releases/$release"
backup="$HOME/landscope-backups/$release"
image="landscope-candidate:$release"
old_image=$(cat "$backup/old-image-id.txt")
docker run --rm --env-file /opt/landscope-backend/.env -e PGOPTIONS='-c default_transaction_read_only=on' \
    -v /opt/landscope-media:/app/media:ro \
    -v /tmp/codex-deploy-smoke.py:/tmp/deploy-smoke.py:ro \
    "$image" python /tmp/deploy-smoke.py
printf 'RELEASE_ID=%s\nSTAGE=%s\nBACKUP=%s\nIMAGE=%s\nOLD_IMAGE_ID=%s\n' \
    "$release" "$stage" "$backup" "$image" "$old_image" > "$HOME/landscope-releases/current-plan.env"
touch "$stage/CANDIDATE_READY"
printf '\nCANDIDATE_READY %s\n' "$release"

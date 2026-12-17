#!/bin/sh
set -eu
umask 077
release=full-for-dev-v2-20261203-051520
stage="$HOME/landscope-releases/$release"
backup="$HOME/landscope-backups/$release"
image="landscope-candidate:$release"
old_image=$(cat "$backup/old-image-id.txt")
cp /tmp/release2-test_api_smoke.py "$stage/backend/tests/test_api_smoke.py"
cp /tmp/release2-exports.py "$stage/backend/app/services/exports.py"
cp /tmp/release2-test_fields.py "$stage/backend/tests/test_release2_fields.py"
docker build -t "$image" "$stage/backend"
docker run --rm --env-file "$stage/.env.test" "$image" python -m pytest -q /app/tests
printf 'RELEASE_ID=%s\nSTAGE=%s\nBACKUP=%s\nIMAGE=%s\nOLD_IMAGE_ID=%s\n' \
    "$release" "$stage" "$backup" "$image" "$old_image" > "$HOME/landscope-releases/current-plan.env"
touch "$stage/CANDIDATE_READY"
printf '\nCANDIDATE_READY %s\n' "$release"

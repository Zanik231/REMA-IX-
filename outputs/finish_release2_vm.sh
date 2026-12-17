#!/bin/sh
set -eu
. "$HOME/landscope-releases/current-plan.env"
test "$RELEASE_ID" = full-for-dev-v2-20261203-051520
if docker inspect landscope-release2-ui-test >/dev/null 2>&1; then
    docker rm -f landscope-release2-ui-test
fi
rm -f "$STAGE/.env.test" /tmp/codex-stage-release2.sh /tmp/codex-resume-release2.sh \
    /tmp/codex-publish-release2.sh /tmp/codex-deploy-smoke.py /tmp/codex-start-release2-ui.sh \
    /tmp/landscope-release2.tgz /tmp/release2-testdb.json /tmp/release2-test_api_smoke.py \
    /tmp/release2-exports.py /tmp/release2-test_fields.py
docker compose -f /opt/landscope-backend/docker-compose.server.yml ps
curl -fsS http://127.0.0.1/api/health

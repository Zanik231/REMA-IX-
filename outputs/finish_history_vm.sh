#!/bin/sh
set -eu
. "$HOME/landscope-releases/current-plan.env"
test "$RELEASE_ID" = history-fix-20261203-053903
docker rm -f landscope-release2-ui-test
rm -f "$STAGE/.env.test" /tmp/codex-stage-history.sh /tmp/codex-deploy-smoke.py \
    /tmp/real_history_smoke.py /tmp/landscope-history-fix.tgz /tmp/release2-testdb.json \
    /tmp/codex-start-history-ui.sh /tmp/codex-publish-history.sh /tmp/audit_history.py
docker compose -f /opt/landscope-backend/docker-compose.server.yml ps
curl -fsS http://127.0.0.1/api/health

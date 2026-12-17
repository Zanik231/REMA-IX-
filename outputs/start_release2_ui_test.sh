#!/bin/sh
set -eu
. "$HOME/landscope-releases/current-plan.env"
docker run -d --name landscope-release2-ui-test --env-file "$STAGE/.env.test" \
    -e MEDIA_DIR=/app/media -v /opt/landscope-media:/app/media:ro \
    -p 172.28.0.10:18000:8000 "$IMAGE" \
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
for attempt in $(seq 1 25); do
    if curl -fsS http://172.28.0.10:18000/api/health >/dev/null 2>&1; then exit 0; fi
    sleep 1
done
exit 1

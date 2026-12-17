#!/bin/sh
set -eu
. "$HOME/landscope-releases/release3-plan.env"
tar -xzf /tmp/release3-frontend-merged.tgz --no-same-owner -C "$STAGE"
chmod -R u+rwX,go+rX "$STAGE/frontend"
curl -fsS http://127.0.0.1:18081/login.html >/dev/null

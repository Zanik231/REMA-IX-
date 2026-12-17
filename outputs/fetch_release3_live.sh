#!/bin/sh
set -eu
. "$HOME/landscope-releases/release3-plan.env"
tar -czf /tmp/release3-live-code.tgz -C /opt/landscope-backend frontend backend/app backend/migrations backend/tests

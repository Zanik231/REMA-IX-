#!/bin/sh
set -eu
live=/opt/landscope-backend/frontend
stamp=$(date +%Y%m%d-%H%M%S)
backup="$HOME/landscope-backups/pagination-$stamp"
stage="/tmp/landscope-pagination-$stamp"
mkdir -p "$backup" "$stage"
tar -czf "$backup/frontend-before.tgz" -C "$live" index.html js/catalog.js css/catalog.css
tar -xzf /tmp/pagination-frontend.tgz -C "$stage"
rollback() { trap - EXIT; tar -xzf "$backup/frontend-before.tgz" -C "$live"; exit 1; }
trap rollback EXIT
cp "$stage/js/catalog.js" "$live/js/catalog.js"
cp "$stage/css/catalog.css" "$live/css/catalog.css"
cp "$stage/index.html" "$live/index.html"
curl -fsS http://127.0.0.1/api/health
cmp "$stage/js/catalog.js" "$live/js/catalog.js"
cmp "$stage/css/catalog.css" "$live/css/catalog.css"
trap - EXIT
printf '\nPAGINATION_PUBLISHED backup=%s\n' "$backup"

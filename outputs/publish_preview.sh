#!/bin/sh
set -eu
umask 077
live=/opt/landscope-backend/frontend
stamp=$(TZ=Asia/Tomsk date +%Y%m%d-%H%M%S)
backup="$HOME/landscope-backups/screenshot-preview-$stamp"
stage="/tmp/landscope-preview-$stamp"
mkdir -p "$backup" "$stage"
tar -czf "$backup/frontend-before.tgz" -C "$live" index.html js/catalog.js css/catalog-layout.css
tar -xzf /tmp/screenshot-preview-frontend.tgz -C "$stage"
rollback() { trap - EXIT; tar -xzf "$backup/frontend-before.tgz" -C "$live"; exit 1; }
trap rollback EXIT
cp "$stage/js/catalog.js" "$live/js/catalog.js"
cp "$stage/css/catalog-layout.css" "$live/css/catalog-layout.css"
cp "$stage/index.html" "$live/index.html"
curl -fsS http://127.0.0.1/api/health
trap - EXIT
printf '\nPREVIEW_PUBLISHED backup=%s\n' "$backup"

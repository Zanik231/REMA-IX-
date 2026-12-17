set -eu
cd /opt/landscope-backend
backup="$HOME/landscope-backups/rent-monthly-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup"
files="backend/app/repositories/listings.py backend/app/services/listings.py"
patch -p1 --dry-run --fuzz=0 < /tmp/rent-monthly.patch
tar -czf "$backup/files.tgz" $files
compose() { docker compose -f docker-compose.server.yml "$@"; }
rollback() { trap - EXIT; tar -xzf "$backup/files.tgz"; compose up -d --build backend; exit 1; }
trap rollback EXIT
patch -p1 --fuzz=0 < /tmp/rent-monthly.patch
compose up -d --build backend
for i in $(seq 1 30); do if curl -fsS http://127.0.0.1/api/health; then break; fi; sleep 2; done
curl -fsS http://127.0.0.1/api/health
compose exec -T backend python - <<'PY'
from app.services.listings import normalize_row
from app.repositories.listings import fetch_listing_rows
rows=fetch_listing_rows(operation='rent',limit=10)
assert rows
for row in rows: normalize_row(row)
row=dict(operation='rent',area=50,history=[dict(amount=1200,basis='per_sqm',period='year')])
assert normalize_row(row)['history'][0]['price']==5000
print('monthly check passed, live rental rows:',len(rows))
PY
trap - EXIT
echo "Published; backup=$backup"

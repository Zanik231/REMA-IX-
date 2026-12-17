#!/bin/sh
set -eu
printf '\n--- Deployment directory ---\n'
id
stat -c '%U %G %a %n' /opt/landscope-backend /opt/landscope-backend/backend /opt/landscope-backend/frontend
printf '\n--- Current deployment ---\n'
docker compose -f /opt/landscope-backend/docker-compose.server.yml ps
printf '\n--- Health ---\n'
curl -fsS --max-time 15 http://127.0.0.1/api/health
printf '\n--- Disk ---\n'
df -h / /home
printf '\n--- File inventory ---\n'
python3 - <<'PY'
import hashlib,json
from pathlib import Path
root=Path('/opt/landscope-backend')
paths=[root/'docker-compose.server.yml',root/'backend/requirements.txt',root/'backend/Dockerfile',*sorted((root/'backend/migrations').glob('*.sql'))]
print(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},indent=2))
print('Environment keys:',','.join(sorted(line.split('=',1)[0] for line in (root/'.env').read_text().splitlines() if '=' in line and not line.lstrip().startswith('#'))))
print('Config exists:',(root/'docker/nginx/default.conf').is_file())
print('Writable:',__import__('os').access(root,__import__('os').W_OK))
PY
printf '\n--- Current nginx routing ---\n'
cat /opt/landscope-backend/docker/nginx/default.conf

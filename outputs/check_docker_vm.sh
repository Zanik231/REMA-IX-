#!/bin/sh
set -eu
printf '\n--- Docker version ---\n'
docker version --format 'Client={{.Client.Version}} Server={{.Server.Version}}'
printf '\n--- Engine ---\n'
docker info --format 'OS={{.OperatingSystem}} Type={{.OSType}} Driver={{.Driver}} CPUs={{.NCPU}} Memory={{.MemTotal}}'
printf '\n--- Service ---\n'
systemctl is-active docker
systemctl is-enabled docker
printf '\n--- Compose projects ---\n'
docker compose ls --format json
printf '\n--- Container configuration ---\n'
python3 - <<'PY'
import json, subprocess
from urllib.parse import urlsplit
ids = subprocess.check_output(['docker', 'ps', '-aq'], text=True).split()
for item in json.loads(subprocess.check_output(['docker', 'inspect', *ids], text=True)):
    config, host = item['Config'], item['HostConfig']
    env = dict(v.split('=', 1) for v in config.get('Env', []) if '=' in v)
    labels = config.get('Labels') or {}
    report = {
        'name': item['Name'], 'image': config['Image'],
        'restart': host['RestartPolicy'], 'state': item['State']['Status'],
        'restartCount': item['RestartCount'], 'startedAt': item['State']['StartedAt'],
        'health': item['State'].get('Health', {}).get('Status'),
        'composeWorkdir': labels.get('com.docker.compose.project.working_dir'),
        'composeFiles': labels.get('com.docker.compose.project.config_files'),
        'mounts': [{k: m.get(k) for k in ('Type','Source','Destination','RW')} for m in item['Mounts']],
        'ports': item['NetworkSettings']['Ports'],
        'networks': {k: v['IPAddress'] for k,v in item['NetworkSettings']['Networks'].items()},
    }
    if env.get('DATABASE_URL'):
        db = urlsplit(env['DATABASE_URL'])
        report['database'] = {'host': db.hostname, 'port': db.port, 'database': db.path.lstrip('/')}
    print(json.dumps(report, ensure_ascii=False))
PY
printf '\n--- Resource usage ---\n'
docker stats --no-stream --format '{{.Name}} CPU={{.CPUPerc}} RAM={{.MemUsage}}'
printf '\n--- Disk ---\n'
df -h /
docker system df

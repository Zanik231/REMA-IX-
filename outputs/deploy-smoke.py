"""Read-only smoke checks for the candidate image, without exposing credentials."""
import json
import sys
import os
sys.path.insert(0, '/app')
from fastapi.testclient import TestClient
import app.main as main
from app.routers.auth import require_data_access

# Only this disposable test process bypasses authentication for read-only data
# requests. The real service retains its production auth configuration.
main.apply_migrations = lambda: None
main.app.dependency_overrides[require_data_access] = lambda: None
checks = []
with TestClient(main.app) as client:
    for path in ('/api/health', '/api/report/total-count?section=land',
                 '/api/report/total-count?section=commercial',
                 '/api/meta/filters?section=commercial',
                 '/api/catalog/commercial?section=commercial'):
        response = client.get(path)
        assert response.status_code == 200, (path, response.status_code, response.text[:300])
        payload = response.json()
        if os.getenv('VERIFY_RELEASE2_FIELDS') == '1' and path.startswith('/api/catalog/commercial'):
            assert payload, 'Empty commercial catalogue'
            for item in payload:
                assert {'hasNds','separateEntrance','wallMaterial','hasBathroom'} <= item.keys()
            assert any(item['hasNds'] is True for item in payload)
            assert any(item['hasNds'] is False for item in payload)
        checks.append({'path': path, 'status': response.status_code,
                       'items': len(payload) if isinstance(payload, list) else None})
    response = client.post('/api/listings', json={'section':'land','page':1,'pageSize':5})
    assert response.status_code == 200, response.text[:300]
    assert 'items' in response.json()
    checks.append({'path':'POST /api/listings','status':200,'items':len(response.json()['items'])})
    assert client.get('/api/auth/me').status_code == 401
    assert client.post('/api/auth/login', json={}).status_code == 422
print(json.dumps({'checks':checks,'authenticationChecks':'passed','databaseMode':'read-only'}, ensure_ascii=False))

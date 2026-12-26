from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import pendant_journal


def test_retired_journal_probes(monkeypatch):
    app = FastAPI()
    app.include_router(pendant_journal.router)
    app.dependency_overrides[pendant_journal.auth.get_current_user_uid] = lambda: 'test'
    monkeypatch.setattr('database.redis_db.check_rate_limit', lambda *args: (True, 1, 0))
    with TestClient(app) as client:
        for response in (client.post('/v1/pendant-journal/epochs'), client.get('/v1/pendant-journal/capabilities')):
            assert response.status_code == 403
            assert response.json() == {'detail': 'journal_unavailable'}

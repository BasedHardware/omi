"""Verify bearer rejection at the backend metrics HTTP boundary."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import metrics


def test_malformed_bearer_header_is_unauthorized(monkeypatch):
    monkeypatch.setenv('METRICS_SECRET', 'test-metrics-secret')
    app = FastAPI()
    app.include_router(metrics.router)

    with TestClient(app) as client:
        response = client.get('/metrics', headers={b'Authorization': b'Bearer \xe9'})

    assert response.status_code == 401

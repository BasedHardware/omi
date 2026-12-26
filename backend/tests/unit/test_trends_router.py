"""Exercise the public trends route with a shared response cache."""

from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database.cache_manager import InMemoryCacheManager
from routers import trends


def test_public_trends_requests_share_one_refresh():
    app = FastAPI()
    app.include_router(trends.router)
    snapshot = [{'category': 'company', 'topics': []}]

    with (
        patch.object(trends, '_trends_cache', InMemoryCacheManager()),
        patch.object(trends.trends_db, 'get_trends_data', return_value=snapshot) as refresh,
        TestClient(app) as client,
    ):
        assert client.get('/v1/trends').json() == snapshot
        assert client.get('/v1/trends').json() == snapshot

    refresh.assert_called_once_with()

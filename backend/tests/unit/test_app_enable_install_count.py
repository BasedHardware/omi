import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")
os.environ.setdefault("PINECONE_API_KEY", "test-pinecone-key-not-real")

import asyncio
import fakeredis
import pytest

from starlette.requests import Request

import database.redis_db as redis_db
import routers.apps as apps


def _fake_request() -> Request:
    """Minimal ASGI-scope Request double for request-taking endpoints.

    ``record_product_event`` only reads ``request.headers`` (fail-open on any
    other shape), so an empty-header Request is a sufficient double here —
    consistent with tests/unit/test_product_metrics.py.
    """
    return Request({'type': 'http', 'headers': []})


def _public_app() -> dict:
    return {
        'id': 'app-1',
        'uid': 'developer-1',
        'name': 'Daily Journal',
        'category': 'productivity-and-organization',
        'author': 'Developer',
        'description': 'Summarizes the day',
        'image': 'https://example.com/icon.png',
        'capabilities': {'memories'},
        'approved': True,
        'private': False,
    }


@pytest.mark.parametrize('tester', [True, False])
def test_rank_tracks_the_original_install(monkeypatch, tester):
    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', fake)
    monkeypatch.setattr(apps, 'get_available_app_by_id', lambda app_id, uid, **kw: _public_app())
    monkeypatch.setattr(apps, 'is_tester', lambda uid: tester)
    monkeypatch.setattr(apps, 'record_product_event', lambda *a, **kw: None)
    for uid in ('user-1', 'user-2', 'user-1'):
        asyncio.run(apps.enable_app_endpoint('app-1', _fake_request(), uid=uid))
    assert redis_db.get_apps_installs_count(['app-1']).get('app-1', 0) == (0 if tester else 2)
    monkeypatch.setattr(apps, 'is_tester', lambda uid: not tester)
    for uid in ('user-1', 'user-2'):
        apps.disable_app_endpoint('app-1', _fake_request(), uid=uid)
    assert int(fake.get('plugins:app-1:installs') or 0) == 0

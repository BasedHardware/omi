"""Stored recap references must address live, owner-scoped feedback targets."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from models.daily_summary import DailySummaryResponse
from models.memories import MemoryDB
from routers import memories
from utils import daily_summary_validation as validation

NOW = datetime(2026, 11, 15, tzinfo=timezone.utc)
UID = 'test-owner'


def _memory(mid, **fields):
    return MemoryDB(
        id=mid, uid=UID, content=f'current {mid}', category='interesting', created_at=NOW, updated_at=NOW, **fields
    )


def _summary(*ids):
    return DailySummaryResponse.model_validate(
        {
            'id': 'recap',
            'date': '2026-11-14',
            'memories_learned': [
                {'memory_id': mid, 'content': 'old snapshot', 'category': 'interesting'} for mid in ids
            ],
            'stats': {'memories_learned_count': len(ids)},
        }
    )


@pytest.fixture
def store():
    db = SimpleNamespace(live={'current': _memory('current')}, writes=[])

    class Service:
        def __init__(self, **kwargs):
            assert kwargs.get('db_client') in (db, None)

        def fetch(self, uid, mid):
            assert uid == UID
            result = db.live.get(mid)
            if isinstance(result, Exception):
                raise result
            if result is None:
                raise HTTPException(404, 'Memory not found')
            return result

        def review(self, uid, mid, value):
            self.fetch(uid, mid)
            db.writes.append(('review', mid, value))

        def update_content(self, uid, mid, value):
            result = self.fetch(uid, mid).model_copy(update={'content': value})
            db.writes.append(('edit', mid, value))
            return result

    db.service = Service
    return db


def test_candidate_validation_keeps_stored_reference():
    raw = _summary('old').model_dump()
    assert (
        validation.require_daily_summary(raw, uid=UID, operation='generation_candidate').memories_learned[0].memory_id
        == 'old'
    )


def test_http_memory_supports_released_right_wrong_and_fix_requests(store, monkeypatch):
    monkeypatch.setattr(memories, 'MemoryService', store.service)
    monkeypatch.setattr(memories.db_client_module, 'db', store)
    monkeypatch.setattr(memories, '_validate_mutable_memory', lambda uid, mid, **_: store.service().fetch(uid, mid))
    monkeypatch.setattr(memories, 'record_memory_feedback', lambda *_: None)
    monkeypatch.setattr(memories, 'record_product_event', lambda *_, **__: None)
    app = FastAPI()
    app.add_api_route('/v3/memories/{memory_id}/review', memories.review_memory, methods=['POST'])
    app.add_api_route('/v3/memories/{memory_id}', memories.edit_memory, methods=['PATCH'])
    for route in app.routes:
        if hasattr(route, 'dependant'):
            for dep in route.dependant.dependencies:
                app.dependency_overrides[dep.call] = lambda: UID
    with TestClient(app) as client:
        mid = 'current'
        assert client.post(f'/v3/memories/{mid}/review?value=true').status_code == 200
        assert client.post(f'/v3/memories/{mid}/review?value=false').status_code == 200
        assert client.patch(f'/v3/memories/{mid}', json={'value': 'user correction'}).status_code == 200
    assert store.writes == [
        ('review', 'current', True),
        ('review', 'current', False),
        ('edit', 'current', 'user correction'),
    ]

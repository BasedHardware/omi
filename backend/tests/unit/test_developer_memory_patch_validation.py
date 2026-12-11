"""PATCH /v1/dev/user/memories/{id} must reject an invalid visibility before writing any field."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import developer


@pytest.fixture
def client(monkeypatch):
    calls = []

    class _MemoryService:
        def __init__(self, **_kwargs):
            pass

        def update_content(self, uid, memory_id, value):
            calls.append(('content', memory_id, value))

        def update_visibility(self, uid, memory_id, value):
            calls.append(('visibility', memory_id, value))

        def update_product_fields(self, uid, memory_id, tags=None, category=None):
            calls.append(('product_fields', memory_id, tags, category))

    monkeypatch.setattr(developer, 'MemoryService', _MemoryService)
    monkeypatch.setattr(
        developer, 'authorize_memory_external_default_memory_write', lambda *_, **__: SimpleNamespace(allowed=True)
    )
    app = FastAPI()
    app.add_api_route('/v1/dev/user/memories/{memory_id}', developer.update_memory, methods=['PATCH'])
    app.dependency_overrides[developer.get_developer_memory_default_memory_write_context] = lambda: SimpleNamespace(
        uid='test-user'
    )
    with TestClient(app) as test_client:
        test_client.memory_calls = calls
        yield test_client


@pytest.mark.parametrize(
    'body',
    [
        {'content': 'New content', 'visibility': 'secret'},
        {'content': 'New content', 'visibility': 'Public', 'tags': ['a']},
    ],
)
def test_invalid_visibility_rejects_without_writing_content(client, body):
    response = client.patch('/v1/dev/user/memories/memory-1', json=body)

    assert response.status_code == 422
    assert response.json()['detail'] == "visibility must be 'public' or 'private'"
    assert client.memory_calls == []


def test_valid_visibility_with_content_still_writes_both(client, monkeypatch):
    monkeypatch.setattr(developer, 'fetch_memory_dict', lambda uid, memory_id, db_client=None: {'id': memory_id})

    response = client.patch('/v1/dev/user/memories/memory-1', json={'content': ' New ', 'visibility': 'public'})

    assert response.status_code == 200
    assert client.memory_calls == [('content', 'memory-1', 'New'), ('visibility', 'memory-1', 'public')]

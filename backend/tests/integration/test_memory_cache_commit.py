"""Read through the HTTP and chat caches across a real Firestore commit."""

import os
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client

from database import _client, memories, released_memory_projection
from database.released_memory_projection import _head
from models.memories import MemoryDB
from tests.unit.test_external_list_routes import routes
from utils import external_list_reads as cache
from utils.llms import memory as prompt

pytestmark = pytest.mark.integration


def test_next_memory_read_after_commit(routes, monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires local Firestore emulator')
    db = Client(project='demo-omi-memory-cache', credentials=AnonymousCredentials())
    client, state, calls, _ = routes
    state.uid = uuid4().hex
    monkeypatch.setattr(released_memory_projection, '_head', _head)
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(cache.polling_cache, 'adaptive_ttl', lambda *args: 300)
    monkeypatch.setattr(prompt, 'get_user_name', lambda uid: 'Tester')
    ref = db.document(f'users/{state.uid}/memories/example')
    now = datetime.now(timezone.utc)
    ref.set(dict(id='example', uid=state.uid, content='Synthetic', category='work', created_at=now, updated_at=now))

    def rows():
        snapshot = ref.get()
        return [snapshot.to_dict()] if snapshot.exists else []

    service = Mock()
    service.read.side_effect = lambda *args, **kwargs: [MemoryDB.model_validate(row) for row in rows()]
    monkeypatch.setattr(prompt, 'MemoryService', lambda **kwargs: service)
    dev, mcp = '/v1/dev/user/memories', '/v1/mcp/memories'
    state.rows = rows()
    for _ in range(2):
        response = client.get(dev)
        assert 'max-age=300' in response.headers['X-Omi-List-Cache']
        assert response.json()[0]['id'] == client.get(mcp).json()[0]['id'] == 'example'
        assert 'Synthetic' in prompt.get_prompt_memories(state.uid)[1]
    assert calls.memories.call_count == calls.mcp_memories.call_count == service.read.call_count == 1

    memories.delete_memory(state.uid, 'example', firestore_client=db)
    state.rows = rows()
    assert client.get(dev).json() == []
    assert client.get(mcp).json() == []
    assert 'Synthetic' not in prompt.get_prompt_memories(state.uid)[1]
    assert calls.memories.call_count == calls.mcp_memories.call_count == service.read.call_count == 2

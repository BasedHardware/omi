"""Search hides tasks sourced from deleted conversations."""

from __future__ import annotations

import os
from unittest.mock import MagicMock
import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from database import conversation_markers
from database import action_items as action_items_db
from routers import action_items as action_items_routes


@pytest.fixture(autouse=True)
def markers(monkeypatch):
    lookup = MagicMock(return_value=set())
    monkeypatch.setattr(conversation_markers, 'deleted_ids', lookup)
    return lookup


def _make_action_item(item_id: str = 'ai-1', conv_id: str = 'conv-1') -> dict:
    return {
        'id': item_id,
        'uid': 'user-1',
        'conversation_id': conv_id,
        'description': 'Test action item',
        'completed': False,
        'created_at': '2024-01-01T00:00:00Z',
        'updated_at': '2024-01-01T00:00:00Z',
    }


def test_marker_hides_tasks_from_search_but_keeps_standalone(monkeypatch, markers):
    markers.return_value = {'conv-1'}
    linked = _make_action_item()
    own = _make_action_item('own')
    del own['conversation_id']
    monkeypatch.setattr(action_items_routes, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(action_items_routes, 'lexical_search_action_item_ids', lambda *a, **kw: ['ai-1', 'own'])
    monkeypatch.setattr(action_items_db, 'get_action_items_by_ids', lambda *a: [linked, own])

    results = action_items_routes.search_action_items('task', limit=10, uid='user-1')
    assert [item.id for item in results['action_items']] == ['own']

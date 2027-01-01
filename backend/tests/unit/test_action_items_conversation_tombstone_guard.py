"""Tests for action items router soft-deleted conversation access guard.

Verifies that soft-deleted conversations (deleted=True / tombstone)
are properly guarded and return 404 Not Found in conversation action items endpoints:
- GET /v1/conversations/{conversation_id}/action-items
- GET /v1/conversations/{conversation_id}/action-items/count
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock
import pytest
from fastapi import HTTPException

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from database import conversation_markers
from database import conversations as conversations_db
from database import action_items as action_items_db
from routers import action_items as action_items_routes


@pytest.fixture(autouse=True)
def markers(monkeypatch):
    lookup = MagicMock(return_value=set())
    monkeypatch.setattr(conversation_markers, 'deleted_ids', lookup)
    return lookup


def _make_conversation(deleted: bool = False, locked: bool = False, conversation_id: str = 'conv-1') -> dict:
    return {
        'id': conversation_id,
        'deleted': deleted,
        'is_locked': locked,
        'structured': {
            'title': 'Test Conversation',
            'action_items': [],
        },
        'transcript_segments': [],
        'started_at': '2024-01-01T00:00:00',
        'finished_at': '2024-01-01T01:00:00',
        'created_at': 1704067200,
        'discarded': False,
    }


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


class TestGetConversationActionItems:
    """GET /v1/conversations/{conversation_id}/action-items access guard tests."""

    def test_get_conversation_action_items_rejects_deleted(self, monkeypatch):
        """GET action-items must return 404 when conversation is soft-deleted."""
        monkeypatch.setattr(
            action_items_routes.conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=True, conversation_id=conv_id),
        )
        get_items_mock = MagicMock(return_value=[_make_action_item()])
        monkeypatch.setattr(action_items_db, 'get_action_items_by_conversation', get_items_mock)

        with pytest.raises(HTTPException) as exc_info:
            action_items_routes.get_conversation_action_items('conv-deleted', uid='user-1')

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Conversation not found'
        get_items_mock.assert_not_called()

    def test_get_conversation_action_items_rejects_locked(self, monkeypatch):
        """GET action-items must return 402 when conversation is locked."""
        monkeypatch.setattr(
            action_items_routes.conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, locked=True, conversation_id=conv_id),
        )
        get_items_mock = MagicMock(return_value=[_make_action_item()])
        monkeypatch.setattr(action_items_db, 'get_action_items_by_conversation', get_items_mock)

        with pytest.raises(HTTPException) as exc_info:
            action_items_routes.get_conversation_action_items('conv-locked', uid='user-1')

        assert exc_info.value.status_code == 402
        assert 'paid plan is required' in exc_info.value.detail
        get_items_mock.assert_not_called()

    def test_get_conversation_action_items_rejects_nonexistent(self, monkeypatch):
        """GET action-items must return 404 when conversation does not exist."""
        monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, conv_id, **kwargs: None)
        get_items_mock = MagicMock(return_value=[_make_action_item()])
        monkeypatch.setattr(action_items_db, 'get_action_items_by_conversation', get_items_mock)

        with pytest.raises(HTTPException) as exc_info:
            action_items_routes.get_conversation_action_items('conv-none', uid='user-1')

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Conversation not found'
        get_items_mock.assert_not_called()

    def test_get_conversation_action_items_allows_valid(self, monkeypatch):
        """GET action-items succeeds on a valid active conversation."""
        monkeypatch.setattr(
            action_items_routes.conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, locked=False, conversation_id=conv_id),
        )
        item = _make_action_item(item_id='ai-1', conv_id='conv-valid')
        monkeypatch.setattr(action_items_db, 'get_action_items_by_conversation', lambda uid, conv_id: [item])

        res = action_items_routes.get_conversation_action_items('conv-valid', uid='user-1')

        assert res['conversation_id'] == 'conv-valid'
        assert len(res['action_items']) == 1
        assert res['action_items'][0].description == 'Test action item'


class TestGetConversationActionItemsCount:
    """GET /v1/conversations/{conversation_id}/action-items/count access guard tests."""

    def test_get_conversation_action_items_count_rejects_deleted(self, monkeypatch):
        """GET count must return 404 when conversation is soft-deleted."""
        monkeypatch.setattr(
            action_items_routes.conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=True, conversation_id=conv_id),
        )
        count_mock = MagicMock(return_value={'total': 2, 'completed': 1, 'incomplete': 1})
        monkeypatch.setattr(action_items_db, 'get_action_items_count_by_conversation', count_mock)

        with pytest.raises(HTTPException) as exc_info:
            action_items_routes.get_conversation_action_items_count('conv-deleted', uid='user-1')

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Conversation not found'
        count_mock.assert_not_called()

    def test_get_conversation_action_items_count_rejects_locked(self, monkeypatch):
        """GET count must return 402 when conversation is locked."""
        monkeypatch.setattr(
            action_items_routes.conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, locked=True, conversation_id=conv_id),
        )
        count_mock = MagicMock(return_value={'total': 2, 'completed': 1, 'incomplete': 1})
        monkeypatch.setattr(action_items_db, 'get_action_items_count_by_conversation', count_mock)

        with pytest.raises(HTTPException) as exc_info:
            action_items_routes.get_conversation_action_items_count('conv-locked', uid='user-1')

        assert exc_info.value.status_code == 402
        assert 'paid plan is required' in exc_info.value.detail
        count_mock.assert_not_called()

    def test_get_conversation_action_items_count_rejects_nonexistent(self, monkeypatch):
        """GET count must return 404 when conversation does not exist."""
        monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, conv_id, **kwargs: None)
        count_mock = MagicMock(return_value={'total': 2, 'completed': 1, 'incomplete': 1})
        monkeypatch.setattr(action_items_db, 'get_action_items_count_by_conversation', count_mock)

        with pytest.raises(HTTPException) as exc_info:
            action_items_routes.get_conversation_action_items_count('conv-none', uid='user-1')

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Conversation not found'
        count_mock.assert_not_called()

    def test_get_conversation_action_items_count_allows_valid(self, monkeypatch):
        """GET count returns counts on a valid active conversation."""
        monkeypatch.setattr(
            action_items_routes.conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, locked=False, conversation_id=conv_id),
        )
        monkeypatch.setattr(
            action_items_db,
            'get_action_items_count_by_conversation',
            lambda uid, conv_id: {'total': 3, 'completed': 1, 'incomplete': 2},
        )

        res = action_items_routes.get_conversation_action_items_count('conv-valid', uid='user-1')

        assert res['total'] == 3
        assert res['completed'] == 1
        assert res['incomplete'] == 2


@pytest.mark.parametrize(
    ('endpoint', 'lookup'),
    [
        (action_items_routes.get_conversation_action_items, 'get_action_items_by_conversation'),
        (action_items_routes.get_conversation_action_items_count, 'get_action_items_count_by_conversation'),
    ],
)
def test_marker_hides_tasks_and_counts_even_when_parent_is_live(monkeypatch, markers, endpoint, lookup):
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=_make_conversation()))
    read = MagicMock()
    monkeypatch.setattr(action_items_db, lookup, read)
    markers.return_value = {'conv-1'}
    with pytest.raises(HTTPException) as error:
        endpoint('conv-1', uid='user-1')
    assert error.value.status_code == 404
    markers.assert_called_once_with('user-1', ['conv-1'], budget=None)
    read.assert_not_called()


def test_marker_hides_tasks_from_search_and_by_id_but_keeps_standalone(monkeypatch, markers):
    markers.return_value = {'conv-1'}
    linked = _make_action_item()
    own = _make_action_item('own')
    del own['conversation_id']
    monkeypatch.setattr(action_items_routes, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(action_items_routes, 'lexical_search_action_item_ids', lambda *a, **kw: ['ai-1', 'own'])
    monkeypatch.setattr(action_items_db, 'get_action_items_by_ids', lambda *a: [linked, own])
    monkeypatch.setattr(action_items_db, 'get_action_item', lambda uid, key: linked if key == 'ai-1' else own)

    results = action_items_routes.search_action_items('task', limit=10, uid='user-1')
    assert [item.id for item in results['action_items']] == ['own']
    with pytest.raises(HTTPException) as error:
        action_items_routes.get_action_item('ai-1', uid='user-1')
    assert error.value.status_code == 404
    markers.reset_mock()
    assert action_items_routes.get_action_item('own', uid='user-1').id == 'own'
    markers.assert_not_called()

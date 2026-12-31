from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database import conversation_list_bookmarks, mcp_conversation_pages
from utils.conversations import media_disclosure
from utils.mcp_server.handlers import conversations
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted


def test_search_disclosure_budget_is_separate_from_list_routes(monkeypatch):
    monkeypatch.setattr(conversations, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(conversations, 'keyword_search_conversation_ids', lambda *a, **kw: ['card'])
    monkeypatch.setattr(conversations.history_gate.HistoryGate, '_rule', lambda self: None)
    monkeypatch.setattr(
        conversations.conversations_db, 'get_mcp_conversations_by_id', MagicMock(return_value=[{'id': 'card'}])
    )
    disclose = MagicMock(return_value=[])
    monkeypatch.setattr(media_disclosure, 'visible_cards', disclose)
    observe, paging, bookmarks = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(mcp_conversation_pages, '_developer_marker_timeout', paging)
    monkeypatch.setattr(conversation_list_bookmarks, 'plan_for', bookmarks)
    monkeypatch.setattr(ListReadBudget, 'observe', observe)
    conversations.search_conversations('owner', {'query': 'query', 'timezone': 'UTC'})
    conversations.search_conversation_hits('owner', 'query', limit=5, start_dt=None, end_dt=None)
    conversations.search_conversations_core('owner', 'query', limit=5, start_dt=None, end_dt=None)
    mcp, other, rest = [call.kwargs['budget'] for call in disclose.call_args_list]
    assert mcp.route == 'mcp-search-conversations'
    assert other.route == rest.route == ''
    assert mcp.route not in conversation_list_bookmarks.ROUTES
    paging.assert_not_called()
    bookmarks.assert_not_called()
    observe.assert_not_called()


@pytest.mark.parametrize(
    'route,remaining,expected',
    [
        ('mcp-search-conversations', 10, 2),
        ('mcp-search-conversations', 6, 2),
        ('mcp-search-conversations', 5, 2),
        ('mcp-search-conversations', 4, 2),
        ('mcp-search-conversations', 3, 2),
        ('mcp-search-conversations', 2, 2),
        ('mcp-search-conversations', 1.5, 1.5),
        ('developer-conversations', 10, 4),
        ('mcp_conversations', 10, 4),
        ('mcp_conversations', 5, 3),
        ('mcp_conversations', 1, 1),
        ('conversations', 10, 2),
        ('', 10, 2),
        ('mcp', 10, 2),
    ],
)
def test_disclosure_retry_deadline_fails_closed(monkeypatch, route, remaining, expected):
    now = 0.0
    budget = ListReadBudget(route=route, deadline_monotonic=12, clock=lambda: now)
    client = MagicMock()
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: client)
    second = DeadlineExceeded('second')

    def fail(refs, **kwargs):
        nonlocal now
        if not now:
            now = 12 - remaining
            raise DeadlineExceeded('first')
        raise second

    client.get_all.side_effect = fail
    rows = [{'id': 'card', 'v3_recording_ids': ['recording']}]
    with pytest.raises(media_disclosure.SourceBatchReadUnavailable) as exc:
        media_disclosure.visible_cards('owner', rows, owner=True, budget=budget)
    assert exc.value.__cause__ is second
    calls = client.get_all.call_args_list
    assert [call.kwargs['timeout'] for call in calls] == [2, expected]
    assert all(call.kwargs['retry'] is None and len(call.args[0]) == 2 for call in calls)
    assert budget.docs_scanned == 4


def test_exhausted_search_budget_stops_before_retry(monkeypatch):
    now = 0.0
    budget = ListReadBudget(route='mcp-search-conversations', deadline_monotonic=2, clock=lambda: now)
    client = MagicMock()
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: client)

    def expire(refs, **kwargs):
        nonlocal now
        now = 2
        raise DeadlineExceeded('first')

    client.get_all.side_effect = expire
    rows = [{'id': 'card', 'v3_recording_ids': ['recording']}]
    with pytest.raises(ListReadBudgetExhausted):
        media_disclosure.visible_cards('owner', rows, owner=True, budget=budget)
    client.get_all.assert_called_once()
    assert budget.docs_scanned == 2


@pytest.mark.parametrize('retry', [False, True])
def test_disclosure_success_still_checks_card_deletion(monkeypatch, retry):
    client = MagicMock()
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: client)
    deleted = MagicMock(return_value={'card'})
    monkeypatch.setattr(media_disclosure, 'deleted_ids', deleted)
    user = client.collection('users').document('owner')
    ref = user.collection.return_value.document.return_value
    ref.id = 'recording'
    snapshots = [SimpleNamespace(reference=ref, exists=False)]
    client.get_all.side_effect = [DeadlineExceeded('first'), snapshots] if retry else [snapshots]
    budget = ListReadBudget(route='mcp-search-conversations', deadline_monotonic=10, clock=lambda: 0)
    rows = [{'id': 'card', 'v3_recording_ids': ['recording']}]
    assert media_disclosure.visible_cards('owner', rows, owner=True, budget=budget) == []
    deleted.assert_called_once_with('owner', {'card'}, client=client, budget=budget)
    assert [call.kwargs['timeout'] for call in client.get_all.call_args_list] == ([2, 2] if retry else [2])
    assert budget.docs_scanned == (4 if retry else 2)

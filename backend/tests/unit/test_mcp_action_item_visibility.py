"""Hosted action-item pages require complete source verification before publication."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Response
from google.api_core.exceptions import DeadlineExceeded

from database import _client
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import mcp
from utils.mcp_server import transport
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import action_items
from utils.other.list_budget import ListReadBudget

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
PAGES = [{'offset': 1}, {'updated_since': START.isoformat()}]


def _marker(cid='source', deleted=False):
    return SimpleNamespace(id=cid, exists=deleted)


def _source(cid='source'):
    return SimpleNamespace(id=cid, exists=True, to_dict=lambda: {'started_at': START, 'status': 'completed'})


@pytest.fixture
def reads(monkeypatch, intact_conversation_sources):
    items = [{'id': 'one', 'description': 'task', 'conversation_id': 'source', 'updated_at': START}]
    monkeypatch.setattr(action_items.action_items_db, 'get_action_items', MagicMock(return_value=items))
    monkeypatch.setattr(
        action_items.action_item_sync_db, 'get_action_items_sync_page', MagicMock(return_value=(items, None))
    )
    client = MagicMock()
    monkeypatch.setattr(_client, 'db', client)
    monkeypatch.setattr(action_items.conversations_db, 'get_firestore_client', lambda: client)
    return items, client.get_all


def _assert_retry(monkeypatch, arguments):
    monkeypatch.setattr(transport, 'enforce_daily_cap', lambda uid: None)
    monkeypatch.setattr(transport, 'schedule_mcp_tool_call', MagicMock())
    exception = MagicMock()
    monkeypatch.setattr(transport.logger, 'exception', exception)
    response = transport.handle_mcp_message(
        MCPAuthContext(uid='u', auth_type='oauth', scopes=['action_items.read']),
        {
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {'name': 'get_action_items', 'arguments': arguments},
        },
    )
    exception.assert_not_called()
    result = response['result']
    assert result['isError'] is True
    assert result['structuredContent'] == {
        'error': {'code': 'unavailable', 'message': 'Action items temporarily unavailable. Retry shortly.'}
    }


@pytest.mark.parametrize('arguments', PAGES)
def test_first_marker_batch_fails_closed(monkeypatch, reads, arguments):
    _, get_all = reads
    get_all.side_effect = DeadlineExceeded('private marker failure')
    _assert_retry(monkeypatch, arguments)
    assert get_all.call_count == 2
    fields = ['id', 'kept_by_merge', 'sync_merged_into']
    assert all(call.kwargs['field_paths'] == fields for call in get_all.call_args_list)


@pytest.mark.parametrize('arguments', PAGES)
def test_source_recheck_and_retry_share_remaining_deadline(monkeypatch, reads, arguments):
    _, get_all = reads
    now = [0.0]
    budget = ListReadBudget(deadline_monotonic=4, clock=lambda: now[0])
    monkeypatch.setattr(action_items, 'ListReadBudget', MagicMock(return_value=budget))

    def read(*args, **kwargs):
        if get_all.call_count == 1:
            now[0] += 1
            return [_marker()]
        if get_all.call_count == 2:
            now[0] += 1
            return [_source()]
        now[0] += kwargs['timeout']
        raise DeadlineExceeded('source recheck')

    get_all.side_effect = read
    _assert_retry(monkeypatch, arguments)
    assert [call.kwargs['timeout'] for call in get_all.call_args_list] == [2, 3, 1, 0.5]
    assert all(call.kwargs['retry'] is FIRESTORE_NO_RETRY for call in get_all.call_args_list)


@pytest.mark.parametrize('arguments', PAGES)
def test_retry_still_filters_tombstones_and_missing_sources(reads, arguments):
    items, get_all = reads
    for cid in ('hidden', 'missing', 'removed'):
        items.append(dict(items[0], id=cid, conversation_id=cid))
    get_all.side_effect = [
        [_marker(), _marker('hidden', deleted=True), _marker('missing'), _marker('removed')],
        [_source(), SimpleNamespace(id='missing', exists=False), _source('removed')],
        DeadlineExceeded('first attempt'),
        [_marker(), _marker('removed', deleted=True)],
    ]
    result = action_items.get_action_items('u', arguments)
    assert {row['id']: row['source_started_at'] for row in result['action_items']} == {
        'one': START,
        'missing': None,
        'removed': None,
    }
    assert get_all.call_count == 4


def test_deadline_spent_on_final_marker_never_attaches_timestamp(monkeypatch, reads):
    items, get_all = reads
    now = [0.0]
    budget = ListReadBudget(deadline_monotonic=1, clock=lambda: now[0])
    monkeypatch.setattr(action_items, 'ListReadBudget', MagicMock(return_value=budget))
    monkeypatch.setattr(action_items, 'clean_action_item', lambda row: row)

    def read(*args, **kwargs):
        if get_all.call_count == 3:
            now[0] = 1
        return [_source()] if get_all.call_count == 2 else [_marker()]

    get_all.side_effect = read
    _assert_retry(monkeypatch, {})
    assert 'source_started_at' not in items[0]


def test_partial_visibility_cannot_publish_a_prefix_or_cursor(monkeypatch, reads):
    items, get_all = reads
    items.extend(dict(items[0], id=cid, conversation_id=cid) for cid in ('unchecked', 'lookahead'))

    def partial(uid, rows, *, budget):
        budget.mark_partial()
        return rows[:1]

    monkeypatch.setattr(action_items, 'visible_action_items', partial)
    _assert_retry(monkeypatch, {'limit': 2})
    get_all.assert_not_called()


def test_interrupted_list_scan_never_verifies_or_returns_partial_rows(monkeypatch, reads):
    items, get_all = reads

    def interrupted(uid, *, budget, **kwargs):
        budget.mark_exhausted('deadline')
        return items

    monkeypatch.setattr(action_items.action_items_db, 'get_action_items', interrupted)
    _assert_retry(monkeypatch, {})
    get_all.assert_not_called()


def test_sync_page_spent_deadline_before_source_checks(monkeypatch, reads):
    _, get_all = reads
    budget = ListReadBudget(deadline_monotonic=1, clock=lambda: 1)
    monkeypatch.setattr(action_items, 'ListReadBudget', MagicMock(return_value=budget))
    _assert_retry(monkeypatch, {'updated_since': START.isoformat()})
    get_all.assert_not_called()


def test_raw_source_timeout_has_retryable_status_but_other_errors_propagate(monkeypatch, reads):
    _, get_all = reads
    get_all.return_value = [_marker()]
    lookup = MagicMock(side_effect=DeadlineExceeded('private source error'))
    monkeypatch.setattr(action_items.conversations_db, 'get_mcp_conversations_by_id', lookup)
    with pytest.raises(ToolExecutionError) as failure:
        action_items.get_action_items('u', {})
    assert (failure.value.code, failure.value.http_status) == (-32009, 503)
    lookup.side_effect = RuntimeError('unexpected')
    with pytest.raises(RuntimeError, match='unexpected'):
        action_items.get_action_items('u', {})


def test_rest_task_stream_timeout_is_retryable_instead_of_an_empty_page(monkeypatch):
    observe = MagicMock()
    monkeypatch.setattr(ListReadBudget, 'observe', observe)
    query = MagicMock()
    monkeypatch.setattr(action_items.action_items_db, 'db', query)
    for method in ('collection', 'document', 'where', 'select', 'limit'):
        getattr(query, method).return_value = query
    query.stream.side_effect = DeadlineExceeded('slow task stream')
    response = Response()
    with pytest.raises(HTTPException) as error:
        mcp.get_action_items(response, completed=False, uid='u')
    assert error.value.status_code == 503
    assert error.value.headers['Retry-After'] == mcp._REST_RETRY_AFTER
    assert 'X-Next-Cursor' not in response.headers
    assert query.stream.call_args.kwargs['timeout'] > 0
    observe.assert_called_once_with('truncated')


def test_rest_sync_task_deadline_is_retryable(monkeypatch, reads):
    action_items.action_item_sync_db.get_action_items_sync_page.side_effect = DeadlineExceeded('slow sync')
    observe = MagicMock()
    monkeypatch.setattr(ListReadBudget, 'observe', observe)
    response = Response()
    with pytest.raises(HTTPException) as error:
        mcp.get_action_items(response, updated_since=START.isoformat(), uid='u')
    assert error.value.status_code == 503
    assert error.value.headers['Retry-After'] == mcp._REST_RETRY_AFTER
    assert 'X-Next-Cursor' not in response.headers
    observe.assert_called_once_with('truncated')


@pytest.mark.parametrize('arguments', PAGES)
def test_rest_complete_task_page_records_budget(monkeypatch, reads, arguments):
    items, _ = reads
    items.clear()
    observe = MagicMock()
    monkeypatch.setattr(ListReadBudget, 'observe', observe)
    assert mcp.get_action_items(Response(), uid='u', **arguments) == []
    observe.assert_called_once_with('complete')


def test_rest_sync_refill_uses_remaining_budget(monkeypatch):
    now = [0]
    budget = ListReadBudget(deadline_monotonic=10, clock=lambda: now[0])
    monkeypatch.setattr(mcp, 'list_read_budget_for_request', lambda *args, **kwargs: budget)
    query = MagicMock()
    monkeypatch.setattr(action_items.action_item_sync_db, 'get_firestore_client', lambda: query)
    for method in ('collection', 'document', 'where', 'order_by', 'select', 'limit', 'start_after'):
        getattr(query, method).return_value = query

    def stream(**kwargs):
        if not now[0]:
            now[0] = 3
            return [SimpleNamespace(id=uid, to_dict=lambda: {'hidden': True}) for uid in ('a', 'b')]
        raise DeadlineExceeded('slow refill')

    query.stream.side_effect = stream
    response = Response()
    with pytest.raises(HTTPException) as error:
        mcp.get_action_items(response, updated_since=START.isoformat(), limit=1, uid='u')
    assert error.value.status_code == 503
    assert error.value.headers['Retry-After'] == mcp._REST_RETRY_AFTER
    assert 'X-Next-Cursor' not in response.headers
    assert [call.kwargs for call in query.stream.call_args_list] == [
        {'timeout': 10, 'retry': FIRESTORE_NO_RETRY},
        {'timeout': 7, 'retry': FIRESTORE_NO_RETRY},
    ]
    assert budget.docs_scanned == 2

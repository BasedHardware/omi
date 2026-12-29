"""Regression test for #20025: a tombstoned row with no ``created_at`` must not
crash ``get_mcp_conversation_cards_page`` with an unhandled ``ValueError``.

Before the fix, every raw doc in a scanned batch (visible or not) overwrote
``last_position`` with ``(raw.get('created_at'), doc.id)``. If the last doc in
a non-exhausted batch was a tombstone missing ``created_at``, the next scan
iteration unpacked ``last_position`` and raised
``ValueError('conversation keyset timestamp is invalid')`` -- an unhandled
crash from a single legitimate first-page request, no malformed external
cursor required.
"""

import time
from datetime import datetime, timezone
from functools import partial
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database import conversation_markers, mcp_conversation_pages, transcript_multipart
from utils.mcp_server import transport
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import conversations
from utils.other.list_budget import ListReadBudget

pytestmark = pytest.mark.usefixtures('nothing_deleted')

T1 = datetime(2026, 6, 1, tzinfo=timezone.utc)
T0 = datetime(2026, 5, 1, tzinfo=timezone.utc)


class _FakeDoc:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data
        self.update_time = None

    def to_dict(self):
        return dict(self._data)


def _self_returning_query():
    query = MagicMock()
    for method in ('where', 'order_by', 'select', 'limit', 'start_after', 'offset'):
        getattr(query, method).return_value = query
    return query


def test_tombstone_without_created_at_stops_scan_instead_of_raising(monkeypatch):
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', lambda uid, ids, **kwargs: set())
    client = MagicMock()
    query = _self_returning_query()
    client.collection.return_value.document.return_value.collection.return_value = query

    # One batch of limit+1 raw docs: a visible row, an invisible-but-timestamped
    # row, then a tombstone with no created_at. Not enough visible rows to stop
    # the scan on this batch alone, so the old code would advance last_position
    # to (None, 'conv-c') and raise on the next loop iteration.
    query.stream.return_value = [
        _FakeDoc('conv-a', {'id': 'conv-a', 'created_at': T1, 'discarded': False}),
        _FakeDoc('conv-b', {'id': 'conv-b', 'created_at': T0, 'discarded': True}),
        _FakeDoc('conv-c', {'id': 'conv-c', 'discarded': False}),
    ]

    page, resume = mcp_conversation_pages.get_mcp_conversation_cards_page(
        'u1',
        limit=2,
        firestore_client=client,
    )

    assert [conversation['id'] for conversation in page] == ['conv-a']
    # No valid keyset position survives the tombstone -- pagination ends safely
    # rather than handing back a cursor the next page would reject.
    assert resume is None


def test_keyset_returns_partial_stream_and_resumes_after_last_scanned(monkeypatch):
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', lambda uid, ids, **kwargs: set())
    client = MagicMock()
    query = _self_returning_query()
    client.collection.return_value.document.return_value.collection.return_value = query
    query.document.side_effect = lambda cid: cid

    def slow_stream():
        yield _FakeDoc('first', {'created_at': T1})
        yield _FakeDoc('hidden', {'created_at': T0, 'deleted': True})
        raise DeadlineExceeded('synthetic query timeout')

    query.stream.side_effect = [slow_stream(), [_FakeDoc('last', {'created_at': T0})]]
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 10)
    rows, resume = mcp_conversation_pages.get_mcp_conversation_cards_page(
        'u1', limit=3, firestore_client=client, budget=budget
    )
    assert budget.truncated
    assert [row['id'] for row in rows] == ['first']
    assert resume == (T0, 'hidden')
    next_rows, after = mcp_conversation_pages.get_mcp_conversation_cards_page(
        'u1', limit=3, firestore_client=client, after=resume
    )
    assert query.start_after.call_args.args[0] == {'created_at': T0, '__name__': 'hidden'}
    assert [row['id'] for row in next_rows] == ['last']
    assert after is None


def test_budgeted_card_marker_retry_uses_more_than_two_seconds(monkeypatch):
    client = MagicMock()
    query = _self_returning_query()
    client.collection.return_value.document.return_value.collection.return_value = query
    query.stream.return_value = [
        _FakeDoc('conv-a', {'id': 'conv-a', 'created_at': T1, 'discarded': False, 'status': 'completed'})
    ]
    client.get_all.side_effect = [
        DeadlineExceeded('first marker attempt'),
        [SimpleNamespace(id='conv-a', exists=False)],
    ]
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 10)
    monkeypatch.setattr(mcp_conversation_pages, 'get_firestore_client', lambda: client)

    rows, resume = mcp_conversation_pages.get_mcp_conversation_cards_page(
        'u1', limit=1, budget=budget, marker_timeout_limit=budget.remaining_seconds
    )

    timeouts = [call.kwargs['timeout'] for call in client.get_all.call_args_list]
    assert [row['id'] for row in rows] == ['conv-a']
    assert resume is None
    assert len(timeouts) == 2 and all(2 < timeout <= 5 for timeout in timeouts)


def test_developer_card_cursor_replays_after_verified_page(monkeypatch):
    first = {'id': 'c1', 'created_at': T1}
    second = {'id': 'c2', 'created_at': T0}
    page_positions = []

    def read_page(uid, limit, *, after=None, **kwargs):
        page_positions.append(after)
        if after is None:
            return [first], (T1, 'c1')
        return [second], None

    monkeypatch.setattr(conversations.mcp_conversation_pages, 'get_mcp_conversation_cards_page', read_page)

    first_page, cursor = conversations.conversation_cards_page_core(
        'u1', limit=1, cursor_kind='developer_conversations'
    )
    second_page, next_cursor = conversations.conversation_cards_page_core(
        'u1', limit=1, cursor_token=cursor, cursor_kind='developer_conversations'
    )

    assert [row['id'] for row in first_page] == ['c1']
    assert cursor and [row['id'] for row in second_page] == ['c2']
    assert page_positions == [None, (T1, 'c1')]
    assert next_cursor is None


def test_developer_first_window_exhaustion_does_not_mint_rest_cursor(monkeypatch):
    def no_progress(uid, limit, *, budget, **kwargs):
        budget.mark_exhausted('deadline')
        return [], None

    monkeypatch.setattr(conversations.mcp_conversation_pages, 'get_mcp_conversation_cards_page', no_progress)
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 10)

    rows, cursor = conversations.conversation_cards_page_core(
        'u1', limit=100, cursor_kind='developer_conversations', budget=budget
    )

    assert rows == []
    assert cursor is None


def test_marker_batch_stops_after_probe_or_failure_consumes_transcript_deadline(monkeypatch):
    for probe in (True, False):
        clock = [100.0]
        monkeypatch.setattr(transcript_multipart, 'monotonic', lambda: clock[0])
        deadline = transcript_multipart.ReadDeadline.start(0.5)
        client = MagicMock()
        markers = client.collection.return_value.document.return_value.collection.return_value
        stream = markers.select.return_value.limit.return_value.stream

        def expire(*args, **kwargs):
            assert 0 < kwargs['timeout'] <= 0.5
            clock[0] += 1.0
            if not probe:
                raise DeadlineExceeded('marker timeout')
            return [object()]

        stream.side_effect = client.get_all.side_effect = expire
        with pytest.raises(transcript_multipart.MultipartReadExpired):
            conversation_markers.deleted_ids(
                'u', [str(i) for i in range(10 if probe else 1)], client=client, read_deadline=deadline
            )
        assert stream.call_count == int(probe)
        assert client.get_all.call_count == int(not probe)


@pytest.fixture
def hosted_page(monkeypatch):
    client = MagicMock()
    query = _self_returning_query()
    client.collection.return_value.document.return_value.collection.return_value = query
    query.stream.return_value = [
        _FakeDoc(cid, {'created_at': at, 'arrival_at': at, 'status': 'completed'})
        for cid, at in [('first', T0), ('second', T1)]
    ]
    monkeypatch.setattr(mcp_conversation_pages, 'get_firestore_client', lambda: client)
    return query, client.get_all


def _assert_retry(monkeypatch, arguments):
    monkeypatch.setattr(transport, 'enforce_daily_cap', lambda uid: None)
    monkeypatch.setattr(transport, 'schedule_mcp_tool_call', MagicMock())
    exception = MagicMock()
    monkeypatch.setattr(transport.logger, 'exception', exception)
    response = transport.handle_mcp_message(
        MCPAuthContext(uid='u', auth_type='oauth', scopes=['conversations.read']),
        {
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {'name': 'get_conversations', 'arguments': arguments},
        },
    )
    exception.assert_not_called()
    result = response['result']
    assert result['isError'] is True
    assert result['structuredContent'] == {
        'error': {'code': 'unavailable', 'message': 'Conversation list temporarily unavailable. Retry shortly.'}
    }


@pytest.mark.parametrize('arguments', [{}, {'offset': 1}, {'ingested_since': T0.isoformat()}])
def test_hosted_marker_timeout_on_both_attempts_is_retryable(hosted_page, monkeypatch, arguments):
    query, markers = hosted_page
    markers.side_effect = DeadlineExceeded('private marker error')
    _assert_retry(monkeypatch, arguments)
    assert 0 < query.stream.call_args.kwargs['timeout'] <= conversations.LIST_READ_DEFAULT_BUDGET_SECONDS
    assert markers.call_count == 2
    assert all(0 < call.kwargs['timeout'] <= 2 for call in markers.call_args_list)


def test_hosted_marker_retry_still_filters_deleted_cards(hosted_page):
    _, markers = hosted_page
    markers.side_effect = [
        DeadlineExceeded('first attempt'),
        [SimpleNamespace(id='first', exists=True), SimpleNamespace(id='second', exists=False)],
    ]
    result = conversations.get_conversations('u', {})
    assert [row['id'] for row in result['conversations']] == ['second']
    assert result['has_more'] is False


def test_ingest_later_marker_failure_never_advances_watermark(hosted_page, monkeypatch):
    _, markers = hosted_page
    markers.side_effect = [
        [SimpleNamespace(id='first', exists=False)],
        DeadlineExceeded('second batch'),
        DeadlineExceeded('second batch retry'),
    ]
    _assert_retry(monkeypatch, {'ingested_since': T0.isoformat(), 'limit': 1})
    assert markers.call_count == 3


def test_ingest_deadline_spent_before_marker_rpc(hosted_page, monkeypatch):
    query, markers = hosted_page
    now = [time.monotonic()]
    monkeypatch.setattr(conversations, 'ListReadBudget', partial(ListReadBudget, clock=lambda: now[0]))

    def slow_stream(**kwargs):
        yield from query.stream.return_value
        now[0] += 60

    query.stream.side_effect = slow_stream
    _assert_retry(monkeypatch, {'ingested_since': T0.isoformat()})
    markers.assert_not_called()


def test_hosted_first_window_timeout_never_returns_rest_retry_cursor(hosted_page, monkeypatch):
    query, markers = hosted_page
    query.stream.side_effect = DeadlineExceeded('list timeout')
    _assert_retry(monkeypatch, {})
    markers.assert_not_called()


@pytest.mark.parametrize(
    'error', [DeadlineExceeded('transcript read'), conversation_markers.ConversationMarkersUnavailable()]
)
def test_hosted_list_transcript_recheck_shares_card_budget(hosted_page, monkeypatch, error):
    _, markers = hosted_page
    markers.return_value = [SimpleNamespace(id=cid, exists=False) for cid in ('first', 'second')]
    check = MagicMock(wraps=conversation_markers.deleted_ids)
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', check)
    hydrate = MagicMock(side_effect=error)
    monkeypatch.setattr(conversations.conversations_db, 'get_mcp_conversations_by_id', hydrate)
    with pytest.raises(ToolExecutionError) as failure:
        conversations.get_conversations('u', {'include_transcript': True})
    assert (failure.value.code, failure.value.http_status) == (-32009, 503)
    assert hydrate.call_args.kwargs['budget'] is check.call_args.kwargs['budget']


def test_hosted_unrelated_failures_are_not_retryable_marker_errors(hosted_page):
    query, _ = hosted_page
    with pytest.raises(ToolExecutionError) as failure:
        conversations.get_conversations('u', {'kind': 'invalid'})
    assert failure.value.code == -32602
    query.stream.side_effect = RuntimeError('unrelated failure')
    with pytest.raises(RuntimeError, match='unrelated failure'):
        conversations.get_conversations('u', {})

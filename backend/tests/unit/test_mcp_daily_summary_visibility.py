"""Hosted daily summaries must verify every source before publishing a page."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database import daily_summaries, recap_sources
from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.mcp_server import transport
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import other
from utils.other.list_budget import ListReadBudget

DAY = {'start_date': '2026-01-02', 'end_date': '2026-01-02'}
WINDOW = {**DAY, 'start_date': '2026-01-01'}


def _summary(date='2026-01-02', source='first'):
    row = {'date': date, 'id': source, 'conversation_refs': [{'id': source}]}
    return SimpleNamespace(to_dict=lambda: row)


@pytest.fixture
def reads(monkeypatch):
    client = MagicMock()
    query = client.collection.return_value.document.return_value.collection.return_value
    for method in ('where', 'order_by', 'limit', 'select'):
        getattr(query, method).return_value = query
    query.stream.return_value = [_summary()]
    # Every conversation is stored. These tests time the read of the deletion markers.
    row = lambda key: SimpleNamespace(id=key, exists=True, to_dict=dict)
    stored = SimpleNamespace(document=row, where=query.where)
    client.collection.return_value.document.return_value.collection.side_effect = lambda name: (
        stored if name == 'conversations' else query
    )
    markers = MagicMock()
    client.get_all = lambda refs, **options: (
        refs if isinstance(refs[0], SimpleNamespace) else markers(refs, **options)
    )
    monkeypatch.setattr(daily_summaries, 'db', client)
    monkeypatch.setattr(daily_summaries, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(recap_sources, '_nothing_hidden', lambda *_args, **_options: None)
    return query, markers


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
            'params': {'name': 'get_daily_summaries', 'arguments': arguments},
        },
    )
    exception.assert_not_called()
    result = response['result']
    assert result['isError'] is True
    assert result['structuredContent'] == {
        'error': {'code': 'unavailable', 'message': 'Daily summaries temporarily unavailable. Retry shortly.'}
    }


@pytest.mark.parametrize('arguments', [DAY, {}])
def test_first_marker_batch_times_out_twice(monkeypatch, reads, arguments):
    query, markers = reads
    markers.side_effect = DeadlineExceeded('private marker failure')
    _assert_retry(monkeypatch, arguments)
    assert markers.call_count == 2
    assert query.stream.call_args.kwargs['retry'] is FIRESTORE_NO_RETRY
    assert all(call.kwargs['retry'] is FIRESTORE_NO_RETRY for call in markers.call_args_list)


def test_retry_filters_tombstone_and_returns_only_verified_summary(reads):
    query, markers = reads
    query.stream.return_value = [_summary(), _summary(source='second')]
    markers.side_effect = [
        DeadlineExceeded('first attempt'),
        [
            SimpleNamespace(id='first', exists=True, to_dict=dict),
            SimpleNamespace(id='second', exists=False),
        ],
    ]
    query.count.return_value.get.return_value = [[SimpleNamespace(value=0)]]
    result = other.get_daily_summaries('u', {**DAY, 'fields': ['id']})
    assert result == {'daily_summaries': [{'date': '2026-01-02', 'id': 'second'}]}
    assert markers.call_count == 2
    assert query.count.return_value.get.call_args.kwargs['retry'] is FIRESTORE_NO_RETRY


def test_second_day_uses_remaining_time_and_failure_discards_verified_day(monkeypatch, reads):
    query, markers = reads
    query.stream.side_effect = [[_summary()], [_summary('2026-01-01', 'second')]]
    now = [0.0]
    budget = ListReadBudget(deadline_monotonic=4, clock=lambda: now[0])
    monkeypatch.setattr(other, 'ListReadBudget', MagicMock(return_value=budget))

    def verify(*args, **kwargs):
        if now[0] == 0:
            now[0] += 2
            return [SimpleNamespace(id='first', exists=False)]
        now[0] += kwargs['timeout']
        raise DeadlineExceeded('second day')

    markers.side_effect = verify
    _assert_retry(monkeypatch, WINDOW)
    assert [call.kwargs['timeout'] for call in query.stream.call_args_list] == [4, 2]
    assert [call.kwargs['timeout'] for call in markers.call_args_list] == [2, 1, 0.5]


def test_exhausted_budget_stops_before_next_day(monkeypatch, reads):
    query, markers = reads
    now = [0.0]
    budget = ListReadBudget(deadline_monotonic=1, clock=lambda: now[0])
    monkeypatch.setattr(other, 'ListReadBudget', MagicMock(return_value=budget))

    def late_result(*args, **kwargs):
        now[0] = 1
        return [SimpleNamespace(id='first', exists=False)]

    markers.side_effect = late_result
    _assert_retry(monkeypatch, WINDOW)
    query.stream.assert_called_once()
    markers.assert_called_once()


def test_document_exhaustion_cannot_skip_marker_verification(monkeypatch, reads):
    _, markers = reads
    monkeypatch.setattr(other, 'LIST_READ_DEFAULT_MAX_DOCUMENTS', 1)
    _assert_retry(monkeypatch, DAY)
    markers.assert_not_called()


def test_lookahead_marker_timeout_cannot_become_missing_day(monkeypatch, reads):
    query, markers = reads
    query.stream.side_effect = [[], [_summary('2026-01-03')]]
    query.document.return_value.get.return_value.exists = False
    monkeypatch.setattr(daily_summaries, 'get_day_recording_count', MagicMock(return_value=1))
    markers.side_effect = DeadlineExceeded('lookahead')
    _assert_retry(monkeypatch, DAY)
    assert markers.call_count == 2
    assert query.document.return_value.get.call_args.kwargs['retry'] is FIRESTORE_NO_RETRY


def test_raw_deadline_maps_to_retryable_status_but_unrelated_errors_propagate(reads):
    query, markers = reads
    markers.return_value = [SimpleNamespace(id='first', exists=False)]
    query.count.return_value.get.side_effect = DeadlineExceeded('private aggregation failure')
    with pytest.raises(ToolExecutionError) as failure:
        other.get_daily_summaries('u', DAY)
    assert (failure.value.code, failure.value.http_status) == (-32009, 503)
    query.stream.side_effect = ValueError('unrelated')
    with pytest.raises(ValueError, match='unrelated'):
        other.get_daily_summaries('u', DAY)

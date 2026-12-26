"""Hosted chat must verify the whole page, including its cursor lookahead."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database import chat
from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.mcp_server import transport
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import other
from utils.mcp_server.payloads import tool_response_serialized_chars
from utils.other.list_budget import ListReadBudget


def _message(key, *sources, reported=False, text=None):
    row = {
        'id': key,
        'text': text or key,
        'sender': 'ai',
        'type': 'text',
        'memories_id': list(sources),
        'reported': reported,
    }
    return SimpleNamespace(to_dict=lambda: row)


class _Ref:
    def __init__(self, path):
        self.path, self.id = path, path.rsplit('/', 1)[-1]


@pytest.fixture
def reads(monkeypatch):
    """The message query, and the read of each source: its row (always stored here) and its deletion marker."""
    client, query, markers = MagicMock(), MagicMock(), MagicMock()

    def collection(name):
        found = MagicMock()
        found.document.side_effect = lambda key: _Ref(f'{name}/{key}')
        found.select.return_value.limit.return_value.stream.return_value = [object()]  # The owner has markers.
        return query if name == 'messages' else found

    def get_all(refs, **options):
        exists = {snapshot.id: snapshot.exists for snapshot in markers(refs, **options)}
        return [
            SimpleNamespace(
                id=ref.id, reference=ref, exists=exists[ref.id] or not ref.path.startswith('deleted_'), to_dict=dict
            )
            for ref in refs
            if ref.id in exists
        ]

    client.collection.return_value.document.return_value.collection.side_effect = collection
    client.get_all.side_effect = get_all
    for method in ('where', 'order_by', 'limit', 'start_after'):
        getattr(query, method).return_value = query
    query.stream.return_value = [_message('answer'), _message('older', 'source')]
    monkeypatch.setattr(chat, 'db', client)
    return query.stream, markers


def _assert_unavailable(monkeypatch):
    monkeypatch.setattr(transport, 'enforce_daily_cap', lambda uid: None)
    monkeypatch.setattr(transport, 'schedule_mcp_tool_call', MagicMock())
    exception = MagicMock()
    monkeypatch.setattr(transport.logger, 'exception', exception)
    response = transport.handle_mcp_message(
        MCPAuthContext(uid='u', auth_type='oauth', scopes=['chat.read']),
        {
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {'name': 'get_chat_messages', 'arguments': {'limit': 1}},
        },
    )
    exception.assert_not_called()
    result = response['result']
    assert result['isError'] is True
    assert result['structuredContent'] == {
        'error': {'code': 'unavailable', 'message': 'Chat messages temporarily unavailable. Retry shortly.'}
    }


def test_retry_leaves_out_an_answer_from_a_deleted_source_and_preserves_cursor(reads):
    stream, markers = reads
    answer = _message('answer', 'deleted')
    stream.return_value = [answer, _message('older')]
    markers.side_effect = [
        DeadlineExceeded('first attempt'),
        [SimpleNamespace(id='deleted', exists=True)],
    ]
    page = other.get_chat_messages('u', {'limit': 1})
    assert page['messages'] == []
    assert markers.call_count == 2
    assert all(call.kwargs['retry'] is FIRESTORE_NO_RETRY for call in markers.call_args_list)
    assert other.get_chat_messages('u', {'limit': 1, 'cursor': page['next_cursor']}) == {
        'messages': [{'id': 'older', 'text': 'older', 'sender': 'ai', 'type': 'text', 'created_at': None}]
    }


def test_pages_cut_to_size_skip_an_answer_from_a_deleted_source_and_lose_no_message(reads):
    stream, markers = reads
    rows = [
        _message('gone', 'deleted'),
        _message('a', text='a' * 900),
        _message('b', text='b' * 3000),
        _message('gone2', 'deleted'),
        _message('c'),
    ]
    stream.side_effect = lambda **_: iter(rows)
    markers.side_effect = lambda refs, **_: [SimpleNamespace(id=ref.id, exists=True) for ref in refs[:1]]
    texts, arguments = [], {'limit': 5}
    for _ in rows:
        page = other.get_chat_messages('u', arguments, max_response_chars=2000)
        assert tool_response_serialized_chars(page) <= 2000
        texts += [row['text'][:1] for row in page['messages']]
        if 'next_cursor' not in page:
            break
        arguments = {'limit': 5, 'cursor': page['next_cursor']}
    assert texts == ['a', 'b', 'c'] and 'next_cursor' not in page


def test_two_marker_timeouts_discard_page_even_when_only_lookahead_is_linked(monkeypatch, reads):
    stream, markers = reads
    now = [0.0]
    budget = ListReadBudget(deadline_monotonic=4, clock=lambda: now[0])
    monkeypatch.setattr(other, 'ListReadBudget', MagicMock(return_value=budget))

    def scan(**kwargs):
        now[0] += 2
        return stream.return_value

    def timeout(*args, **kwargs):
        now[0] += kwargs['timeout']
        raise DeadlineExceeded('private marker failure')

    stream.side_effect = scan
    markers.side_effect = timeout
    _assert_unavailable(monkeypatch)
    stream.assert_called_once_with(timeout=4, retry=FIRESTORE_NO_RETRY)
    assert [call.kwargs['timeout'] for call in markers.call_args_list] == [1, 0.5]


@pytest.mark.parametrize('late_success', [False, True])
def test_expired_marker_budget_neither_retries_nor_publishes_a_late_result(monkeypatch, reads, late_success):
    _, markers = reads
    now = [0.0]
    budget = ListReadBudget(deadline_monotonic=1, clock=lambda: now[0])
    monkeypatch.setattr(other, 'ListReadBudget', MagicMock(return_value=budget))

    def late(*args, **kwargs):
        now[0] = 1
        if late_success:
            return [SimpleNamespace(id='source', exists=False)]
        raise DeadlineExceeded('first attempt')

    markers.side_effect = late
    _assert_unavailable(monkeypatch)
    markers.assert_called_once()


def test_marker_retry_must_fit_remaining_document_allowance(monkeypatch, reads):
    _, markers = reads
    # Two messages, the probe, one row and its marker exhaust this call's allowance.
    monkeypatch.setattr(other, 'LIST_READ_DEFAULT_MAX_DOCUMENTS', 5)
    markers.side_effect = DeadlineExceeded('first attempt')
    _assert_unavailable(monkeypatch)
    markers.assert_called_once()


def test_visible_offset_does_not_consume_the_page_allowance(monkeypatch, reads):
    stream, markers = reads
    monkeypatch.setattr(other, 'LIST_READ_DEFAULT_MAX_DOCUMENTS', 4)
    stream.return_value = [_message('first'), _message('second'), _message('third', 'live')]
    markers.return_value = [SimpleNamespace(id='live', exists=False)]
    page = other.get_chat_messages('u', {'limit': 1, 'offset': 2})
    assert [row['id'] for row in page['messages']] == ['third']
    assert 'next_cursor' not in page


def test_message_stream_timeout_does_not_publish_partial_results(monkeypatch, reads):
    stream, markers = reads

    def interrupted():
        yield _message('answer', 'source')
        raise DeadlineExceeded('stream interrupted')

    stream.return_value = interrupted()
    _assert_unavailable(monkeypatch)
    markers.assert_not_called()


def test_reported_scan_ceiling_is_not_a_complete_page(monkeypatch, reads):
    stream, _ = reads
    monkeypatch.setattr(chat, 'CHAT_MESSAGES_VISIBLE_PAGE_SCAN_SLACK', 0)
    stream.return_value = [_message('answer'), _message('hidden', reported=True)]
    _assert_unavailable(monkeypatch)


def test_incomplete_marker_snapshots_never_reach_hydration(reads):
    _, markers = reads
    markers.return_value = []
    with pytest.raises(ConversationMarkersUnavailable):
        chat.get_messages(
            'u', include_conversations=True, budget=ListReadBudget(deadline_monotonic=10, clock=lambda: 0)
        )
    assert markers.call_count == 2
    assert all(call.kwargs['field_paths'] == ['id'] for call in markers.call_args_list)


def test_raw_deadline_is_a_retryable_tool_failure(monkeypatch):
    monkeypatch.setattr(chat, 'get_messages', MagicMock(side_effect=DeadlineExceeded('private failure')))
    with pytest.raises(ToolExecutionError) as error:
        other.get_chat_messages('u', {})
    assert (error.value.code, error.value.http_status) == (-32009, 503)

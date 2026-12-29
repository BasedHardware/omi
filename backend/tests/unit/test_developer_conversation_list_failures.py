"""Exercise the Developer list's real marker checks and both HTTP error translations."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded

from database import _client, mcp_conversation_pages
from dependencies import ApiKeyAuth
from routers import developer
from utils.conversations import media_disclosure
from utils.mcp_server.handlers.conversations import conversation_list_cursor_after
from utils.observability import conversation_list_failures
from utils.observability.external_lists import CONVERSATION_LIST_503, ExternalListMetricsMiddleware
from utils.other.list_budget import ListReadBudget

PATH = '/v1/dev/user/conversations'
CREATED = datetime(2026, 10, 1, tzinfo=timezone.utc)


def _row():
    return {
        'created_at': CREATED,
        'started_at': None,
        'finished_at': None,
        'status': 'completed',
        'structured': {'title': 'private-title', 'overview': '', 'category': 'work'},
    }


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '24')
    monkeypatch.setenv('HOME_TRANSCRIPTION_PRESENTATION_GATE', 'off')
    monkeypatch.setattr(developer, 'check_conversation_transcript_read_limit', Mock())
    monkeypatch.setattr(developer, 'populate_folder_names', Mock())
    store, cards, markers = MagicMock(), MagicMock(), MagicMock()
    for method in ('where', 'order_by', 'select', 'limit', 'offset', 'start_after'):
        getattr(cards, method).return_value = cards
    cards.stream.return_value = [SimpleNamespace(id=str(i), update_time=None, to_dict=_row) for i in range(12)]
    probe = markers.select.return_value.limit.return_value.stream
    probe.return_value = [SimpleNamespace(id='private-marker')]
    query = markers.where.return_value.select.return_value.stream
    store.collection.return_value.document.return_value.collection.side_effect = {
        'conversations': cards,
        'deleted_conversations': markers,
    }.__getitem__
    monkeypatch.setattr(mcp_conversation_pages, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(_client, 'db', store)
    app = FastAPI()
    app.include_router(developer.router)
    app.add_middleware(ExternalListMetricsMiddleware)
    app.dependency_overrides[developer.get_auth_with_conversations_read] = lambda: ApiKeyAuth(
        'private-owner', ['conversations:read'], app_id='private-app', key_id='private-key'
    )
    return SimpleNamespace(client=TestClient(app), store=store, cards=cards, probe=probe, query=query)


def _failure(response, capsys):
    assert response.status_code == 503, response.text
    assert response.json() == {'detail': 'Conversation list temporarily unavailable. Retry shortly.'}
    assert not {'x-omi-next-cursor', 'x-omi-next-offset', 'x-omi-list-truncated'}.intersection(response.headers)
    lines = capsys.readouterr().out.splitlines()
    (event,) = [json.loads(line) for line in lines if 'developer_conversation_list_503' in line]
    assert event['severity'] == 'WARNING'
    assert 'private' not in json.dumps(event)
    return event


def test_first_query_deadline_retries_and_hides_deleted_card(page, capsys):
    # The initial scan and the disclosure pass both run. Only verified survivors can be returned.
    page.query.side_effect = [DeadlineExceeded('private-error'), [SimpleNamespace(id='0')], []]
    response = page.client.get(PATH)
    assert response.status_code == 200, response.text
    assert [row['id'] for row in response.json()] == [str(i) for i in range(1, 12)]
    assert page.query.call_count == 3
    assert 'developer_conversation_list_503' not in capsys.readouterr().out


@pytest.mark.parametrize('operation,limit', [('probe', 25), ('query', 30), ('batch_get', 4)])
def test_offset_marker_deadlines_retain_operation_and_counter(page, capsys, operation, limit):
    if operation == 'batch_get':
        page.cards.stream.return_value = page.cards.stream.return_value[:4]
    rpc = {'probe': page.probe, 'query': page.query, 'batch_get': page.store.get_all}[operation]
    rpc.side_effect = DeadlineExceeded('private-error')
    counter = CONVERSATION_LIST_503.labels(route=PATH, reason='marker_read')
    before = counter._value.get()
    response = page.client.get(PATH, params={'limit': limit, 'offset': 325})
    event = _failure(response, capsys)
    assert response.headers['Retry-After'] == '60'
    assert [call.kwargs['timeout'] for call in rpc.call_args_list] == [2, 2]
    assert counter._value.get() == before + 1
    assert event['operation'] == f'marker_{operation}' and event['marker_attempt'] == 2
    assert event['first_marker_timeout'] == operation
    assert event['stage'] == 'cards' and not event['disclosure_markers']
    assert event['reason'] == 'firestore_deadline'
    assert event['limit'] == limit and event['paging'] == 'offset' and event['transcript'] is False


def test_later_cursor_batch_timeout_without_visible_prefix_withholds_page(page, capsys):
    page.cards.stream.return_value = [SimpleNamespace(id=str(i), update_time=None, to_dict=_row) for i in range(40)]
    error = DeadlineExceeded('private-error')
    page.query.side_effect = [[SimpleNamespace(id=str(i)) for i in range(30)], error, error]
    cursor = conversation_list_cursor_after(
        'private-owner', {'id': 'private-position', 'created_at': CREATED}, cursor_kind='developer_conversations'
    )
    event = _failure(page.client.get(PATH, params={'limit': 200, 'cursor': cursor}), capsys)
    assert event['paging'] == 'cursor' and event['limit'] == 200 and cursor not in json.dumps(event)
    assert event['operation'] == 'marker_query' and event['checked_before_failure'] == 30
    assert event['marker_attempt'] == 2 and event['reason'] == 'firestore_deadline'


@pytest.mark.parametrize('paging', ['cursor', 'offset'])
def test_later_marker_timeout_resumes_before_first_unchecked_card(page, paging):
    docs = [SimpleNamespace(id=str(i), update_time=None, to_dict=_row) for i in range(40)]
    page.cards.stream.side_effect = [docs, docs[30:]]
    page.cards.document.side_effect = lambda key: key
    error = DeadlineExceeded('private-error')
    # Hide 0 in the initial check and 1 during disclosure. Group two is
    # unreadable until the next request, where 30 turns out to be deleted.
    page.query.side_effect = [
        [SimpleNamespace(id='0')],
        error,
        error,
        [SimpleNamespace(id='1')],
        [SimpleNamespace(id='30')],
    ]
    page.store.get_all.return_value = [SimpleNamespace(id=str(i), exists=False) for i in range(31, 40)]
    cursor = conversation_list_cursor_after(
        'private-owner', {'id': 'private-position', 'created_at': CREATED}, cursor_kind='developer_conversations'
    )
    params = {'cursor': cursor} if paging == 'cursor' else {'offset': 325}
    response = page.client.get(PATH, params={'limit': 200, **params})
    assert response.status_code == 200, response.text
    assert [row['id'] for row in response.json()] == [str(i) for i in range(2, 30)]
    assert response.headers['X-Omi-List-Truncated'] == response.headers['X-Omi-Has-More'] == 'true'
    assert 'X-Omi-Next-Offset' not in response.headers
    following = page.client.get(PATH, params={'limit': 200, 'cursor': response.headers['X-Omi-Next-Cursor']})
    assert following.status_code == 200, following.text
    assert page.cards.start_after.call_args.args[0]['__name__'] == '29'
    assert [row['id'] for row in following.json()] == [str(i) for i in range(31, 40)]
    assert 'X-Omi-List-Truncated' not in following.headers


def test_checked_prefix_still_fails_closed_on_disclosure_timeout(page, capsys):
    page.cards.stream.return_value = [SimpleNamespace(id=str(i), update_time=None, to_dict=_row) for i in range(40)]
    error = DeadlineExceeded('private-error')
    page.query.side_effect = [[], error, error, error, error]
    event = _failure(page.client.get(PATH, params={'limit': 200}), capsys)
    assert event['operation'] == 'marker_query' and event['disclosure_markers']


def test_retry_document_charge_fails_before_second_query(page, monkeypatch, capsys):
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '30')
    page.query.side_effect = DeadlineExceeded('private-error')
    event = _failure(page.client.get(PATH, params={'limit': 12}), capsys)
    assert page.query.call_count == 1
    assert event['reason'] == 'budget_documents' and event['operation'] == 'marker_query'
    assert event['first_marker_timeout'] == 'query'
    assert event['marker_attempt'] == 2


def test_scan_deadline_survives_empty_truncated_page(page, capsys):
    page.cards.stream.side_effect = DeadlineExceeded('private-error')
    response = page.client.get(PATH)
    event = _failure(response, capsys)
    assert response.headers['Retry-After'] == '60'
    assert event['reason'] == 'budget_deadline' and event['budget_rpc_deadline'] == 'query_stream'
    assert event['stage'] == 'cards' and event['marker_attempt'] is None


@pytest.fixture
def transcript_offset(page, monkeypatch):
    now = [0.0]
    budget = ListReadBudget(route='developer-conversations', deadline_monotonic=24, clock=lambda: now[0])
    monkeypatch.setattr(developer.external_lists, 'developer_conversation_list_budget', Mock(return_value=budget))
    monkeypatch.setattr(developer.conversations_db, 'db', page.store)
    monkeypatch.setattr(developer, 'populate_speaker_names', Mock(side_effect=lambda *a, **kw: budget.check()))
    page.now = now
    page.budget = budget
    page.params = {'include_transcript': 'true', 'offset': 325, 'limit': 25}
    return page


def test_offset_retries_early_query_deadline_with_same_allowance(transcript_offset):
    page = transcript_offset

    def first_attempt():
        page.now[0] = 14.5
        raise DeadlineExceeded('private-error')

    page.cards.stream.side_effect = [iter(first_attempt, None), []]
    response = page.client.get(PATH, params=page.params)
    assert response.status_code == 200 and response.json() == []
    assert 'x-omi-list-truncated' not in response.headers
    assert [c.kwargs['timeout'] for c in page.cards.stream.call_args_list] == [24, 9.5]
    assert page.budget.docs_scanned == 650


@pytest.mark.parametrize('elapsed,documents,attempts', [(14.5, 25000, 2), (24, 25000, 1), (14.5, 650, 1)])
def test_offset_without_checkpoint_fails_closed(transcript_offset, capsys, elapsed, documents, attempts):
    page = transcript_offset
    page.budget.set_document_limit(documents)

    def fail(**kwargs):
        page.now[0] = elapsed
        raise DeadlineExceeded('private-error')

    page.cards.stream.side_effect = fail
    response = page.client.get(PATH, params=page.params)
    event = _failure(response, capsys)
    assert response.headers['Retry-After'] == '60'
    assert event['stage'] == 'filtered_page' and event['budget_rpc_deadline'] == 'query_stream'
    assert page.cards.stream.call_count == attempts
    developer.populate_speaker_names.assert_not_called()


def test_offset_with_verified_checkpoint_finishes_disclosure_without_replay(transcript_offset, monkeypatch):
    page = transcript_offset

    def read(uid, limit, offset, *, budget, cursor_page, **kwargs):
        cursor_page.update(storage_rows=3, has_more=True)
        budget.firestore_deadline_operation = 'query_stream'
        budget.mark_exhausted('deadline')
        return [dict(_row(), id=str(i), transcript_segments=[]) for i in range(2)]

    scan = Mock(side_effect=read)
    monkeypatch.setattr(developer.conversations_db, 'get_conversations_without_photos', scan)
    monkeypatch.setattr(media_disclosure, 'deleted_ids', Mock(return_value={'0'}))
    response = page.client.get(PATH, params=page.params)
    assert response.status_code == 200, response.text
    assert [row['id'] for row in response.json()] == ['1']
    assert response.headers['X-Omi-Next-Offset'] == '328'
    assert response.headers['X-Omi-List-Truncated'] == response.headers['X-Omi-Has-More'] == 'true'
    scan.assert_called_once()


def test_expired_request_budget_is_not_a_firestore_deadline(page, monkeypatch, capsys):
    expired = ListReadBudget(deadline_monotonic=24, clock=lambda: 25)
    monkeypatch.setattr(developer.external_lists, 'developer_conversation_list_budget', Mock(return_value=expired))
    event = _failure(page.client.get(PATH), capsys)
    page.cards.stream.assert_not_called()
    assert event['reason'] == 'budget_deadline' and event['budget_rpc_deadline'] is None


def test_disclosure_failure_after_successful_card_check(page, capsys):
    error = DeadlineExceeded('private-error')
    page.query.side_effect = [[], error, error]
    event = _failure(page.client.get(PATH), capsys)
    assert event['stage'] == 'cards' and event['disclosure_markers']
    assert event['operation'] == 'marker_query' and event['reason'] == 'firestore_deadline'


@pytest.mark.parametrize('complete', [False, True])
def test_card_source_deadline_retries_both_references_before_disclosure(page, capsys, complete):
    page.cards.stream.return_value[0].to_dict = lambda: dict(_row(), v3_recording_ids=['private-recording'])
    page.cards.document.side_effect = lambda rid: SimpleNamespace(id=rid, path='conversations/' + rid)
    markers = page.store.collection('users').document('private-owner').collection('deleted_conversations')
    markers.document.side_effect = lambda rid: SimpleNamespace(id=rid, path='deleted_conversations/' + rid)
    page.query.side_effect = [[], [SimpleNamespace(id='0')]]

    def load(refs, **kwargs):
        assert [ref.path for ref in refs] == [
            'conversations/private-recording',
            'deleted_conversations/private-recording',
        ]
        if kwargs['timeout'] < 3:
            raise DeadlineExceeded('private-error')
        return [SimpleNamespace(reference=ref, exists=False) for ref in (refs if complete else refs[:1])]

    page.store.get_all.side_effect = load
    response = page.client.get(PATH)
    assert [c.kwargs['timeout'] for c in page.store.get_all.call_args_list] == [2, 4]
    if not complete:
        assert _failure(response, capsys)['operation'] == 'source_batch_get'
        assert response.headers['Retry-After'] == '60'
    else:
        assert response.status_code == 200, response.text
        assert [row['id'] for row in response.json()] == [str(i) for i in range(1, 12)]


@pytest.mark.parametrize(
    'route,remaining,expected',
    [
        ('developer-conversations', 1, 1),
        ('mcp-conversation-search', 24, 4),
        ('mcp-conversation-search', 5, 3),
        ('mcp-conversation-search', 1, 1),
        ('mcp', 24, 2),
    ],
)
def test_source_retry_respects_clock_and_other_routes(route, remaining, expected):
    now = [0]
    budget = ListReadBudget(route=route, deadline_monotonic=24, clock=lambda: now[0])
    store = MagicMock()

    def fail(*args, **kwargs):
        now[0] = 24 - remaining
        raise DeadlineExceeded('private-error')

    store.get_all.side_effect = fail
    with pytest.raises(DeadlineExceeded):
        media_disclosure._load_page(store, MagicMock(), ['private-recording'], budget)
    assert [c.kwargs['timeout'] for c in store.get_all.call_args_list] == [2, expected]
    assert budget.docs_scanned == 4


@pytest.mark.parametrize('source', [False, True])
def test_transcript_disclosure_distinguishes_two_batch_reads(page, monkeypatch, capsys, source):
    row = dict(_row(), id='private-card')
    if source:
        row['v3_recording_ids'] = ['private-recording']
    monkeypatch.setattr(developer.conversations_db, 'get_conversations_without_photos', Mock(return_value=[row]))
    page.store.get_all.side_effect = DeadlineExceeded('private-error')
    response = page.client.get(PATH, params={'include_transcript': 'true', 'limit': 100, 'offset': 0})
    event = _failure(response, capsys)
    assert response.headers['Retry-After'] == '60' and page.store.get_all.call_count == 2
    assert event['stage'] == 'disclosure' and event['reason'] == 'firestore_deadline'
    assert event['operation'] == ('source_batch_get' if source else 'marker_batch_get')
    assert event['disclosure_markers'] is (not source)
    assert event['paging'] == 'offset_zero' and event['transcript'] is True


@pytest.mark.parametrize('body', [b'[]', b'[{"id":"private-stale"}]'])
def test_cached_body_cannot_bypass_failed_probe(page, monkeypatch, capsys, body):
    monkeypatch.setattr(developer.external_lists, 'cached_external_list', Mock(return_value=Response(content=body)))
    page.probe.side_effect = DeadlineExceeded('private-error')
    event = _failure(page.client.get(PATH), capsys)
    assert event['stage'] == ('cache_probe' if body == b'[]' else 'cards')
    assert event['operation'] == 'marker_probe' and event['marker_attempt'] == (1 if body == b'[]' else 2)
    assert event['paging'] == 'first' and event['limit'] == 25


def test_dependency_failure_is_not_attributed_to_a_marker(page, capsys):
    def unavailable():
        raise HTTPException(503, 'Conversation list temporarily unavailable. Retry shortly.')

    page.client.app.dependency_overrides[developer.get_auth_with_conversations_read] = unavailable
    event = _failure(page.client.get(PATH, params={'limit': 'private', 'cursor': 'private'}), capsys)
    assert event['stage'] == 'dependency' and event['operation'] == 'unknown'
    assert event['limit'] is None and event['paging'] == 'cursor'


def test_failed_log_write_preserves_retryable_response(page, monkeypatch):
    sink = Mock()
    sink.write.side_effect = OSError('closed')
    monkeypatch.setattr(conversation_list_failures, 'sys', SimpleNamespace(stdout=sink))
    page.cards.stream.side_effect = DeadlineExceeded('private-error')
    response = page.client.get(PATH)
    sink.write.assert_called_once()
    assert response.status_code == 503 and response.headers['Retry-After'] == '60'

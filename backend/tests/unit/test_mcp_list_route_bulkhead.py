"""GET /v1/mcp/conversations answers a truncated 200 when its read cannot start or finish.

The residual bodyless 30 s 504s on this route are requests that never reached the
handler: the endpoint was synchronous, so it needed a token from the shared
thread pool before any code ran, and long batch-pipeline work on the same
container held those tokens past the GET cutoff (measured on
backend-integration-p118351b-61949, 2026-12-10: no `get_conversations` handler
log for the 03:14:49Z and 04:36:08Z 504s, while `get_conversations` ran 30 s
in-handler for the 01:15:26Z one).

The route is now async and runs its page read on the conversation-list
bulkhead inside the request's list budget. These tests pin the outcomes:

* a budget already spent at entry returns the contract's empty truncated page
  without touching Firestore or the pool,
* a page that cannot finish inside the budget returns the truncated page
  instead of dying at the middleware wall,
* failed deletion checks return a retryable 503 without publishing cards,
* a normal page still returns the released body and `X-Next-Cursor`.
"""

import asyncio
import concurrent.futures
import json
import logging
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded

import dependencies
import routers.mcp as rest
from database import conversation_markers, mcp_conversation_pages, released_memory_projection
from utils.conversations import media_disclosure
from utils.observability import conversation_list_failures
from utils.observability.external_lists import CONVERSATION_LIST_503, ExternalListMetricsMiddleware

_CREATED_AT = datetime(2026, 6, 1, tzinfo=timezone.utc)


class _StampRequestStart:
    """Stamp the middleware's monotonic request start, as TimeoutMiddleware does."""

    def __init__(self, app, seconds_ago):
        self.app = app
        self.seconds_ago = seconds_ago

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            scope.setdefault('state', {})['omi_request_started_monotonic'] = time.monotonic() - self.seconds_ago
        await self.app(scope, receive, send)


class _ImmediateExecutor:
    def __init__(self):
        self.calls = 0

    def submit(self, fn, *args, **kwargs):
        self.calls += 1
        future = concurrent.futures.Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as error:  # noqa: BLE001 - surface the read's own failure
            future.set_exception(error)
        return future


class _NeverFinishesExecutor:
    def __init__(self):
        self.calls = 0

    def submit(self, fn, *args, **kwargs):
        self.calls += 1
        return concurrent.futures.Future()  # never resolved, like a page stuck in a batch-starved pool


@pytest.fixture
def client_factory(monkeypatch):
    clients = []

    def build(*, seconds_ago, executor, budget_seconds=2.0, override_auth=True):
        monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', str(budget_seconds))
        monkeypatch.setattr(rest, 'conversation_list_executor', executor)
        app = FastAPI()
        app.add_middleware(ExternalListMetricsMiddleware)
        app.add_middleware(_StampRequestStart, seconds_ago=seconds_ago)
        app.include_router(rest.router)
        if override_auth:
            app.dependency_overrides[rest.get_uid_with_mcp_conversations_list_read] = lambda: 'synthetic-owner'
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def page_store(monkeypatch):
    """Exercise the real grouped deletion check, including its probe and retry."""
    client = MagicMock()
    cards = MagicMock()
    for method in ('where', 'order_by', 'select', 'limit', 'offset', 'start_after'):
        getattr(cards, method).return_value = cards
    cards.stream.return_value = [
        SimpleNamespace(id=str(i), update_time=None, to_dict=lambda: {'created_at': _CREATED_AT, 'status': 'completed'})
        for i in range(10)
    ]
    markers = MagicMock()
    markers.select.return_value.limit.return_value.stream.return_value = [SimpleNamespace(id='0')]
    client.collection.return_value.document.return_value.collection.side_effect = {
        'conversations': cards,
        'deleted_conversations': markers,
    }.__getitem__
    monkeypatch.setattr(mcp_conversation_pages, 'get_firestore_client', lambda: client)
    return client, cards, markers


@pytest.fixture
def marker_stream(page_store):
    return page_store[2].where.return_value.select.return_value.stream


def _failure_event(capsys):
    lines = capsys.readouterr().out.splitlines()
    (event,) = [json.loads(line) for line in lines if 'mcp_conversation_list_503' in line]
    assert event['event'] == 'mcp_conversation_list_503'
    assert event['severity'] == 'WARNING'
    assert set(event) == {
        'event',
        'severity',
        'handler_entered',
        'operation',
        'reason',
        'marker_attempt',
        'first_marker_timeout',
        'disclosure_markers',
        'checked_before_failure',
        'limit',
        'paging',
        'transcript',
        'elapsed_ms',
        'scan_s',
    }
    assert 'private' not in json.dumps(event) and 'synthetic-owner' not in json.dumps(event)
    return event


def _assert_list_unavailable(response):
    assert response.status_code == 503, response.text
    assert response.json() == {'detail': 'Conversation list temporarily unavailable. Retry shortly.'}
    assert response.headers['Retry-After'] == '60'
    assert 'X-Next-Cursor' not in response.headers
    assert 'X-Omi-List-Truncated' not in response.headers


@pytest.mark.parametrize(('offset', 'max_documents', 'attempts'), [(0, 100, 2), (20, 100, 2), (0, 25, 1)])
def test_marker_timeout_fails_closed_even_when_retry_exceeds_budget(
    client_factory, monkeypatch, marker_stream, offset, max_documents, attempts, capsys
):
    # 10 cards + 1 probe + 10 marker reads leave only 4 of 25 for a retry.
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', str(max_documents))
    marker_stream.side_effect = DeadlineExceeded('private marker error')
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor())
    reason = 'budget' if attempts == 1 else 'marker_read'
    counter = CONVERSATION_LIST_503.labels(route='/v1/mcp/conversations', reason=reason)
    before = counter._value.get()

    response = client.get('/v1/mcp/conversations', params={'offset': offset, 'limit': 10})

    _assert_list_unavailable(response)
    assert marker_stream.call_count == attempts
    assert all(0 < call.kwargs['timeout'] <= 2 for call in marker_stream.call_args_list)
    assert counter._value.get() == before + 1
    expected = 'budget_documents' if attempts == 1 else 'firestore_deadline'
    event = _failure_event(capsys)
    assert event['operation'] == 'marker_query' and event['reason'] == expected
    assert event['marker_attempt'] == 2 and event['first_marker_timeout'] == 'query'
    assert event['paging'] == ('offset' if offset else 'offset_zero')


@pytest.mark.parametrize('operation', ['probe', 'batch_get'])
def test_marker_failure_identifies_failed_rpc(client_factory, page_store, operation, capsys):
    store, cards, markers = page_store
    failed = markers.select.return_value.limit.return_value.stream
    if operation == 'batch_get':
        cards.stream.return_value = cards.stream.return_value[:5]
        failed = store.get_all
    failed.side_effect = DeadlineExceeded('private marker error')
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)

    _assert_list_unavailable(client.get('/v1/mcp/conversations', params={'limit': 25}))

    assert failed.call_count == 2
    assert [call.kwargs['timeout'] for call in failed.call_args_list] == [2, 4 if operation == 'batch_get' else 2]
    event = _failure_event(capsys)
    assert event['operation'] == f'marker_{operation}' and event['reason'] == 'firestore_deadline'
    assert event['limit'] == 25 and event['paging'] == 'first'


@pytest.fixture
def timed_store(page_store, monkeypatch):
    store, cards, markers = page_store
    cards.document.side_effect = lambda key: SimpleNamespace(id=key, path='conversations/' + key)
    markers.document.side_effect = lambda key: SimpleNamespace(id=key, path='deleted_conversations/' + key)
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: store)
    state = SimpleNamespace(now=0.0)
    monkeypatch.setattr(
        released_memory_projection,
        'time',
        SimpleNamespace(monotonic=lambda: state.now, perf_counter_ns=lambda: round(state.now * 1e9)),
    )
    factory = rest.list_read_budget_for_request

    def make_budget(request, **kwargs):
        request.state.omi_request_started_monotonic = 0.0
        state.now = 0.0
        state.budget = factory(request, clock=lambda: state.now, **kwargs)
        return state.budget

    monkeypatch.setattr(rest, 'list_read_budget_for_request', make_budget)
    return state


def _row(key):
    return SimpleNamespace(id=key, update_time=None, to_dict=lambda: {'created_at': _CREATED_AT, 'status': 'completed'})


def _position(key):
    return rest.mcp_conversation_handlers.conversation_list_cursor_after(
        'synthetic-owner', {'created_at': _CREATED_AT, 'id': key}, cursor_kind='rest_get_conversations'
    )


@pytest.mark.parametrize('prior,second', [(5.165, 4), (18, 2)])
def test_primary_batch_retry_rechecks_remaining_and_disclosure(client_factory, page_store, timed_store, prior, second):
    store, cards, _ = page_store

    def scan(**kwargs):
        timed_store.now = prior
        return [_row(str(i)) for i in range(5)]

    def batch(refs, timeout, **kwargs):
        if store.get_all.call_count == 1:
            timed_store.now += timeout
            raise DeadlineExceeded('private timeout')
        if store.get_all.call_count == 2 and timeout < 3:
            raise DeadlineExceeded('still too slow')
        # The primary retry finds one tombstone. Another appears during disclosure.
        deleted = '0' if store.get_all.call_count == 2 else '1'
        return [SimpleNamespace(id=ref.id, exists=ref.id == deleted) for ref in refs]

    cards.stream.side_effect = scan
    store.get_all.side_effect = batch
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)
    response = client.get('/v1/mcp/conversations', params={'limit': 10})
    assert [call.kwargs['timeout'] for call in store.get_all.call_args_list] == (
        [2, second, 2] if second == 4 else [2, second]
    )
    assert timed_store.budget.docs_scanned == (19 if second == 4 else 15)
    if second == 4:
        assert response.status_code == 200
        assert [card['id'] for card in response.json()] == ['2', '3', '4']
    else:
        _assert_list_unavailable(response)


@pytest.mark.parametrize('complete', [True, False])
def test_later_singleton_retry_requires_complete_snapshot(
    client_factory, page_store, marker_stream, timed_store, complete
):
    store, cards, _ = page_store
    cards.stream.return_value = [_row(str(i)) for i in range(101)]
    marker_stream.return_value = []
    store.get_all.side_effect = [
        DeadlineExceeded('private'),
        [SimpleNamespace(id='100', exists=False)] if complete else [],
    ]
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)
    response = client.get('/v1/mcp/conversations', params={'limit': 100, 'offset': 20})
    assert [call.kwargs['timeout'] for call in store.get_all.call_args_list] == [2, 4]
    assert [call.args[0][0].id for call in store.get_all.call_args_list] == ['100', '100']
    if complete:
        assert [row['id'] for row in response.json()] == [str(i) for i in range(100)]
        assert response.headers['X-Next-Cursor'] == _position('99')
    else:
        _assert_list_unavailable(response)


@pytest.mark.parametrize('paging', ['first', 'offset', 'cursor'])
@pytest.mark.parametrize('empty', [True, False])
def test_late_scan_resumes_without_gaps(client_factory, page_store, marker_stream, timed_store, paging, empty, capsys):
    _, cards, _ = page_store
    params = {'limit': 200}
    if paging == 'cursor':
        params['cursor'] = _position('25')
    if paging == 'offset':
        params['offset'] = 20

    def scan(timeout, **kwargs):
        assert timeout == 22
        if cards.stream.call_count == 1:
            if not empty:
                for i in range(24, 12, -1):
                    yield _row(f'{i:02}')
            timed_store.now = timeout - 0.041
            raise DeadlineExceeded('private interrupted scan')
        if empty and paging == 'first':
            assert not cards.start_after.called
        elif empty and paging == 'offset':
            assert cards.offset.call_args.args == (20,)
        else:
            assert cards.start_after.call_args.args[0]['__name__'].id == ('25' if empty else '13')
        for i in range(24 if empty else 12, 0, -1):
            yield _row(f'{i:02}')

    def verify(timeout, **kwargs):
        if cards.stream.call_count == 1:
            assert timeout == pytest.approx((24 - timed_store.now) / 2)
            timed_store.now += 0.300
        return (
            [SimpleNamespace(id='22' if marker_stream.call_count == 1 else '18')]
            if marker_stream.call_count <= 2
            else []
        )

    cards.stream.side_effect = scan
    marker_stream.side_effect = verify
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)
    first = client.get('/v1/mcp/conversations', params=params)
    assert first.status_code == 200 and first.headers['X-Omi-List-Truncated'] == 'true'
    token = first.headers['X-Next-Cursor']
    if empty:
        assert not first.json() and not marker_stream.called
        assert token == (
            params.get('cursor')
            or rest.mcp_conversation_handlers.rest_conversation_retry_cursor(
                'synthetic-owner', params.get('offset', 0), None, None, []
            )
        )
    else:
        assert timed_store.now == pytest.approx(22.559)
        assert token == _position('13')
    next_page = client.get('/v1/mcp/conversations', params={'limit': 200, 'cursor': token})
    assert next_page.status_code == 200
    assert 'X-Omi-List-Truncated' not in next_page.headers and 'X-Next-Cursor' not in next_page.headers
    assert [row['id'] for row in first.json() + next_page.json()] == [
        f'{i:02}' for i in range(24, 0, -1) if i not in (22, 18)
    ]
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if 'mcp_conversation_list_page' in line]
    assert [(e['limit'], e['paging'], e['truncated']) for e in events] == [(200, paging, True), (200, 'cursor', False)]
    assert [e['scan_s'] for e in events] == ['le_22', 'le_0.1']
    assert set(events[0]) == {'event', 'severity', 'limit', 'paging', 'transcript', 'truncated', 'scan_s'}
    assert token not in json.dumps(events) and 'synthetic-owner' not in json.dumps(events)


@pytest.mark.parametrize('failure', ['disclosure', 'missing_position'])
def test_partial_scan_requires_disclosure_and_resume(client_factory, page_store, timed_store, marker_stream, failure):
    _, cards, _ = page_store

    def partial(**kwargs):
        yield from [_row(str(i)) for i in range(10)]
        if failure == 'missing_position':
            yield SimpleNamespace(id='10', update_time=None, to_dict=lambda: {})
        timed_store.now = 21.959
        raise DeadlineExceeded('private')

    cards.stream.side_effect = partial
    marker_stream.side_effect = (
        [[], DeadlineExceeded('private'), DeadlineExceeded('private')] if failure == 'disclosure' else [[], []]
    )
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)
    _assert_list_unavailable(client.get('/v1/mcp/conversations', params={'limit': 100}))


@pytest.mark.parametrize('route', ['get_conversations', 'conversations'])
def test_other_callers_keep_full_scan_and_default_batch_retry(page_store, route):
    store, cards, _ = page_store
    budget = rest.ListReadBudget(route=route, deadline_monotonic=24, clock=lambda: 0)
    store.get_all.side_effect = DeadlineExceeded('private')
    with pytest.raises(conversation_markers.MarkerReadUnavailable):
        if route == 'get_conversations':
            cards.stream.return_value = [_row('one')]
            mcp_conversation_pages.get_mcp_conversation_cards_page('synthetic-owner', 10, budget=budget)
        else:
            conversation_markers.deleted_ids('synthetic-owner', ['one'], client=store, budget=budget)
    if route == 'get_conversations':
        assert cards.stream.call_args.kwargs['timeout'] == 24
    assert [call.kwargs['timeout'] for call in store.get_all.call_args_list] == [2, 2]


def test_outer_wait_keeps_verification_time_if_worker_starts_during_submit(monkeypatch):
    budget = rest.ListReadBudget(route='mcp_conversations', deadline_monotonic=24, clock=lambda: 0)
    wait = asyncio.wait_for

    async def observe(future, timeout):
        assert budget.remaining_seconds == 22
        assert 23 < timeout <= 24
        return await wait(future, timeout)

    monkeypatch.setattr(rest.asyncio, 'wait_for', observe)
    with ExitStack() as stack:
        asyncio.run(
            rest._read_within_budget(
                lambda: stack.enter_context(budget.reserve_time(2)), budget, executor=_ImmediateExecutor()
            )
        )


@pytest.mark.parametrize('error', [TimeoutError, ValueError])
def test_primary_batch_other_failures_keep_two_seconds(client_factory, page_store, error):
    store, cards, _ = page_store
    cards.stream.return_value = [_row('one')]
    store.get_all.side_effect = error('private')
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)
    _assert_list_unavailable(client.get('/v1/mcp/conversations'))
    assert [call.kwargs['timeout'] for call in store.get_all.call_args_list] == [2, 2]


@pytest.mark.parametrize('paging', ['offset', 'cursor'])
def test_later_marker_batch_timeout_withholds_unverified_suffix(
    client_factory, page_store, marker_stream, paging, capsys, caplog
):
    caplog.set_level(logging.INFO, logger=rest.__name__)
    _, cards, _ = page_store
    cards.stream.return_value = [
        SimpleNamespace(id=str(i), update_time=None, to_dict=lambda: {'created_at': _CREATED_AT, 'status': 'completed'})
        for i in range(40)
    ]
    cards.stream.return_value[0].id = 'private-tombstone'
    params = {'limit': 100, 'offset': 20}
    if paging == 'cursor':
        params = {
            'limit': 1000,
            'cursor': rest.mcp_conversation_handlers.conversation_list_cursor_after(
                'synthetic-owner',
                {'created_at': _CREATED_AT, 'id': 'private-position'},
                cursor_kind='rest_get_conversations',
            ),
        }
    failure = DeadlineExceeded('private marker error')
    marker_stream.side_effect = [[SimpleNamespace(id='private-tombstone')], failure, failure]
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)

    _assert_list_unavailable(client.get('/v1/mcp/conversations', params=params))

    assert [call.kwargs['timeout'] for call in marker_stream.call_args_list] == [2, 2, 4]
    event = _failure_event(capsys)
    assert event['operation'] == 'marker_query' and event['reason'] == 'firestore_deadline'
    assert event['checked_before_failure'] == 30 and event['handler_entered'] is True
    assert event['limit'] == params['limit'] and event['paging'] == paging
    route_logs = '\n'.join(record.getMessage() for record in caplog.records if record.name == rest.__name__)
    assert 'synthetic-owner' not in route_logs and 'private' not in route_logs
    if paging == 'cursor':
        assert params['cursor'] not in json.dumps(event) + route_logs
        cards.start_after.assert_called_once()


@pytest.mark.parametrize(
    'prior,retry,remaining,scan', [(0, 4, ('gt_22', 'le_22'), 'le_0.1'), (19.8, 2, ('le_6', 'le_4'), 'le_20')]
)
def test_source_timeout_on_non_transcript_page_is_distinct_from_marker_timeout(
    client_factory, page_store, marker_stream, capsys, timed_store, prior, retry, remaining, scan
):
    store, cards, _ = page_store
    marker_stream.return_value = []
    cards.stream.return_value[0].to_dict = lambda: {
        'created_at': _CREATED_AT,
        'status': 'completed',
        'v3_recording_ids': ['private-recording'],
    }

    def read(**kwargs):
        timed_store.now = prior
        return cards.stream.return_value

    cards.stream.side_effect = read

    def timeout(refs, timeout, **kwargs):
        timed_store.now += timeout
        raise DeadlineExceeded('private source error')

    store.get_all.side_effect = timeout
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)

    _assert_list_unavailable(client.get('/v1/mcp/conversations', params={'limit': 200}))

    marker_stream.assert_called_once()
    assert [call.kwargs['timeout'] for call in store.get_all.call_args_list] == [2, retry]
    lines = capsys.readouterr().out.splitlines()
    events = [json.loads(line) for line in lines if 'mcp_conversation_source_batch' in line]
    assert events == [
        {
            'event': 'mcp_conversation_source_batch',
            'severity': 'WARNING',
            'attempt': attempt,
            'pairs_le': 1,
            'remaining_s': bucket,
            'scan_s': scan,
            'outcome': 'deadline',
        }
        for attempt, bucket in enumerate(remaining, 1)
    ]
    (event,) = [json.loads(line) for line in lines if 'mcp_conversation_list_503' in line]
    assert 'private' not in json.dumps(event)
    assert event['scan_s'] == scan
    assert event['operation'] == 'source_batch_get' and event['reason'] == 'firestore_deadline'
    assert event['limit'] == 200 and event['transcript'] is False


@pytest.mark.parametrize('complete', [True, False])
def test_source_retry_requires_both_snapshots_and_rechecks_deletions(
    client_factory, page_store, marker_stream, monkeypatch, complete
):
    store, cards, markers = page_store
    cards.stream.return_value[0].to_dict = lambda: {
        'created_at': _CREATED_AT,
        'status': 'completed',
        'v3_recording_ids': ['recording'],
    }
    cards.document.side_effect = lambda rid: SimpleNamespace(id=rid, path='conversations/' + rid)
    markers.document.side_effect = lambda rid: SimpleNamespace(id=rid, path='deleted_conversations/' + rid)
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: store)
    # The card is deleted between the initial scan and disclosure.
    marker_stream.side_effect = [[], [SimpleNamespace(id='0')]]

    def load(refs, **kwargs):
        assert [ref.path for ref in refs] == ['conversations/recording', 'deleted_conversations/recording']
        if kwargs['timeout'] < 3:
            raise DeadlineExceeded('slow source pair')
        return [SimpleNamespace(reference=ref, exists=False) for ref in (refs if complete else refs[:1])]

    store.get_all.side_effect = load
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)
    response = client.get('/v1/mcp/conversations', params={'limit': 100, 'offset': 20})

    assert [call.kwargs['timeout'] for call in store.get_all.call_args_list] == [2, 4]
    if not complete:
        _assert_list_unavailable(response)
        return
    assert response.status_code == 200, response.text
    assert [card['id'] for card in response.json()] == [str(i) for i in range(1, 10)]
    assert marker_stream.call_count == 2


@pytest.mark.usefixtures('nothing_deleted')
def test_marker_query_retry_only_extends_the_failed_batch(client_factory, page_store, marker_stream):
    _, cards, _ = page_store
    cards.stream.return_value = [
        SimpleNamespace(id=str(i), update_time=None, to_dict=lambda: {'created_at': _CREATED_AT, 'status': 'completed'})
        for i in range(40)
    ]

    def query(**kwargs):
        if marker_stream.call_count <= 2:
            if kwargs['timeout'] < 3:
                raise DeadlineExceeded('slow marker query')
            return [SimpleNamespace(id='0')]
        return [SimpleNamespace(id='39')]

    marker_stream.side_effect = query
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor(), budget_seconds=24)
    response = client.get('/v1/mcp/conversations', params={'limit': 50, 'offset': 0})

    assert [call.kwargs['timeout'] for call in marker_stream.call_args_list] == [2, 4, 2]
    assert response.status_code == 200, response.text
    assert [card['id'] for card in response.json()] == [str(i) for i in range(1, 39)]
    assert 'X-Omi-List-Truncated' not in response.headers


# Only the downstream media disclosure lookup is stubbed. The page still checks marker_stream.
@pytest.mark.usefixtures('nothing_deleted')
def test_marker_retry_filters_tombstone_before_returning_cards(client_factory, marker_stream, capsys):
    marker_stream.side_effect = [DeadlineExceeded('first attempt'), [SimpleNamespace(id='0')]]
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor())

    response = client.get('/v1/mcp/conversations', params={'limit': 10})

    assert response.status_code == 200, response.text
    assert [card['id'] for card in response.json()] == [str(i) for i in range(1, 10)]
    assert marker_stream.call_count == 2
    assert 'mcp_conversation_list_503' not in capsys.readouterr().out
    assert 'X-Omi-List-Truncated' not in response.headers
    assert 'X-Next-Cursor' not in response.headers


@pytest.mark.usefixtures('nothing_deleted')
def test_budget_limited_verified_prefix_resumes_after_last_checked_tombstone(
    client_factory, monkeypatch, marker_stream
):
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '21')
    marker_stream.return_value = [SimpleNamespace(id='9')]
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor())

    response = client.get('/v1/mcp/conversations', params={'limit': 10})

    assert response.status_code == 200, response.text
    assert [card['id'] for card in response.json()] == [str(i) for i in range(9)]
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Next-Cursor'] == rest.mcp_conversation_handlers.conversation_list_cursor_after(
        'synthetic-owner', {'created_at': _CREATED_AT, 'id': '9'}, cursor_kind='rest_get_conversations'
    )


def test_unclassified_visibility_error_stays_unknown(client_factory, monkeypatch, capsys):
    read = MagicMock(side_effect=rest.ConversationMarkersUnavailable('private visibility error'))
    monkeypatch.setattr(rest.mcp_conversation_handlers, 'conversation_cards_page_core', read)
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor())

    _assert_list_unavailable(client.get('/v1/mcp/conversations', params={'include_transcript': True}))

    event = _failure_event(capsys)
    assert event['operation'] == 'visibility' and event['reason'] == 'unknown'
    assert event['transcript'] is True


def test_failed_log_write_preserves_retryable_response(client_factory, monkeypatch, marker_stream):
    sink = MagicMock()
    sink.write.side_effect = OSError('log unavailable')
    monkeypatch.setattr(conversation_list_failures, 'sys', SimpleNamespace(stdout=sink))
    marker_stream.side_effect = DeadlineExceeded('private marker error')
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor())

    _assert_list_unavailable(client.get('/v1/mcp/conversations'))
    sink.write.assert_called_once()


def test_escaped_firestore_deadline_is_retryable(client_factory, monkeypatch, capsys):
    read = MagicMock(side_effect=DeadlineExceeded('private read error'))
    monkeypatch.setattr(rest.mcp_conversation_handlers, 'conversation_cards_page_core', read)
    client = client_factory(seconds_ago=0, executor=_ImmediateExecutor())

    _assert_list_unavailable(client.get('/v1/mcp/conversations'))
    read.assert_called_once()
    event = _failure_event(capsys)
    assert event['operation'] == 'unknown' and event['reason'] == 'firestore_deadline'


@pytest.mark.parametrize('offset', [0, 20])
def test_spent_budget_returns_empty_truncated_page_without_reading(client_factory, monkeypatch, offset):
    def _must_not_read(*args, **kwargs):
        raise AssertionError('a spent budget must not start a page read')

    monkeypatch.setattr(rest.mcp_conversation_handlers, 'conversation_cards_page_core', _must_not_read)
    executor = _ImmediateExecutor()
    client = client_factory(seconds_ago=5.0, executor=executor)

    response = client.get('/v1/mcp/conversations', params={'limit': 25, 'offset': offset})

    assert response.status_code == 200, response.text
    assert response.json() == []
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Next-Cursor'] == rest.mcp_conversation_handlers.rest_conversation_retry_cursor(
        'synthetic-owner', offset, None, None, []
    )
    # The pool is never asked for a worker when the budget is already gone.
    assert executor.calls == 0


def test_spent_budget_echoes_the_callers_cursor(client_factory, monkeypatch):
    monkeypatch.setattr(
        rest.mcp_conversation_handlers,
        'conversation_cards_page_core',
        lambda *a, **k: (_ for _ in ()).throw(AssertionError('no read with a spent budget')),
    )
    client = client_factory(seconds_ago=5.0, executor=_ImmediateExecutor())

    response = client.get('/v1/mcp/conversations', params={'limit': 25, 'cursor': 'opaque-position'})

    assert response.status_code == 200, response.text
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Next-Cursor'] == 'opaque-position'


def test_page_that_cannot_finish_in_budget_returns_truncated_page(client_factory, monkeypatch):
    monkeypatch.setattr(rest.mcp_conversation_handlers, 'conversation_cards_page_core', lambda *a, **k: ([], None))
    executor = _NeverFinishesExecutor()
    client = client_factory(seconds_ago=0.5, executor=executor)

    started = time.monotonic()
    response = client.get('/v1/mcp/conversations', params={'limit': 25, 'offset': 0})
    elapsed = time.monotonic() - started

    assert response.status_code == 200, response.text
    assert response.json() == []
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert executor.calls == 1
    # Bounded by the remaining budget (0.5 s), never by the middleware's 30 s wall.
    assert elapsed < 5.0


def test_normal_page_reads_on_the_bulkhead_and_keeps_headers(client_factory, monkeypatch):
    captured = {}

    def _page(uid, limit, *, offset, budget, **kwargs):
        captured['uid'] = uid
        captured['limit'] = limit
        captured['offset'] = offset
        captured['budget'] = budget
        return [], 'next-position'

    monkeypatch.setattr(rest.mcp_conversation_handlers, 'conversation_cards_page_core', _page)
    executor = _ImmediateExecutor()
    client = client_factory(seconds_ago=0.0, executor=executor)

    response = client.get('/v1/mcp/conversations', params={'limit': 10, 'offset': 20})

    assert response.status_code == 200, response.text
    assert response.json() == []
    assert response.headers['X-Next-Cursor'] == 'next-position'
    assert 'X-Omi-List-Truncated' not in response.headers
    assert executor.calls == 1
    assert captured['uid'] == 'synthetic-owner'
    assert captured['offset'] == 20
    assert captured['budget'].truncated is False


def test_bulkhead_wait_is_bounded_by_the_budget_not_the_middleware(client_factory, monkeypatch):
    monkeypatch.setattr(rest.mcp_conversation_handlers, 'conversation_cards_page_core', lambda *a, **k: ([], None))
    executor = _NeverFinishesExecutor()
    client = client_factory(seconds_ago=0.8, executor=executor)

    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '2.0')
    budget = rest.list_read_budget_for_request(
        type(
            'Request', (), {'state': type('State', (), {'omi_request_started_monotonic': time.monotonic() - 0.5})()}
        )(),
        route='mcp_conversations',
    )
    with pytest.raises(rest.ListReadBudgetExhausted):
        asyncio.run(rest._read_within_budget(lambda: ([], None), budget))
    assert budget.truncated is True
    assert budget.exhaustion_reason == 'deadline'


def test_auth_wait_is_bounded_by_the_request_budget(client_factory, monkeypatch, capsys):
    async def _slow_auth(**kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(dependencies, 'get_mcp_api_key_auth', _slow_auth)
    monkeypatch.setattr(
        rest.mcp_conversation_handlers,
        'conversation_cards_page_core',
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('no page read after auth timeout')),
    )
    client = client_factory(seconds_ago=0.0, executor=_ImmediateExecutor(), budget_seconds=0.5, override_auth=False)

    response = client.get(
        '/v1/mcp/conversations',
        params={'limit': 25, 'offset': 0},
        headers={'Authorization': 'Bearer test-key'},
    )

    assert response.status_code == 503, response.text
    assert response.headers['Retry-After'] == '1'
    assert response.json()['detail'] == 'Authentication temporarily unavailable. Try again shortly.'
    event = _failure_event(capsys)
    assert event['handler_entered'] is False and event['operation'] == 'unknown'
    assert event['reason'] == 'timeout' and 'test-key' not in json.dumps(event)

"""MCP REST detail reads answer before the GET middleware's 30-second wall."""

import asyncio
import concurrent.futures
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import dependencies
from tests.unit.fixtures.work_contracts import RequestClock, deadline_cases
from database import conversations as conversations_db
from database import recurring_voices as recurring_voices_db
import routers.mcp as rest
from utils.mcp_server.handlers import conversations as detail_handler
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
UID = 'synthetic-owner'
MAX_QUERY = {'max_segments': 500, 'max_chars': 100000}


class _StampRequestStart:
    def __init__(self, app, seconds_ago, now):
        self.now = now
        self.app = app
        self.seconds_ago = seconds_ago

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            scope.setdefault('state', {})['omi_request_started_monotonic'] = self.now() - self.seconds_ago
        await self.app(scope, receive, send)


class _ImmediateExecutor:
    def __init__(self):
        self.calls = 0

    def submit(self, fn, *args, **kwargs):
        self.calls += 1
        future = concurrent.futures.Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as error:  # noqa: BLE001 - preserve the route's error behavior
            future.set_exception(error)
        return future


class _NeverFinishesExecutor:
    def __init__(self):
        self.calls = 0

    def submit(self, fn, *args, **kwargs):
        self.calls += 1
        return concurrent.futures.Future()


@pytest.fixture
def client_factory(monkeypatch):
    clients = []

    def build(*, seconds_ago, executor, budget_seconds=2.0, override_auth=True, now=time.monotonic):
        monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', str(budget_seconds))
        monkeypatch.setattr(rest, 'conversation_list_executor', executor)
        app = FastAPI()
        app.add_middleware(_StampRequestStart, seconds_ago=seconds_ago, now=now)
        app.include_router(rest.router)
        if override_auth:
            app.dependency_overrides[rest.get_uid_with_mcp_conversations_detail_read] = lambda: UID
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def _conversation():
    return {
        'id': 'c1',
        'started_at': NOW,
        'finished_at': NOW,
        'structured': {'title': 'Standup', 'overview': 'Daily sync', 'category': 'technology'},
        'language': 'en',
        'transcript_segments': [],
    }


def _assert_bounded_503(response):
    assert response.status_code == 503, response.text
    assert response.json() == {'detail': 'Conversation read temporarily unavailable. Try again shortly.'}
    assert response.headers['Retry-After'] == '1'
    assert response.content


@pytest.mark.parametrize('params', [{}, MAX_QUERY])
def test_spent_budget_returns_bounded_503_without_starting_detail(client_factory, monkeypatch, params):
    def _must_not_read(*args, **kwargs):
        raise AssertionError('a spent budget must not start a detail read')

    monkeypatch.setattr(rest.mcp_conversation_handlers, 'fetch_conversation_for_detail', _must_not_read)
    executor = _ImmediateExecutor()
    client = client_factory(seconds_ago=5.0, executor=executor)

    _assert_bounded_503(client.get('/v1/mcp/conversations/c1', params=params))
    assert executor.calls == 0


def test_detail_that_cannot_finish_returns_bounded_503(client_factory, monkeypatch):
    executor = _NeverFinishesExecutor()
    client = client_factory(seconds_ago=0.5, executor=executor)

    async def expire(future, timeout):
        assert 0 < timeout <= 1.5
        return await asyncio.wait_for(future, timeout=0)

    monkeypatch.setattr(
        rest,
        'asyncio',
        SimpleNamespace(wait_for=expire, wrap_future=asyncio.wrap_future, TimeoutError=asyncio.TimeoutError),
    )
    _assert_bounded_503(client.get('/v1/mcp/conversations/c1', params=MAX_QUERY))
    assert executor.calls == 1


def test_auth_wait_is_bounded_by_the_request_budget(client_factory, monkeypatch):
    async def _slow_auth(**kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(dependencies, 'get_mcp_api_key_auth', _slow_auth)
    monkeypatch.setattr(
        rest.mcp_conversation_handlers,
        'fetch_conversation_for_detail',
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('no detail read after auth timeout')),
    )
    executor = _ImmediateExecutor()
    client = client_factory(seconds_ago=0.0, executor=executor, budget_seconds=0.5, override_auth=False)

    started = time.monotonic()
    response = client.get('/v1/mcp/conversations/c1', headers={'Authorization': 'Bearer test-key'})
    elapsed = time.monotonic() - started

    assert response.status_code == 503, response.text
    assert response.headers['Retry-After'] == '1'
    assert response.json()['detail'] == 'Authentication temporarily unavailable. Try again shortly.'
    assert response.content
    assert elapsed < 5.0
    assert executor.calls == 0


def test_nested_read_exhaustion_returns_bounded_503(client_factory, monkeypatch):
    def _exhausted(*args, budget, **kwargs):
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(rest.mcp_conversation_handlers, 'fetch_conversation_for_detail', _exhausted)
    client = client_factory(seconds_ago=0.0, executor=_ImmediateExecutor())

    _assert_bounded_503(client.get('/v1/mcp/conversations/c1'))


@deadline_cases
def test_detail_deadline(client_factory, monkeypatch, admission, queued, scan, remaining):
    executor = _ImmediateExecutor()
    clock = RequestClock(monkeypatch, executor, queued)
    clock.now += admission
    reads = []

    def fetch(uid, conversation_id, *, budget=None, **kwargs):
        reads.append(budget)
        assert budget.rpc_timeout() == 24 - admission - queued
        clock.now += scan
        return _conversation()

    def speakers(uid, conversations, *, budget=None):
        assert budget is reads[0]
        assert budget.remaining_seconds == remaining
        clock.now += budget.rpc_timeout() - 1

    monkeypatch.setattr(rest.mcp_conversation_handlers, 'fetch_conversation_for_detail', fetch)
    monkeypatch.setattr(rest, 'populate_speaker_names', speakers)
    client = client_factory(seconds_ago=admission, executor=executor, budget_seconds=24, now=clock.monotonic)
    response = client.get('/v1/mcp/conversations/c1', params=MAX_QUERY if queued else {})

    assert clock.dispatches == [100 + admission]
    assert reads[0].route == 'mcp_conversation_detail'
    if not remaining:
        _assert_bounded_503(response)
    else:
        assert response.status_code == 200, response.text
        assert response.json()['id'] == 'c1'
        assert response.json()['truncated'] is False
        assert 'X-Omi-List-Truncated' not in response.headers
        assert clock.now == 123  # One second of read time plus the six-second response reserve.


def test_shared_detail_fetch_activates_multipart_budget(monkeypatch):
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 5)
    seen = {}
    real_document_budget = detail_handler.transcript_multipart.use_document_budget

    @contextmanager
    def _document_budget(value):
        seen['context_budget'] = value
        with real_document_budget(value):
            yield

    def _read(uid, ids, **kwargs):
        seen['read_budget'] = kwargs['budget']
        return []

    monkeypatch.setattr(detail_handler.transcript_multipart, 'use_document_budget', _document_budget)
    monkeypatch.setattr(detail_handler.conversations_db, 'get_mcp_conversations_by_id', _read)

    assert detail_handler.fetch_conversation_for_detail(UID, 'c1', budget=budget) is None
    assert seen == {'context_budget': budget, 'read_budget': budget}


class _FakeDocument:
    def __init__(self, client, path):
        self.client = client
        self.path = path
        self.id = path[-1]

    def collection(self, name):
        return _FakeCollection(self.client, (*self.path, name))

    def get(self, **kwargs):
        self.client.direct_gets.append((self.path, kwargs))
        return _FakeSnapshot(self.path, self.client.documents.get(self.path))


class _FakeCollection:
    def __init__(self, client, path):
        self.client = client
        self.path = path

    def document(self, document_id):
        return _FakeDocument(self.client, (*self.path, document_id))


class _FakeSnapshot:
    def __init__(self, path, data):
        self.path = path
        self.id = path[-1]
        self._data = deepcopy(data) if data is not None else None
        self.exists = self._data is not None
        self.update_time = None

    def to_dict(self):
        return deepcopy(self._data)


class _FakeFirestore:
    def __init__(self, documents):
        self.documents = documents
        self.direct_gets = []

    def collection(self, name):
        return _FakeCollection(self, (name,))

    def get_all(self, references, **kwargs):
        return [_FakeSnapshot(ref.path, self.documents.get(ref.path)) for ref in references]


def test_recurring_voice_hydration_uses_budgeted_reads_not_a_transaction(monkeypatch):
    raw = _conversation()
    raw['transcript_segments'] = [
        {'id': 's1', 'text': 'hello', 'start': 0.0, 'end': 1.0, 'recurring_voice_id': 'revocable'}
    ]
    client = _FakeFirestore({('users', UID, 'conversations', 'c1'): raw})
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 5, max_documents=10)

    def _no_transaction(*args, **kwargs):
        raise AssertionError('recurring-voice hydration started an unbudgeted transaction')

    monkeypatch.setattr(recurring_voices_db._client, 'run_transactional', _no_transaction)
    monkeypatch.setattr(recurring_voices_db, 'get_firestore_client', lambda: client)

    rows = conversations_db.get_mcp_conversations_by_id(
        UID,
        ['c1'],
        include_transcript=True,
        firestore_client=client,
        budget=budget,
    )

    assert len(rows) == 1
    assert 'recurring_voice_id' not in rows[0]['transcript_segments'][0]
    owner_gets = [kwargs for path, kwargs in client.direct_gets if path == ('users', UID)]
    assert len(owner_gets) == 1
    assert 0 < owner_gets[0]['timeout'] <= 5
    assert 'transaction' not in owner_gets[0]
    assert budget.docs_scanned == 2  # Card and visibility check.

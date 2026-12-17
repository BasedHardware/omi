"""MCP REST detail reads answer before the GET middleware's 30-second wall."""

import concurrent.futures
from contextlib import contextmanager
from datetime import datetime, timezone
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.mcp as rest
from utils.mcp_server.handlers import conversations as detail_handler
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
UID = 'synthetic-owner'
MAX_QUERY = {'max_segments': 500, 'max_chars': 100000}


class _StampRequestStart:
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

    def build(*, seconds_ago, executor, budget_seconds=2.0):
        monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', str(budget_seconds))
        monkeypatch.setattr(rest, 'conversation_list_executor', executor)
        app = FastAPI()
        app.add_middleware(_StampRequestStart, seconds_ago=seconds_ago)
        app.include_router(rest.router)
        app.dependency_overrides[rest.get_uid_with_mcp_conversations_read] = lambda: UID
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


def test_detail_that_cannot_finish_returns_bounded_503(client_factory):
    executor = _NeverFinishesExecutor()
    client = client_factory(seconds_ago=0.5, executor=executor)

    started = time.monotonic()
    response = client.get('/v1/mcp/conversations/c1', params=MAX_QUERY)
    elapsed = time.monotonic() - started

    _assert_bounded_503(response)
    assert executor.calls == 1
    assert elapsed < 5.0


def test_nested_read_exhaustion_returns_bounded_503(client_factory, monkeypatch):
    def _exhausted(*args, budget, **kwargs):
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(rest.mcp_conversation_handlers, 'fetch_conversation_for_detail', _exhausted)
    client = client_factory(seconds_ago=0.0, executor=_ImmediateExecutor())

    _assert_bounded_503(client.get('/v1/mcp/conversations/c1'))


@pytest.mark.parametrize('params', [{}, MAX_QUERY])
def test_normal_detail_shares_one_budget_with_fetch_and_speaker_reads(client_factory, monkeypatch, params):
    captured = {}

    def _fetch(uid, conversation_id, **kwargs):
        captured['fetch_budget'] = kwargs['budget']
        return _conversation()

    def _name_speakers(uid, conversations, *, budget=None):
        captured['speaker_budget'] = budget

    monkeypatch.setattr(rest.mcp_conversation_handlers, 'fetch_conversation_for_detail', _fetch)
    monkeypatch.setattr(rest, 'populate_speaker_names', _name_speakers)
    executor = _ImmediateExecutor()
    client = client_factory(seconds_ago=0.0, executor=executor)

    response = client.get('/v1/mcp/conversations/c1', params=params)

    assert response.status_code == 200, response.text
    assert response.json()['id'] == 'c1'
    assert response.json()['truncated'] is False
    assert 'X-Omi-List-Truncated' not in response.headers
    assert executor.calls == 1
    assert captured['fetch_budget'] is captured['speaker_budget']
    assert captured['fetch_budget'].route == 'mcp_conversation_detail'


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

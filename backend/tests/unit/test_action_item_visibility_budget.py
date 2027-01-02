"""Exercise both list routes with real marker batches and a simulated Firestore clock."""

from inspect import signature
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded

from database import _client
from dependencies import ApiKeyAuth
from routers import action_items, developer
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted


@pytest.fixture(params=['developer', 'developer-offset', 'product'])
def page(request, monkeypatch, intact_conversation_sources):
    dev = request.param != 'product'
    router = developer if dev else action_items
    app = FastAPI()
    app.include_router(router.router)
    owner = signature(router.get_action_items).parameters['uid'].default.dependency
    app.dependency_overrides[owner] = lambda: 'owner'
    app.dependency_overrides[developer.get_api_key_auth] = lambda: ApiKeyAuth('owner', ['action_items:read'])
    path = '/v1/dev/user/action-items' if dev else '/v1/action-items'
    limit, offset = (1000, 0) if request.param == 'developer' else (100, 700)
    rows = [dict(id=str(i), description='task', completed=False, conversation_id=f'c{i}') for i in range(limit)]
    rows[2]['conversation_id'] = None
    rows[3]['conversation_id'] = 'c0'  # Repeated tombstone.
    rows[33]['conversation_id'] = None  # Beyond the first unchecked source.
    rows[34]['conversation_id'] = 'c1'
    state = SimpleNamespace(now=0.0, cached=False, rows=rows, dev=dev, offset=offset)
    budget = ListReadBudget.for_request(None, route='test', seconds=24, clock=lambda: state.now)
    state.budget = budget
    monkeypatch.setattr(router, 'list_read_budget_for_request', lambda *a, **kw: budget)
    state.scan = Mock(return_value=rows)
    monkeypatch.setattr(router.action_items_db, 'get_action_items', state.scan)
    if dev:
        monkeypatch.setattr(
            developer.external_lists, 'cached_external_list', lambda *a: JSONResponse(rows) if state.cached else None
        )
    else:
        monkeypatch.setattr(action_items, 'lever_enabled', lambda *a: False)
        monkeypatch.setattr(action_items, 'list_cache_ttl_seconds', lambda: 30)
        monkeypatch.setattr(action_items, 'get_action_items_list_version', lambda uid: 'v1')
        entry = {'body': {'action_items': rows, 'has_more': False, 'truncated': False}, 'etag': '"full"'}
        monkeypatch.setattr(action_items, 'read_cached_list', lambda key: entry if state.cached else None)
        state.store = Mock()
        monkeypatch.setattr(action_items, 'write_cached_list', state.store)
    db = Mock()
    markers = db.collection.return_value.document.return_value.collection.return_value
    markers.document.side_effect = lambda key: key
    state.probe = markers.select.return_value.limit.return_value.stream
    state.probe.return_value = [SimpleNamespace(id='c0')]
    state.query = markers.where.return_value.select.return_value.stream
    monkeypatch.setattr(_client, 'db', db)
    client = TestClient(app)
    state.read = lambda: client.get(
        path, params={'limit': limit, 'offset': offset, 'completed': 'false'}, headers={'If-None-Match': '*'}
    )
    return state


def assert_prefix(page, response):
    assert response.status_code == 200
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert 'etag' not in response.headers
    body = response.json()
    if not page.dev:
        assert body['has_more'] is body['truncated'] is True
        page.store.assert_not_called()
        body = body['action_items']
    assert [item['id'] for item in body] == [str(i) for i in range(32) if i not in (0, 3)]
    assert page.scan.call_count == int(not page.cached)


@pytest.mark.parametrize('cached', [False, True])
def test_later_batch_times_out_twice(page, cached):
    page.cached = cached

    def timed_batch(*, timeout, **kwargs):
        if page.query.call_count == 1:
            return [SimpleNamespace(id='c0')]
        assert 0 < timeout <= min(2, 24 - page.now)
        page.now += timeout
        raise DeadlineExceeded('slow')

    page.now = 21.5
    page.query.side_effect = timed_batch
    assert_prefix(page, page.read())
    page.probe.assert_called_once()
    assert page.query.call_count == 3
    assert page.now < 24
    assert page.budget.docs_scanned == 91  # One probe and three charged batches.


@pytest.mark.parametrize('cached', [False, True])
def test_first_batch_times_out_twice(page, cached):
    page.cached = cached
    page.query.side_effect = DeadlineExceeded('slow')
    response = page.read()
    assert response.status_code == 503
    assert response.json() == {'detail': 'Action items temporarily unavailable'}
    assert page.query.call_count == 2


def test_retry_recovers_and_filters_deleted_sources(page):
    page.query.side_effect = [DeadlineExceeded('slow'), [SimpleNamespace(id='c0')]] + [[]] * 33
    response = page.read()
    assert response.status_code == 200
    assert 'X-Omi-List-Truncated' not in response.headers
    body = response.json()
    if not page.dev:
        assert body['has_more'] is body['truncated'] is False
        body = body['action_items']
    assert len(body) == len(page.rows) - 2
    assert all(item['conversation_id'] != 'c0' for item in body)
    page.probe.assert_called_once()


def test_scan_reserves_marker_time_and_stops_at_request_deadline(page):
    def scan(**kwargs):
        assert kwargs['offset'] == page.offset
        assert kwargs['limit'] == len(page.rows) + int(not page.dev)
        page.now += kwargs['budget'].rpc_timeout()
        assert page.now == 22
        with pytest.raises(ListReadBudgetExhausted):
            kwargs['budget'].check()
        return page.rows

    def first_batch(**kwargs):
        assert 0 < kwargs['timeout'] <= 2
        page.now = 24
        return [SimpleNamespace(id='c0')]

    page.scan.side_effect = scan
    page.query.side_effect = first_batch
    assert_prefix(page, page.read())
    page.query.assert_called_once()


@pytest.mark.parametrize('cached', [False, True])
def test_document_allowance_ends_after_one_batch(page, cached):
    page.cached = cached
    page.budget.charge(page.budget.remaining_documents - 30)
    page.query.return_value = [SimpleNamespace(id='c0')]
    assert_prefix(page, page.read())
    page.query.assert_called_once()
    # The optional absence probe is skipped when the document allowance is tight.
    page.probe.assert_not_called()


def test_empty_marker_probe_covers_the_whole_page(page):
    page.probe.return_value = []
    response = page.read()
    assert response.status_code == 200
    body = response.json()
    assert len(body if page.dev else body['action_items']) == len(page.rows)
    assert 'X-Omi-List-Truncated' not in response.headers
    page.probe.assert_called_once()
    page.query.assert_not_called()

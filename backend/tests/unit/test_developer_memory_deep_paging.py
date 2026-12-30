"""Developer memory sync through the HTTP route and budgeted Firestore readers."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.product_memory import MemoryItemStatus
from routers import developer
from tests.unit.test_dev_memory_read_windows import legacy_rows
from tests.unit.test_external_list_nested_budget import Store
from utils.memory import read_resilience
from utils.memory.memory_service import MemoryService
from utils.other.list_budget import ListReadBudget


@pytest.fixture
def sync_client(monkeypatch):
    rows = legacy_rows(3511)
    for i, row in enumerate(rows.values()):
        row.pop('invalid_at', None)
        row.pop('user_review', None)
        row.update(conversation_id=f'c-{i}', updated_at=row['created_at'])
    rows['users/owner/deleted_conversations/c-5'] = {}
    rows['users/owner/memory_historical_overrides/h-0017'] = {'suppression': 'hidden'}
    store = Store(rows)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"canonical_statuses_dedupe":100}')
    monkeypatch.setattr(developer, 'db', store)
    monkeypatch.setattr(
        developer, 'authorize_memory_external_default_memory_read', lambda *a, **kw: SimpleNamespace(allowed=True)
    )
    monkeypatch.setattr(developer.external_lists, 'cached_external_list', lambda *a, **kw: None)
    ticks = iter(range(1000))
    monkeypatch.setattr(read_resilience, '_retry_allowance', read_resilience.RetryAllowance(clock=lambda: next(ticks)))

    def request_budget(request, *, route, **kwargs):
        # Simulate 75 ms per serial Firestore RPC, including empty queries.
        start = store.streams + store.batch_gets
        return ListReadBudget(
            route=route, deadline_monotonic=24, clock=lambda: (store.streams + store.batch_gets - start) * 0.075
        )

    monkeypatch.setattr(developer, 'list_read_budget_for_request', request_budget)
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_developer_memory_default_memory_read_context] = lambda: SimpleNamespace(
        uid='owner'
    )
    with TestClient(app) as client:
        yield client, store


def test_kill_switch_reproduces_deep_offset_marker_deadline(sync_client, monkeypatch):
    client, store = sync_client
    monkeypatch.setenv('OMI_DEV_MEMORY_DEEP_PAGING_ENABLED', 'false')
    response = client.get('/v1/dev/user/memories?limit=100&offset=3400')
    assert response.status_code == 503
    assert response.json() == {'detail': 'Memories temporarily unavailable'}
    assert response.headers['Retry-After'] == '1'
    assert (store.streams + store.batch_gets) * 0.075 == pytest.approx(23.925)


def test_deep_offset_finishes_with_marker_headroom(sync_client):
    client, store = sync_client
    response = client.get('/v1/dev/user/memories?limit=100&offset=3400')
    assert response.status_code == 200
    assert [row['id'] for row in response.json()] == [f'h-{i:04}' for i in range(3402, 3502)]
    assert store.streams + store.batch_gets < 150
    assert 'X-Omi-List-Truncated' not in response.headers


def test_unfinished_deep_page_signals_truncation(sync_client, monkeypatch):
    client, store = sync_client
    budget = ListReadBudget(
        route='developer-memories', deadline_monotonic=24, clock=lambda: (store.streams + store.batch_gets) * 0.25
    )
    monkeypatch.setattr(developer, 'list_read_budget_for_request', lambda *a, **kw: budget)
    response = client.get('/v1/dev/user/memories?limit=100&offset=3400')
    assert response.status_code == 200
    assert response.json() == []
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert 'X-Omi-Next-Offset' not in response.headers


def test_full_status_probe_checks_remaining_keys_and_preserves_item_precedence(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"canonical_statuses_dedupe":100}')
    rows = {f'users/owner/memory_items/unrelated-{i}': {'status': 'hidden'} for i in range(40)}
    rows['users/owner/memory_items/998'] = {'status': 'active'}
    rows['users/owner/memory_historical_overrides/998'] = {'suppression': 'hidden'}
    rows['users/owner/memory_historical_overrides/999'] = {'suppression': 'tombstoned'}
    store = Store(rows)
    budget = ListReadBudget(route='developer-memories', deadline_monotonic=24, clock=lambda: 0)
    result = MemoryService(db_client=store).canonical_statuses('owner', [str(i) for i in range(1000)], budget=budget)
    assert result == {'998': MemoryItemStatus.active, '999': MemoryItemStatus.tombstoned}
    assert store.streams == 2 and store.batch_gets == 2
    assert budget.docs_scanned == store.physical == 35 + 1000 + 2


@pytest.mark.slow
def test_sync_to_end_under_request_budget(sync_client):
    client, _ = sync_client
    seen = []
    for offset in range(0, 3600, 100):
        response = client.get('/v1/dev/user/memories', params={'limit': 100, 'offset': offset})
        assert response.status_code == 200, offset
        assert 'X-Omi-List-Truncated' not in response.headers
        seen.extend(row['id'] for row in response.json())
        if offset < 3500:
            assert response.headers['X-Omi-Has-More'] == 'true'
            assert int(response.headers['X-Omi-Next-Offset']) == offset + 100
        else:
            assert response.headers['X-Omi-Has-More'] == 'false'
            assert 'X-Omi-Next-Offset' not in response.headers
    assert seen == [f'h-{i:04}' for i in range(3511) if i not in (5, 17)]

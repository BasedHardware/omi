"""Developer and MCP memory search under one request budget, with each source slow, then dead."""

import os
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable

from dependencies import get_developer_memory_default_memory_read_context
from models.memories import MemoryCategory
from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
from models.product_memory import MemoryItem, MemoryItemStatus, MemoryLayer, ProcessingState
from routers import developer, developer_read, mcp
from utils.mcp_server.handlers import memories as memory_handlers
from utils.memory import atom_keyword_index, canonical_memory_adapter, read_resilience, recent_word_candidates
from utils.memory.memory_service import MemorySearchMatch, MemoryService
from utils.other import timeout

# 30 and 24 seconds, scaled down.
REQUEST_CUTOFF = 1.8
READ_BUDGET = 1.3
NOW = datetime(2026, 11, 17, tzinfo=timezone.utc)
ROUTES = {
    'core': ('/v1/dev/user/memories/search', 'memories'),
    'vector': ('/v1/dev/user/memories/vector/search', 'items'),
    'mcp': ('/v1/mcp/memories/search', None),
}


def stall(timeout=None):
    """A backing store that never answers: only the caller's own deadline ends the wait."""
    time.sleep(REQUEST_CUTOFF + 0.4 if timeout is None else timeout)
    raise DeadlineExceeded('synthetic stall')


@pytest.fixture
def client(monkeypatch):
    # MemoryService.search keeps its circuit across requests; synthetic failures must not open it.
    monkeypatch.setattr(read_resilience, '_retry_allowance', read_resilience.RetryAllowance())
    monkeypatch.setattr(read_resilience, 'transient_store_error', lambda exc: False)
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', str(READ_BUDGET))
    monkeypatch.setattr(mcp, 'resolve_list_read_budget_seconds', lambda: READ_BUDGET - 1.9)
    monkeypatch.delenv('MEMORY_HISTORICAL_SEARCH_ENABLED', raising=False)
    monkeypatch.setenv('OMI_LEXICAL_RECALL_ENABLED', 'false')
    allowed = Mock(return_value=SimpleNamespace(allowed=True))
    for module in (mcp, memory_handlers, developer):
        monkeypatch.setattr(module, 'authorize_memory_external_default_memory_read', allowed)
    monkeypatch.setattr('utils.memory.product_authorization.authorize_memory_external_default_memory_read', allowed)

    def auth():
        return SimpleNamespace(uid='synthetic-owner', app_id='app', key_id='key')

    app = FastAPI()
    app.add_middleware(timeout.TimeoutMiddleware, methods_timeout={'GET': REQUEST_CUTOFF})
    for router in (developer_read.router, developer.router, mcp.router):
        app.include_router(router)
    app.dependency_overrides[get_developer_memory_default_memory_read_context] = auth
    app.dependency_overrides[mcp.get_mcp_memory_default_memory_read_context] = auth
    with TestClient(app) as test_client:
        yield test_client


def get(client, route):
    path, key = ROUTES[route]
    response = client.get(path, params={'query': 'tea'})
    if response.status_code != 200:
        return response, None
    body = response.json()
    return response, [row['id'] for row in (body if key is None else body[key])]


@pytest.fixture
def service(monkeypatch):
    """Canonical hits are ready; ``history`` is the newest-32 keyword scan."""
    db = Mock()
    history = (
        db.collection.return_value.document.return_value.collection.return_value.order_by.return_value.limit.return_value
    )
    history.stream.return_value = []
    memory = SimpleNamespace(id='canonical', content='tea', category=MemoryCategory.interesting, model_dump=dict)
    result = MemoryService(db_client=db)
    result._canonical.search = Mock(return_value=[MemorySearchMatch(memory, 0.8)])
    monkeypatch.setattr('utils.memory.memory_service.visible_records', lambda uid, rows, **k: rows)
    for module in (memory_handlers, developer):
        monkeypatch.setattr(module, 'MemoryService', Mock(return_value=result))
    return SimpleNamespace(history=history, canonical=result._canonical.search)


@pytest.mark.parametrize('route', ['core', 'vector'])
def test_healthy_search_has_no_marker(client, service, route):
    response, ids = get(client, route)
    assert response.status_code == 200, response.text
    assert ids == ['canonical']
    assert 'X-Omi-List-Truncated' not in response.headers


@pytest.mark.parametrize('route', ['core', 'vector', 'mcp'])
@pytest.mark.parametrize('fault', ['slow', 'dead'])
def test_stalled_history_scan_keeps_the_canonical_hits(client, service, route, fault):
    """The scan is given the time left in the request, not a new clock of its own."""

    def scan(*, timeout, retry):
        if fault == 'slow':
            stall(timeout)
        raise ServiceUnavailable('storage offline')

    hit = service.canonical.return_value
    service.canonical.side_effect = lambda *a, **k: time.sleep(0.6) or hit
    service.history.stream.side_effect = scan
    response, ids = get(client, route)
    assert response.status_code == 200, response.text
    assert ids == ['canonical']
    assert service.history.stream.call_args.kwargs['timeout'] < READ_BUDGET - 0.6
    assert response.headers['X-Omi-List-Truncated'] == 'true'


@pytest.mark.parametrize('route', ['core', 'vector', 'mcp'])
def test_empty_answer_after_a_failed_source_is_a_503(client, service, route):
    service.canonical.return_value = []
    service.history.stream.side_effect = ServiceUnavailable('storage offline')
    response, _ = get(client, route)
    assert response.status_code == 503
    assert response.json()['detail']
    assert response.headers['Retry-After'] == '1'


@pytest.fixture
def sources(monkeypatch):
    """The real canonical search over a keyword index, a recent scan and storage."""
    state = {'words': None, 'recent': None, 'storage': None, 'found': ['m1']}

    def fail(kind, budget):
        if kind == 'slow':
            stall(budget.rpc_timeout() if budget is not None else None)
        if kind == 'dead':
            raise ServiceUnavailable('offline')

    class Documents:
        def search(self, parameters):
            if state['words']:
                raise TimeoutError('timed out')
            return {'hits': [{'document': {'memory_id': memory_id}} for memory_id in state['found']]}

    index = SimpleNamespace(
        collections={atom_keyword_index.memories_collection_name(): SimpleNamespace(documents=Documents())}
    )
    monkeypatch.setattr(atom_keyword_index, '_typesense_client', lambda: index)
    monkeypatch.setattr(atom_keyword_index, 'user_allows_atom_keyword_index', lambda *a, **k: True)

    def recent(uid, query, limit, client, scope, budget, as_of):
        fail(state['recent'], budget)
        return ['m2']

    monkeypatch.setattr(recent_word_candidates, 'recent_exact_word_memory_ids', recent)

    def hydrate(uid, ids, *, budget=None, **kwargs):
        fail(state['storage'], budget)
        state['read'] = list(ids)
        return canonical_memory_adapter.BoundedLedgerSearchHydration(
            candidate_items=(), lineage_items_by_id={}, survivor_items_by_id={}
        )

    monkeypatch.setattr(canonical_memory_adapter, '_hydrate_bounded_ledger_search_items', hydrate)
    monkeypatch.setattr(
        canonical_memory_adapter,
        '_deduplicate_canonical_search_candidates',
        lambda *a, **k: [{'id': i, 'content': 'tea', 'item': item(i)} for i in state['read']],
    )
    monkeypatch.setattr('utils.memory.memory_service.visible_records', lambda uid, rows, **k: rows)
    monkeypatch.setattr('utils.memory.memory_service.memories_db.recent_search_memories', lambda *a, **k: [])
    return state


def item(memory_id):
    return MemoryItem(
        memory_id=memory_id,
        uid='synthetic-owner',
        version=1,
        tier=MemoryLayer.short_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content='tea',
        evidence=[
            MemoryEvidence(
                evidence_id='evidence',
                source_id='c1',
                source_type='conversation',
                source_version='v1',
                conversation_id='c1',
                artifact_preservation=ArtifactPreservationState.preserved,
            )
        ],
        source_state=SourceState.active,
        sensitivity_labels=[],
        visibility='private',
        user_asserted=False,
        captured_at=NOW,
        updated_at=NOW,
        expires_at=NOW + timedelta(days=30),
    )


@pytest.mark.parametrize('fault', ['slow', 'dead'])
@pytest.mark.parametrize('source, found', [('words', {'m2'}), ('recent', {'m1'})])
def test_canonical_search_leaves_out_the_source_that_failed(client, sources, source, found, fault):
    sources[source] = fault
    response, ids = get(client, 'core')
    assert response.status_code == 200, response.text
    assert set(ids) == found
    assert response.headers['X-Omi-List-Truncated'] == 'true'


@pytest.mark.parametrize('fault', ['slow', 'dead'])
@pytest.mark.parametrize('route', ['core', 'vector'])
def test_storage_that_cannot_verify_a_match_is_a_503(client, sources, route, fault):
    sources['storage'] = fault
    response, _ = get(client, route)
    assert response.status_code == 503
    assert response.json()['detail']

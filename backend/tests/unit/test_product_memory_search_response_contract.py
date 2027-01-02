"""Response-contract tests for the product memory search routes.

The routers declare ``response_model=ProductMemorySearchResponse`` /
``ArchiveProductMemorySearchResponse``, so FastAPI validates every response
body against those models. The rest of the product-memory router suite stubs
``fastapi`` out entirely and calls the endpoint functions directly, which never
exercises that validation — the shipped default page 500'd on any non-empty
result while the suite stayed green (issue #11438). These tests run the real
projection through the real response model behind a real FastAPI route.
"""

import logging
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.api_core.exceptions import DeadlineExceeded, PermissionDenied  # noqa: E402

from config.memory_rollout import universal_memory_capabilities  # noqa: E402
from models.memory_evidence import (  # noqa: E402
    ArtifactPreservationState,
    MemoryEvidence,
    SourceState,
)
from models.memory_product import (  # noqa: E402
    ArchiveProductMemorySearchResponse,
    ProductMemorySearchResponse,
)
from models.product_memory import (  # noqa: E402
    MemoryAccessPolicy,
    MemoryItem,
    MemoryItemStatus,
    MemoryLayer,
    ProcessingState,
)
from omi_logging import InfoBurstFilter  # noqa: E402
from routers import memory_product  # noqa: E402
from utils.memory.default_read_rollout import (  # noqa: E402
    DefaultReadRolloutDecision,
    build_default_read_rollout_observability,
)
from utils.memory.memory_read_api import (  # noqa: E402
    query_archive_product_memory_items,
    query_default_product_memory_items,
)

NOW = datetime(2026, 6, 19, 12, 0, tzinfo=timezone.utc)
CAPTURED_AT = NOW - timedelta(days=1)


def _memory_item(memory_id: str, *, tier: MemoryLayer) -> MemoryItem:
    return MemoryItem(
        memory_id=memory_id,
        uid='u1',
        version=1,
        tier=tier,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content='prefers strong coffee before software review',
        evidence=[
            MemoryEvidence(
                evidence_id=f'ev-{memory_id}',
                source_id='conv1',
                source_type='conversation',
                source_version='v1',
                artifact_preservation=ArtifactPreservationState.preserved,
                source_state=SourceState.active,
            )
        ],
        source_state=SourceState.active,
        sensitivity_labels=[],
        visibility='private',
        user_asserted=False,
        captured_at=CAPTURED_AT,
        updated_at=CAPTURED_AT,
        ledger_commit_id='commit-1',
        ledger_sequence=1,
    )


def _policy_payload(policy: MemoryAccessPolicy) -> dict:
    return {
        'consumer': policy.consumer.value,
        'app_has_default_memory_grant': policy.app_has_default_memory_grant,
        'archive_capability': policy.archive_capability,
        'raw_provenance_capability': policy.raw_provenance_capability,
    }


def _rollout_payload(policy: MemoryAccessPolicy, *, archive: bool) -> dict:
    decision = DefaultReadRolloutDecision(
        uid='u1',
        source_path='users/u1/memory_control/default_read_rollout',
        consumer=policy.consumer.value,
        rollout_capabilities=universal_memory_capabilities('u1'),
        app_has_default_memory_grant=policy.app_has_default_memory_grant,
        archive_capability=policy.archive_capability,
    )
    observability = build_default_read_rollout_observability(decision)
    observability.update(
        {
            'surface': 'product_archive_search' if archive else 'product_default_search',
            'archive_capability_required': archive,
            'archive_capability_granted': policy.archive_capability,
            'explicit_archive_request': archive,
            'app_context': {},
        }
    )
    return observability


def _envelope(policy: MemoryAccessPolicy, items: list, *, archive: bool) -> dict:
    payload = {
        'uid': 'u1',
        'query': 'coffee',
        'items': items,
        'total_count': len(items),
        'returned_count': len(items),
        'limit': 100,
        'offset': 0,
        'archive_default_visible': False,
        'policy': _policy_payload(policy),
        'global_read_gate': {
            'source_path': 'memory_control/global_read_gate',
            'read_decision': 'USE_MEMORY',
            'fallback_reason': None,
            'reason': 'ok',
        },
        'rollout': _rollout_payload(policy, archive=archive),
    }
    if archive:
        payload['archive_capability_required'] = True
        payload['archive_capability_granted'] = policy.archive_capability
    return payload


def _client(response_model, payload: dict) -> TestClient:
    app = FastAPI()

    @app.get('/memory/search', response_model=response_model)
    def _search():
        return payload

    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize('query', ['coffee', 'zzzznomatch'])
def test_default_product_search_response_serializes_matching_and_empty_pages(query: str):
    policy = MemoryAccessPolicy.for_omi_chat(archive_capability=False)
    items = query_default_product_memory_items(
        query,
        [_memory_item('mem-long-term', tier=MemoryLayer.long_term)],
        policy=policy,
        now=NOW,
    )
    assert len(items) == (1 if query == 'coffee' else 0)

    response = _client(ProductMemorySearchResponse, _envelope(policy, items, archive=False)).get('/memory/search')

    assert response.status_code == 200
    body = response.json()
    assert [item['memory_id'] for item in body['items']] == [item['memory_id'] for item in items]
    if items:
        assert body['items'][0]['memory_layer'] == 'product_memory'
        assert body['items'][0]['content'] == items[0]['content']
        assert body['items'][0]['date'] == items[0]['date']
        assert body['items'][0]['access_reason'] == items[0]['access_reason']
        assert body['items'][0]['evidence'] == items[0]['evidence']


def test_archive_product_search_response_serializes_matching_page():
    policy = MemoryAccessPolicy.for_omi_chat(archive_capability=True)
    items = query_archive_product_memory_items(
        'coffee',
        [_memory_item('mem-archive', tier=MemoryLayer.archive)],
        policy=policy,
        now=NOW,
    )
    assert len(items) == 1

    response = _client(ArchiveProductMemorySearchResponse, _envelope(policy, items, archive=True)).get('/memory/search')

    assert response.status_code == 200
    body = response.json()
    assert [item['memory_id'] for item in body['items']] == ['mem-archive']
    assert body['items'][0]['agent_use'] == 'explicit_archive_memory'
    assert body['archive_capability_granted'] is True


@pytest.fixture
def budgeted_product_search(monkeypatch):
    from database.firestore_retry import FIRESTORE_NO_RETRY
    from routers import memory_product
    from utils.other.list_budget import list_read_budget_for_request
    from utils.other.timeout import TimeoutMiddleware
    from utils.memory import read_resilience
    from utils.memory.read_resilience import RetryAllowance

    monkeypatch.setenv('HTTP_GET_TIMEOUT', '30')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '20')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"canonical_statuses_dedupe": 0}')
    monkeypatch.setattr(read_resilience, '_retry_allowance', RetryAllowance())
    elapsed = 3.0
    budget = None
    calls = []

    def make_budget(request, **kwargs):
        nonlocal budget
        assert budget is None
        started = request.state.omi_request_started_monotonic
        budget = list_read_budget_for_request(request, clock=lambda: started + elapsed, **kwargs)
        return budget

    def rpc(name, result, *, control=False):
        def read(*args, timeout, retry):
            nonlocal elapsed
            expected_timeout = min(2.0, 20.0 - elapsed) if control else 20.0 - elapsed
            assert retry is FIRESTORE_NO_RETRY
            assert timeout == pytest.approx(expected_timeout)
            calls.append(name)
            elapsed += 0.5
            return result

        return read

    def snapshot(path, data=None):
        return SimpleNamespace(
            id=path.rsplit('/', 1)[-1],
            exists=data is not None,
            reference=SimpleNamespace(path=path),
            to_dict=lambda: data,
        )

    gate_path = 'memory_control/global_read_gate'
    rollout_path = 'users/u1/memory_control/state'
    canonical_path = 'users/u1/memory_items'
    legacy_path = 'users/u1/memories/legacy'
    gate = snapshot(gate_path, {'memory_reads_enabled': True, 'kill_switch_active': False})
    control_docs = {gate_path: gate, rollout_path: snapshot(rollout_path)}
    legacy = snapshot(
        legacy_path,
        {
            'id': 'legacy',
            'content': 'coffee',
            'category': 'interesting',
            'created_at': NOW,
            'updated_at': NOW,
            'visibility': 'private',
        },
    )
    legacy_documents = {legacy_path: legacy}
    # A one-row cap can verify an unlinked memory. The next record also
    # exercises source checks when the full budget is available.
    first = _memory_item('canonical-b', tier=MemoryLayer.long_term).model_dump()
    canonical = [
        snapshot(f'{canonical_path}/canonical-b', {**first, 'evidence': [], 'user_asserted': True}),
        snapshot(f'{canonical_path}/canonical-a', _memory_item('canonical-a', tier=MemoryLayer.long_term).model_dump()),
    ]
    query = Mock()
    query.select.return_value = query
    query.order_by.return_value = query
    query.limit.return_value = query
    query.stream.side_effect = rpc('legacy index', [legacy])
    scan = Mock(side_effect=rpc('canonical scan', canonical))

    def document(path):
        if path in control_docs:
            getter = rpc('authorization', control_docs[path], control=True)
        else:
            getter = rpc('suppression point read', snapshot(path))
        return SimpleNamespace(path=path, get=getter)

    def get_all(refs, **kwargs):
        paths = [reference.path for reference in refs]
        if not paths:
            return []
        if paths == ['users/u1/conversations/conv1']:
            return rpc('source snapshot', [snapshot(paths[0])])(**kwargs)
        if paths == ['users/u1/deleted_conversations/conv1']:
            assert kwargs.pop('field_paths') == ['id']
            return rpc('source check', [snapshot(paths[0])], control=True)(**kwargs)
        if paths and all(path in legacy_documents for path in paths):
            return rpc('hydrate', [legacy_documents[path] for path in paths])(**kwargs)
        if paths and all(
            path.startswith(('users/u1/memory_items/', 'users/u1/memory_historical_overrides/')) for path in paths
        ):
            return rpc('suppression batch', [snapshot(path) for path in paths])(**kwargs)
        # Preserve the malformed-reference fallback for unrelated fake reads.
        return rpc('suppression batch', [SimpleNamespace(exists=False)])(**kwargs)

    query.document.side_effect = lambda name: document(f'users/u1/memories/{name}')
    markers = SimpleNamespace(document=lambda name: document(f'users/u1/deleted_conversations/{name}'))
    sources = SimpleNamespace(document=lambda name: document(f'users/u1/conversations/{name}'))
    db = SimpleNamespace(
        document=document,
        collection=lambda path: (
            SimpleNamespace(stream=scan)
            if path == canonical_path
            else SimpleNamespace(
                document=lambda uid: SimpleNamespace(
                    collection=lambda name: (
                        markers if name == 'deleted_conversations' else sources if name == 'conversations' else query
                    )
                )
            )
        ),
        get_all=get_all,
    )
    monkeypatch.setattr(memory_product, 'db', db)
    monkeypatch.setattr(memory_product, '_current_time', lambda: NOW)
    monkeypatch.setattr(memory_product, 'list_read_budget_for_request', make_budget)
    app = FastAPI()
    app.add_middleware(TimeoutMiddleware, methods_timeout={'GET': 30})
    app.include_router(memory_product.router)
    app.dependency_overrides[memory_product.auth.get_current_user_uid] = lambda: 'u1'

    def failing_scan(error):
        def snapshots():
            nonlocal elapsed
            yield canonical[0]
            if isinstance(error, DeadlineExceeded):
                elapsed = 20.0
            raise error

        scan.side_effect = rpc('canonical scan', snapshots())

    def set_scan_results(rows=None, *, deadline_mode=None):
        source_rows = canonical if rows is None else rows
        if deadline_mode == 'on_last_row':

            def rows_at_deadline():
                nonlocal elapsed
                for row in source_rows:
                    elapsed = 20.0
                    yield row

            rows = rows_at_deadline()
        elif deadline_mode == 'after_cap':

            def rows_then_deadline():
                nonlocal elapsed
                try:
                    yield from source_rows
                finally:
                    elapsed = 20.0

            rows = rows_then_deadline()
        scan.side_effect = rpc('canonical scan', rows)

    def set_legacy_results(count):
        legacy_documents.clear()
        rows = []
        expected_ids = []
        for index in range(count):
            memory_id = f'legacy-{index:03d}'
            timestamp = NOW - timedelta(seconds=index)
            data = {
                'id': memory_id,
                'content': f'coffee memory {index:03d}',
                'category': 'interesting',
                'created_at': timestamp,
                'updated_at': timestamp,
                'visibility': 'private',
            }
            row = snapshot(f'users/u1/memories/{memory_id}', data)
            rows.append(row)
            expected_ids.append(memory_id)
            legacy_documents[row.reference.path] = row
        query.stream.side_effect = rpc('legacy index', rows)
        return expected_ids

    # Surface failed RPC budget assertions instead of masking them as HTTP 500s.
    with TestClient(app) as client:
        yield client, calls, failing_scan, lambda: elapsed, set_scan_results, set_legacy_results


def test_product_search_budget_reaches_all_reads_and_preserves_released_page(budgeted_product_search, monkeypatch):
    monkeypatch.delenv('OMI_MEMORY_SEARCH_MAX_SCAN_ROWS', raising=False)
    client, calls, _, _, _, _ = budgeted_product_search
    response = client.get('/memory/search', params={'query': 'coffee', 'limit': 2, 'offset': 1, 'view': 'archive'})

    assert response.status_code == 200
    assert calls == [
        'authorization',
        'authorization',
        'canonical scan',
        'legacy index',
        'legacy index',
        'suppression batch',
        'suppression batch',
        'hydrate',
        'source check',
        'source snapshot',
    ]
    body = response.json()
    assert [item['memory_id'] for item in body['items']] == ['canonical-a', 'canonical-b']
    assert (body['total_count'], body['returned_count'], body['offset']) == (3, 2, 1)


@pytest.mark.parametrize('exhaustion', ['deadline', 'documents'])
def test_product_search_scan_exhaustion_returns_retry_before_get_deadline(
    budgeted_product_search, monkeypatch, exhaustion
):
    client, calls, failing_scan, elapsed, _, _ = budgeted_product_search
    if exhaustion == 'deadline':
        failing_scan(DeadlineExceeded('synthetic deadline'))
    else:
        monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '2')

    response = client.get('/memory/search', params={'query': 'coffee'})

    assert response.status_code == 503
    assert response.json() == {'detail': 'memory_search_busy'}
    assert response.headers['Retry-After'] == '1'
    assert elapsed() <= 20.0
    assert calls == ['authorization', 'authorization', 'canonical scan']


def test_product_search_backing_store_error_does_not_return_empty_page(budgeted_product_search, caplog):
    client, calls, failing_scan, _, _, _ = budgeted_product_search
    failing_scan(PermissionDenied('synthetic permission failure'))

    caplog.set_level(logging.INFO, logger=memory_product.logger.name)
    info_cap = _exhaust_info_cap()
    with caplog.filtering(info_cap):
        memory_product.logger.info('ordinary info should stay capped')
        response = client.get('/memory/search', params={'query': 'coffee'})

        assert response.status_code == 503
        assert response.json() == {'detail': 'Canonical memory unavailable'}
        assert calls == ['authorization', 'authorization', 'canonical scan']
        assert not [record for record in caplog.records if record.name == memory_product.logger.name]
        assert not any(record.getMessage() == 'ordinary info should stay capped' for record in caplog.records)
    assert info_cap.tokens == 0
    _assert_ordinary_info_capture_resumes(caplog)


def _exhaust_info_cap():
    info_cap = InfoBurstFilter(rate=0, burst=1)
    info_cap.tokens = 0
    return info_cap


def _assert_ordinary_info_capture_resumes(caplog):
    message = 'ordinary info capture resumed after filter cleanup'
    memory_product.logger.info(message)
    assert any(record.getMessage() == message for record in caplog.records)


@pytest.mark.parametrize(
    ('max_scan_rows', 'expected_outcome'),
    [(None, 'complete'), (1, 'truncated')],
)
def test_product_search_logs_one_privacy_safe_outcome_matching_response_header(
    budgeted_product_search, monkeypatch, caplog, max_scan_rows, expected_outcome
):
    if max_scan_rows is None:
        monkeypatch.delenv('OMI_MEMORY_SEARCH_MAX_SCAN_ROWS', raising=False)
    else:
        monkeypatch.setenv('OMI_MEMORY_SEARCH_MAX_SCAN_ROWS', str(max_scan_rows))
    caplog.set_level(logging.INFO, logger=memory_product.logger.name)
    info_cap = _exhaust_info_cap()
    with caplog.filtering(info_cap):
        memory_product.logger.info('ordinary info should stay capped')

        client, *_ = budgeted_product_search
        response = client.get('/memory/search', params={'query': 'synthetic query must not be logged'})

        assert response.status_code == 200
        expected_header = 'true' if expected_outcome == 'truncated' else None
        assert response.headers.get('X-Omi-List-Truncated') == expected_header
        records = [record for record in caplog.records if record.name == memory_product.logger.name]
        assert len(records) == 1
        assert records[0].msg == 'memory search outcome route=/memory/search outcome=%s'
        assert records[0].args == (expected_outcome,)
        assert records[0].getMessage() == f'memory search outcome route=/memory/search outcome={expected_outcome}'
        assert not any(record.getMessage() == 'ordinary info should stay capped' for record in caplog.records)
    assert info_cap.tokens == 0
    _assert_ordinary_info_capture_resumes(caplog)


def test_product_search_scan_cap_returns_truncated_canonical_prefix(budgeted_product_search, monkeypatch):
    monkeypatch.setenv('OMI_MEMORY_SEARCH_MAX_SCAN_ROWS', '1')
    client, calls, _, elapsed, _, _ = budgeted_product_search

    response = client.get('/memory/search', params={'query': 'coffee'})

    assert response.status_code == 200
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert [item['memory_id'] for item in response.json()['items']] == ['canonical-b']
    assert calls == ['authorization', 'authorization', 'canonical scan']
    assert elapsed() < 20.0


@pytest.mark.parametrize('deadline_mode', ['on_last_row', 'after_cap'])
def test_product_search_scan_cap_preserves_prefix_when_deadline_hits_at_cap(
    budgeted_product_search, monkeypatch, deadline_mode
):
    monkeypatch.setenv('OMI_MEMORY_SEARCH_MAX_SCAN_ROWS', '1')
    client, calls, _, _, set_scan_results, _ = budgeted_product_search
    set_scan_results(deadline_mode=deadline_mode)

    response = client.get('/memory/search', params={'query': 'coffee'})

    assert response.status_code == 200
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert [item['memory_id'] for item in response.json()['items']] == ['canonical-b']
    assert calls == ['authorization', 'authorization', 'canonical scan']


def _assert_search_failure(caplog, expected):
    records = [record for record in caplog.records if record.name == memory_product.logger.name]
    assert [record.getMessage() for record in records] == ['memory search failure route=/memory/search ' + expected]
    assert records[0].levelno == logging.WARNING
    assert records[0].exc_info is None
    assert records[0].stack_info is None
    assert records[0].omit_trace is True


@pytest.mark.parametrize('reason, logged', [('deadline', 'deadline'), ('documents', 'documents'), ('private', 'other')])
def test_product_search_failure_before_scan(budgeted_product_search, monkeypatch, caplog, reason, logged):
    from utils.other.list_budget import ListReadBudgetExhausted

    client, calls, *_ = budgeted_product_search
    caplog.set_level(logging.INFO, logger=memory_product.logger.name)
    monkeypatch.setattr(
        memory_product, '_require_product_authorization', Mock(side_effect=ListReadBudgetExhausted(reason))
    )

    response = client.get('/memory/search', params={'query': 'synthetic query'})

    assert response.status_code == 503
    assert response.json() == {'detail': 'memory_search_busy'}
    assert response.headers['Retry-After'] == '1'
    assert calls == []
    _assert_search_failure(
        caplog,
        f'reason={logged} phase=authorization cap_enabled=False cap_reached=False '
        'remaining_scan_rows=unset docs_scanned=0 elapsed_seconds=3.000 firestore_deadline=False',
    )


def test_product_search_deadline_before_scan_cap_still_returns_retry(budgeted_product_search, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=memory_product.logger.name)
    # Allow two canonical candidates even with room for their source checks.
    monkeypatch.setenv('OMI_MEMORY_SEARCH_MAX_SCAN_ROWS', '5')
    client, calls, failing_scan, _, _, _ = budgeted_product_search
    failing_scan(DeadlineExceeded('synthetic deadline'))

    response = client.get('/memory/search', params={'query': 'coffee'})

    assert response.status_code == 503
    assert response.json() == {'detail': 'memory_search_busy'}
    assert response.headers['Retry-After'] == '1'
    assert calls == ['authorization', 'authorization', 'canonical scan']
    _assert_search_failure(
        caplog,
        'reason=deadline phase=search cap_enabled=True cap_reached=False '
        'remaining_scan_rows=4 docs_scanned=2 elapsed_seconds=20.000 firestore_deadline=True',
    )


def test_product_search_scan_cap_bounds_legacy_index_status_and_hydration(budgeted_product_search, monkeypatch):
    monkeypatch.setenv('OMI_MEMORY_SEARCH_MAX_SCAN_ROWS', '6')
    client, calls, _, elapsed, set_scan_results, _ = budgeted_product_search
    set_scan_results([])

    response = client.get('/memory/search', params={'query': 'coffee'})

    assert response.status_code == 200
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert [item['memory_id'] for item in response.json()['items']] == ['legacy']
    assert calls == [
        'authorization',
        'authorization',
        'canonical scan',
        'legacy index',
        'legacy index',
        'suppression batch',
        'suppression batch',
        'hydrate',
    ]
    assert elapsed() < 20.0


@pytest.mark.parametrize(('offset', 'limit', 'expected_start', 'expected_end'), [(0, 200, 0, 150), (125, 25, 125, 150)])
def test_product_search_legacy_rows_use_remaining_scan_budget_without_truncation(
    budgeted_product_search, monkeypatch, offset, limit, expected_start, expected_end
):
    monkeypatch.setenv('OMI_MEMORY_SEARCH_MAX_SCAN_ROWS', '1000')
    client, calls, _, elapsed, set_scan_results, set_legacy_results = budgeted_product_search
    expected_ids = set_legacy_results(150)
    set_scan_results([])

    response = client.get('/memory/search', params={'query': 'coffee', 'limit': limit, 'offset': offset})

    assert response.status_code == 200
    assert response.headers.get('X-Omi-List-Truncated') is None
    body = response.json()
    assert [item['memory_id'] for item in body['items']] == expected_ids[expected_start:expected_end]
    assert body['total_count'] == 150
    assert body['returned_count'] == expected_end - expected_start
    assert calls.count('legacy index') == 2
    assert calls.count('suppression batch') == 4
    assert calls.count('hydrate') == 1
    assert elapsed() < 20.0

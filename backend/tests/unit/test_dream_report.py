"""Owner-only API and independent transactional manual allowances."""

import time
from collections import Counter
from datetime import timedelta

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis.aioredis
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded

from config.vertex_reservations import State
from database import dream_store, review_store
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import dream_report as routes
from utils import dream_agent, dream_capacity, dream_report
from scripts.export_openapi import build_openapi
from scripts.generate_dart_models import build_output
from tests.support import dream_firestore

from tests.unit.test_dream_harness_runtime import runtime, scripted, store, UID

REAL_CAPACITY_CLAIM = dream_capacity.claim

pytestmark = pytest.mark.usefixtures('no_deletion_markers')


def test_checked_in_dream_schema_and_mobile_dtos_match_real_routes():
    root = Path(__file__).resolve().parents[3]
    app = FastAPI()
    app.include_router(routes.router)
    spec = json.loads((root / 'backend/docs/api/dream-openapi.json').read_text())
    assert spec == build_openapi(app, 'dream')
    assert (root / 'app/lib/backend/schema/gen/dream_wire.g.dart').read_text() == build_output(spec, 'dream')
    assert 'GeneratedDreamRunRequest({' not in build_output(spec, 'dream')


@pytest.fixture
def app(runtime, monkeypatch):
    monkeypatch.setattr(dream_report, 'get_firestore_client', dream_store.get_firestore_client)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: UID
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


def test_manual_run_requires_json_content_type(client, monkeypatch):
    run_pass = AsyncMock(return_value={'status': 'idle'})
    monkeypatch.setattr(dream_agent, 'run_pass', run_pass)

    assert client.post('/v1/dream/runs', content=b'{}').status_code == 422
    run_pass.assert_not_awaited()
    assert client.post('/v1/dream/runs', json={}).status_code == 200
    run_pass.assert_awaited_once()


def test_manual_capacity_wait_is_retryable(client, monkeypatch):
    monkeypatch.setattr(
        dream_agent, 'run_pass', AsyncMock(return_value={'status': 'waiting', 'reason': 'reserved_capacity'})
    )
    response = client.post('/v1/dream/runs', json={})
    assert response.status_code == 503 and response.headers['retry-after'] == '120'


@pytest.mark.asyncio
@pytest.mark.parametrize('saturation', ['evidence', 'shared_slots'])
async def test_manual_wait_claims_capacity_after_release(app, runtime, monkeypatch, saturation):
    started_wait = asyncio.Event()
    headroom = AsyncMock(return_value='saturated' if saturation == 'evidence' else None)
    capacity = dream_capacity.LocalCapacity()
    run_session = dream_agent.run_session
    turn = scripted([True, True])

    async def run_scripted_session(*args, **kwargs):
        return await run_session(*args, **(kwargs | {'turn': turn}))

    session = AsyncMock(side_effect=run_scripted_session)

    def retry_delay(attempt):
        started_wait.set()
        return 0.01

    monkeypatch.setattr(dream_capacity, 'claim', REAL_CAPACITY_CLAIM)
    monkeypatch.setattr(dream_agent, 'concurrency', lambda: 1)
    monkeypatch.setattr(dream_agent, 'admission_for', lambda uid: ('reserved', False))
    monkeypatch.setattr(dream_agent, 'run_session', session)
    monkeypatch.setattr(dream_report.dream_reads, 'read_record', lambda uid, ref: {})
    monkeypatch.setattr(routes, 'DRAIN_TIMEOUT_SECONDS', 1200)
    monkeypatch.setattr(dream_capacity, '_local', lambda: capacity)
    monkeypatch.setattr(dream_capacity, 'retry_delay', retry_delay)
    async with fakeredis.aioredis.FakeRedis(decode_responses=True) as redis:
        key = 'synthetic-dream:dream-slot:0'
        state = SimpleNamespace(
            client=lambda: redis,
            key=lambda: 'synthetic-dream',
            refresh=AsyncMock(return_value={dream_capacity.DREAM_MODEL: State.ACTIVE}),
            dream_headroom=headroom,
        )
        monkeypatch.setattr(dream_capacity, 'reservation_state', state)
        if saturation == 'shared_slots':
            await redis.set(key, 'held-by-another-worker')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as http:
            async with asyncio.timeout(5):
                request = asyncio.create_task(http.post('/v1/dream/runs', json={}))
                try:
                    await started_wait.wait()
                    assert not request.done()
                    assert ('dream_users', UID) not in runtime.rows
                    session.assert_not_awaited()
                    headroom.return_value = None
                    if saturation == 'shared_slots':
                        await redis.delete(key)
                    response = await request
                finally:
                    if not request.done():
                        request.cancel()
                        await asyncio.gather(request, return_exceptions=True)
        assert response.status_code == 200
        assert response.json()['status'] == 'complete'
        assert response.json()['run_id']
        session.assert_awaited_once()
        assert dream_agent.MIN_PASS_SECONDS <= session.call_args.kwargs['timeout_seconds'] < 1170
        dream_capacity.release.assert_awaited_once_with((key, await redis.get(key)))


def test_manual_saturation_stops_at_admission_deadline(client, monkeypatch):
    claim = AsyncMock(return_value=None)
    monkeypatch.setattr(dream_capacity, 'claim', claim)
    monkeypatch.setattr(dream_capacity, 'retry_delay', lambda attempt: 10)
    monkeypatch.setattr(routes, 'DRAIN_TIMEOUT_SECONDS', 1.4)
    monkeypatch.setattr(dream_agent, 'MIN_PASS_SECONDS', 1)
    monkeypatch.setattr(dream_agent, 'FINISH_MARGIN_SECONDS', 0.05)
    response = client.post('/v1/dream/runs', json={})
    assert response.status_code == 503
    assert response.headers['retry-after'] == '120'
    assert response.json() == {'detail': 'reserved_capacity'}
    claim.assert_awaited_once()


def test_manual_active_owner_gets_conflict_while_slots_are_full(client, runtime, monkeypatch):
    runtime.rows[('dream_users', UID)] = {'lease': {'started_at': datetime.now(timezone.utc)}}
    claim = AsyncMock(return_value=None)
    monkeypatch.setattr(dream_capacity, 'claim', claim)
    response = client.post('/v1/dream/runs', json={})
    assert response.status_code == 409
    assert response.json() == {'detail': 'dream_run_in_progress'}
    claim.assert_awaited_once()


def test_global_kill_closes_owner_reports_before_model_dispatch(client, monkeypatch):
    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'false')
    model = AsyncMock()
    monkeypatch.setattr(dream_agent, 'run_pass', model)
    assert client.get('/v1/dream/runs').status_code == 404
    assert client.post('/v1/dream/runs', json={}).status_code == 404
    model.assert_not_called()


@pytest.mark.parametrize(
    'reason,code', [('dream_run_in_progress', 409), ('dream_manual_limit', 429), ('dream_budget_unavailable', 503)]
)
def test_manual_decline_is_not_mistaken_for_idle(client, monkeypatch, reason, code):
    monkeypatch.setattr(dream_agent, 'run_pass', AsyncMock(side_effect=dream_store.AdmissionDenied(reason)))
    assert client.post('/v1/dream/runs', json={}).status_code == code


def test_projection_only_exposes_owner_labels_and_no_seed_refs(runtime, monkeypatch):
    monkeypatch.setattr(
        dream_report.dream_reads, 'read_record', lambda *args, **kwargs: {'structured': {'title': 'Synthetic report'}}
    )
    source = {
        'status': 'complete',
        'tokens': 50,
        'proposed': {
            'edits': [
                {
                    'key': 'synthetic-key',
                    'kind': 'dismiss_person',
                    'target': 'people/junk',
                    'reason': 'Synthetic correction',
                    'evidence': ['conversations/one'],
                    'policy': 'auto',
                }
            ]
        },
        'notes': 'Private synthetic future digest',
        'outcomes': [{'key': 'synthetic-key', 'status': 'applied'}],
    }
    raw = review_store.encode_doc(UID, {'source': source}) | {'created_at': datetime.now(timezone.utc), 'mode': 'on'}
    report = dream_report.project_run(UID, 'synthetic-run', raw)
    text = report.model_dump_json()
    assert 'Private synthetic' not in text and 'people/junk' not in text and 'conversations/one' not in text
    assert report.edits[0].outcome == 'applied'


def seed_owner(runtime, *, passes=1, dirty=0, runs=()):
    """One eligible owner with bounded state, dirty rows, and projected run rows."""
    runtime.rows[('users', UID)] = {}
    runtime.rows[('dream_users', UID)] = {
        'day': datetime.now(timezone.utc).date().isoformat(),
        'passes': passes,
        'manual_runs': 0,
        'score': 0,
    }
    for index in range(dirty):
        runtime.rows[('dream_users', UID, 'dirty', f'dirty-{index}')] = {
            'id': f'dirty-{index}',
            'collection': 'conversations',
            'last_changed_at': datetime.now(timezone.utc),
        }
    for run_id, created_at, targets in runs:
        source = {
            'status': 'complete',
            'proposed': {
                'edits': [
                    {'key': f'{run_id}-{index}', 'kind': 'title', 'target': target, 'reason': 'Synthetic correction'}
                    for index, target in enumerate(targets)
                ]
            },
            'outcomes': [],
        }
        runtime.rows[('users', UID, 'dream_runs', run_id)] = review_store.encode_doc(UID, {'source': source}) | {
            'created_at': created_at,
            'mode': 'on',
        }


def test_get_runs_reports_the_owner_history_without_a_truncation_header(client, runtime, monkeypatch):
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '2')
    now = datetime.now(timezone.utc)
    seed_owner(
        runtime,
        passes=2,
        dirty=2,
        runs=[
            ('newer-run', now, ['conversations/one']),
            ('older-run', now - timedelta(minutes=3), []),
        ],
    )
    monkeypatch.setattr(dream_report.dream_reads, 'read_record', lambda *args, **kwargs: {'structured': {'title': 'T'}})
    response = client.get('/v1/dream/runs')

    assert response.status_code == 200
    assert 'x-omi-list-truncated' not in {key.lower() for key in response.headers}
    body = response.json()
    assert [run['run_id'] for run in body['runs']] == ['newer-run', 'older-run']
    assert body['passes_today'] == 2 and body['queued_changes'] == 2 and body['mode'] == 'on'


def test_stalled_run_stream_returns_the_runs_it_has_with_the_truncation_header(client, runtime, monkeypatch):
    """One slow Firestore op ends the list at the budget, not at the 90 s cutoff."""
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0.5')
    now = datetime.now(timezone.utc)
    seed_owner(
        runtime,
        runs=[
            ('first-run', now, []),
            ('second-run', now - timedelta(minutes=1), []),
        ],
    )
    monkeypatch.setattr(
        dream_report.dream_reads,
        'read_record',
        lambda *args, **kwargs: pytest.fail('no target read should start after the budget is spent'),
    )
    original_stream = dream_firestore.Query.stream

    def stalled(query, transaction=None, timeout=None, retry=None):
        if query.path[-1] != 'dream_runs':
            return original_stream(query, transaction=transaction, timeout=timeout, retry=retry)
        # Every Firestore call on this path must carry the budget's deadline
        # with retries disabled.
        assert retry is FIRESTORE_NO_RETRY
        assert timeout is not None and 0 < timeout <= 0.5
        rows = list(original_stream(query, transaction=transaction, timeout=timeout, retry=retry))

        def stream():
            yield rows[0]
            time.sleep(0.7)
            raise DeadlineExceeded('simulated stalled query stream')

        return stream()

    monkeypatch.setattr(dream_firestore.Query, 'stream', stalled)
    started = time.monotonic()
    response = client.get('/v1/dream/runs')
    elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.headers['x-omi-list-truncated'] == 'true'
    # The row that crossed the wire before the stall still ships.
    assert [run['run_id'] for run in response.json()['runs']] == ['first-run']
    assert elapsed < 5


def test_spent_budget_stops_the_sequence_before_any_later_read(client, runtime, monkeypatch):
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0.5')
    now = datetime.now(timezone.utc)
    seed_owner(runtime, dirty=1, runs=[('only-run', now, ['conversations/one'])])
    target_reads = []
    monkeypatch.setattr(
        dream_report.dream_reads,
        'read_record',
        lambda uid, ref, **kwargs: target_reads.append(ref) or {'structured': {'title': 'T'}},
    )
    streams = []
    original_stream = dream_firestore.Query.stream

    def recording_stream(query, transaction=None, timeout=None, retry=None):
        streams.append(query.path)
        return original_stream(query, transaction=transaction, timeout=timeout, retry=retry)

    monkeypatch.setattr(dream_firestore.Query, 'stream', recording_stream)
    original_get = dream_firestore.Document.get

    def stalled_state(document, transaction=None, **kwargs):
        if document.path == ('dream_users', UID):
            time.sleep(0.7)
            raise DeadlineExceeded('simulated stalled state read')
        return original_get(document, transaction=transaction, **kwargs)

    monkeypatch.setattr(dream_firestore.Document, 'get', stalled_state)
    started = time.monotonic()
    response = client.get('/v1/dream/runs')
    elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.headers['x-omi-list-truncated'] == 'true'
    body = response.json()
    assert body['runs'] == [] and body['queued_changes'] == 0
    # A spent deadline never starts the run stream, the target reads, or the count.
    assert target_reads == [] and streams == []
    assert elapsed < 5


def test_stalled_eligibility_gate_answers_a_truncated_200(client, runtime, monkeypatch):
    """The gate is the path's first read: a budget trip answers 200 + header, never 504."""
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0.5')
    seed_owner(runtime, passes=2, dirty=1, runs=[('only-run', datetime.now(timezone.utc), [])])
    streams = []
    original_stream = dream_firestore.Query.stream

    def recording_stream(query, transaction=None, timeout=None, retry=None):
        streams.append(query.path)
        return original_stream(query, transaction=transaction, timeout=timeout, retry=retry)

    monkeypatch.setattr(dream_firestore.Query, 'stream', recording_stream)
    original_get = dream_firestore.Document.get

    def stalled_gate(document, transaction=None, **kwargs):
        if document.path == ('users', UID):
            time.sleep(0.7)
            raise DeadlineExceeded('simulated stalled eligibility read')
        return original_get(document, transaction=transaction, **kwargs)

    monkeypatch.setattr(dream_firestore.Document, 'get', stalled_gate)
    started = time.monotonic()
    response = client.get('/v1/dream/runs')
    elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.headers['x-omi-list-truncated'] == 'true'
    body = response.json()
    # Nothing was projected past the stalled gate, and the truncated flag says so.
    assert body['runs'] == [] and body['queued_changes'] == 0 and body['passes_today'] == 0
    # A stalled gate never starts the state read, run stream, or count.
    assert streams == []
    assert elapsed < 5


def test_disabled_route_still_answers_404_before_any_read(client, runtime, monkeypatch):
    """The truncation path must not turn a disabled route into an empty 200."""
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0.5')
    seed_owner(runtime)
    monkeypatch.setattr(dream_report, 'mode', lambda **kwargs: 'off')
    response = client.get('/v1/dream/runs')
    assert response.status_code == 404
    assert 'x-omi-list-truncated' not in {key.lower() for key in response.headers}


@pytest.mark.parametrize('enabled, status', [(None, 200), (False, 404)])
def test_cold_global_flag_get_shares_the_request_budget(client, runtime, monkeypatch, enabled, status):
    from config import dream_control
    from database import _client

    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0.5')
    monkeypatch.setattr(dream_control, '_until', 0)
    monkeypatch.setattr(dream_control, '_allowed', False)
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: runtime)
    runtime.rows[('dream_control', 'global')] = {'enabled': enabled}
    calls = []
    original_get = dream_firestore.Document.get

    def read_flag(document, transaction=None, *, timeout=None, retry=None, **kwargs):
        calls.append(document.path)
        assert document.path == ('dream_control', 'global')
        assert retry is FIRESTORE_NO_RETRY
        assert timeout is not None and 0 < timeout <= 0.5
        if enabled is None:
            raise DeadlineExceeded('simulated stalled global flag read')
        return original_get(document, transaction=transaction, timeout=timeout, retry=retry, **kwargs)

    monkeypatch.setattr(dream_firestore.Document, 'get', read_flag)
    response = client.get('/v1/dream/runs')

    assert response.status_code == status
    assert calls == [('dream_control', 'global')]
    if enabled is None:
        assert response.headers['x-omi-list-truncated'] == 'true'
        assert response.json()['runs'] == [] and response.json()['mode'] == 'shadow'
    else:
        assert 'x-omi-list-truncated' not in response.headers


def test_person_report_labels_do_not_reconcile_the_voice_learning_ledger(client, runtime, monkeypatch):
    from database import users

    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '2')
    monkeypatch.setattr(users, 'db', runtime)
    monkeypatch.setattr(users, 'project_person_learning', lambda *a, **k: pytest.fail('unexpected reconciliation'))
    seed_owner(runtime, runs=[('person-run', datetime.now(timezone.utc), ['people/junk', 'people/hidden'])])
    runtime.rows[('users', UID, 'people', 'junk')].update(
        name='Sam', voice_learning_job={'job_id': 'job', 'conversation_id': 'one'}
    )
    runtime.rows[('users', UID, 'people', 'hidden')] = {'name': 'Hidden name', 'is_dismissed': True}
    response = client.get('/v1/dream/runs')

    assert response.status_code == 200
    assert 'x-omi-list-truncated' not in response.headers
    assert [edit['target_label'] for edit in response.json()['runs'][0]['edits']] == [
        'Person · Sam',
        'Deleted item',
    ]
    assert runtime.transactions == []


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_stalled_conversation_privacy_lookup_truncates_report(client, runtime, monkeypatch, level):
    from database import conversations, recurring_voices

    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0.5')
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: runtime)
    monkeypatch.setattr(recurring_voices, 'get_firestore_client', lambda: runtime)
    seed_owner(runtime, runs=[('voice-run', datetime.now(timezone.utc), ['conversations/one'])])
    runtime.rows[('users', UID)] = {recurring_voices.INDEX: {'voice': 'sealed-token'}}
    profile_path = ('users', UID, recurring_voices.COLLECTION, 'voice')
    runtime.rows[('users', UID, 'conversations', 'one')].update(
        conversations.encode_conversation_for_write(
            UID,
            {'transcript_segments': [{'id': 'segment', 'text': 'Hello', 'recurring_voice_id': 'voice'}]},
            level,
        ),
        data_protection_level=level,
    )
    reads = []
    original_get = dream_firestore.Document.get

    def read_document(document, transaction=None, *, timeout=None, retry=None, **kwargs):
        reads.append(document.path)
        assert transaction is None
        assert retry is FIRESTORE_NO_RETRY
        assert timeout is not None and 0 < timeout <= 0.5
        if document.path == profile_path:
            raise DeadlineExceeded('simulated stalled privacy lookup')
        return original_get(document, transaction=transaction, timeout=timeout, retry=retry, **kwargs)

    monkeypatch.setattr(dream_firestore.Document, 'get', read_document)
    response = client.get('/v1/dream/runs')

    assert response.status_code == 200
    assert response.headers['x-omi-list-truncated'] == 'true'
    assert response.json()['runs'] == []
    assert reads[-2:] == [('users', UID), profile_path]
    assert runtime.transactions == []


def test_stalled_time_zone_read_truncates_conversation_label(runtime, monkeypatch):
    from database import notifications
    from utils.conversations import home_titles
    from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

    monkeypatch.setattr(notifications, 'db', runtime)
    monkeypatch.setattr(notifications, 'get_memory_cache', lambda: SimpleNamespace(get=lambda key: None))
    monkeypatch.setattr(home_titles, 'home_neutral_minimum_titles_enabled', lambda: True)
    row = runtime.rows[('users', UID, 'conversations', 'one')]
    row.update(
        structured={'title': 'Provisional', 'title_provenance': 'server_minimum'},
        finished_at=row['started_at'] + timedelta(seconds=30),
    )
    original_get = dream_firestore.Document.get

    def stalled_timezone(document, transaction=None, *, field_paths=None, timeout=None, retry=None, **kwargs):
        if field_paths == ['time_zone']:
            assert document.path == ('users', UID)
            assert retry is FIRESTORE_NO_RETRY
            assert timeout is not None and 0 < timeout <= 0.3
            raise DeadlineExceeded('simulated stalled title time-zone lookup')
        return original_get(document, transaction=transaction, timeout=timeout, retry=retry, **kwargs)

    monkeypatch.setattr(dream_firestore.Document, 'get', stalled_timezone)
    budget = ListReadBudget(deadline_monotonic=0.3, clock=lambda: 0, strict_documents=True)
    with pytest.raises(ListReadBudgetExhausted, match='deadline'):
        home_titles.project_home(UID, row, read_budget=budget)


@pytest.mark.parametrize('cap', [1, 3])
def test_document_cap_bounds_the_query_and_skips_later_reads(client, runtime, monkeypatch, cap):
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '2')
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', str(cap))
    now = datetime.now(timezone.utc)
    seed_owner(runtime, runs=[('newer', now, []), ('older', now - timedelta(seconds=1), ['people/junk'])])
    monkeypatch.setattr(dream_report.dream_reads, 'read_record', lambda *a, **k: pytest.fail('unexpected target read'))
    monkeypatch.setattr(
        dream_firestore.Query,
        'count',
        lambda query: SimpleNamespace(get=lambda **kwargs: pytest.fail('unexpected count RPC')),
    )
    original_stream = dream_firestore.Query.stream
    limits = []

    def read_stream(query, **kwargs):
        limits.append(query.bound)
        return original_stream(query, **kwargs)

    monkeypatch.setattr(dream_firestore.Query, 'stream', read_stream)
    response = client.get('/v1/dream/runs')

    assert response.status_code == 200
    assert response.headers['x-omi-list-truncated'] == 'true'
    if cap == 1:
        assert runtime.reads == [('users', UID)]
        assert limits == [] and response.json()['runs'] == []
    else:
        assert runtime.reads == [('users', UID), ('dream_users', UID)]
        assert limits == [1]
        assert [run['run_id'] for run in response.json()['runs']] == ['newer']


def test_memory_target_reads_the_canonical_document_once(client, runtime, monkeypatch):
    """One canonical read decides the item and the fallback; no duplicate or third read."""
    from utils.memory import canonical_memory_adapter
    from utils.memory.memory_service import MemoryService
    from database.memory_apply_store import privacy_deletion_receipt_id

    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '2')
    seed_owner(runtime, runs=[('memory-run', datetime.now(timezone.utc), ['memory_items/legacy-one'])])
    original_read = canonical_memory_adapter.read_canonical_memory_item

    def read_runtime_memory(uid, memory_id, **kwargs):
        return original_read(uid, memory_id, db_client=runtime, **kwargs)

    monkeypatch.setattr(dream_report.dream_reads, 'read_canonical_memory_item', read_runtime_memory)
    monkeypatch.setattr(dream_report.dream_reads, 'MemoryService', lambda: MemoryService(db_client=runtime))

    # The service reaches documents by string path; route those through the
    # recording Document so the read count is the fake's real one.
    def recording_document(path):
        parts = path.split('/')
        ref = runtime.collection(parts[0]).document(parts[1])
        index = 2
        while index < len(parts):
            ref = ref.collection(parts[index]).document(parts[index + 1])
            index += 2
        return ref

    monkeypatch.setattr(runtime, 'document', recording_document)
    response = client.get('/v1/dream/runs')

    assert response.status_code == 200
    memory_collections = {'memory_items', 'memory_deletion_receipts', 'memory_historical_overrides', 'memories'}
    memory_reads = [
        path
        for path in runtime.reads
        if len(path) == 4 and path[:2] == ('users', UID) and path[2] in memory_collections
    ]
    # Exactly one canonical read, then the receipt/override frontier and the
    # historical row — never a duplicate canonical get inside the fallback.
    assert memory_reads == [
        ('users', UID, 'memory_items', 'legacy-one'),
        ('users', UID, 'memory_deletion_receipts', privacy_deletion_receipt_id(UID, 'legacy-one')),
        ('users', UID, 'memory_historical_overrides', 'legacy-one'),
        ('users', UID, 'memories', 'legacy-one'),
    ]


def test_report_reads_each_edit_target_once_per_run(client, runtime, monkeypatch):
    """The documented bound: gate + state + run stream + count + one read per unique target per run."""
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '2')
    now = datetime.now(timezone.utc)
    seed_owner(
        runtime,
        dirty=3,
        runs=[
            ('newer-run', now, ['conversations/one', 'conversations/two']),
            ('older-run', now - timedelta(minutes=1), ['conversations/one']),
        ],
    )
    target_reads = []
    monkeypatch.setattr(
        dream_report.dream_reads,
        'read_record',
        lambda uid, ref, **kwargs: target_reads.append(ref) or {'structured': {'title': 'T'}},
    )
    before = list(runtime.reads)
    response = client.get('/v1/dream/runs?limit=10')

    assert response.status_code == 200
    assert 'x-omi-list-truncated' not in {key.lower() for key in response.headers}
    assert len(response.json()['runs']) == 2 and response.json()['queued_changes'] == 3
    assert Counter(target_reads) == Counter({'conversations/one': 2, 'conversations/two': 1})
    # One gate document and one state document; the run stream and the count
    # aggregation are index reads, and no run row or target is read twice.
    assert runtime.reads[len(before) :] == [('users', UID), ('dream_users', UID)]


def test_stalled_task_control_read_truncates_action_item_target(client, runtime, monkeypatch):
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0.5')
    seed_owner(runtime, runs=[('action-run', datetime.now(timezone.utc), ['action_items/task-one'])])
    original_get = dream_firestore.Document.get

    def stalled_control(document, transaction=None, *, timeout=None, retry=None, **kwargs):
        if document.path == ('users', UID, 'task_intelligence_control', 'state'):
            assert retry is FIRESTORE_NO_RETRY
            assert timeout is not None and 0 < timeout <= 0.5
            raise DeadlineExceeded('simulated stalled task-control read')
        return original_get(document, transaction=transaction, timeout=timeout, retry=retry, **kwargs)

    monkeypatch.setattr(dream_firestore.Document, 'get', stalled_control)
    response = client.get('/v1/dream/runs')

    assert response.status_code == 200
    assert response.headers['x-omi-list-truncated'] == 'true'
    assert response.json()['runs'] == []


def test_workstream_generation_read_uses_request_budget(runtime, monkeypatch):
    from database import task_intelligence_control
    from utils import entity_pages
    from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

    monkeypatch.setattr(entity_pages.knowledge_graph, 'get_knowledge_node', lambda *args, **kwargs: {})
    runtime.rows[('users', UID, 'workstreams', 'stream-one')] = {
        'title': 'Synthetic stream',
        'account_generation': 0,
    }
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 1, route='GET /v1/dream/runs')
    original_get = dream_firestore.Document.get

    def stalled_control(document, transaction=None, *, timeout=None, retry=None, **kwargs):
        if document.path == ('users', UID, 'task_intelligence_control', 'state'):
            assert retry is FIRESTORE_NO_RETRY
            assert timeout is not None and 0 < timeout <= 1
            raise DeadlineExceeded('simulated stalled workstream-control read')
        return original_get(document, transaction=transaction, timeout=timeout, retry=retry, **kwargs)

    monkeypatch.setattr(dream_firestore.Document, 'get', stalled_control)
    with pytest.raises(ListReadBudgetExhausted):
        entity_pages.resolve_entity(UID, 'stream-one', budget=budget)
    assert task_intelligence_control.get_firestore_client() is runtime


def test_stalled_historical_memory_fallback_truncates_report(client, runtime, monkeypatch):
    from utils.memory import canonical_memory_adapter
    from utils.memory.memory_service import MemoryService

    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0.5')
    seed_owner(runtime, runs=[('memory-run', datetime.now(timezone.utc), ['memory_items/legacy-one'])])
    original_read = canonical_memory_adapter.read_canonical_memory_item

    def read_runtime_memory(uid, memory_id, **kwargs):
        return original_read(uid, memory_id, db_client=runtime, **kwargs)

    monkeypatch.setattr(dream_report.dream_reads, 'read_canonical_memory_item', read_runtime_memory)
    monkeypatch.setattr(dream_report.dream_reads, 'MemoryService', lambda: MemoryService(db_client=runtime))
    original_get = dream_firestore.Document.get

    def stalled_history(document, transaction=None, *, timeout=None, retry=None, **kwargs):
        if document.path == ('users', UID, 'memories', 'legacy-one'):
            assert retry is FIRESTORE_NO_RETRY
            assert timeout is not None and 0 < timeout <= 0.5
            raise DeadlineExceeded('simulated stalled historical-memory read')
        return original_get(document, transaction=transaction, timeout=timeout, retry=retry, **kwargs)

    monkeypatch.setattr(dream_firestore.Document, 'get', stalled_history)
    response = client.get('/v1/dream/runs')

    assert response.status_code == 200
    assert response.headers['x-omi-list-truncated'] == 'true'
    assert response.json()['runs'] == []

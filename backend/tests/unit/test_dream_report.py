"""Owner-only API and independent transactional manual allowances."""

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

from config.vertex_reservations import State
from database import dream_store, review_store
from routers import dream_report as routes
from utils import dream_agent, dream_capacity, dream_report
from scripts.export_openapi import build_openapi
from scripts.generate_dart_models import build_output

from tests.unit.test_dream_harness_runtime import runtime, scripted, store, UID

REAL_CAPACITY_CLAIM = dream_capacity.claim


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
        dream_report.dream_reads, 'read_record', lambda *args: {'structured': {'title': 'Synthetic report'}}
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

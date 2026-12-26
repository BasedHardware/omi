"""Pushd audio-bytes apps route: the realtime-integrations gate, 202 and trigger_realtime_audio_bytes."""

import asyncio
import threading

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import routers.pushd_app_integrations as pushd_route

ROUTE = '/internal/pushd/realtime-audio-bytes'
GATE_ENV = {
    'PUSHD_APP_INTEGRATIONS_ENABLED': 'true',
    'PUSHD_APP_INTEGRATIONS_AUDIENCE': 'pushd-audience',
    'PUSHD_APP_INTEGRATIONS_INVOKER_SA': 'pushd@app.iam.gserviceaccount.com',
    'PUSHD_APP_INTEGRATIONS_AUTHORIZATION_APPROVED': 'true',
    'PUSHD_APP_INTEGRATIONS_HEADROOM_APPROVED': 'true',
    'PUSHD_APP_INTEGRATIONS_RETENTION_APPROVED': 'true',
}
HEADERS = {
    'authorization': 'Bearer pushd-token',
    'content-type': 'application/octet-stream',
    'x-pushd-uid': 'uid-1',
    'x-pushd-conversation-id': 'Y2FyZA==',
    'x-pushd-sample-rate': '16000',
}


@pytest.fixture
def harness(monkeypatch):
    for key in GATE_ENV:
        monkeypatch.delenv(key, raising=False)
    for key in ('SYNC_TASKS_INVOKER_SA', 'SPEAKER_LEARNING_TASKS_INVOKER_SA'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(pushd_route, '_audio_slots', threading.BoundedSemaphore(2))
    triggered, scheduled, verified = [], [], []

    async def trigger(uid, sample_rate, data, conversation_id):
        triggered.append((uid, sample_rate, conversation_id, bytes(data)))

    def verify(request, *, audience, invoker_sa, log_failure):
        verified.append((audience, invoker_sa))
        if request.headers.get('authorization') != 'Bearer pushd-token':
            raise HTTPException(status_code=403, detail='Invalid OIDC token')
        return 0

    def start(coro, **_kwargs):
        scheduled.append(coro)

    monkeypatch.setattr(pushd_route, 'trigger_realtime_audio_bytes', trigger)
    monkeypatch.setattr(pushd_route, 'verify_configured_cloud_tasks_oidc', verify)
    monkeypatch.setattr(pushd_route, 'start_background_task', start)
    app = FastAPI()
    app.include_router(pushd_route.router)

    def run_scheduled():
        while scheduled:
            asyncio.run(scheduled.pop(0))

    return TestClient(app), triggered, verified, run_scheduled


def enable(monkeypatch):
    for key, value in GATE_ENV.items():
        monkeypatch.setenv(key, value)


def test_route_is_off_by_default_and_never_triggers(harness):
    client, triggered, verified, run_scheduled = harness
    response = client.post(ROUTE, content=b'\x01\x02', headers=HEADERS)
    run_scheduled()
    assert response.status_code == 503
    assert verified == [] and triggered == []


def test_enabled_route_requires_the_pushd_oidc_caller(harness, monkeypatch):
    client, triggered, verified, run_scheduled = harness
    enable(monkeypatch)
    for authorization in (None, 'Bearer someone-else'):
        headers = {k: v for k, v in HEADERS.items() if k != 'authorization'}
        if authorization:
            headers['authorization'] = authorization
        response = client.post(ROUTE, content=b'\x01\x02', headers=headers)
        assert response.status_code == 403
    run_scheduled()
    assert triggered == []
    assert set(verified) == {('pushd-audience', 'pushd@app.iam.gserviceaccount.com')}


def test_authorized_batch_returns_202_and_calls_trigger_realtime_audio_bytes(harness, monkeypatch):
    client, triggered, _verified, run_scheduled = harness
    enable(monkeypatch)
    response = client.post(ROUTE, content=b'\x01\x02\x03\x04', headers=HEADERS)
    assert response.status_code == 202
    assert response.json() == {'outcome': 'accepted'}
    run_scheduled()
    assert triggered == [('uid-1', 16000, 'card', b'\x01\x02\x03\x04')]
    # The worker released its slot: both slots are free again.
    assert pushd_route._audio_slots.acquire(blocking=False)
    assert pushd_route._audio_slots.acquire(blocking=False)


@pytest.mark.parametrize(
    'override, body, status',
    [
        ({'content-type': 'application/json'}, b'\x01', 415),
        ({'x-pushd-uid': ''}, b'\x01', 400),
        ({'x-pushd-sample-rate': '1000'}, b'\x01', 400),
        ({'x-pushd-sample-rate': 'fast'}, b'\x01', 400),
        ({}, b'', 400),
        ({}, b'\x00' * (pushd_route.MAX_BODY_BYTES + 1), 413),
    ],
    ids=['not-octet-stream', 'no-uid', 'rate-out-of-range', 'rate-not-integer', 'empty', 'over-budget'],
)
def test_malformed_batches_are_refused_before_trigger(harness, monkeypatch, override, body, status):
    client, triggered, _verified, run_scheduled = harness
    enable(monkeypatch)
    response = client.post(ROUTE, content=body, headers={**HEADERS, **override})
    run_scheduled()
    assert response.status_code == status
    assert triggered == []


def test_full_process_sheds_with_503_and_a_failed_trigger_frees_its_slot(harness, monkeypatch):
    client, triggered, _verified, run_scheduled = harness
    enable(monkeypatch)
    assert client.post(ROUTE, content=b'\x01', headers=HEADERS).status_code == 202
    assert client.post(ROUTE, content=b'\x02', headers=HEADERS).status_code == 202
    assert client.post(ROUTE, content=b'\x03', headers=HEADERS).status_code == 503

    async def failing(uid, sample_rate, data, conversation_id):
        raise RuntimeError('app delivery failed')

    monkeypatch.setattr(pushd_route, 'trigger_realtime_audio_bytes', failing)
    run_scheduled()
    assert client.post(ROUTE, content=b'\x04', headers=HEADERS).status_code == 202
    run_scheduled()
    assert triggered == []


@pytest.mark.parametrize('encoded', ['', 'Lw==', 'invalid!', '/w=='])
def test_audio_requires_recording(harness, encoded, monkeypatch):
    enable(monkeypatch)
    client, triggered, _, run_scheduled = harness
    headers = dict(HEADERS)
    headers['x-pushd-conversation-id'] = encoded
    assert client.post(ROUTE, headers=headers, content=b'pcm').status_code == 400
    run_scheduled()
    assert not triggered

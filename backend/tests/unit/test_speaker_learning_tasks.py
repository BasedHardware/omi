"""Serve the task route locally with synthetic identities and a real ledger when opted in."""

from datetime import datetime, timedelta, timezone
import os
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from google.cloud import firestore
import pytest

from config.backend_sync_callers import LEGACY_CALLER_ENVS, validate_pushd_callers
from database import conversations, speaker_learning_jobs as ledger, users
from routers import batch_pipeline, batch_provider_stt, enrichment, pipeline_ledger
from routers import speaker_learning_tasks as route
from utils import cloud_tasks, speaker_learning_jobs as jobs

INVOKER = 'speaker@example.test'
APP = 'proactive@example.test'
LEGACY = 'legacy@example.test'
URL = 'https://backend-sync.example.test' + route.PATH
HEADERS = {'Authorization': f'Bearer {INVOKER}|{URL}', 'X-CloudTasks-QueueName': route.QUEUE}
LEARN = {
    'v': 1,
    'kind': 'learn',
    'uid': 'uid',
    'conversation_id': 'c',
    'person_id': 'p',
    'segment_ids': ['s0'],
    'sample_rate': 16000,
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('SPEAKER_LEARNING_TASKS_ENABLED', 'true')
    monkeypatch.setenv('SPEAKER_LEARNING_TASKS_INVOKER_SA', INVOKER)
    monkeypatch.setenv('SPEAKER_LEARNING_TASKS_HANDLER_URL', URL)
    monkeypatch.setenv('PUSHD_PROACTIVE_CALLER_SA', APP)
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', LEGACY)
    monkeypatch.setenv('SYNC_TASKS_OIDC_AUDIENCE', 'https://sync.example.test')
    monkeypatch.setattr(cloud_tasks, '_get_auth_request', object)

    def verify(token, request, audience):
        email, signed_audience = token.split('|')
        if signed_audience != audience:
            raise ValueError('audience')
        return {'email': email, 'email_verified': True}

    monkeypatch.setattr(cloud_tasks.id_token, 'verify_oauth2_token', verify)
    app = FastAPI()
    app.include_router(route.router)
    with TestClient(app) as probe:
        yield probe


@pytest.mark.parametrize(
    'header',
    [
        {},
        {**HEADERS, 'Authorization': f'Bearer {LEGACY}|{URL}'},
        {**HEADERS, 'Authorization': f'Bearer {APP}|{URL}'},
        {**HEADERS, 'Authorization': f'Bearer {INVOKER}|https://sync.example.test'},
        {**HEADERS, 'X-CloudTasks-QueueName': 'sync-jobs'},
    ],
)
def test_105_requires_dedicated_caller_audience_and_queue(client, monkeypatch, header):
    check = Mock()
    monkeypatch.setattr(route, 'account_deletion_blocks_user_work', check)
    assert client.post(route.PATH, json=LEARN, headers=header).status_code == 403
    check.assert_not_called()


def test_dark_handler_defaults_to_disabled(client, monkeypatch):
    monkeypatch.delenv('SPEAKER_LEARNING_TASKS_ENABLED')
    assert client.post(route.PATH, json=LEARN, headers=HEADERS).status_code == 403


def test_new_callers_cannot_reuse_any_legacy_pin():
    env = dict.fromkeys(LEGACY_CALLER_ENVS, LEGACY)
    validate_pushd_callers({**env, 'PUSHD_PROACTIVE_CALLER_SA': APP, 'SPEAKER_LEARNING_TASKS_INVOKER_SA': INVOKER})
    for key in LEGACY_CALLER_ENVS:
        with pytest.raises(RuntimeError):
            validate_pushd_callers({key: LEGACY, 'SPEAKER_LEARNING_TASKS_INVOKER_SA': LEGACY})
    with pytest.raises(RuntimeError):
        validate_pushd_callers({'PUSHD_PROACTIVE_CALLER_SA': APP, 'SPEAKER_LEARNING_TASKS_INVOKER_SA': APP})


@pytest.mark.parametrize('identity', [INVOKER, APP])
def test_legacy_oidc_routes_deny_both_new_callers(client, monkeypatch, identity):
    audience = 'https://sync.example.test'
    for key in LEGACY_CALLER_ENVS:
        monkeypatch.setenv(key, LEGACY)
    for key in (
        'AUDIO_MERGE_HANDLER_URL',
        'ACCOUNT_DELETION_TASKS_OIDC_AUDIENCE',
        'ACCOUNT_DELETION_HANDLER_URL',
        'LISTEN_FINALIZATION_TASKS_OIDC_AUDIENCE',
        'BATCH_PIPELINE_WORKER_AUDIENCE',
        'BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE',
        'PROVIDER_STT_TASKS_OIDC_AUDIENCE',
        'ENRICHMENT_TASKS_OIDC_AUDIENCE',
        'PIPELINE_LEDGER_CENSUS_AUDIENCE',
    ):
        monkeypatch.setenv(key, audience)

    verifiers = (
        ('/v2/sync-jobs/run', cloud_tasks.verify_cloud_tasks_oidc),
        ('/v2/audio-merge-jobs/run', cloud_tasks.verify_audio_merge_cloud_tasks_oidc),
        ('/v1/account-deletion/run', cloud_tasks.verify_account_deletion_cloud_tasks_oidc),
        (cloud_tasks.CONVERSATION_BATCH_PURGE_PATH, cloud_tasks.verify_conversation_batch_purge_cloud_tasks_oidc),
        ('/v1/conversation-finalization-jobs/run', cloud_tasks.verify_listen_finalization_cloud_tasks_oidc),
        ('/v2/batch-pipeline/recover-quarantine', batch_pipeline.verify_worker),
        ('/v2/batch-pipeline/pull', batch_pipeline.verify_worker),
        ('/v2/batch-pipeline/provider-stt/run', batch_provider_stt.verify_provider_stt_task),
        ('/v2/enrichment/run', enrichment.verify_enrichment_task),
        ('/v2/pipeline-ledger/census', pipeline_ledger.verify_census),
    )
    for path, verify in verifiers:
        scope = {'type': 'http', 'path': path}
        signed_for = audience + path if path == cloud_tasks.CONVERSATION_BATCH_PURGE_PATH else audience
        legacy = Request({**scope, 'headers': [(b'authorization', f'Bearer {LEGACY}|{signed_for}'.encode())]})
        verify(legacy)
        new = Request({**scope, 'headers': [(b'authorization', f'Bearer {identity}|{signed_for}'.encode())]})
        with pytest.raises(HTTPException) as refused:
            verify(new)
        assert refused.value.status_code == 403, path


@pytest.mark.parametrize(
    'patch',
    [
        {'audio': 'no'},
        {'segment_ids': ['é' * 65]},
        {'segment_ids': ['s'] * 201},
        {'sample_rate': True},
        {'sample_rate': 48001},
        {'uid': 'u/other'},
        {'person_id': '..'},
        {'v': True},
        {'kind': 'retry'},
        {'uid': 'x' * (32 * 1024)},
    ],
)
def test_invalid_payload_acknowledged_without_work(client, monkeypatch, patch):
    check = Mock()
    monkeypatch.setattr(route, 'account_deletion_blocks_user_work', check)
    response = client.post(route.PATH, json={**LEARN, **patch}, headers=HEADERS)
    assert (response.status_code, response.json()) == (200, {'outcome': 'invalid_payload'})
    check.assert_not_called()


@pytest.mark.parametrize(
    ('outcome', 'status'),
    [
        ('stored', 200),
        ('deleted', 200),
        ('stale_assignment', 200),
        ('no_work', 200),
        ('no_audio', 200),
        ('embedding_failed', 200),
        ('error', 200),
        ('pending', 503),
        ('timeout', 503),
        ('interrupted', 503),
    ],
)
def test_http_acknowledgment(client, monkeypatch, outcome, status):
    check = Mock(return_value=False)
    learn = AsyncMock(return_value=outcome)
    if outcome == 'interrupted':
        learn.side_effect = RuntimeError('synthetic failure')
    monkeypatch.setattr(route, 'account_deletion_blocks_user_work', check)
    monkeypatch.setattr(route, 'run_authorized_person_learning', learn)
    response = client.post(route.PATH, json=LEARN, headers=HEADERS)
    assert (response.status_code, response.json()) == (status, {'outcome': outcome})
    check.assert_called_once_with('uid', fresh=True)
    learn.assert_awaited_once_with('uid', 'p', 'c', ['s0'], sample_rate=16000, task_delivery=True)


def test_deletion_authority_blocks_both_task_kinds(client, monkeypatch):
    check = Mock(side_effect=[True, OSError('authority unavailable')])
    monkeypatch.setattr(route, 'account_deletion_blocks_user_work', check)
    learn = AsyncMock()
    retry = AsyncMock()
    monkeypatch.setattr(route, 'run_authorized_person_learning', learn)
    monkeypatch.setattr(route, 'run_speaker_learning_jobs', retry)
    blocked = client.post(route.PATH, json=LEARN, headers=HEADERS)
    unavailable = client.post(
        route.PATH,
        json={'v': 1, 'kind': 'retry', 'uid': 'uid', 'conversation_id': 'c'},
        headers=HEADERS,
    )
    assert blocked.json() == {'outcome': 'account_blocked'} and blocked.status_code == 200
    assert unavailable.status_code == 503
    learn.assert_not_called()
    retry.assert_not_called()


@pytest.fixture
def real_ledger(monkeypatch):
    if not os.environ.get('FIRESTORE_EMULATOR_HOST'):
        pytest.skip('requires a local Firestore emulator')
    db = firestore.Client(project='demo-speaker-learning')
    uid = uuid4().hex
    user = db.collection('users').document(uid)
    user.set({'uid': uid})
    user.collection('people').document('p').set({'id': 'p', 'name': 'Synthetic'})
    user.collection('people').document('q').set({'id': 'q', 'name': 'Synthetic again'})
    user.collection('conversations').document('c').set(
        {
            'id': 'c',
            'status': 'completed',
            'transcript_segments': [
                {
                    'id': 's0',
                    'speaker': 'SPEAKER_00',
                    'speaker_id': 0,
                    'text': 'Synthetic text',
                    'start': 0.0,
                    'end': 8.0,
                    'is_user': False,
                    'person_id': None,
                },
            ],
        }
    )
    monkeypatch.setenv('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')
    monkeypatch.setattr(ledger, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(users, 'db', db)
    monkeypatch.setattr(route, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    monkeypatch.setattr(jobs, 'enroll', lambda *_: None)
    clock = [datetime.now(timezone.utc) + timedelta(seconds=30)]
    monkeypatch.setattr(ledger, '_now', lambda: clock[0])
    try:
        yield uid, user, clock
    finally:
        db.recursive_delete(user)
        db.close()


def test_replay_and_reteach_use_ledger_generations(client, real_ledger, monkeypatch):
    uid, user, clock = real_ledger
    extract = AsyncMock(return_value='insufficient_speech')
    monkeypatch.setattr(jobs, 'extract_speaker_samples', extract)
    ids = []
    for generation, person in enumerate(('p', 'q', 'p'), 1):
        conversations.assign_conversation_speaker(uid, 'c', person_id=person, segment_ids=['s0'])
        body = {**LEARN, 'uid': uid, 'person_id': person}
        for _ in range(2):
            assert client.post(route.PATH, json=body, headers=HEADERS).status_code == 200
        ids.append(user.collection('people').document(person).get().to_dict()['voice_learning_job']['job_id'])
        assert extract.await_count == generation
        clock[0] += timedelta(seconds=1)
    assert len(set(ids)) == 3


def test_claim_recovery_and_late_audio_use_real_ledger(client, real_ledger, monkeypatch):
    uid, user, clock = real_ledger
    conversations.assign_conversation_speaker(uid, 'c', person_id='p', segment_ids=['s0'])
    held = ledger.claim_next_job(uid, 'c')
    assert held is not None
    extract = AsyncMock(side_effect=['no_audio', 'stored'])
    monkeypatch.setattr(jobs, 'extract_speaker_samples', extract)
    owner_retry = Mock()
    monkeypatch.setattr(route, 'schedule_completed_identity_retries', owner_retry)
    body = {**LEARN, 'uid': uid}
    retry = {'v': 1, 'kind': 'retry', 'uid': uid, 'conversation_id': 'c'}
    assert client.post(route.PATH, json=body, headers=HEADERS).status_code == 503
    extract.assert_not_called()
    clock[0] += ledger.LEASE_DURATION + timedelta(seconds=1)
    assert client.post(route.PATH, json=body, headers=HEADERS).json() == {'outcome': 'no_audio'}
    assert client.post(route.PATH, json=retry, headers=HEADERS).status_code == 503
    clock[0] += timedelta(seconds=ledger.RETRY_DELAYS[1])
    assert client.post(route.PATH, json=retry, headers=HEADERS).status_code == 200
    row = ledger.jobs_ref(user, 'c').get().to_dict()['jobs'][held['job_id']]
    assert row['last_outcome'] == 'stored'
    owner_retry.assert_called_once_with(uid, {'c'})


def test_wipe_during_publication_never_recreates_person_or_ledger(client, real_ledger, monkeypatch):
    uid, user, _ = real_ledger
    conversations.assign_conversation_speaker(uid, 'c', person_id='p', segment_ids=['s0'])
    person = user.collection('people').document('p')
    ref = ledger.jobs_ref(user, 'c')
    deleted_samples = []

    async def publish_sample(*_args, **_kwargs):
        previous = person.get().to_dict().get('updated_at')
        sample = 'synthetic-sample.wav'
        person.delete()
        user.collection('conversations').document('c').delete()
        ref.delete()
        if users.replace_person_speech_profile(uid, 'p', previous, sample, '', [1.0], 'c', ['s0']) is None:
            deleted_samples.append(sample)
            return 'stale_assignment'
        pytest.fail('profile publication crossed the wipe fence')

    monkeypatch.setattr(jobs, 'extract_speaker_samples', publish_sample)
    monkeypatch.setattr(route, 'schedule_completed_identity_retries', Mock())
    assert client.post(route.PATH, json={**LEARN, 'uid': uid}, headers=HEADERS).status_code == 503
    assert client.post(route.PATH, json={**LEARN, 'uid': uid}, headers=HEADERS).json() == {'outcome': 'deleted'}
    assert not person.get().exists and not ref.get().exists
    assert deleted_samples == ['synthetic-sample.wav']

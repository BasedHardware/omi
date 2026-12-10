"""Real Firestore cutover races with fake objects and a fake workerd."""

import asyncio
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

pytestmark = pytest.mark.integration


@pytest.fixture
def plane(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('owned loopback Firestore emulator required')
    from database import _client
    from database.batch_pipeline_store import FirestoreStore

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'false')
    monkeypatch.setenv('BATCH_SOURCE_REUSE_ENABLED', 'false')
    client = firestore.Client(project=f'demo-edge-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    uid = 'synthetic-owner'
    client.collection('users').document(uid).set(
        {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True}
    )
    store = FirestoreStore(f'batch_pipeline_test_{uuid4().hex}', firestore_client=client)
    yield client, store, uid
    client.close()


def _configured(monkeypatch, uid):
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', uid)
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'x' * 32)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'test')


@pytest.mark.asyncio
async def test_inflight_go_retry_during_transport_pause_keeps_one_admission_owner(plane, monkeypatch):
    from config.policy import BatchUnitPolicy
    from database.batch_engine_pin import EnginePin, begin_go_handoff
    from utils.batch_pipeline import go_session, intake
    from utils.batch_pipeline.scheduler import owner_key

    client, store, uid = plane
    _configured(monkeypatch, uid)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *args, **kwargs: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    resumes = asyncio.Event()
    started = asyncio.Event()
    requests = []

    def authorize(store, seed, *, snapshots):
        snapshots['user'] = {'private_cloud_sync_enabled': True}
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)

    async def admit_go(*args, **kwargs):
        requests.append(args[3])
        started.set()
        await resumes.wait()
        # The original process lost its reply when the operator stopped transport.
        return intake.sync_unavailable_response()

    monkeypatch.setattr(intake, 'admit_session_upload', admit_go)
    monkeypatch.setattr(go_session, '_call', lambda *a, **k: {'version': 1, 'ready': True})
    assert await asyncio.to_thread(begin_go_handoff, store, uid) == EnginePin('to_go', 1)
    fields = dict(
        uid=uid,
        content_id='synthetic-content',
        paths=['capture.bin'],
        lane='backfill',
        recording_age_seconds=10000,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
        policy=BatchUnitPolicy(batch_enabled=True),
    )
    first = asyncio.create_task(intake.accept_upload(job_id='first', **fields))
    try:
        await asyncio.wait_for(started.wait(), 10)
        monkeypatch.delenv('GO_BATCH_SESSION_EDGE_KEY')
        retry = await intake.accept_upload(job_id='retry', **fields)
        assert retry.status_code == 503
        assert json.loads(retry.body)['code'] == 'sync_batch_unavailable'
    finally:
        resumes.set()
        assert (await first).status_code == 503
    assert requests == [EnginePin('to_go', 1)]
    assert not list(client.collection(f'{store.namespace}_jobs').stream())
    assert client.collection(f'{store.namespace}_owners').document(owner_key(uid)).get().get('batch_engine') == 'to_go'


@pytest.mark.parametrize('reply', [None, {'version': 1, 'ready': True}])
def test_unusable_transport_or_byok_cannot_write_go_pin(plane, monkeypatch, reply):
    from database.batch_engine_pin import GoCohortRefused, begin_go_handoff
    from utils.batch_pipeline import go_session
    from utils.batch_pipeline.scheduler import owner_key

    client, store, uid = plane
    _configured(monkeypatch, uid)
    monkeypatch.setattr(go_session, '_call', lambda *a, **k: reply)
    if reply:
        client.collection('users').document(uid).update({'byok.active': True})
    with pytest.raises(GoCohortRefused, match='BYOK' if reply else 'readiness'):
        begin_go_handoff(store, uid)
    assert not client.collection(f'{store.namespace}_owners').document(owner_key(uid)).get().exists


def test_protection_purge_keeps_engine_authority_and_drops_fairness(plane, monkeypatch):
    from database import batch_pipeline_purge
    from utils.batch_pipeline.scheduler import owner_key

    client, store, uid = plane
    owner = client.collection(f'{store.namespace}_owners').document(owner_key(uid))
    pin = {'batch_engine': 'go', 'batch_engine_epoch': 7}
    owner.set({**pin, 'revision': 33, 'log_sequence': 10})
    monkeypatch.setattr(batch_pipeline_purge, 'purge_jobstore_owner', lambda *args: None)
    batch_pipeline_purge.purge_batch_owner(
        uid,
        firestore_client=client,
        reason='data_protection',
        namespaces=(store.namespace,),
        delete_uri=lambda *args: None,
    )
    assert owner.get().to_dict() == pin


@pytest.mark.asyncio
@pytest.mark.parametrize('in_next_bucket', [True, False])
async def test_external_handback_projects_sealed_receipts_before_python_admission(plane, monkeypatch, in_next_bucket):
    from config import go_batch
    from database import batch_engine_pin as fence
    from database.sync_ledger import sync_content_reference
    from utils.batch_pipeline import go_session, go_session_intake

    client, store, uid = plane
    _configured(monkeypatch, 'step0')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    percent = [100]
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, *, env_default: percent[0])
    monkeypatch.setattr(fence, 'legacy_sync_mode', lambda uid: 'dark')
    monkeypatch.setattr(fence, 'account_authority_writer_enabled', lambda: True)
    monkeypatch.setattr(go_session, 'require_ready_transport', lambda uid: None)
    assert fence.begin_go_handoff(store, uid) == fence.EnginePin('to_go', 1)

    percent[0] = 0
    assert fence.park_external_go_owner(store, uid) == fence.EnginePin('to_python', 1)
    owner = fence.owner_reference(store, uid)
    with pytest.raises(fence.GoAdmissionRequired):
        fence.require_python_admission(owner.get().to_dict())

    def draining(uid, epoch, after):
        raise go_session.GoAdmissionUnavailable('custody still draining')

    monkeypatch.setattr(go_session, 'sealed_receipts', draining)
    with pytest.raises(go_session.GoAdmissionUnavailable, match='still draining'):
        fence.finish_external_go_handback(store, uid, 1)

    content, handle = 'a' * 64, 'bp_go_' + 'b' * 64
    monkeypatch.setattr(
        go_session, 'sealed_receipts', lambda uid, epoch, after: [] if after else [(content, handle, False)]
    )
    assert fence.finish_external_go_handback(store, uid, 1) == fence.EnginePin('to_python', 1)
    with pytest.raises(fence.GoAdmissionRequired):
        fence.require_python_admission(owner.get().to_dict())
    assert sync_content_reference(client, uid, content).get().get('job_id') == handle
    percent[0] = 100 if in_next_bucket else 1  # the next ramp can start before this parked owner retries
    monkeypatch.setattr(go_batch, 'cohort_bucket', lambda uid, salt: 50)
    if in_next_bucket:
        assert await go_session_intake.admission_pin(uid, store) == fence.EnginePin('python', 2)
    else:
        # Owners outside the new bucket use the existing Python transaction fence.
        await go_session_intake.resume_external_handback(uid, store, fence.EnginePin('to_python', 1))
    fence.require_python_admission(owner.get().to_dict())


def test_external_zero_cannot_park_a_step0_pin_after_allowlist_change(plane, monkeypatch):
    from config import go_batch
    from database import batch_engine_pin as fence
    from utils.batch_pipeline import go_session

    _, store, uid = plane
    _configured(monkeypatch, uid)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, *, env_default: 0)
    monkeypatch.setattr(go_session, 'require_ready_transport', lambda uid: None)
    assert fence.begin_go_handoff(store, uid) == fence.EnginePin('to_go', 1)

    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', 'different-owner')
    with pytest.raises(fence.GoCohortRefused, match='outside external Go Batch custody'):
        fence.park_external_go_owner(store, uid)
    pin = fence.read_pin(fence.owner_reference(store, uid).get().to_dict())
    assert pin == fence.EnginePin('to_go', 1)


def test_external_privacy_projection_survives_account_writer_rollback(plane, monkeypatch):
    from database import batch_account_authority, batch_go_privacy
    from database.batch_pipeline_privacy import privacy_owner_key

    client, _, uid = plane
    _configured(monkeypatch, 'step0')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(batch_account_authority, 'account_authority_writer_enabled', lambda: False)
    notices = []
    monkeypatch.setattr(batch_go_privacy, '_send', lambda target, notice: notices.append(notice))
    owner = client.collection(batch_go_privacy.PRIVACY_COLLECTION).document(privacy_owner_key(uid))
    owner.set({batch_go_privacy.GO_BATCH_CUSTODY: True}, merge=True)

    user = client.collection('users').document(uid)
    batch_account_authority.merge_account_authority(client, user, {'data_protection_level': 'e2ee'})
    assert user.get().get('data_protection_level') == 'e2ee'
    assert owner.get().get('go_user_refused') is True
    assert len(notices) == 1 and notices[0]['purge_staging'] is True

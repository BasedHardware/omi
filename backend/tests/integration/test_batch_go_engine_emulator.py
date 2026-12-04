"""Real Firestore cutover races with fake objects and a fake workerd."""

import asyncio
import json
import os
import struct
from datetime import datetime, timedelta, timezone
from threading import Event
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


@pytest.mark.asyncio
@pytest.mark.parametrize('lost_response', [False, True])
async def test_intake_racing_pin_flip_has_one_engine_and_follows_bound_handle(
    plane, monkeypatch, tmp_path, lost_response
):
    from config.policy import BatchUnitPolicy
    from database.batch_engine_pin import EnginePin, begin_go_handoff
    from database.batch_pipeline_staging import ORPHAN_GRACE, reap
    from database.batch_pipeline_store import FirestoreTransaction
    from tests.unit.test_batch_pipeline_artifacts import ObjectClient
    from utils.batch_pipeline import go_engine, intake
    from utils.batch_pipeline.artifact_policy import create_artifact_store
    from utils.batch_pipeline.retention import cleanup_completed_artifacts
    from utils.batch_pipeline.scheduler import owner_key
    from utils.sync.legacy_dark import LegacySyncMode

    client, store, uid = plane
    owner = client.collection(f'{store.namespace}_owners').document(owner_key(uid))
    owner.set({'revision': 7, 'batch_engine': 'python', 'batch_engine_epoch': 7})
    path = tmp_path / 'audio_omi_pcm16_16000_1750000100.bin'
    frame = b'\x01\x00' * 16000
    path.write_bytes((struct.pack('<I', len(frame)) + frame) * 4)
    objects = ObjectClient()
    artifacts = create_artifact_store(store, objects, 'synthetic-bucket', b'synthetic-master-key-0123456789012345')
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *args, **kwargs: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda s: s)
    monkeypatch.setattr(intake, 'artifacts_for', lambda s: artifacts)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: LegacySyncMode.DARK)
    monkeypatch.setattr(intake, 'admission_language_exclusion_enabled', lambda: False)
    monkeypatch.setattr(go_engine, 'switch_open', lambda: True)

    async def classify_without_model(*args, **kwargs):
        return (
            SimpleNamespace(language='en', parakeet_safe=True, evidence='declared', confidence=None, probe_seconds=0),
            None,
        )

    monkeypatch.setattr(intake, '_classify_unit', classify_without_model)
    monkeypatch.setattr(
        go_engine,
        'archive_references',
        lambda uid, paths: [{'uri': 'gs://synthetic-archive/first', 'generation': 19}],
    )
    reached_fence, flipped = Event(), Event()
    get = FirestoreTransaction.get

    def interleave(tx, table, key):
        if table == 'owners' and key == owner.id and not reached_fence.is_set():
            reached_fence.set()
            assert flipped.wait(15), 'cutover did not reach the Firestore fence'
        return get(tx, table, key)

    monkeypatch.setattr(FirestoreTransaction, 'get', interleave)
    requests = []

    def workerd(envelope):
        requests.append(json.dumps(envelope, sort_keys=True))
        assert owner.get().to_dict()['batch_engine_epoch'] == envelope['engine_epoch'] == 8
        assert not list(client.collection(f'{store.namespace}_jobs').stream())
        content = f"{uid}/{envelope['content_id']}"
        store.run(lambda tx: tx.put('content', content, {'engine': 'go', 'job_id': envelope['upload_id']}))
        if lost_response:
            raise go_engine.GoAdmissionUnavailable('synthetic lost reply after binding')
        return {'version': 1, 'disposition': 'accepted', 'upload_id': envelope['upload_id']}

    monkeypatch.setattr(go_engine, 'submit', workerd)
    args = {
        'uid': uid,
        'content_id': 'synthetic-content',
        'paths': [str(path)],
        'lane': 'backfill',
        'recording_age_seconds': 10000,
        'source': 'omi',
        'should_lock': False,
        'conversation_id': None,
        'client_device_id': None,
        'client_platform': 'ios',
        'intake_context': {'raw_capture_paths': [f'raw-mobile-batch/{uid}/synthetic']},
        'policy': BatchUnitPolicy(batch_enabled=True),
    }

    client_request = asyncio.create_task(intake.accept_upload(job_id='first_handle', **args))
    try:
        assert await asyncio.to_thread(reached_fence.wait, 15), 'intake never reached its owner snapshot'
        assert await asyncio.to_thread(begin_go_handoff, store, uid) == EnginePin('to_go', 8)
    finally:
        flipped.set()
        first = await client_request
    assert first.status_code == (503 if lost_response else 202)
    if not lost_response:
        assert json.loads(first.body) == {
            'job_id': 'bp_first_handle',
            'status': 'queued',
            'total_files': 1,
            'total_segments': 1,
            'poll_after_ms': 3000,
            'lane': 'backfill',
        }
    second = await intake.accept_upload(job_id='different_handle', **args)
    assert second.status_code == 409
    assert json.loads(second.body)['job_id'] == 'bp_first_handle'
    assert len(requests) == 1
    pin = owner.get().to_dict()
    assert pin['revision'] == 7 and pin['batch_engine'] == 'to_go' and pin['batch_engine_epoch'] == 8
    assert not list(client.collection(f'{store.namespace}_jobs').stream())
    if lost_response:
        before = dict(objects.objects)
        assert before
        now = datetime.now(timezone.utc) + ORPHAN_GRACE + timedelta(days=1)

        def delete_object(_uid, uri):
            del objects.objects[uri.split('/', 3)[3]]

        rows = list(client.collection(f'{store.namespace}_artifacts').stream())
        assert rows
        for artifact in rows:
            row = artifact.to_dict()
            assert 'write_pending_until' not in row
            assert row.get('late_erasure_pending_until')
            assert row['go_content_id'] == args['content_id']
        assert reap(store, now) == 0
        assert cleanup_completed_artifacts(store, now, delete_uri=delete_object) == 0

        # First the pin protects the input, then the Go ledger receipt keeps
        # protecting a pending reservation after Python regains ownership.
        # Exercise the reaper even if a reservation still has its old deadline.
        for artifact in rows:
            artifact.reference.update({'write_pending_until': artifact.to_dict()['late_erasure_pending_until']})
        assert reap(store, now) == 0
        assert cleanup_completed_artifacts(store, now, delete_uri=delete_object) == 0
        owner.update({'batch_engine': 'python', 'batch_engine_epoch': 9})
        assert reap(store, now) == 0
        assert cleanup_completed_artifacts(store, now, delete_uri=delete_object) == 0
        assert objects.objects == before


@pytest.mark.parametrize(
    'flag, reason',
    [
        ('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'native record'),
        ('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'upload coalescing'),
        ('BATCH_SOURCE_REUSE_ENABLED', 'batch source reuse'),
        (None, 'BYOK'),
    ],
)
def test_ineligible_owner_cannot_write_go_pin(plane, monkeypatch, flag, reason):
    from config.policy import batch
    from database.batch_engine_pin import GoCohortRefused, begin_go_handoff
    from utils.batch_pipeline.scheduler import owner_key

    client, store, uid = plane
    monkeypatch.setattr(batch, 'runtime_percent', lambda name, *, env_default: env_default)
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    if flag is None:
        client.collection('users').document(uid).update({'byok.active': True})
    else:
        monkeypatch.setenv(flag, 'true')
    with pytest.raises(GoCohortRefused, match=reason):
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

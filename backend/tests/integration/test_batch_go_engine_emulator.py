"""Real Firestore cutover races with fake objects and a fake workerd."""

import asyncio
import json
import os
import struct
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
    from database.batch_pipeline_store import FirestoreTransaction
    from tests.unit.test_batch_pipeline_artifacts import ObjectClient
    from utils.batch_pipeline import go_engine, intake
    from utils.batch_pipeline.artifact_policy import create_artifact_store
    from utils.batch_pipeline.scheduler import owner_key
    from utils.sync.legacy_dark import LegacySyncMode

    client, store, uid = plane
    owner = client.collection(f'{store.namespace}_owners').document(owner_key(uid))
    owner.set({'revision': 7})
    path = tmp_path / 'audio_omi_pcm16_16000_1750000100.bin'
    frame = b'\x01\x00' * 16000
    path.write_bytes((struct.pack('<I', len(frame)) + frame) * 4)
    artifacts = create_artifact_store(
        store, ObjectClient(), 'synthetic-bucket', b'synthetic-master-key-0123456789012345'
    )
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

    @firestore.transactional
    def flip(tx):
        snapshot = owner.get(transaction=tx).to_dict()
        assert snapshot == {'revision': 7}
        tx.update(owner, {'batch_engine': 'to_go', 'batch_engine_epoch': 8})

    client_request = asyncio.create_task(intake.accept_upload(job_id='first_handle', **args))
    try:
        assert await asyncio.to_thread(reached_fence.wait, 15), 'intake never reached its owner snapshot'
        await asyncio.to_thread(flip, client.transaction())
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
    assert owner.get().to_dict() == {'revision': 7, 'batch_engine': 'to_go', 'batch_engine_epoch': 8}
    assert not list(client.collection(f'{store.namespace}_jobs').stream())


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

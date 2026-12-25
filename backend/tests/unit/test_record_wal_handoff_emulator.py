"""Real transaction atomicity, contention and durable discovery; synthetic only."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import os
import json
import struct
import time
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock, Mock

from google.api_core.exceptions import Aborted, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import record_wal_handoff as handoff
from database import record_wal_sample as sample_state
from database import batch_pipeline_purge as purge
from database import batch_pipeline_conversation_purge as conversation_purge
from database import record_wal_capacity as capacity
from contextlib import contextmanager
from database import batch_pipeline_privacy as privacy
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline import live_upload, intake, record_lease_append, record_wal_erasure, record_wal_sample
from utils.batch_pipeline import record_wal_handoff as record_wal_handoff_flow
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget
from utils.other import storage, local_storage
from utils.other.local_storage import LocalStorageClient

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')),
    reason='isolated loopback Firestore emulator required',
)


@pytest.fixture
def world(monkeypatch):
    project = os.environ.get('GOOGLE_CLOUD_PROJECT', '')
    assert project.startswith('demo-'), 'emulator proofs require a demo project'
    client = firestore.Client(project=project, credentials=AnonymousCredentials())
    uid, cid = 'synthetic-wal-' + uuid4().hex, 'record'
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    namespace = 'batch_pipeline_dev'
    user = client.collection('users').document(uid)
    conversation = user.collection('conversations').document(cid)
    user.set({'private_cloud_sync_enabled': True})
    conversation.set(
        {
            'record_lane_owner': 'batch_live_v1',
            'source': 'omi',
            'client_device_id': 'synthetic-device',
            'private_cloud_sync_enabled': True,
            'record_upload_revision': 7,
            'record_audio_closed': True,
        }
    )
    files = [
        {
            'name': f'audio_omi_pcm16_16000_1_fs160_{1700000000 + ordinal}.bin',
            'sha256': str(ordinal + 1) * 64,
            'size': 324,
            'codec': 'pcm16',
            'sample_rate': 16000,
            'channels': 1,
            'frame_size': 160,
            'capture_start': float(1700000000 + ordinal),
            'frame_count': 1,
            'sample_count': 160,
        }
        for ordinal in range(2)
    ]

    def begin(entries=None):
        return handoff.begin(
            client, namespace, uid, cid, files if entries is None else entries, 'omi', 'synthetic-device'
        )

    def originals(fence):
        return [
            {
                'name': entry['name'],
                'file_id': entry['file_id'],
                'sha256': entry['sha256'],
                'size': entry['size'],
                'stored_size': 356,
                'generation': '17',
                'crc32c': 'synthetic-checksum',
                'uri': f"gs://synthetic/record-wal/{uid}/{cid}/{entry['file_id']}.enc#17",
            }
            for entry in fence['files']
        ]

    monkeypatch.setattr(purge, 'purge_jobstore_owner', lambda *_: 0)
    yield client, namespace, uid, cid, conversation, files, begin, originals
    for stage in (namespace, capacity.NAMESPACE):
        for doc in handoff.intake_collection(client, stage).stream():
            doc.reference.delete()
    client.recursive_delete(user)
    # The disposable emulator owns this authority marker; production's write
    # fence correctly forbids deleting privacy generations.
    client.close()


def test_committed_reply_loss_replays_one_revision_and_one_outbox(world, monkeypatch):
    client, namespace, uid, cid, conversation, files, begin, originals = world
    fence = begin()
    commit_rpc = client._firestore_api.commit
    lost = []

    def lose_committed_reply(*args, **kwargs):
        result = commit_rpc(*args, **kwargs)
        request = kwargs.get('request') or args[0]
        if not lost and any(write.update.name.endswith('/' + fence['job_id']) for write in request['writes']):
            lost.append(True)
            raise ServiceUnavailable('synthetic committed response loss')
        return result

    monkeypatch.setattr(client._firestore_api, 'commit', lose_committed_reply)
    accepted = handoff.commit(client, namespace, fence, originals(fence))
    assert accepted['state'] == 'accepted' and lost
    assert conversation.get().to_dict()['record_upload_revision'] == 8
    assert (
        len([row for row in handoff.intake_collection(client, namespace).stream() if row.to_dict().get('outbox')]) == 2
    )
    count, oldest = capacity.pending_sample(client, namespace)
    assert count == 2 and 0 < oldest <= accepted['accepted_at']
    # Restarted reader/producer with phone offline: no local bytes or old process state.
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    restarted = firestore.Client(project=client.project, credentials=AnonymousCredentials())
    try:
        assert handoff.read_status(restarted, namespace, uid, accepted['job_id'])['status'] == 'processing'
    finally:
        restarted.close()
    assert begin()['job_id'] == accepted['job_id']
    assert conversation.get().to_dict()['record_upload_revision'] == 8


def test_interrupted_object_only_attempt_is_superseded_without_acceptance(world):
    client, namespace, uid, cid, conversation, files, begin, originals = world
    interrupted = begin()
    # Synthetic objects exist externally; there is no committed receipt/work yet.
    restarted = begin()
    assert restarted['fence_token'] != interrupted['fence_token']
    with pytest.raises(handoff.HandoffConflict):
        handoff.commit(client, namespace, interrupted, originals(interrupted))
    assert not any(row.to_dict().get('obligation') for row in handoff.intake_collection(client, namespace).stream())
    handoff.commit(client, namespace, restarted, originals(restarted))
    assert conversation.get().to_dict()['record_upload_revision'] == 8


def test_concurrent_rebundles_commit_one_per_file_obligation(world):
    client, namespace, uid, cid, conversation, files, begin, originals = world
    first, second = begin(files[:1]), begin()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(handoff.commit, client, namespace, fence, originals(fence)) for fence in (first, second)]
        results = [future.result(timeout=30) for future in futures]
    assert all(row['state'] == 'accepted' for row in results)
    assert conversation.get().to_dict()['record_upload_revision'] == 9
    rows = [row.to_dict() for row in handoff.intake_collection(client, namespace).stream()]
    assert len([row for row in rows if row.get('kind') == handoff.FILE_KIND]) == 2
    assert len([row for row in rows if row.get('obligation') and row.get('outbox')]) == 2


def test_privacy_generation_change_cannot_commit_and_erasure_finds_all_receipts(world):
    client, namespace, uid, cid, conversation, files, begin, originals = world
    fence = begin()
    privacy = client.collection('batch_pipeline_privacy').document(privacy_owner_key(uid))
    privacy.set({'generation': 1, 'blocked': False, 'purging': False})
    with pytest.raises(BatchPrivacyBlocked):
        handoff.commit(client, namespace, fence, originals(fence))
    assert not any(row.to_dict().get('outbox') for row in handoff.intake_collection(client, namespace).stream())
    # A separate valid bundle proves deletion discovers every new table and URI.
    privacy.set({'generation': 0, 'blocked': False, 'purging': False})
    accepted = handoff.commit(client, namespace, fence, originals(fence))
    client.collection('users').document(uid).collection('deleted_conversations').document(cid).set({'deleted': True})
    deleted = []
    purge.purge_batch_owner(
        uid,
        conversation_id=cid,
        namespaces=(namespace,),
        firestore_client=client,
        delete_uri=lambda owner, uri: deleted.append((owner, uri)),
    )
    assert len(deleted) == 2 and all(owner == uid for owner, _ in deleted)
    assert not list(handoff.intake_collection(client, namespace).stream())
    assert handoff.read_status(client, namespace, uid, accepted['job_id']) is None


@pytest.mark.parametrize('erasure', ['account', 'conversation', 'resumable'])
async def test_registered_handoff_status_restart_and_actual_original_erasure(world, monkeypatch, tmp_path, erasure):
    client, namespace, uid, cid, conversation, files, begin, originals = world
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-wal-combined-emulator-secret')
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'synthetic-wal-private')
    monkeypatch.delenv('BUCKET_BATCH_PIPELINE', raising=False)
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'true')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'false')
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'synthetic-wal-private')
    objects = LocalStorageClient(tmp_path / 'durable-storage')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: objects)
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: objects)
    monkeypatch.setattr(record_wal_erasure, 'create_storage_client', lambda: objects)
    monkeypatch.setattr(
        storage.conversation_tombstones,
        'is_deleted',
        lambda owner, record: (
            client.collection('users').document(owner).collection('deleted_conversations').document(record).get().exists
        ),
    )
    store = FirestoreStore(namespace, firestore_client=client)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    paths = []
    for ordinal in range(2):
        path = tmp_path / files[ordinal]['name']
        packet = struct.pack('<h', ordinal + 1) * 160
        path.write_bytes(struct.pack('<I', len(packet)) + packet)
        paths.append(path)
    response = await live_upload.registered_record_response(
        uid=uid,
        conversation_id=cid,
        content_id='synthetic-combined',
        paths=paths,
        source='omi',
        client_device_id='synthetic-device',
        loaded_conversation=conversation.get().to_dict(),
        policy=SimpleNamespace(live_admission_enabled=False, live_record_enabled=True),
    )
    assert response.status_code == 202
    job_id = json.loads(response.body)['job_id']
    assert intake.durable_status(store, uid, job_id)['status'] == 'processing'
    assert handoff.has_receipts(uid, cid, firestore_client=client)
    restarted = firestore.Client(project=client.project, credentials=AnonymousCredentials())
    try:
        assert handoff.read_status(restarted, namespace, uid, job_id)['status'] == 'processing'
    finally:
        restarted.close()
    assert capacity.pending_sample(client, namespace)[0] == 2
    assert len(list(objects.bucket('synthetic-wal-private').list_blobs(prefix=f'record-wal/{uid}/'))) == 2
    # Simulate object-only interrupted custody: account/protection erasure must
    # also find media which no committed file receipt can reference yet.
    orphan = objects.bucket('synthetic-wal-private').blob(f'record-wal/{uid}/{cid}/orphan.bin')
    orphan.upload_from_string(b'synthetic crash orphan', if_generation_match=0)
    if erasure == 'account':
        purge.purge_batch_owner(uid, namespaces=(namespace,), firestore_client=client)
    else:
        client.collection('users').document(uid).collection('deleted_conversations').document(cid).set(
            {'deleted': True}
        )
        if erasure == 'conversation':
            sweep = purge.purge_record_wal_owner
            monkeypatch.setattr(
                purge,
                'purge_record_wal_owner',
                Mock(side_effect=OSError('synthetic prefix failure')),
            )
            with pytest.raises(OSError, match='synthetic prefix failure'):
                purge.purge_batch_owner(uid, conversation_id=cid, namespaces=(namespace,), firestore_client=client)
            assert capacity.sample(client)['files'] == 2
            assert any(row.to_dict().get('receipt') for row in handoff.intake_collection(client, namespace).stream())
            assert len(list(objects.bucket('synthetic-wal-private').list_blobs(prefix=f'record-wal/{uid}/'))) == 3
            monkeypatch.setattr(purge, 'purge_record_wal_owner', sweep)
            release = capacity.erase_file
            monkeypatch.setattr(
                capacity,
                'erase_file',
                Mock(side_effect=OSError('synthetic post-sweep crash')),
            )
            with pytest.raises(OSError, match='synthetic post-sweep crash'):
                purge.purge_batch_owner(uid, conversation_id=cid, namespaces=(namespace,), firestore_client=client)
            assert capacity.sample(client)['files'] == 2  # Missing reply cannot undercharge.
            assert not list(objects.bucket('synthetic-wal-private').list_blobs(prefix=f'record-wal/{uid}/'))
            monkeypatch.setattr(capacity, 'erase_file', release)
            purge.purge_batch_owner(uid, conversation_id=cid, namespaces=(namespace,), firestore_client=client)
        else:
            monkeypatch.setattr(conversation_purge, 'NAMESPACES', (namespace,))
            monkeypatch.setattr(conversation_purge, 'purge_jobstore_owner', lambda *_: None)
            conversation_purge.purge_conversation(uid, cid, SyntheticProgress(), firestore_client=client)
    assert capacity.sample(client) == {'bytes': 0, 'files': 0}
    assert not list(objects.bucket('synthetic-wal-private').list_blobs(prefix=f'record-wal/{uid}/'))
    assert not list(handoff.intake_collection(client, namespace).stream())
    assert all(path.exists() for path in paths)  # 202 never released the phone copies.


class SyntheticProgress:
    """No production gate claim; real erasing transactions still execute on the emulator."""

    position = {}

    def checkpoint(self, position, **kwargs):
        self.position = position

    def segments(self, namespace):
        return set()

    def pending_segments(self, namespace, limit):
        return []

    def expired(self):
        return False

    def settle_stuck(self, resolve):
        pass

    @contextmanager
    def unit(self):
        yield SimpleNamespace(fence=lambda tx: None, remote=lambda action, target: action())


def test_global_capacity_serializes_concurrent_admission_across_namespaces(world, monkeypatch):
    client, namespace, uid, cid, conversation, files, begin, originals = world
    monkeypatch.setenv('RECORD_WAL_PENDING_GLOBAL_FILES', '1')
    other = client.collection('users').document('synthetic-second-owner')
    other.set({'private_cloud_sync_enabled': True})
    other.collection('conversations').document(cid).set(conversation.get().to_dict())

    def admit(owner, stage, entries):
        try:
            handoff.begin(client, stage, owner, cid, entries, 'omi', 'synthetic-device')
            return 'reserved'
        except capacity.CapacityExceeded:
            return 'capacity'

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(admit, uid, namespace, files[:1]),
                pool.submit(admit, 'synthetic-second-owner', capacity.NAMESPACE, files[1:]),
            ]
            assert sorted(future.result(timeout=30) for future in futures) == ['capacity', 'reserved']
        assert capacity.sample(client) == {'bytes': 356, 'files': 1}
    finally:
        client.recursive_delete(other)


def test_completed_legacy_purge_checkpoint_still_sweeps_crash_orphans(world, monkeypatch, tmp_path):
    client, namespace, uid, cid, conversation, files, begin, originals = world
    objects = LocalStorageClient(tmp_path)
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'synthetic-wal-private')
    monkeypatch.setattr(record_wal_erasure, 'create_storage_client', lambda: objects)
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: objects)
    monkeypatch.setattr(conversation_purge, 'NAMESPACES', (namespace,))
    client.collection('users').document(uid).collection('deleted_conversations').document(cid).set({'deleted': True})
    bucket = objects.bucket('synthetic-wal-private')
    bucket.blob(f'record-wal/{uid}/{cid}/orphan.bin').upload_from_string(b'synthetic crash orphan')
    bucket.blob(f'record-wal/{uid}/other/keep.bin').upload_from_string(b'synthetic other conversation')
    progress = SyntheticProgress()
    progress.position = {'ns': 1, 'phase': 'discover'}
    conversation_purge.purge_conversation(uid, cid, progress, firestore_client=client)
    assert [blob.name for blob in bucket.list_blobs(prefix=f'record-wal/{uid}/')] == [
        f'record-wal/{uid}/other/keep.bin'
    ]


def test_sample_slot_only_has_one_winner_across_runtime_namespaces(world, monkeypatch):
    client, _, uid, cid, _, _, _, _ = world
    old_revision = FirestoreStore('batch_pipeline_test_sampler_a', firestore_client=client)
    new_revision = FirestoreStore('batch_pipeline_test_sampler_b', firestore_client=client)
    slot = 600_000

    def claim(store):
        return sample_state.claim_slot(store, slot, ArtifactReadBudget(time.monotonic() + 5, 0, 0))

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(claim, [old_revision, new_revision])) == [False, True]

    # An authorization memo can return no owner rows. Both sampler fences need
    # a fresh complete snapshot even when the production memo lever enforces.
    monkeypatch.setattr(privacy, 'lever_enabled', lambda name, *_: name in {'bpp_owner_memo', 'bpp_owner_memo_enforce'})
    memo = Mock(side_effect=AssertionError('sampler must read live rows'))
    monkeypatch.setattr(privacy, '_assert_batch_write_allowed_memo', memo)
    budget = ArtifactReadBudget(time.monotonic() + 5, 0, 0)
    reads = record_wal_sample.SampleReads(budget)
    generation, snapshot = sample_state.authority(old_revision, uid, cid, 'omi', 'synthetic-device', budget, reads)
    assert snapshot['record_upload_revision'] == 7
    _, same = sample_state.authority(
        old_revision, uid, cid, 'omi', 'synthetic-device', budget, reads, expected_generation=generation
    )
    assert same == snapshot
    assert reads.issued == 10
    memo.assert_not_called()


@pytest.fixture
def duplicate_world(world, monkeypatch):
    from config.record_audio import record_identity
    from config.record_wal_duplicate import SOURCE_FIELD
    from database import record_wal_duplicate as duplicate

    client, namespace, uid, cid, conversation, files, _, _ = world
    store = FirestoreStore(namespace, firestore_client=client)
    conversation.update({'status': 'completed', 'finished_at': datetime.now(timezone.utc)})
    record, segment = record_identity(uid, cid)
    canonical = 'bp_' + record
    source = {
        'bucket': 'private',
        'revision': 7,
        'units': [segment],
        'slices': [{'unit': segment, 'path': 'raw-live/example', 'generation': 2, 'first': 0, 'count': 3200}],
    }
    client.collection(namespace + '_intakes').document(canonical).set(
        {
            'owner_id': uid,
            'conversation_id': cid,
            'content_id': record,
            'segment_ids': [segment],
            'total_files': 1,
            'lane': 'fresh',
            SOURCE_FIELD: source,
        }
    )
    job_ref = client.collection(namespace + '_jobs').document(segment)
    job_ref.set({'state': 'committed', 'owner_id': uid, 'conversation_id': cid, 'privacy_generation': 0})
    store.run(
        lambda tx: tx.put(
            'content',
            f'{uid}/{record}',
            {
                'job_id': canonical,
                'dispatch_protocol': 'batch_v1',
                'status': 'completed',
                'result': {'total_segments': 1, 'failed_segments': 0, 'errors': [], 'new_memories': [cid]},
            },
        )
    )

    def request(content):
        return duplicate.Request(uid, cid, 'omi', 'synthetic-device', content, None, 'header-digest')

    def attempt(req, **options):
        budget = ArtifactReadBudget(time.monotonic() + 10, 0, 0)
        return duplicate.reconcile(store, duplicate.PointReads(budget), req, **options)

    yield SimpleNamespace(
        store=store,
        files=files,
        request=request,
        attempt=attempt,
        canonical=canonical,
        conversation=conversation,
        user=client.collection('users').document(uid),
        cid=cid,
        intake=client.collection(namespace + '_intakes').document(canonical),
        job_ref=job_ref,
    )
    job_ref.delete()


@pytest.mark.asyncio
async def test_positioned_upload_commits_and_replays_before_handoff(duplicate_world, monkeypatch, tmp_path):
    from hashlib import sha256
    from utils.batch_pipeline import record_wal_duplicate as proof
    from utils.batch_pipeline.record_wal_alignment import Packet
    from utils.batch_pipeline.record_wal_positions import observe_upload
    from utils.sync.content_id import compute_sync_content_id

    case = duplicate_world
    request = case.request('scope')
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_SOURCE_FENCE_VERIFIED', 'true')
    # The fence qualifies; an explicit cohort enables settlement (review F3).
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_PERCENT', '100')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'true')
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'fixture')
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: case.store)
    path = tmp_path / 'audio_fixture_opus_16000_1_fs320_1700000000.bin'
    raw = b'\xf8\x00'
    path.write_bytes(struct.pack('<I', len(raw)) + raw)
    device = sha256(b'pendant').hexdigest()
    root = '00000000-0000-4000-8000-000000000001'
    track = (root, 1)
    audio = Packet(sha256(raw).hexdigest(), 960, 0, 2, (*track, 0))
    witness = Packet('c' * 64, 960, 960, 2, (*track, 1), (device, '7', 30, 0, (1,)))
    inventory = proof.Inventory([[audio, witness]], {(0, 0)}, [], ('socket',), ('generations',))
    read = Mock(return_value=inventory)
    monkeypatch.setattr(proof, '_inventory', read)
    monkeypatch.setattr(proof, '_recheck', Mock())
    unexpected = AsyncMock(side_effect=AssertionError('settled original reached handoff'))
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff', unexpected)
    args = dict(
        uid=request.uid,
        conversation_id=case.cid,
        content_id=compute_sync_content_id(request.uid, [str(path)]),
        paths=[str(path)],
        source='omi',
        client_device_id=request.device,
        loaded_conversation=case.conversation.get().to_dict(),
        capture_claims={},
    )
    position = dict(
        kind='drain',
        device=device,
        ring='7',
        seq=30,
        offset=0,
        counts=[1],
        samples_per_frame=320,
        sha256=sha256(path.read_bytes()).hexdigest(),
    )
    header = json.dumps(
        {
            'version': 1,
            'files': [
                dict(name=path.name, position=position, rate_hz=16000, codec='opus', channel='mono', frame_count=1)
            ],
        }
    )
    first = await observe_upload(live_upload.registered_record_response, header, [path.name], **args)
    assert json.loads(first.body)['status'] == 'completed'
    monkeypatch.setenv('RECORD_WAL_SOURCE_POSITIONS_ENABLED', 'false')
    for replay_header in (header, None):
        replay = await observe_upload(live_upload.registered_record_response, replay_header, [path.name], **args)
        assert replay.body == first.body
    # A different original has no receipt. With the switch off, both forms
    # must reach the original registered-upload path with the same arguments.
    path.write_bytes(struct.pack('<I', 2) + b'\xf8\x01')
    args['content_id'] = compute_sync_content_id(request.uid, [str(path)])
    fallback = AsyncMock(return_value=live_upload.JSONResponse({'status': 'processing'}))
    monkeypatch.setattr(live_upload, '_answer_registered_upload', fallback)
    monkeypatch.setattr(record_wal_sample, 'observe', AsyncMock())
    for fresh_header in (header, None):
        response = await observe_upload(live_upload.registered_record_response, fresh_header, [path.name], **args)
        assert response is fallback.return_value
    assert fallback.await_count == 2
    assert fallback.await_args_list[0] == fallback.await_args_list[1]
    read.assert_called_once()
    unexpected.assert_not_awaited()


@pytest.mark.parametrize('privacy_shadow', (False, True))
def test_duplicate_cas_replay_while_disabled_and_rebundle(duplicate_world, monkeypatch, privacy_shadow):
    from config.record_wal_duplicate import mode

    case = duplicate_world
    if privacy_shadow:
        monkeypatch.setattr(privacy, 'lever_enabled', lambda name, *_: name == 'privacy_checks_shadow')
    first = case.request('first')
    candidate = case.attempt(first, files=case.files)
    assert candidate is not None
    saved = case.attempt(first, files=case.files, expected=candidate.scope, placements=['a', 'b'], commit=True)
    assert saved.reply['job_id'] == case.canonical
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_PERCENT', '0')
    assert mode(first.uid, time.time()) == ('off', None)
    assert case.attempt(first).reply == saved.reply
    assert case.attempt(first, files=[{**case.files[0], 'sha256': 'f' * 64}, case.files[1]]) is None
    rebundle = case.request('second')
    existing = case.attempt(rebundle, files=case.files[:1])
    assert len(existing.known) == 1
    assert (
        case.attempt(rebundle, files=case.files[:1], expected=existing.scope, placements=['wrong'], commit=True) is None
    )
    assert case.attempt(rebundle) is None
    assert (
        case.attempt(rebundle, files=case.files[:1], expected=existing.scope, placements=['a'], commit=True).reply
        == saved.reply
    )
    original = case.attempt(first)
    later = case.attempt(rebundle)
    assert later.prior['expires_at'] > original.prior['expires_at']
    assert later.known[later.file_ids[0]]['expires_at'] == later.prior['expires_at']
    assert original.known[original.file_ids[1]]['expires_at'] == original.prior['expires_at']


@pytest.mark.parametrize('winner', ('settlement', 'handoff'))
def test_phase_one_and_duplicate_receipts_cannot_both_commit(duplicate_world, world, winner):
    case = duplicate_world
    client, namespace, uid, cid, conversation, files, begin, originals = world
    # Same-file reservations already hold duplicate settlement. This race is
    # between different files that share the canonical record and revision.
    other_files = [{**entry, 'name': 'handoff-' + entry['name']} for entry in files]
    pending = begin(other_files)
    staged = originals(pending)
    request = case.request('competing-handoff')
    candidate = case.attempt(request, files=files)
    assert candidate is not None

    def settle():
        return case.attempt(request, files=files, expected=candidate.scope, placements=['a', 'b'], commit=True)

    if winner == 'handoff':
        saved = handoff.commit(client, namespace, pending, staged)
        assert settle() is None
        assert case.attempt(request) is None
        assert handoff.read_status(client, namespace, uid, saved['job_id'])['status'] == 'processing'
        assert conversation.get().get('record_upload_revision') == 8
    else:
        saved = settle()
        assert saved is not None
        for operation in (
            begin,
            lambda: handoff.check_fence(client, namespace, pending),
            lambda: handoff.commit(client, namespace, pending, staged),
        ):
            with pytest.raises(handoff.HandoffConflict, match='duplicate settlement owns the record'):
                operation()
        row = conversation.get().to_dict()
        assert row['record_upload_revision'] == 7 and 'record_wal_handoff_present' not in row
        assert handoff.read_status(client, namespace, uid, pending['job_id']) is None
        assert [
            doc.to_dict()['kind']
            for doc in handoff.intake_collection(client, namespace).stream()
            if doc.id.startswith('wal_file_')
        ] == [capacity.RESERVATION_KIND] * len(files)
        assert case.attempt(request).reply == saved.reply


GO_NATIVE_FENCE = {
    'engine': 'go',
    'kind': 'native_record',
    'status': 'go_session_receipt',
    'engine_epoch': 3,
    'job_id': 'bp_go_' + 'c' * 64,
    'claim_token': 'synthetic-claim',
}


@pytest.mark.parametrize('go_fence', [True, False])
def test_repin_fences_new_wal_receipts_per_recording(duplicate_world, world, go_fence):
    from config.record_audio import record_identity

    client, namespace, uid, cid, conversation, files, begin, originals = world
    case = duplicate_world
    request = case.request('repin')
    candidate = case.attempt(request, files=files)
    fence = begin()
    client.collection(namespace + '_owners').document(privacy_owner_key(uid)).set(
        {'batch_engine': 'to_go', 'batch_engine_epoch': 3, 'go_batch_external': True}
    )
    if not go_fence:
        # A repinned owner's Python-owned recording still commits its own WAL custody.
        assert handoff.commit(client, namespace, fence, originals(fence), 'repin')['state'] == 'accepted'
        assert conversation.get().to_dict()['record_wal_handoff_present'] is True
        return
    record, _ = record_identity(uid, cid)
    case.store.run(lambda tx: tx.put('content', f'{uid}/{record}', GO_NATIVE_FENCE))
    assert case.attempt(request, files=files, expected=candidate.scope, placements=['a', 'b'], commit=True) is None
    with pytest.raises(handoff.HandoffConflict, match='sync owner changed'):
        handoff.commit(client, namespace, fence, originals(fence), 'repin')
    assert not case.store.run(lambda tx: tx.get('content', f'{uid}/repin'))
    assert conversation.get().get('record_upload_revision') == 7


@pytest.mark.parametrize('pin', ['python', 'go'])
@pytest.mark.parametrize('fence_on', [None, 'record', 'wal'])
def test_python_wal_writer_fence_is_per_recording(world, pin, fence_on):
    from config.record_audio import record_identity

    client, namespace, uid, cid, _, _, _, _ = world
    store = FirestoreStore(namespace, firestore_client=client)
    if pin == 'go':
        client.collection(namespace + '_owners').document(privacy_owner_key(uid)).set(
            {'batch_engine': 'go', 'batch_engine_epoch': 3, 'go_batch_external': True}
        )
    record, _ = record_identity(uid, cid)
    if fence_on:
        key = record if fence_on == 'record' else 'wal'
        store.run(lambda tx: tx.put('content', f'{uid}/{key}', GO_NATIVE_FENCE))
    owns = store.run(lambda tx: handoff.python_owns_recording(tx, uid, record, 'wal'))
    assert owns is (pin == 'python' or fence_on is None)


def _record_wal_storage(monkeypatch, client, tmp_path):
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-wal-combined-emulator-secret')
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'synthetic-wal-private')
    monkeypatch.delenv('BUCKET_BATCH_PIPELINE', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'synthetic-wal-private')
    objects = LocalStorageClient(tmp_path / 'durable-storage')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: objects)
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: objects)
    monkeypatch.setattr(
        storage.conversation_tombstones,
        'is_deleted',
        lambda owner, record: (
            client.collection('users').document(owner).collection('deleted_conversations').document(record).get().exists
        ),
    )
    return objects


def _wal_paths(tmp_path, files):
    paths = []
    for ordinal, entry in enumerate(files):
        path = tmp_path / entry['name']
        packet = struct.pack('<h', ordinal + 1) * 160
        path.write_bytes(struct.pack('<I', len(packet)) + packet)
        paths.append(path)
    return paths


@pytest.mark.asyncio
async def test_handoff_conflict_after_upload_releases_reservation_and_deletes_objects(world, monkeypatch, tmp_path):
    """F1: Go fence lands between routing and receipts.commit → the handoff wrapper
    releases this request's exact-request fence, its capacity reservation, and
    deletes the generations it just uploaded."""
    from config.record_audio import record_identity as rec_identity

    client, namespace, uid, cid, conversation, files, _, _ = world
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'true')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'false')
    objects = _record_wal_storage(monkeypatch, client, tmp_path)
    store = FirestoreStore(namespace, firestore_client=client)
    paths = [str(p) for p in _wal_paths(tmp_path, files)]
    record, _ = rec_identity(uid, cid)
    # A Go-pinned owner routes the recording to the external writer, so the
    # content-level Go fence gates python_owns_recording at commit time.
    client.collection(namespace + '_owners').document(privacy_owner_key(uid)).set(
        {'batch_engine': 'go', 'batch_engine_epoch': 3, 'go_batch_external': True}
    )
    original_commit = record_wal_handoff_flow.receipts.commit

    def land_go_fence_before_commit(*args, **kwargs):
        # Go claims the recording between the routing read and our commit.
        store.run(lambda tx: tx.put('content', f'{uid}/{record}', GO_NATIVE_FENCE))
        return original_commit(*args, **kwargs)

    monkeypatch.setattr(record_wal_handoff_flow.receipts, 'commit', land_go_fence_before_commit)
    with pytest.raises(handoff.HandoffConflict, match='sync owner changed'):
        await record_wal_handoff_flow.handoff(
            store=store,
            uid=uid,
            cid=cid,
            paths=paths,
            source='omi',
            device='synthetic-device',
        )
    # Non-expiring capacity reservation released; preparing fence and file
    # reservation rows deleted; uploaded generations cleaned up.
    assert capacity.sample(client) == {'bytes': 0, 'files': 0}
    assert not list(handoff.intake_collection(client, namespace).stream())
    assert not list(objects.bucket('synthetic-wal-private').list_blobs(prefix=f'record-wal/{uid}/'))
    assert not conversation.get().to_dict().get('record_wal_handoff_present')


def test_abandon_leaves_an_accepted_receipt_and_its_reservation_intact(world):
    """F1 safety: abandon is a no-op once a bundle is accepted (racing commit landed)."""
    client, namespace, uid, _, _, _, begin, originals = world
    fence = begin()
    accepted = handoff.commit(client, namespace, fence, originals(fence))
    assert accepted['state'] == 'accepted'
    before_rows = {row.id: row.to_dict() for row in handoff.intake_collection(client, namespace).stream()}
    before_sample = capacity.sample(client)
    # A stale-token caller tries to abandon the accepted bundle; the guard refuses.
    assert handoff.abandon(client, namespace, fence) is False
    after_rows = {row.id: row.to_dict() for row in handoff.intake_collection(client, namespace).stream()}
    assert after_rows == before_rows
    assert capacity.sample(client) == before_sample
    assert handoff.read_status(client, namespace, uid, accepted['job_id'])['status'] == 'processing'


def test_abandon_refuses_when_a_newer_fence_token_owns_the_bundle(world):
    """F1 safety: a superseded attempt cannot release the live attempt's reservation."""
    client, namespace, uid, _, _, _, begin, _ = world
    first = begin()
    second = begin()
    assert second['fence_token'] != first['fence_token']
    before_rows = {row.id: row.to_dict() for row in handoff.intake_collection(client, namespace).stream()}
    before_sample = capacity.sample(client)
    assert handoff.abandon(client, namespace, first) is False
    after_rows = {row.id: row.to_dict() for row in handoff.intake_collection(client, namespace).stream()}
    assert after_rows == before_rows
    assert capacity.sample(client) == before_sample


@pytest.mark.asyncio
@pytest.mark.parametrize('fence_on', ['record', 'wal'])
async def test_go_fenced_recording_stays_on_external_replay(world, monkeypatch, fence_on):
    from config.record_audio import record_identity
    from database.batch_engine_pin import EnginePin, owner_reference

    client, namespace, uid, cid, conversation, files, begin, originals = world
    store = FirestoreStore(namespace, firestore_client=client)
    owner_reference(store, uid).set({'batch_engine': 'go', 'batch_engine_epoch': 3, 'go_batch_external': True})
    record, _ = record_identity(uid, cid)
    key = record if fence_on == 'record' else 'go-wal'
    store.run(lambda tx: tx.put('content', f'{uid}/{key}', GO_NATIVE_FENCE))
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    forbidden = Mock(side_effect=AssertionError('Python WAL custody for a Go-owned recording'))
    monkeypatch.setattr(live_upload.record_wal_duplicate, 'evaluate', forbidden)
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff', forbidden)
    monkeypatch.setattr(live_upload.record_gap_fill, 'run_gap_fill', forbidden)
    monkeypatch.setattr(live_upload, 'durable_status', forbidden)
    replay = AsyncMock(side_effect=live_upload._external_replay)
    monkeypatch.setattr(live_upload, '_external_replay', replay)
    response = await live_upload.registered_record_response(
        uid=uid,
        conversation_id=cid,
        content_id='go-wal',
        paths=['one'],
        source='omi',
        client_device_id='synthetic-device',
        loaded_conversation=conversation.get().to_dict(),
        before_coverage=forbidden,
        replay_pin=EnginePin('go', 3),
    )
    replay.assert_awaited_once()
    assert response.status_code == 503
    forbidden.assert_not_called()
    # A racing Python writer re-reads the same fence inside its own transaction.
    fence = begin()
    with pytest.raises(handoff.HandoffConflict, match='sync owner changed'):
        handoff.commit(client, namespace, fence, originals(fence), 'go-wal')
    assert store.run(lambda tx: tx.get('content', f'{uid}/{key}')) == GO_NATIVE_FENCE
    assert conversation.get().get('record_upload_revision') == 7
    assert not conversation.get().to_dict().get('record_wal_handoff_present')


@pytest.mark.asyncio
async def test_go_pinned_owner_settles_python_owned_record_without_go_fence(
    duplicate_world, world, monkeypatch, tmp_path
):
    from database.batch_engine_pin import EnginePin, owner_reference

    client, namespace, uid, cid, conversation, files, _, _ = world
    case = duplicate_world
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'true')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    _record_wal_storage(monkeypatch, client, tmp_path)
    owner_reference(case.store, uid).set({'batch_engine': 'go', 'batch_engine_epoch': 3, 'go_batch_external': True})
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: case.store)
    forbidden = Mock(side_effect=AssertionError('Go replay or gap fill for a Python-owned record'))
    monkeypatch.setattr(live_upload, '_external_replay', forbidden)
    monkeypatch.setattr(live_upload.record_gap_fill, 'run_gap_fill', forbidden)
    # Raw PCM differs from the record units; only the envelope_v2 proof covers.
    monkeypatch.setattr(live_upload, '_covered', Mock(return_value=False))
    envelope = AsyncMock(return_value=('covered', 1.0))
    monkeypatch.setattr(live_upload.record_wal_handoff, 'coverage', envelope)
    response = await live_upload.registered_record_response(
        uid=uid,
        conversation_id=cid,
        content_id='python-owned',
        paths=_wal_paths(tmp_path, files),
        source='omi',
        client_device_id='synthetic-device',
        loaded_conversation=conversation.get().to_dict(),
        replay_pin=EnginePin('go', 3),
    )
    assert response.status_code == 200
    assert [job['state'] for job in envelope.await_args.args[1]] == ['committed']
    forbidden.assert_not_called()
    assert handoff.has_receipts(uid, cid, firestore_client=client)
    rows = [row.to_dict() for row in handoff.intake_collection(client, namespace).stream()]
    bundles = [row for row in rows if row.get('kind') == handoff.BUNDLE_KIND]
    assert [row['settlement'] for row in bundles] == [record_wal_handoff_flow.SETTLEMENT_METHOD]
    originals = [row for row in rows if row.get('kind') == handoff.FILE_KIND]
    assert len(originals) == len(files)
    assert {row['obligation']['state'] for row in originals} == {'settled'}


def test_duplicate_cas_and_replay_point_reads_are_bounded(duplicate_world):
    from database import record_wal_duplicate as duplicate
    from utils.batch_pipeline.record_wal_duplicate import _views

    case = duplicate_world
    request = case.request('read-budget')
    budget = ArtifactReadBudget(time.monotonic() + 10, 0, 0)
    prepare, finish = _views(budget, 'settle')
    candidate = duplicate.reconcile(case.store, prepare, request, files=case.files)
    assert candidate is not None
    saved = duplicate.reconcile(
        case.store, finish, request, files=case.files, expected=candidate.scope, placements=['a', 'b'], commit=True
    )
    assert saved is not None
    assert 0 < prepare.issued <= 52
    assert finish.issued == prepare.issued + 2  # terminal witness and the WAL writer fence
    assert 0 < finish.issued <= 54
    assert prepare.issued + finish.issued <= 106

    replay, _ = _views(budget, 'replay')
    assert duplicate.reconcile(case.store, replay, request).reply == saved.reply
    assert 0 < replay.issued <= 56


def test_duplicate_terminal_keeps_its_alias_window_after_canonical_expiry(duplicate_world, monkeypatch):
    from config.record_audio import record_identity
    from database import record_wal_duplicate as duplicate
    from utils.batch_pipeline import intake
    from utils.sync.stage import collection_name

    case = duplicate_world
    first = case.request('terminal-witness')
    candidate = case.attempt(first, files=case.files)
    saved = case.attempt(first, files=case.files, expected=candidate.scope, placements=['a', 'b'], commit=True)
    assert saved.reply['job_id'] == case.canonical
    ledger = case.user.collection(collection_name('sync_content_ledger'))
    alias = ledger.document(first.content_id)
    witness = case.store.client.collection(case.store.namespace + '_intakes').document(
        'wal_duplicate_terminal_' + case.canonical
    )
    first_expiry = alias.get().to_dict()['expires_at']
    assert witness.get().to_dict()['expires_at'] == first_expiry
    case.intake.delete()
    case.job_ref.delete()
    ledger.document(record_identity(first.uid, first.cid)[0]).delete()
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_PERCENT', '0')
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *_: case.store)
    legacy = Mock(side_effect=AssertionError('legacy status ran'))
    monkeypatch.setattr(intake, 'durable_status', legacy)
    assert case.attempt(first).reply == saved.reply
    assert intake.get_durable_job_status(case.canonical, first.uid) == saved.reply
    assert legacy.call_count == 0
    assert witness.get().to_dict()['expires_at'] == first_expiry
    assert alias.get().to_dict()['expires_at'] == first_expiry
    assert case.attempt(case.request('late-rebundle'), files=case.files) is None

    # TTL removal is asynchronous. Past the absolute deadline, even retained
    # documents do not authorize replay.
    past = datetime(2000, 1, 1, tzinfo=timezone.utc)
    alias.update({'expires_at': past})
    assert case.attempt(first) is None
    witness.update({'expires_at': past})
    assert duplicate.terminal_status(case.store, first.uid, case.canonical) == (True, None)


@pytest.mark.parametrize('erase', ('conversation', 'account'))
def test_duplicate_terminal_receipt_is_purged_with_its_erased_owner(duplicate_world, erase):
    from database import record_wal_duplicate as duplicate

    case = duplicate_world
    request = case.request('purge-witness')
    candidate = case.attempt(request, files=case.files)
    assert case.attempt(request, files=case.files, expected=candidate.scope, placements=['a', 'b'], commit=True)
    assert duplicate.terminal_status(case.store, request.uid, case.canonical)[1]['status'] == 'completed'
    if erase == 'conversation':
        marker = case.user.collection('deleted_conversations').document(case.cid)
        marker.set({'reason': 'synthetic'})
    else:
        marker = case.store.client.collection('account_deletions').document(request.uid)
        marker.set({'wipe_status': 'pending_deletion'})
    with pytest.raises(BatchPrivacyBlocked):
        case.attempt(request)
    with pytest.raises(BatchPrivacyBlocked):
        duplicate.terminal_status(case.store, request.uid, case.canonical)
    purge.purge_batch_owner(
        request.uid,
        conversation_id=case.cid if erase == 'conversation' else None,
        namespaces=(case.store.namespace,),
        firestore_client=case.store.client,
        delete_uri=Mock(side_effect=AssertionError('metadata-only witness has no object URI')),
    )
    assert duplicate.terminal_status(case.store, request.uid, case.canonical) == (False, None)
    marker.delete()


@pytest.mark.parametrize('order', ('settle_then_purge', 'purge_then_settle'))
def test_v3_audio_purge_invalidates_duplicate_custody_against_settlement(duplicate_world, order):
    """A released recording's purge outranks duplicate custody on both sides of the race."""
    from config.record_wal_duplicate import SETTLED_FIELD, has_retained_custody
    from database import conversations_v3
    from database import record_wal_duplicate as duplicate

    case = duplicate_world
    request = case.request('v3-purge')
    candidate = case.attempt(request, files=case.files)
    authority = {'expected': candidate.scope, 'files': case.files, 'placements': ['a', 'b'], 'commit': True}
    case.conversation.update({'recording': True, 'claims': [], 'v3_audio_purge_pending': True})
    if order == 'settle_then_purge':
        assert case.attempt(request, **authority)
        assert case.conversation.get().to_dict()[SETTLED_FIELD] is True
    claim = conversations_v3.claim_audio_purge(request.uid, case.cid, firestore_client=case.store.client)
    assert claim and claim.custody_invalidated is (order == 'settle_then_purge')
    row = case.conversation.get().to_dict()
    assert row['deleted'] is True and not has_retained_custody(row)
    if order == 'purge_then_settle':
        # The claim's tombstone and deleted row refuse a settlement prepared before it.
        with pytest.raises(BatchPrivacyBlocked):
            case.attempt(request, **authority)
        assert not has_retained_custody(case.conversation.get().to_dict())
        assert claim.intakes == 'none'
    else:
        assert claim.intakes == 'inline'
        purge.purge_batch_owner(
            request.uid,
            conversation_id=case.cid,
            namespaces=(case.store.namespace,),
            firestore_client=case.store.client,
            delete_uri=Mock(side_effect=AssertionError('metadata-only witness has no object URI')),
        )
    case.user.collection('deleted_conversations').document(case.cid).delete()
    assert duplicate.terminal_status(case.store, request.uid, case.canonical) == (False, None)


def test_v3_audio_purge_claim_erases_retained_donors_and_successor_lineage():
    """Donor intents, donor custody and the successor's lineage move in the claim's one commit."""
    from config.record_wal_duplicate import MERGE_TARGET_FIELD, RETAINED_DONORS_FIELD, SETTLED_FIELD
    from database import conversations_v3

    project = os.environ.get('GOOGLE_CLOUD_PROJECT', '')
    assert project.startswith('demo-'), 'emulator proofs require a demo project'
    client = firestore.Client(project=project, credentials=AnonymousCredentials())
    uid = 'synthetic-purge-' + uuid4().hex
    user = client.collection('users').document(uid)
    rows = user.collection('conversations')
    pending = {'recording': True, 'status': 'completed', 'claims': [], 'v3_audio_purge_pending': True}
    rows.document('r').set(
        {
            **pending,
            SETTLED_FIELD: True,
            RETAINED_DONORS_FIELD: ['d1', 'd2'],
            'sync_merged_from': ['d1', 'd2'],
            MERGE_TARGET_FIELD: 'successor',
        }
    )
    for donor in ('d1', 'd2'):
        rows.document(donor).set({'deleted': True, SETTLED_FIELD: True, MERGE_TARGET_FIELD: 'r'})
    rows.document('successor').set({RETAINED_DONORS_FIELD: ['other', 'r'], 'sync_merged_from': ['other', 'r']})
    try:
        claim = conversations_v3.claim_audio_purge(uid, 'r', firestore_client=client)
        assert claim.custody_invalidated and claim.intakes == 'inline' and claim.donor_ids == ('d1', 'd2')
        row = rows.document('r').get().to_dict()
        assert not {SETTLED_FIELD, RETAINED_DONORS_FIELD, MERGE_TARGET_FIELD} & set(row)
        assert row[conversations_v3.AUDIO_PURGE_DONORS_FIELD] == ['d1', 'd2']
        for donor in ('d1', 'd2'):
            assert user.collection('deleted_conversations').document(donor).get().exists
            assert not {SETTLED_FIELD, MERGE_TARGET_FIELD} & set(rows.document(donor).get().to_dict())
        successor = rows.document('successor').get().to_dict()
        assert successor[RETAINED_DONORS_FIELD] == successor['sync_merged_from'] == ['other']
        # A retry after a failed erase keeps every donor owed.
        again = conversations_v3.claim_audio_purge(uid, 'r', firestore_client=client)
        assert again.donor_ids == ('d1', 'd2') and again.intakes == 'inline' and not again.custody_invalidated
    finally:
        for collection in ('conversations', 'deleted_conversations'):
            for snapshot in user.collection(collection).stream():
                snapshot.reference.delete()


@pytest.mark.parametrize('race', ('revision', 'tombstone', 'merge_removal'))
def test_duplicate_cas_revalidates_source_and_privacy_after_compare(duplicate_world, race):
    case = duplicate_world
    request = case.request('race')
    old = case.attempt(request, files=case.files)
    authority = {'expected': old.scope, 'files': case.files, 'placements': ['a', 'b'], 'commit': True}
    if race == 'tombstone':
        case.user.collection('deleted_conversations').document(case.cid).set({'reason': 'synthetic'})
        with pytest.raises(BatchPrivacyBlocked):
            case.attempt(request, **authority)
    else:
        if race == 'revision':
            case.conversation.update({'record_upload_revision': 8})
        else:
            from database.record_audio import fence_record_audio_removal

            fence_record_audio_removal(request.uid, request.cid, firestore_client=case.store.client)
        assert case.attempt(request, **authority) is None
        assert case.attempt(request) is None


def test_duplicate_shadow_and_mixed_version_leave_no_alias(duplicate_world, monkeypatch):
    from database import record_wal_duplicate as duplicate

    lifecycle = Mock()
    monkeypatch.setattr(duplicate, 'lifecycle_rpcs', lifecycle)
    case = duplicate_world
    request = case.request('shadow')
    old = case.attempt(request, files=case.files)
    snapshot = case.attempt(request, files=case.files, expected=old.scope, placements=['a', 'b'])
    assert snapshot.reply['job_id'] == case.canonical
    assert [call.args[1:] for call in lifecycle.labels.call_args_list] == [
        ('begin', 'attempt'),
        ('begin', 'success'),
        ('rollback', 'attempt'),
        ('rollback', 'success'),
    ] * 2
    assert case.attempt(request) is None
    case.intake.update({'wal_duplicate_source_v1': firestore.DELETE_FIELD})
    assert case.attempt(request, files=case.files) is None


def test_duplicate_settlement_holds_an_unknown_competing_alias(duplicate_world):
    from config.record_wal_duplicate import RECEIPT_FIELD

    case = duplicate_world
    request = case.request('unknown-alias')
    before = case.attempt(request, files=case.files)
    case.store.run(lambda tx: tx.put('content', f'{request.uid}/{request.content_id}', {RECEIPT_FIELD: {}}))
    assert case.attempt(request, files=case.files, expected=before.scope, placements=['a', 'b'], commit=True) is None


def test_duplicate_competing_concurrent_retries_publish_one_alias(duplicate_world):
    from google.api_core.exceptions import Aborted

    case = duplicate_world
    request = case.request('concurrent')
    old = case.attempt(request, files=case.files)

    def commit():
        try:
            return case.attempt(request, files=case.files, expected=old.scope, placements=['a', 'b'], commit=True)
        except Aborted:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: commit(), range(2)))
    successful_creates = sum(1 for result in results if result and result.prior is None)
    assert successful_creates <= 1
    # A bounded snapshot can refuse both contenders under emulator locks.
    # The next request still converges on one durable alias.
    if not successful_creates:
        assert commit().prior is None
    assert case.attempt(request).reply['job_id'] == case.canonical
    assert commit().prior is not None


@pytest.mark.asyncio
@pytest.mark.parametrize('rotate_privacy', (False, True))
async def test_duplicate_replay_route_never_calls_legacy_status_or_archive(
    duplicate_world, monkeypatch, tmp_path, rotate_privacy
):
    from database import record_wal_handoff as handoff

    case = duplicate_world
    first = case.request('route')
    request = type(first)(
        first.uid, first.cid, first.source, first.device, first.content_id, None, handoff.identity({})
    )
    old = case.attempt(request, files=case.files)
    assert case.attempt(request, files=case.files, expected=old.scope, placements=['a', 'b'], commit=True)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: case.store)
    legacy = Mock(side_effect=AssertionError('legacy status ran'))
    archive = Mock(side_effect=AssertionError('archive ran'))
    monkeypatch.setattr(live_upload, 'durable_status', legacy)
    path = tmp_path / 'already-hashed'
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_PERCENT', '0')
    if rotate_privacy:
        case.store.client.collection('batch_pipeline_privacy').document(privacy_owner_key(request.uid)).set(
            {'generation': 1, 'blocked': False, 'purging': False}
        )
    response = await live_upload.registered_record_response(
        uid=request.uid,
        conversation_id=request.cid,
        content_id=request.content_id,
        paths=[str(path)],
        source=request.source,
        client_device_id=request.device,
        loaded_conversation=case.conversation.get().to_dict(),
        before_coverage=archive,
    )
    if rotate_privacy:
        assert response.status_code == 503
    else:
        assert response.status_code == 202
        assert json.loads(response.body)['job_id'] == case.canonical
        assert json.loads(response.body)['status'] == 'completed'
    legacy.assert_not_called()
    archive.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('rotate_privacy', [False, True])
async def test_expired_alias_race_revalidates_the_winning_receipt(duplicate_world, monkeypatch, rotate_privacy):
    case = duplicate_world
    request = case.request('expired-race')
    prepared = case.attempt(request, files=case.files)
    key = f'{request.uid}/{request.content_id}'
    winner = []

    def settle_during_coverage(*args):
        assert case.attempt(request, files=case.files, expected=prepared.scope, placements=['a', 'b'], commit=True)
        winner.append(case.store.run(lambda tx: tx.get('content', key)))
        if rotate_privacy:
            case.store.client.collection('batch_pipeline_privacy').document(privacy_owner_key(request.uid)).set(
                {'generation': 1, 'blocked': False, 'purging': False}
            )
        return True

    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: case.store)
    monkeypatch.setattr(live_upload, 'coverage_wait_memo_enabled', lambda: False)
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(live_upload, '_covered', settle_during_coverage)
    legacy = Mock(side_effect=AssertionError('legacy status must not redrive the winner'))
    monkeypatch.setattr(live_upload, 'durable_status', legacy)
    response = await live_upload.registered_record_response(
        uid=request.uid,
        conversation_id=request.cid,
        content_id=request.content_id,
        paths=['synthetic'],
        source=request.source,
        client_device_id=request.device,
        loaded_conversation=case.conversation.get().to_dict(),
        audio_end_seconds=1700000060,
    )
    assert winner == [case.store.run(lambda tx: tx.get('content', key))]
    assert response.status_code == (409 if rotate_privacy else 202)
    if not rotate_privacy:
        assert json.loads(response.body)['job_id'] == case.canonical
        assert json.loads(response.body)['status'] == 'completed'
    legacy.assert_not_called()


@pytest.mark.asyncio
async def test_legacy_alias_transaction_retries_after_settlement_wins(duplicate_world, monkeypatch):
    from config.record_wal_duplicate import RECEIPT_FIELD
    from database.batch_pipeline_store import FirestoreTransaction
    from utils.sync.stage import collection_name

    case = duplicate_world
    request = case.request('legacy-loses')
    alias = case.user.collection(collection_name('sync_content_ledger')).document(request.content_id)
    client = case.store.client
    api = client._firestore_api
    commit_rpc = api.commit
    winner = {'dispatch_protocol': 'batch_v1', 'job_id': case.canonical, RECEIPT_FIELD: {'scope': 'synthetic'}}
    aborted, observed = [], []
    original_get = FirestoreTransaction.get

    def get(view, table, key):
        row = original_get(view, table, key)
        if (table, key) == ('content', f'{request.uid}/{request.content_id}'):
            observed.append(row)
        return row

    def interleave(*args, **kwargs):
        rpc = kwargs.get('request') or args[0]
        if not aborted and any(write.update.name.endswith('/' + alias.path) for write in rpc['writes']):
            assert observed == [{}, {}]
            # The emulator uses read locks. Release the losing transaction
            # before committing the competing write and reporting contention.
            api.rollback(
                request={'database': rpc['database'], 'transaction': rpc['transaction']},
                metadata=kwargs.get('metadata', ()),
                timeout=2,
                retry=None,
            )
            aborted.append(True)
            alias.set(winner)
            raise Aborted('synthetic competing settlement')
        return commit_rpc(*args, **kwargs)

    monkeypatch.setattr(FirestoreTransaction, 'get', get)
    monkeypatch.setattr(api, 'commit', interleave)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: case.store)
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setattr(live_upload, 'coverage_wait_memo_enabled', lambda: False)
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(live_upload, '_covered', lambda *_: True)
    legacy = Mock(side_effect=AssertionError('legacy status must not redrive a settled alias'))
    monkeypatch.setattr(live_upload, 'durable_status', legacy)
    response = await live_upload.registered_record_response(
        uid=request.uid,
        conversation_id=request.cid,
        content_id=request.content_id,
        paths=['synthetic'],
        source=request.source,
        client_device_id=request.device,
        loaded_conversation=case.conversation.get().to_dict(),
    )
    assert aborted == [True]
    assert observed == [{}, {}, winner]
    assert response.status_code == 503
    assert alias.get().to_dict() == winner
    legacy.assert_not_called()


def test_merge_removal_cannot_use_missing_source_as_durable_fence(duplicate_world):
    from google.api_core.exceptions import NotFound
    from database.record_audio import fence_record_audio_removal

    case = duplicate_world
    request = case.request('missing-source')
    case.conversation.delete()
    with pytest.raises(NotFound):
        fence_record_audio_removal(request.uid, request.cid, firestore_client=case.store.client)
    case.user.collection('deleted_conversations').document(case.cid).set({'reason': 'synthetic'})
    fence_record_audio_removal(request.uid, request.cid, firestore_client=case.store.client)
    assert not case.conversation.get().exists


def _prepare_retained_merge(case, other_id, monkeypatch):
    from database import conversation_merge_jobs as jobs

    monkeypatch.setattr(jobs, 'stop_quiet_checks_for_job', lambda *args, **kwargs: None)
    request = case.request('retained')
    other = case.user.collection('conversations').document(other_id)
    other.set({'status': 'completed', 'private_cloud_sync_enabled': True})
    admitted = jobs.admit(request.uid, [request.cid, other_id], False, firestore_client=case.store.client)
    assert admitted
    return jobs.claim(admitted['job_id'], firestore_client=case.store.client)


def _publish_retained_merge(case, job):
    from database import review_overlay_merge

    target_id = job['merge_target_id']
    case.user.collection('conversations').document(target_id).set(
        {'status': 'completed', 'private_cloud_sync_enabled': True}
    )
    assert review_overlay_merge.transfer(
        job['uid'],
        job['conversation_ids'],
        target_id,
        firestore_client=case.store.client,
        merge_job_id=job['job_id'],
        merge_lease_epoch=job['lease_epoch'],
    )
    return target_id


@pytest.mark.asyncio
@pytest.mark.parametrize('erase_end', ['original', 'successor'])
async def test_duplicate_replays_original_handle_through_preparation_and_two_merges(
    duplicate_world, monkeypatch, erase_end
):
    from config.record_wal_duplicate import MERGE_TARGET_FIELD, RETAINED_DONORS_FIELD
    from database import conversation_merge_jobs as jobs, conversation_tombstones
    from database import record_wal_duplicate as duplicate
    from database.record_audio import fence_record_audio_removal

    case = duplicate_world
    request = case.request('retained')
    old = case.attempt(request, files=case.files)
    assert case.attempt(request, files=case.files, expected=old.scope, placements=['a', 'b'], commit=True)
    first = _prepare_retained_merge(case, 'first-other', monkeypatch)

    # An interruption after the donor fence leaves the original readable and
    # refuses new settlements. Cleanup cannot run before publication.
    assert case.attempt(request).reply['job_id'] == case.canonical
    assert case.attempt(case.request('new-bundle'), files=case.files) is None
    from database.record_wal_merge import RetainedMergeDeferred

    with pytest.raises(RetainedMergeDeferred):
        fence_record_audio_removal(request.uid, request.cid, firestore_client=case.store.client)

    successor = _publish_retained_merge(case, first)
    assert fence_record_audio_removal(request.uid, request.cid, firestore_client=case.store.client)
    assert case.attempt(request).reply['job_id'] == case.canonical

    second_other = case.user.collection('conversations').document('second-other')
    second_other.set({'status': 'completed', 'private_cloud_sync_enabled': True})
    admitted = jobs.admit(request.uid, [successor, 'second-other'], False, firestore_client=case.store.client)
    assert admitted
    second = jobs.claim(admitted['job_id'], firestore_client=case.store.client)
    final_target = _publish_retained_merge(case, second)
    assert case.conversation.get().to_dict()[MERGE_TARGET_FIELD] == final_target
    assert case.user.collection('conversations').document(final_target).get().to_dict()[RETAINED_DONORS_FIELD] == [
        case.cid
    ]
    assert case.user.collection('conversations').document(successor).get().to_dict()['sync_merged_from'] == []
    monkeypatch.setenv('RECORD_WAL_DUPLICATE_PERCENT', '0')
    assert case.attempt(request).reply['job_id'] == case.canonical
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: case.store)
    legacy = Mock(side_effect=AssertionError('legacy poll would redrive'))
    monkeypatch.setattr(live_upload, 'durable_status', legacy)
    response = await live_upload.registered_record_response(
        uid=request.uid,
        conversation_id=request.cid,
        content_id=request.content_id,
        paths=['synthetic'],
        source=request.source,
        client_device_id=request.device,
        loaded_conversation=case.conversation.get().to_dict(),
    )
    assert isinstance(response, live_upload.JSONResponse)
    assert response.status_code == 202
    assert json.loads(bytes(response.body))['job_id'] == case.canonical
    legacy.assert_not_called()
    assert duplicate.terminal_status(case.store, request.uid, case.canonical)[1]['status'] == 'completed'

    erased = case.cid if erase_end == 'original' else final_target
    conversation_tombstones.accept_deletion(
        request.uid, erased, firestore_client=case.store.client, legal_hold_deferred=True
    )
    with pytest.raises(BatchPrivacyBlocked):
        case.attempt(request)
    with pytest.raises(BatchPrivacyBlocked):
        duplicate.terminal_status(case.store, request.uid, case.canonical)
    if erase_end == 'successor':
        from database.conversation_batch_purge_jobs import erasure_job_ref

        owed = erasure_job_ref(case.store.client, request.uid, final_target).get().to_dict()
        assert owed['audio_source_ids'] == [case.cid]


def test_erase_after_merge_preparation_blocks_publication(duplicate_world, monkeypatch):
    from config.record_wal_duplicate import MERGE_TARGET_FIELD
    from database.review_store import ReviewConflict
    from database import conversation_tombstones

    case = duplicate_world
    request = case.request('retained')
    old = case.attempt(request, files=case.files)
    assert case.attempt(request, files=case.files, expected=old.scope, placements=['a', 'b'], commit=True)
    prepared = _prepare_retained_merge(case, 'other', monkeypatch)
    conversation_tombstones.accept_deletion(
        request.uid, request.cid, firestore_client=case.store.client, legal_hold_deferred=True
    )
    with pytest.raises(ReviewConflict, match='Merge source unavailable'):
        _publish_retained_merge(case, prepared)
    assert MERGE_TARGET_FIELD not in case.conversation.get().to_dict()


def test_retained_merge_admit_defers_above_limit_without_changing_donors(duplicate_world, monkeypatch):
    from config.record_wal_duplicate import MERGE_PLAN_FIELD, SETTLED_FIELD
    from database import conversation_merge_jobs as jobs

    case = duplicate_world
    request = case.request('limit')
    monkeypatch.setattr(jobs, 'stop_quiet_checks_for_job', lambda *args, **kwargs: None)
    refs = [case.user.collection('conversations').document(f'source-{number:02}') for number in range(17)]
    for ref in refs:
        ref.set({'status': 'completed', SETTLED_FIELD: True})
    assert jobs.admit(request.uid, [ref.id for ref in refs], False, firestore_client=case.store.client) is None
    assert all(ref.get().to_dict()['status'] == 'completed' for ref in refs)
    admitted = jobs.admit(request.uid, [ref.id for ref in refs[:16]], False, firestore_client=case.store.client)
    assert admitted and len(admitted[MERGE_PLAN_FIELD]) == 16
    claimed = jobs.claim(admitted['job_id'], firestore_client=case.store.client)
    target = _publish_retained_merge(case, claimed)
    row = case.user.collection('conversations').document(target).get().to_dict()
    assert row['sync_merged_from'] == [ref.id for ref in refs[:16]]


def test_retained_merge_with_custom_stt_defers_before_claiming_sources(duplicate_world):
    from config.record_wal_duplicate import SETTLED_FIELD
    from database import conversation_merge_jobs as jobs

    case = duplicate_world
    request = case.request('custom-stt')
    case.conversation.update({SETTLED_FIELD: True})
    custom = case.user.collection('conversations').document('custom')
    custom.set({'status': 'completed', 'uses_custom_stt': True})
    before = [ref.get().to_dict() for ref in (case.conversation, custom)]
    assert jobs.admit(request.uid, [case.cid, custom.id], False, firestore_client=case.store.client) is None
    assert [ref.get().to_dict() for ref in (case.conversation, custom)] == before


def test_merge_preparation_wins_against_uncommitted_settlement(duplicate_world, monkeypatch):
    case = duplicate_world
    request = case.request('retained')
    old = case.attempt(request, files=case.files)
    _prepare_retained_merge(case, 'other', monkeypatch)
    assert case.attempt(request, files=case.files, expected=old.scope, placements=['a', 'b'], commit=True) is None
    assert case.attempt(request) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'partial', 'deleted', 'revision', 'repin', 'byok', 'missing_file'])
async def test_external_replay_checks_exact_receipt_without_admission(duplicate_world, monkeypatch, change):
    from database.batch_engine_pin import EnginePin, owner_reference

    case = duplicate_world
    request = case.request('replay')
    prepared = case.attempt(request, files=case.files)
    saved = case.attempt(request, files=case.files, expected=prepared.scope, placements=['a', 'b'], commit=True)
    owner = owner_reference(case.store, request.uid)
    pin = {'batch_engine': 'go', 'batch_engine_epoch': 3, 'go_batch_external': True}
    owner.set(pin)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: case.store)
    unexpected = Mock(side_effect=AssertionError('replay attempted new custody'))
    # These proofs belong to the Go replay: stand in for its record's native_record fence.
    monkeypatch.setattr(live_upload, '_go_recording', lambda *a: True)
    monkeypatch.setattr(live_upload.record_wal_duplicate, 'evaluate', unexpected)
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff', unexpected)
    proof = live_upload.record_wal_duplicate.replay

    async def race(*args):
        result = await proof(*args)
        if change == 'deleted':
            case.conversation.update({'deleted': True})
        if change == 'revision':
            case.conversation.update({'record_upload_revision': 8})
        if change == 'repin':
            owner.update({'batch_engine_epoch': 4})
        return result

    monkeypatch.setattr(live_upload.record_wal_duplicate, 'replay', race)
    if change == 'missing_file':
        case.intake.parent.document('wal_duplicate_' + saved.file_ids[-1]).delete()
    if change == 'byok':
        case.user.update({'byok': {'active': True}})
    args = dict(
        uid=request.uid,
        conversation_id=request.cid,
        content_id=request.content_id,
        paths=['one'] if change == 'partial' else ['one', 'two'],
        source=request.source,
        client_device_id=request.device,
        loaded_conversation=case.conversation.get().to_dict(),
        before_coverage=unexpected,
        replay_pin=EnginePin('go', 3),
    )
    response = await live_upload.registered_record_response(**args)
    if change == 'none':
        assert response.status_code == 202
        assert json.loads(response.body)['job_id'] == case.canonical
        # A lost reply must converge on precisely the same handle, even after the gate rolls back.
        assert (await live_upload.registered_record_response(**args)).body == response.body
    else:
        assert response.status_code == 503
        assert json.loads(response.body)['code'] == 'record_capture_pending'
        assert response.headers['retry-after'].endswith(' GMT')
    unexpected.assert_not_called()
    assert owner.get().to_dict() == {**pin, 'batch_engine_epoch': 4 if change == 'repin' else 3}


@pytest.mark.asyncio
@pytest.mark.parametrize('partial', [False, True])
async def test_external_replay_requires_every_accepted_original(world, monkeypatch, partial):
    from database.batch_engine_pin import EnginePin, owner_reference

    client, namespace, uid, cid, conversation, files, begin, originals = world
    store = FirestoreStore(namespace, firestore_client=client)
    fence = begin()
    committed = handoff.commit(client, namespace, fence, originals(fence))
    if partial:
        handoff.intake_collection(client, namespace).document('wal_file_' + fence['files'][1]['file_id']).delete()
    owner_reference(store, uid).set({'batch_engine': 'go', 'batch_engine_epoch': 2, 'go_batch_external': True})
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    # These proofs belong to the Go replay: stand in for its record's native_record fence.
    monkeypatch.setattr(live_upload, '_go_recording', lambda *a: True)
    monkeypatch.setattr(live_upload.record_wal_handoff, 'inspect_files', lambda paths: files)
    response = await live_upload.registered_record_response(
        uid=uid,
        conversation_id=cid,
        content_id='held',
        paths=['a', 'b'],
        source='omi',
        client_device_id='synthetic-device',
        loaded_conversation=conversation.get().to_dict(),
        replay_pin=EnginePin('go', 2),
    )
    if partial:
        assert response.status_code == 503 and response.headers['retry-after'].endswith(' GMT')
    else:
        assert response.status_code == 202
        assert json.loads(response.body)['job_id'] == committed['job_id']
    assert conversation.get().to_dict()['record_upload_revision'] == 8


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['alias', 'missing', 'wrong_device', 'wrong_source', 'recovery', 'go', 'go_mismatch'])
async def test_external_replay_respects_record_authority_and_recovery(duplicate_world, monkeypatch, kind):
    from database.batch_engine_pin import EnginePin, owner_reference

    case = duplicate_world
    request = case.request('original')
    uid, cid = request.uid, request.cid
    owner_reference(case.store, uid).set({'batch_engine': 'go', 'batch_engine_epoch': 2, 'go_batch_external': True})
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: case.store)
    # These proofs belong to the Go replay: stand in for its record's native_record fence.
    monkeypatch.setattr(live_upload, '_go_recording', lambda *a: True)
    forbidden = Mock(side_effect=AssertionError('new admission or mutable poll'))
    monkeypatch.setattr(live_upload, 'durable_status', forbidden)
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff', forbidden)
    handle = 'bp_go_' + 'b' * 64
    if kind.startswith('go'):
        receipt = {'engine': 'go', 'status': 'go_session_receipt', 'job_id': handle, 'engine_epoch': 1}
        receipt.update(record_content_id=case.canonical[3:], privacy_generation=0)
        monkeypatch.setattr(
            live_upload.go_session,
            'status',
            lambda *_: dict(
                job_id=handle,
                status='completed',
                total_files=1 if kind == 'go' else 2,
                total_segments=1,
                poll_after_ms=0,
                lane='fresh',
            ),
        )
    else:
        receipt = {'dispatch_protocol': 'batch_v1', 'record_content_id': case.canonical[3:], 'job_id': case.canonical}
    key = f'{uid}/original'
    if kind not in ('missing', 'recovery'):
        case.store.run(lambda tx: tx.put('content', key, receipt))
    grant = Mock(return_value=True)
    monkeypatch.setattr(live_upload, 'verify_coverage_recovery_handle', grant)
    response = await live_upload.registered_record_response(
        uid=uid,
        conversation_id=cid,
        content_id='original',
        paths=['one'],
        source='other' if kind == 'wrong_source' else request.source,
        client_device_id='other' if kind == 'wrong_device' else request.device,
        loaded_conversation=case.conversation.get().to_dict(),
        before_coverage=forbidden,
        replay_pin=EnginePin('go', 2),
        coverage_recovery_handle='grant' if kind == 'recovery' else None,
    )
    if kind in ('alias', 'go'):
        assert response.status_code == 202
        assert json.loads(response.body)['job_id'] == (handle if kind == 'go' else case.canonical)
    else:
        assert response.status_code == 503 and response.headers['retry-after'].endswith(' GMT')
    if kind == 'recovery':
        grant.assert_called_once_with('grant', uid, request.device, cid, 'original')
        assert response.coverage_wait_conversation == cid
        assert live_upload.RECOVERY_HEADER not in response.headers
        assert not case.store.run(lambda tx: tx.get('content', key))
    forbidden.assert_not_called()


# ``device_changed``: the same custody for a copy saved after the phone's id changed (SCA-9435).
@pytest.mark.parametrize('device_changed', [False, True])
@pytest.mark.parametrize(
    'erase',
    [
        'account',
        'conversation',
        'manual',
        'projected',
        'late_slot',
        'late_slot_reload',
        'late_slot_delete',
        'retiring',
        'abandoned',
    ],
)
def test_original_receipt_survives_retries_and_late_write_is_swept(world, monkeypatch, tmp_path, erase, device_changed):
    from config.record_wal_duplicate import DEVICE_ORIGINAL_FIELD, DEVICE_ORIGINAL_IDS_FIELD
    from database import conversations_v3

    if device_changed and erase == 'projected':
        pytest.skip('a copy saved after an id change is never published')
    from utils.batch_pipeline.record_wal_original import Original, ORIGINAL_FIELD, ORIGINAL_IDS_FIELD
    import hashlib

    client, namespace, uid, cid, conversation, files, _, _ = world
    store = FirestoreStore(namespace, firestore_client=client)
    for key in ('RECORD_WAL_ROLLOVER_S1_OWNER_KEY', 'RECORD_WAL_RETAIN_ORIGINAL_OWNER_KEY'):
        monkeypatch.setenv(key, privacy_owner_key(uid))
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '10')
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'synthetic-wal-private')
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'synthetic-wal-private')
    objects = LocalStorageClient(tmp_path)
    bucket = objects.bucket('synthetic-wal-private')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: objects)
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *_: False)
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: objects)
    monkeypatch.setattr(record_wal_erasure, 'create_storage_client', lambda: objects)
    monkeypatch.setattr(conversation_purge, 'NAMESPACES', (namespace,))
    monkeypatch.setattr(conversation_purge, 'purge_jobstore_owner', lambda *_: None)
    from utils.other.record_wal_readback import retained_original, _destination
    from google.api_core.exceptions import PreconditionFailed, NotFound

    raw = (bytes([2, 0, 0, 0, 248, 1])) * 10
    entry = dict(files[0], codec='opus', sample_count=3200, size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    if erase == 'projected':
        card = conversation.parent.document('visible')
        card.set(
            dict(
                id=card.id,
                status='completed',
                v3_derived=True,
                v3_recording_ids=[cid],
                recording_pieces=[{'recording_id': cid}],
            )
        )
        conversation.update(dict(id=cid, status='completed', recording=True, claims=[{'conversation_id': card.id}]))
    upload = {'client_device_id': 'synthetic-new-device'} if device_changed else None
    item = Original(uid, cid, 0, 'standard', entry, {}, lambda view, reserved: True, upload=upload)
    index = DEVICE_ORIGINAL_IDS_FIELD if device_changed else ORIGINAL_IDS_FIELD
    counter = DEVICE_ORIGINAL_FIELD if device_changed else ORIGINAL_FIELD
    from utils.batch_pipeline.record_wal_slots import slot_checkpoint

    checkpoint = client.collection(namespace + '_control').document(slot_checkpoint('synthetic-wal-private'))
    checkpoint.delete()
    rows = [item.transaction(store), item.transaction(store)]
    assert checkpoint.get().to_dict()['next_scan'] > time.time()
    assert capacity.sample(client)['files'] == 1
    _, path = _destination(rows[0])
    if erase.startswith('late_slot'):
        # The empty create arrives only after erasure removed its reservation.
        create = local_storage.LocalBlob.upload_from_string

        def delayed(blob, data, **opts):
            assert not data
            purge.purge_batch_owner(uid, namespaces=(namespace,), firestore_client=client)
            return create(blob, data, **opts)

        monkeypatch.setattr(local_storage.LocalBlob, 'upload_from_string', delayed)
        with monkeypatch.context() as patch:
            if erase != 'late_slot':

                def unavailable(*a, **kw):
                    raise TimeoutError()

                patch.setattr(local_storage.LocalBlob, erase.split('_')[-1], unavailable)
            with pytest.raises((handoff.HandoffConflict, TimeoutError)):
                item.archive(store, rows[0], raw)
        if erase != 'late_slot':
            from contextlib import nullcontext
            from types import SimpleNamespace
            from utils.batch_pipeline.record_wal_slots import sweep_slots

            assert bucket.blob(path).size == 0

            # Local storage has no page iterator or creation time.
            def listing(bucket, **kwargs):
                assert kwargs['versions'] and kwargs['page_size'] == 128
                orphan = bucket.blob(path)
                orphan.time_created = datetime.now(timezone.utc)
                return SimpleNamespace(pages=iter([[orphan]]), next_page_token=None)

            with monkeypatch.context() as patch:
                patch.setattr(local_storage.LocalBucket, 'list_blobs', listing)
                patch.setattr(storage, 'destructive_operation_gate', lambda *a, **kw: nullcontext())
                sweep_slots(store, datetime.fromtimestamp(time.time() + 1900, timezone.utc))
        assert not list(bucket.list_blobs(prefix=f'record-wal/{uid}/'))
        assert capacity.sample(client) == {'bytes': 0, 'files': 0}
        return

    if erase in ('retiring', 'abandoned'):
        from utils.batch_pipeline.record_wal_cleanup import discard, reap_originals

        retained_original(rows[0], raw, lambda: None)
        client.collection('users').document(uid).update({'private_cloud_sync_enabled': False})
        monkeypatch.delenv('RECORD_WAL_RETAIN_ORIGINAL_OWNER_KEY')
        if erase == 'retiring':
            with monkeypatch.context() as patch:

                def unavailable(*args, **kwargs):
                    raise TimeoutError()

                patch.setattr(local_storage.LocalBlob, 'delete', unavailable)
                with pytest.raises(TimeoutError):
                    discard(store, rows[0])
        assert capacity.sample(client)['files'] == 1
        assert list(bucket.list_blobs(prefix=f'record-wal/{uid}/'))
        due = datetime.fromtimestamp(time.time() + 1900, timezone.utc)
        reap_originals(store, due)
        reap_originals(store, due)
        assert not list(bucket.list_blobs(prefix=f'record-wal/{uid}/'))
        assert not list(handoff.intake_collection(client, namespace).stream())
        assert capacity.sample(client) == {'bytes': 0, 'files': 0}
        assert counter not in conversation.get().to_dict()
        assert index not in conversation.get().to_dict()
        return
    slot = bucket.blob(path)
    slot.metadata = {'wal_slot': rows[0]['reservation_id']}
    slot.upload_from_string(b'', if_generation_match=0)
    generation = slot.generation
    if erase in ('manual', 'projected'):
        retained_original(rows[0], raw, lambda: None)
        with ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(pool.map(lambda row: item.archive(store, row, raw), rows))
        assert answers[0] == answers[1]
        assert conversation.get().to_dict()[index] == [answers[0]['job_id']]
        if erase == 'projected':
            assert handoff.published_ids(card.get().to_dict()) == [answers[0]['job_id']]
            assert handoff.published_ids(conversation.get().to_dict()) == []
            merged = conversation.parent.document('merged')
            merged.set({'id': merged.id})
            with pytest.raises(conversations_v3.Conflict, match='merge_original_unavailable'):
                conversations_v3.transfer_claims(
                    uid, [card.get().to_dict()], {'id': merged.id}, firestore_client=client
                )
            assert conversation.get().to_dict()['claims'] == [{'conversation_id': card.id}]
            assert 'v3_claims_transferred_to' not in card.get().to_dict()
            card.parent.parent.collection('deleted_conversations').document(card.id).set({'deleted': True})
            with pytest.raises((handoff.BatchPrivacyBlocked, handoff.HandoffConflict)):
                item.transaction(store)
            card.update(
                dict(
                    started_at=datetime.fromtimestamp(1700000000, timezone.utc),
                    finished_at=datetime.fromtimestamp(1700000001, timezone.utc),
                )
            )
            conversations_v3.release_claims(uid, card.get().to_dict(), firestore_client=client)
            assert conversation.get().to_dict()['deleted_spans'][0]['conversation_id'] == card.id
            assert conversation.get().to_dict()['v3_audio_purge_pending']
            erase = 'manual'
        assert capacity.sample(client)['files'] == 0
        conversation.update(dict(status='completed', recording=True, v3_audio_purge_pending=True))
        assert conversations_v3.claim_audio_purge(uid, cid, firestore_client=client).intakes == 'inline'
        assert counter not in conversation.get().to_dict()
        assert index not in conversation.get().to_dict()
    elif erase == 'conversation':
        client.collection('users').document(uid).collection('deleted_conversations').document(cid).set(
            {'deleted': True}
        )
    if erase == 'conversation':
        progress = SyntheticProgress()

        def sweep():
            conversation_purge.purge_conversation(uid, cid, progress, firestore_client=client)

    else:

        def sweep():
            purge.purge_batch_owner(
                uid,
                conversation_id=cid if erase == 'manual' else None,
                namespaces=(namespace,),
                firestore_client=client,
            )

    sweep()
    with pytest.raises((PreconditionFailed, NotFound)):
        bucket.blob(path).upload_from_string(raw, if_generation_match=generation)
    assert not list(bucket.list_blobs(prefix=f'record-wal/{uid}/'))
    assert not list(handoff.intake_collection(client, namespace).stream())
    assert capacity.sample(client) == {'bytes': 0, 'files': 0}


def wal_view(store, body):
    return store.run_read_only(body, deadline=time.monotonic() + 20)


def minutes(count):
    return datetime.fromtimestamp(1700000000 + 60 * count, timezone.utc)


def test_a_time_another_recording_may_have_held_is_found_by_the_real_queries(world):
    """SCA-9435: the lineage and deletion queries behind a copy saved outside its recording's own times."""
    from database.recording_time_owner import held_by_another

    client, namespace, uid, cid, conversation, _, _, _ = world
    store = FirestoreStore(namespace, firestore_client=client)
    entry = dict(capture_start=1700000000.0 + 600, sample_count=16000 * 60, sample_rate=16000)
    origin = dict(external_data={'recording_origin_id': 'session'})
    conversation.update(dict(origin, started_at=minutes(5), finished_at=minutes(20)))

    def held():
        return wal_view(store, lambda view: held_by_another(view, uid, cid, 'session', [entry], since=1700000000.0))

    assert not held()
    neighbor = conversation.parent.document('neighbor')
    for start, end, expected in ((0, 9, False), (12, 30, False), (0, 10, True), (10.5, 30, True)):
        neighbor.set(dict(origin, started_at=minutes(start), finished_at=minutes(end)))
        assert held() is expected, (start, end)
    neighbor.set(dict(external_data={'recording_origin_id': 'other'}, started_at=minutes(0), finished_at=minutes(30)))
    assert not held()
    # Deleting a recording removes its row, so only the deletion record can speak for it.
    neighbor.delete()
    deleted = client.collection('users').document(uid).collection('deleted_conversations').document('neighbor')
    for fields, expected in (
        (dict(started_at=minutes(3)), True),
        (dict(created_at=minutes(3)), True),
        (dict(started_at=minutes(-30)), False),
        (dict(started_at=minutes(30)), False),
        ({}, True),
    ):
        deleted.set(dict(fields, deleted_at=minutes(600)))
        assert held() is expected, fields

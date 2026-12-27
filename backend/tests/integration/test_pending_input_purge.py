"""An unprocessed input can have a destination separate from its own conversation."""

import time

import pytest

from config.policy import BatchUnitPolicy
from database import batch_pipeline_conversation_purge as resumed, batch_pipeline_purge as immediate
from database.batch_pipeline_intake import admit
from database.batch_pipeline_store import FirestoreStore
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401
from tests.unit.test_conversation_purge_artifact_union import _Progress
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.sync.capture import chunk_identity

pytestmark = pytest.mark.integration
NS = 'batch_pipeline_test_pending_input'
STATES = ('ready', 'retry', 'leased', 'allowance_held', 'target_held', 'quarantine_parked', 'future_state')


def prepare(p, state, calculated=False):
    user = p.client.collection('users').document(p.uid)
    user.collection('conversations').document('own').set({'id': 'own', 'status': 'completed'})
    other = chunk_identity(p.uid, 'omi', None, False, 0) if calculated else 'destination'
    item = WorkItem(
        'piece', p.uid, 0, 'gs://synthetic/piece', 30, Priority.DEEP, conversation_id='own', privacy_generation=0
    )
    binding = ProjectionBinding(
        p.uid, 'ticket', 'content', ('piece',), target_conversation_id='own' if calculated else other
    )
    admit(
        FirestoreStore(NS, firestore_client=p.client),
        [item],
        binding,
        0,
        namespace=NS,
        policy=BatchUnitPolicy(batch_enabled=True),
        intake={
            'owner_id': p.uid,
            'owner_key': p.key,
            'conversation_id': 'own',
            'segment_ids': ['piece'],
            'lane': 'backfill',
        },
    )
    job = p.client.collection(NS + '_jobs').document('piece')
    receipt = p.client.collection(NS + '_intakes').document('ticket')
    if state != 'ready':
        job.update(
            {
                'state': state,
                'merge_pending': False,
                'token': 'busy' if state == 'leased' else '',
                'lease_until': time.time() + 300 if state == 'leased' else 0,
            }
        )
    audio = p.client.collection(NS + '_artifacts').document('audio')
    audio.set(
        {
            'owner_id': p.uid,
            'owner_key': p.key,
            'segment_id': 'piece',
            'kind': 'audio',
            'uri': item.audio_uri,
            'conversation_ids': ['own', other],
        }
    )
    return other, (job, audio, receipt)


@pytest.fixture
def purge(plane, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(resumed, 'NAMESPACES', (NS,))
    for module in (immediate, resumed):
        monkeypatch.setattr(module, 'purge_jobstore_owner', lambda *_: 0)

    def run(cid, path, journal=('piece',)):
        removed = []

        def record(owner, uri):
            assert owner == plane.uid
            removed.append(uri)

        if cid is not None:
            plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').set({'conversation_id': cid})
        if path == 'immediate':
            immediate.purge_batch_owner(
                plane.uid, conversation_id=cid, namespaces=(NS,), firestore_client=plane.client, delete_uri=record
            )
        else:
            progress = (
                _Progress() if path == 'fresh' else _Progress(position={'ns': 0, 'phase': path}, journal={NS: journal})
            )
            resumed.purge_conversation(plane.uid, cid, progress, firestore_client=plane.client, delete_uri=record)
            assert not progress.segments(NS)
        return removed

    return run


@pytest.mark.parametrize('path', ['immediate', 'fresh', 'dependents', 'segments'])
@pytest.mark.parametrize('state', STATES)
@pytest.mark.parametrize('calculated', [False, True])
def test_only_an_original_delete_takes_pending_input(plane, purge, path, state, calculated):
    other, refs = prepare(plane, state, calculated)
    before = [ref.get().to_dict() for ref in refs]
    assert all(before)
    assert not purge(other, path)
    assert [ref.get().to_dict() for ref in refs] == before
    assert before[0]['audio_uri'] in purge('own', 'immediate' if path == 'immediate' else 'fresh')
    assert not any(ref.get().exists for ref in refs)


@pytest.mark.parametrize('state', STATES)
def test_account_purge_still_owns_every_input(plane, purge, state):
    _, refs = prepare(plane, state)
    assert refs[0].get().get('audio_uri') in purge(None, 'immediate')
    assert not any(ref.get().exists for ref in refs)


@pytest.mark.parametrize('path', ['immediate', 'fresh', 'dependents'])
@pytest.mark.parametrize(
    'reason', ['source', 'stored_result', 'deleted', 'discarded', 'merged', 'removed', 'tombstone']
)
def test_no_exception_for_a_source_finished_input_or_missing_original(plane, purge, path, reason):
    other, (job, audio, _) = prepare(plane, 'retry')
    own = plane.client.document(f'users/{plane.uid}/conversations/own')
    if reason == 'source':
        job.update({'capture_source_conversation_id': other})
    elif reason == 'stored_result':
        job.update({'result': {'result_uri': 'gs://synthetic/result'}})
    elif reason == 'removed':
        own.delete()
    elif reason == 'tombstone':
        plane.client.document(f'users/{plane.uid}/deleted_conversations/own').set({'deleted': True})
    else:
        own.update({'sync_merged_into': 'another'} if reason == 'merged' else {reason: True})
    assert job.get().get('audio_uri') in purge(other, path)
    assert not job.get().exists and not audio.get().exists


@pytest.mark.parametrize('path', ['immediate', 'fresh', 'dependents'])
def test_shared_receipt_keeps_only_the_independent_pending_piece(plane, purge, path):
    other, (job, audio, receipt) = prepare(plane, 'target_held')
    removed = job.parent.document('sibling')
    removed.set(
        {
            **job.get().to_dict(),
            'segment_id': 'sibling',
            'conversation_id': other,
            'audio_uri': 'gs://synthetic/sibling',
        }
    )
    receipt.update({'segment_ids': ['piece', 'sibling'], 'total_audio_seconds': 60})
    deleted = purge(other, path, journal=('piece', 'sibling'))
    assert deleted == ['gs://synthetic/sibling']
    assert not removed.get().exists and audio.get().exists and job.get().exists
    assert receipt.get().get('segment_ids') == ['piece']
    assert receipt.get().get('total_audio_seconds') == 30


@pytest.mark.parametrize('path', ['immediate', 'fresh', 'dependents'])
def test_repaired_input_survives_destination_purge(plane, purge, monkeypatch, tmp_path, path):
    from database.batch_pipeline_staging import artifact_id
    from tests.integration.test_conversation_batch_purge_emulator import _conversation, _stage_reupload
    from utils.batch_pipeline.artifact_policy import create_artifact_store
    from utils.batch_pipeline.retention import delete_batch_object
    from utils.other.local_storage import LocalStorageClient

    ns = 'batch_pipeline_dev'
    monkeypatch.setattr(resumed, 'NAMESPACES', (ns,))
    bucket = 'synthetic-late-batch'
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    storage = LocalStorageClient(tmp_path / 'repair')
    store = FirestoreStore(ns, firestore_client=plane.client)
    artifacts = create_artifact_store(store, storage, bucket, b'x' * 32)
    _conversation(plane, 'own')
    _conversation(plane, 'destination')
    item = WorkItem(
        'piece',
        plane.uid,
        100,
        'gs://synthetic/unset#1',
        1,
        Priority.FRESH,
        conversation_id='own',
        privacy_generation=0,
    )
    binding = ProjectionBinding(plane.uid, 'ticket', 'content', ('piece',), target_conversation_id='destination')
    uri, retire = _stage_reupload(store, artifacts, item, binding, time.time())
    retire()
    job = plane.client.collection(ns + '_jobs').document('piece')
    receipt = plane.client.collection(ns + '_artifacts').document(artifact_id('piece', uri))
    address, _, generation = uri.partition('#')
    blob = storage.bucket(bucket).blob(address.removeprefix(f'gs://{bucket}/'))
    assert generation and job.get().get('audio_uri') == uri
    assert receipt.get().get('uri') == address and 'destination' in receipt.get().get('conversation_ids')
    assert blob.exists()

    def delete(owner, address):
        return delete_batch_object(owner, address, storage_client=storage)

    plane.client.document(f'users/{plane.uid}/deleted_conversations/destination').set(
        {'conversation_id': 'destination'}
    )
    if path == 'immediate':
        immediate.purge_batch_owner(
            plane.uid, conversation_id='destination', namespaces=(ns,), firestore_client=plane.client, delete_uri=delete
        )
    else:
        progress = (
            _Progress() if path == 'fresh' else _Progress(position={'ns': 0, 'phase': path}, journal={ns: ['piece']})
        )
        resumed.purge_conversation(plane.uid, 'destination', progress, firestore_client=plane.client, delete_uri=delete)
    assert job.get().exists and blob.exists() and receipt.get().exists


@pytest.mark.parametrize(
    'path,fallback',
    [('immediate', False), ('fresh', False), ('dependents', False), ('immediate', True), ('parked', True)],
)
@pytest.mark.parametrize('other_uri', ['gs://synthetic/second', 'gs://synthetic/piece#2'])
def test_each_attempt_has_its_own_attachment(plane, purge, path, other_uri, fallback, monkeypatch):
    from google.cloud import firestore

    monkeypatch.setenv('CONVERSATION_PURGE_ARTIFACT_UNION_SCAN_ENABLED', 'false')
    other, (job, audio, _) = prepare(plane, 'target_held')
    job.update({'audio_uri': 'gs://synthetic/piece#1'})
    audio.update({'uri': 'gs://synthetic/piece#1'})
    if fallback:
        audio.update({'owner_key': firestore.DELETE_FIELD})
    second = audio.parent.document('second')
    second.set({**audio.get().to_dict(), 'uri': other_uri, 'conversation_ids': [other]})
    assert purge(other, path) == [other_uri]
    assert not second.get().exists and audio.get().exists and job.get().exists


@pytest.mark.parametrize('path', ['immediate', 'fresh', 'dependents'])
def test_stored_result_disqualifies_an_apparently_pending_job(plane, purge, path):
    other, (job, audio, _) = prepare(plane, 'retry')
    result = plane.client.collection(NS + '_results').document('piece')
    result.set(
        {
            'owner_id': plane.uid,
            'owner_key': plane.key,
            'segment_id': 'piece',
            'previous_segment_id': 'prior',
            'projection_state': 'pending',
        }
    )
    assert job.get().get('audio_uri') in purge(other, path)
    assert not job.get().exists and not audio.get().exists
    assert result.get().get('projection_state') == 'erased'


def test_recording_erasure_revokes_target_held_input(plane, purge):
    from google.cloud import firestore

    _, (job, audio, _) = prepare(plane, 'target_held')
    receipt = audio.get()

    @firestore.transactional
    def revoke(transaction):
        immediate.retire_recording_audio_job(plane.client, NS, transaction, receipt, job.id, receipt.get('uri'), 123)

    revoke(plane.client.transaction())
    row = job.get().to_dict()
    assert row['state'] == 'privacy_blocked' and row['audio_erased_at'] == 123
    assert not row['merge_pending']


@pytest.mark.parametrize('survivors', [0, 127, 128])
def test_resumed_intake_advances_within_one_unit(plane, purge, monkeypatch, survivors):
    from contextlib import contextmanager

    from google.cloud import firestore

    from database import legal_holds, rpc_deadline

    other, (job, _, intake) = prepare(plane, 'retry')
    ids = [f'unit-{i}' for i in range(128)]
    seed = job.get().to_dict()
    batch = plane.client.batch()
    for idx, sid in enumerate(ids):
        batch.set(
            job.parent.document(sid),
            {**seed, 'segment_id': sid, 'conversation_id': 'own' if idx < survivors else other},
        )
    batch.update(intake, {'segment_ids': ids, 'conversation_id': None})
    batch.set(plane.client.document(f'users/{plane.uid}/deleted_conversations/{other}'), {'conversation_id': other})
    batch.commit()
    now = [0.0]
    batches = []
    monkeypatch.setattr(rpc_deadline, 'now', lambda: now[0])

    def timed(method):
        def call(*args, **kwargs):
            if rpc_deadline.current() is not None:
                now[0] += 0.025
                if method == original_batch_get:
                    batches.append(kwargs.get('transaction'))
            return method(*args, **kwargs)

        return call

    monkeypatch.setattr(firestore.DocumentReference, 'get', timed(firestore.DocumentReference.get))
    original_batch_get = plane.client.get_all
    monkeypatch.setattr(plane.client, 'get_all', timed(original_batch_get))

    class Budget(_Progress):
        @contextmanager
        def unit(self):
            with rpc_deadline.rpc_deadline(now[0] + legal_holds.UNIT_BODY_SECONDS), super().unit() as authority:
                yield authority

        def expired(self):
            return bool(self.marks)

    progress = Budget(position={'ns': 0, 'phase': 'dependents', 'table': 2}, journal={NS: ids})
    with pytest.raises(resumed.PurgeCheckpointed):
        resumed.purge_conversation(
            plane.uid, other, progress, firestore_client=plane.client, delete_uri=lambda *_: None
        )
    assert progress.position['after'] == intake.id
    assert now[0] < legal_holds.UNIT_BODY_SECONDS
    assert batches and batches[0] is not None and all(tx is batches[0] for tx in batches)
    saved = intake.get()
    assert saved.exists == bool(survivors)
    if survivors:
        assert saved.get('segment_ids') == ids[:survivors]
        if survivors < len(ids):
            assert saved.get('total_audio_seconds') == survivors * 30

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
@pytest.mark.parametrize('reason', ['source', 'stored_result', 'discarded', 'merged', 'removed', 'tombstone'])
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
        own.update({'sync_merged_into': 'another'} if reason == 'merged' else {'discarded': True})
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

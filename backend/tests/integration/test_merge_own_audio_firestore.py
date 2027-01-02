"""Two merges in a row through the admitted merge job on a loopback Firestore: no source audio is lost.

Admission, lease, merge, correction seal, claim transfer, source retraction, erasure and playback assembly are
real. Objects live in the local storage adapter; vectors, search and push delivery are off.
"""

import asyncio
import os
from uuid import uuid4

import pytest

from database import conversation_batch_purge_jobs, conversation_merge_jobs, conversation_tombstones, conversations
from database import go_conversation_purge, sync_bridges
from database._client import get_firestore_client
from tests.unit.test_merge_own_audio import RATE, CaptureSegment, Storage, World
from utils import cloud_tasks, notification_dispatch
from utils.batch_pipeline import record_wal_erasure
from utils.conversations import merge_conversations as merge
from utils.conversations import merge_conversations_job as coordinator
from utils.other import storage
from utils.sync import playback

pytestmark = pytest.mark.integration


class FirestoreWorld(World):
    def __init__(self, client, uid):
        super().__init__(client, uid)
        self.documents = get_firestore_client().collection('users').document(uid).collection('conversations')

    def seed(self):
        for cid, row in self.rows.items():
            text = [{'id': f'{cid}-line', 'text': f'Synthetic line {cid}.', 'start': 0, 'end': 5, 'is_user': True}]
            self.documents.document(cid).set({**row, 'transcript_segments': text})
        self.rows.clear()

    def merge(self, *sources):
        job = conversation_merge_jobs.admit(self.uid, list(sources), False)
        assert job
        assert asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation'])) == 'completed'
        assert not any(self.documents.document(cid).get().exists for cid in sources)
        return job['merge_target_id']


@pytest.fixture
def world(monkeypatch, tmp_path):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires a loopback Firestore emulator')
    for name in ('BUCKET_CANONICAL_AUDIO', 'BUCKET_AUDIO_DERIVED'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')  # Which upload links to read.
    client = Storage(tmp_path / 'objects')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(merge, '_get_storage_client', lambda: client)
    monkeypatch.setattr(record_wal_erasure, 'create_storage_client', lambda: client)
    monkeypatch.setattr(playback, 'AudioSegment', CaptureSegment)
    monkeypatch.setattr(playback, 'AUDIO_SAMPLE_RATE', RATE)
    monkeypatch.setattr(merge, 'delete_vector', lambda *_args: None)
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', lambda *_args: None)
    world = FirestoreWorld(client, 'merge-own-audio-' + uuid4().hex)
    yield world
    get_firestore_client().recursive_delete(world.documents.parent)


def test_closing_manual_admission_does_not_interrupt_an_accepted_merge(world, monkeypatch):
    world.ordinary('a', (0, 10, 1))
    world.v3('b', 'rec', 100, 10, 2)
    world.seed()
    job = conversation_merge_jobs.admit(world.uid, ['a', 'b'], False)
    assert job
    monkeypatch.setenv('MANUAL_CONVERSATION_MERGE_ENABLED', 'false')
    assert asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation'])) == 'completed'
    assert world.heard(job['merge_target_id']) == [(0, 10, 1), (100, 10, 2)]


def test_two_merges_in_a_row_keep_and_later_erase_every_audio_file(world):
    world.ordinary('a', (0, 10, 1), (300, 20, 4))
    world.v3('b', 'rec', 100, 10, 2)
    world.ordinary('c', (600, 10, 3))
    world.seed()

    first = world.merge('a', 'b')
    before = world.heard(first)
    assert before == [(0, 10, 1), (100, 10, 2), (300, 20, 4)]

    second = world.merge(first, 'c')

    assert world.stored(first) == []
    world.assert_every_file_readable(second)
    assert world.heard(second) == [*before, (600, 10, 3)]

    # Deleting the result: its own prefix goes, and the recording is released for its own purge.
    conversation_tombstones.record_deletion(world.uid, second)
    storage.delete_privacy_conversation_audio(world.uid, second)
    conversations.delete_conversation(world.uid, second)
    assert world.stored(second) == []
    recording = world.documents.document('rec').get().to_dict()
    assert recording['claims'] == [] and recording['v3_audio_purge_pending'] is True


FIRST_ERASE_STEPS = (
    'utils.other.storage.delete_owner_prompt_embedding_cache',
    'utils.screen_frames.store.delete_conversation_screen_frames',
    'database.vector_db.delete_transcript_chunk_vectors',
)


@pytest.mark.parametrize('paused', [True, False])
@pytest.mark.parametrize('order', ['old, new', 'new'])
def test_the_originals_of_a_source_go_with_the_conversation_a_stopped_merge_moved_it_to(
    world, monkeypatch, order, paused
):
    """x joins s. A merge of s and c into t moves x on, and stops for good before it removes s."""
    from routers.conversations import erase_accepted_conversation

    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', str(paused).lower())
    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', lambda *_args, **_kwargs: None)
    for name in FIRST_ERASE_STEPS:
        monkeypatch.setattr(name, lambda *_args: None)
    world.ordinary('s', (0, 10, 1))
    world.ordinary('c', (300, 10, 2))
    world.seed()
    # A previous manual merge left a Go recording redirect. Use the real
    # cleanup projection so the new merge can verify its destination.
    world.documents.document('s').update({'merge_target_job_id': 'first'})
    donor = world.documents.document('x')
    donor.set(
        {'id': 'x', 'sync_batch_session_id': 'session', 'merge_job_id': 'first', 'transcript_corrections_moved_to': 's'}
    )
    go_conversation_purge.delete_document(get_firestore_client(), donor, world.uid, 'x', 's')
    remove = merge._delete_document

    def stop(uid, cid, merged_into, merge_claim=None):
        if cid == 's':
            raise RuntimeError('worker stopped')
        remove(uid, cid, merged_into, merge_claim)

    job = conversation_merge_jobs.admit(world.uid, ['s', 'c'], False)
    assert job is not None
    with monkeypatch.context() as patched:
        patched.setattr(merge, '_delete_document', stop)
        asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation']))
    t = job['merge_target_id']
    assert world.documents.document('x').get().to_dict()['sync_merged_into'] == t
    assert world.documents.document(t).get().to_dict()['sync_merged_from'] == ['x']
    assert world.documents.document('s').get().to_dict()['sync_merged_from'] == ['x']

    uploads = {}
    for path in ('raw-sync', 'raw-mobile-batch'):
        for name, says in (('of-x', {'conversation_id': 'x'}), ('both', {'conversation_ids': '["s", "x"]'})):
            uploads[path, name] = blob = world.bucket.blob(f'{path}/{world.uid}/{name}.opus')
            blob.metadata = says
            blob.upload_from_string(b'synthetic audio')

    def delete(cid):
        conversation_tombstones.accept_deletion(world.uid, cid, expected_exists=True)
        client = get_firestore_client()
        ref = conversation_batch_purge_jobs.erasure_job_ref(client, world.uid, cid)
        generation = int(ref.get().to_dict().get('generation') or 0)
        return conversation_batch_purge_jobs.run_erasure_job(ref.id, generation, erase=erase_accepted_conversation)

    if order == 'old, new':
        assert delete('s') == 'erased'
        assert uploads['raw-sync', 'of-x'].exists() and uploads['raw-mobile-batch', 'of-x'].exists()
        # x lives on in t, so an original they share stays, with the pause on or off.
        assert all(uploads[path, 'both'].exists() for path in ('raw-sync', 'raw-mobile-batch'))
    assert delete(t) == 'erased' and not world.documents.document(t).get().exists
    if order == 'new':
        # s still lists x, so x stays and is owed. It goes with s.
        assert all(blob.exists() for blob in uploads.values())
        assert delete('s') == 'erased'
    expected = [('raw-sync', 'both'), ('raw-mobile-batch', 'both')]
    assert [name for name, blob in uploads.items() if blob.exists()] == expected


@pytest.mark.parametrize('late', [None, 's', 'x'])
def test_bridge_publication_pins_donor_and_survivor_until_claim(world, monkeypatch, late):
    world.ordinary('s', (0, 10, 1))
    world.ordinary('c', (300, 10, 2))
    world.seed()
    world.documents.parent.set({'private_cloud_sync_enabled': True})
    source = world.documents.document('s')
    source.update({'sync_merged_from': ['x'], 'private_cloud_sync_enabled': True})
    donor = world.documents.document('x')
    donor.set(dict(deleted=True, sync_merged_into='s', sync_content_revision=2, sync_bridge_cleaned_revision=2))
    retry = conversation_merge_jobs.bridge_retry.Retry
    after_copy = retry.after_copy

    def between_transactions(self, results):
        assert donor.get().get('sync_bridge_audio_target') == 's'
        if late:
            with sync_bridges.audio_writer(world.uid, late):
                pass
        return after_copy(self, results)

    monkeypatch.setattr(retry, 'after_copy', between_transactions)
    job = coordinator.admit(world.uid, ['s', 'c'], False)
    assert donor.get().get('sync_bridge_audio_target') == 's'
    if late:
        assert not job and source.get().get('status') == 'completed'
        assert world.documents.document(late).get().get('sync_audio_upload_revision') == 1
    else:
        assert job and job[conversation_merge_jobs.MERGE_COPIES]['s']['x'] == donor.get().update_time


def test_empty_bridge_requires_drained_uploads_and_no_routes(world, monkeypatch):
    """Exercise Firestore nested tokens, transaction queries, version pins and worker handoff together."""
    monkeypatch.setattr(conversation_merge_jobs.listen_merge_drain, 'verified', lambda client: True)
    monkeypatch.setattr(merge, 'copy_sync_bridge_audio', lambda *a: pytest.fail('cloud sync disabled'))
    world.ordinary('s', (0, 10, 1))
    world.ordinary('c', (300, 10, 2))
    world.seed()
    world.documents.parent.set({'private_cloud_sync_enabled': False})
    world.documents.document('s').update({'sync_merged_from': ['x'], 'private_cloud_sync_enabled': False})
    donor = world.documents.document('x')
    donor.set(
        dict(
            deleted=True,
            sync_merged_into='s',
            sync_content_revision=2,
            sync_bridge_cleaned_revision=2,
            sync_bridge_audio_target=None,
        )
    )

    def admit():
        return coordinator.admit(world.uid, ['s', 'c'], False)

    route = world.documents.parent.collection('raw_live_routes').document('reservation')
    for field in ('conversation_id', 'pending_for', 'published_for'):
        route.set({field: 'x'})
        assert admit() is None
    route.delete()
    with sync_bridges.audio_writer(world.uid, 'x'):
        assert admit() is None
    assert donor.get().get('sync_audio_upload_revision') == 1
    job = admit()
    assert job and donor.get().get('sync_bridge_audio_target') is None
    assert asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation'])) == 'completed'
    assert donor.get().get('sync_merged_into') == job['merge_target_id']
    assert donor.get().get('sync_bridge_audio_target') is None

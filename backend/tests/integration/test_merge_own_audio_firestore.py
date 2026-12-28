"""Two merges in a row through the admitted merge job on a loopback Firestore: no source audio is lost.

Admission, lease, merge, correction seal, claim transfer, source retraction, erasure and playback assembly are
real. Objects live in the local storage adapter; vectors, search and push delivery are off.
"""

import asyncio
import os
from uuid import uuid4

import pytest

from database import conversation_batch_purge_jobs, conversation_merge_jobs, conversation_tombstones, conversations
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
    joined = {'deleted': True, 'discarded': True, 'sync_merged_into': 's', 'sync_batch_session_id': 'session'}
    world.documents.document('x').set({'id': 'x', **joined})
    world.documents.document('s').update({'sync_merged_from': ['x']})
    remove = merge._delete_document

    def stop(uid, cid, merged_into, merge_claim=None):
        if cid == 's':
            raise RuntimeError('worker stopped')
        remove(uid, cid, merged_into, merge_claim)

    job = conversation_merge_jobs.admit(world.uid, ['s', 'c'], False)
    with monkeypatch.context() as patched:
        patched.setattr(merge, '_delete_document', stop)
        asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation']))
    t = job['merge_target_id']
    assert world.documents.document('x').get().to_dict()['sync_merged_into'] == t
    assert world.documents.document(t).get().to_dict()['sync_merged_from'] == ['x']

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
    expected = [('raw-sync', 'both'), ('raw-mobile-batch', 'both')] if paused else []
    assert [name for name, blob in uploads.items() if blob.exists()] == expected


@pytest.mark.parametrize('prefix', ['raw-mobile-batch', 'raw-sync'])
@pytest.mark.parametrize('with_other', [False, True])
def test_merge_keeps_the_only_upload_for_a_later_owner_delete(world, monkeypatch, prefix, with_other):
    """An admitted merge can finish without any chunks. Its inputs still have an upload."""
    from database import session_audio_purge_jobs as jobs
    from routers.conversations import erase_accepted_conversation

    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', lambda *_args, **_kwargs: None)
    for name in FIRST_ERASE_STEPS:
        monkeypatch.setattr(name, lambda *_args: None)
    for index, cid in enumerate('abx'):
        world.rows[cid] = {**world._row(cid, index * 30, 10), 'audio_files': []}
    world.seed()
    blob = world.bucket.blob(f'{prefix}/{world.uid}/input.bin')
    blob.metadata = {'conversation_id': 'a', 'final_conversation_ids': '["a","x"]' if with_other else '["a"]'}
    payload = bytes(range(256)) * 32
    blob.upload_from_string(payload)
    assert all(not world.stored(cid) for cid in 'abx')
    target = world.merge('a', 'b')
    card = conversations.get_conversation(world.uid, target)
    assert card and not card.get('audio_files') and not world.stored(target)
    assert not world.stored('x') and world.documents.document('x').get().exists
    assert {part['text'] for part in card['transcript_segments']} == {'Synthetic line a.', 'Synthetic line b.'}
    assert blob.exists() and blob.download_as_bytes() == payload

    client = get_firestore_client()
    ref = jobs.originals_ref(client, world.uid, 'a')
    assert ref.get().get('original_merged_into') == target
    conversation_tombstones.accept_deletion(world.uid, target, expected_exists=True)
    task = conversation_batch_purge_jobs.erasure_job_ref(client, world.uid, target)
    generation = int(task.get().to_dict().get('generation') or 0)
    assert (
        conversation_batch_purge_jobs.run_erasure_job(task.id, generation, erase=erase_accepted_conversation)
        == 'erased'
    )
    assert not world.documents.document(target).get().exists
    kept = ref.get().to_dict()
    assert kept['original_owner'] == world.uid and kept['original_id'] == 'a'
    assert kept['original_merged_into'] == target and kept['original_owed_at']
    assert blob.exists() and blob.download_as_bytes() == payload

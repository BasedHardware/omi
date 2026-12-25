"""Two merges in a row through the admitted merge job on a loopback Firestore: no source audio is lost.

Admission, lease, merge, correction seal, claim transfer, source retraction, erasure and playback assembly are
real. Objects live in the local storage adapter; vectors, search and push delivery are off.
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from database import conversation_merge_jobs, conversation_tombstones, conversations
from database._client import get_firestore_client
from tests.unit.test_merge_own_audio import RATE, CaptureSegment, Storage, World
from utils import notification_dispatch
from utils.batch_pipeline import record_wal_erasure
from utils.conversations import merge_conversations as merge
from utils.conversations import merge_conversations_job as coordinator
from utils.conversations import process_conversation as processing
from utils.conversations import summary_delivery
from utils.conversations.v3 import processing as v3_processing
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

    def merge(self, *sources, reprocess=False):
        job = conversation_merge_jobs.admit(self.uid, list(sources), reprocess)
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


class WorkerStopped(BaseException):
    """The process dies: no handler of the merge runs."""


def failing(*_args, **_kwargs):
    raise RuntimeError('synthetic: no notes')


def stopping(*_args, **_kwargs):
    raise WorkerStopped()


def recover(job_id, monkeypatch):
    """The sweeper finds the lease expired, and the queue delivers what it asks for."""
    monkeypatch.setattr(
        'utils.cloud_tasks.enqueue_listen_finalization_job',
        lambda job, generation: asyncio.run(coordinator.run(job, generation)),
    )
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    get_firestore_client().collection(conversation_merge_jobs.COLLECTION).document(job_id).update(
        {'reconcile_after_at': past, 'lease_expires_at': past}
    )
    return coordinator.reconcile(job_id)


def two_sources(world, kind):
    world.ordinary('a', (0, 10, 1))
    if kind == 'ordinary':
        world.ordinary('b', (100, 10, 1))
    else:
        world.v3('b', 'rec', 100, 10, 1)
    world.seed()


def break_notes(monkeypatch, kind):
    if kind == 'v3 never started':  # Another worker holds the card, so its pass can't begin.
        monkeypatch.setattr(v3_processing.leases, 'acquire', lambda *_args, **_kw: None)
    monkeypatch.setattr(processing, '_scoped_processing_steps', failing)


def assert_notes_settled_or_owed(row, kind):
    assert row['status'] == 'completed'
    if kind == 'ordinary':  # Its first words are its title, and the summary repair accepts it.
        assert row['structured']['title'] == 'Synthetic line a.'
        assert row['summary_due_at'] and summary_delivery.refusal(row) is None
    elif kind == 'v3 never started':  # The v3 sweep queries the second field.
        assert (row['tile_state'], row.get('v3_process_pending')) == ('writing', True)
    else:  # The pass itself showed the failure. Nothing may start it again.
        assert (row['tile_state'], row['v3_process_pending'], row['v3_process_failed']) == ('failed', False, True)


KINDS = ['ordinary', 'v3 never started', 'v3 failed']


@pytest.mark.parametrize('kind', KINDS)
def test_a_merge_without_notes_still_owes_them(world, monkeypatch, kind):
    two_sources(world, kind)
    break_notes(monkeypatch, kind)
    merged = world.merge('a', 'b', reprocess=True)
    assert_notes_settled_or_owed(world.documents.document(merged).get().to_dict(), kind)


@pytest.mark.parametrize('kind', KINDS)
def test_a_worker_that_stops_while_removing_sources_leaves_the_notes_owed(world, monkeypatch, kind):
    two_sources(world, kind)
    break_notes(monkeypatch, kind)
    job = conversation_merge_jobs.admit(world.uid, ['a', 'b'], True)
    with monkeypatch.context() as stopped:
        stopped.setattr(merge, '_delete_conversation_and_related_data', stopping)
        with pytest.raises(WorkerStopped):
            asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation']))

    assert recover(job['job_id'], monkeypatch) == 'cleanup_requeued'
    assert not any(world.documents.document(cid).get().exists for cid in ('a', 'b'))
    assert_notes_settled_or_owed(world.documents.document(job['merge_target_id']).get().to_dict(), kind)


@pytest.mark.parametrize('kind', KINDS)
def test_a_worker_that_stops_while_writing_notes_gives_the_sources_back(world, monkeypatch, kind):
    two_sources(world, kind)
    job = conversation_merge_jobs.admit(world.uid, ['a', 'b'], True)
    with monkeypatch.context() as stopped:
        stopped.setattr(processing, '_scoped_processing_steps', stopping)
        with pytest.raises(WorkerStopped):
            asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation']))

    assert recover(job['job_id'], monkeypatch) == 'rolled_back'
    assert not world.documents.document(job['merge_target_id']).get().exists
    assert {world.documents.document(cid).get().to_dict()['status'] for cid in ('a', 'b')} == {'completed'}
    break_notes(monkeypatch, kind)
    merged = world.merge('a', 'b', reprocess=True)
    assert_notes_settled_or_owed(world.documents.document(merged).get().to_dict(), kind)


@pytest.mark.parametrize('kind', ['ordinary', 'v3'])
def test_a_merge_asked_not_to_process_never_owes_a_paid_run(world, monkeypatch, kind):
    two_sources(world, kind)
    monkeypatch.setattr(processing, '_scoped_processing_steps', stopping)
    row = world.documents.document(world.merge('a', 'b')).get().to_dict()
    assert row['status'] == 'completed' and row.get('tile_state') == (None if kind == 'ordinary' else 'done')
    assert not row.get('summary_due_at') and not row.get('v3_process_pending')
    assert summary_delivery.refusal(row) is not None


def test_notes_skipped_for_the_budget_are_not_owed(world, monkeypatch):
    """Processing stores a capture without notes only while its `structured` is empty."""
    two_sources(world, 'ordinary')
    monkeypatch.setattr(processing.funded_processing, 'enabled', lambda *_args: True)
    monkeypatch.setattr(processing.funded_processing, 'processing_allowed', lambda *_args: False)
    row = world.documents.document(world.merge('a', 'b', reprocess=True)).get().to_dict()
    assert row['status'] == 'completed' and row['processing_deferred'] is True
    assert row['summary_due_at'] is None and summary_delivery.refusal(row) == 'local_only'

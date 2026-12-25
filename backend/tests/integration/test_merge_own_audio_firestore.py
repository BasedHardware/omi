"""Two merges in a row through the admitted merge job on a loopback Firestore: no source audio is lost.

Admission, lease, merge, correction seal, claim transfer, source retraction, erasure and playback assembly are
real. Objects live in the local storage adapter; vectors, search and push delivery are off.
"""

import asyncio
from datetime import timedelta
import os
from uuid import uuid4

import pytest
from google.cloud.firestore_v1 import DELETE_FIELD
from google.cloud.firestore_v1.base_query import FieldFilter

from database import conversation_merge_jobs, conversation_tombstones, conversations, merge_trail
from database._client import get_firestore_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from tests.unit.test_merge_own_audio import AT, RATE, CaptureSegment, Storage, World
from tests.unit.test_sync_cross_job_assignment import chunk
from utils import notification_dispatch
from utils.batch_pipeline import record_wal_erasure
from utils.conversations import merge_conversations as merge
from utils.conversations import merge_conversations_job as coordinator
from utils.other import storage
from utils.sync import playback
from utils.sync.assignment_errors import SyncAssignmentSuperseded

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


DEVICE = {'client_device_id': 'pendant', 'client_platform': 'ios'}


class LateUpload:
    """``x`` joined ``s`` by itself. A person merges ``s`` and ``c``. Then a phone uploads audio that names ``x``."""

    def __init__(self, world):
        self.world = world
        account = {'data_protection_level': 'enhanced', 'private_cloud_sync_enabled': True}
        world.documents.parent.set(account)
        one, two = self.upload('one', 0, 'The first part.'), self.upload('two', 200, 'The last part.')
        assert (one, two) == ('one', 'two')
        self.s = self.upload('three', 100, 'What lies between them.')
        self.x = 'two' if self.s == 'one' else 'one'
        row = world.documents.document(self.x).get().to_dict()
        assert row['deleted'] and row['sync_merged_into'] == self.s
        merge.copy_sync_bridge_audio(world.uid, self.x, self.s)
        self.other('c', 2000)
        self.mark = world.documents.parent.collection('deleted_conversations').document(self.x)

    def other(self, cid, start, **device):
        self.world.ordinary(cid, (start, 10, 3))
        self.world.rows[cid].update(DEVICE | device)
        self.world.seed()

    def upload(self, cid, start, text, **options):
        at = {'started_at': AT + timedelta(seconds=start), 'finished_at': AT + timedelta(seconds=start + 9.5)}
        row = {**chunk(cid, 0, text), **DEVICE, **at, 'created_at': at['started_at']}
        return conversations.assign_sync_conversation(self.world.uid, row, defer_index=lambda *_: None, **options)[0][
            'id'
        ]

    def late(self, start=40, cid='late'):
        """Both gates: the privacy check runs before the assignment."""
        assert_batch_write_allowed(get_firestore_client(), None, self.world.uid, conversation_ids=[self.x])
        return self.upload(cid, start, 'What the phone still had.', target_id=self.x)

    def counted(self):
        return sum(merge_trail.REFUSED.labels(reason)._value.get() for reason in ('mark_without_target', 'trail_ends'))

    def refused(self):
        with pytest.raises(BatchPrivacyBlocked) as blocked:
            assert_batch_write_allowed(get_firestore_client(), None, self.world.uid, conversation_ids=[self.x])
        before = self.counted()
        with pytest.raises(SyncAssignmentSuperseded):
            self.upload('late', 40, 'What the phone still had.', target_id=self.x)
        assert self.counted() == before + 1
        return (
            blocked.value.reason.value == 'conversation_deleted'
            and not self.world.documents.document('late').get().exists
        )

    def times_said(self, cid):
        row = conversations.get_conversation(self.world.uid, cid)
        return sum(segment['text'] == 'What the phone still had.' for segment in row['transcript_segments'])

    def delete(self, cid):
        conversation_tombstones.record_deletion(self.world.uid, cid)
        conversations.delete_conversation(self.world.uid, cid)


@pytest.fixture
def phone(world):
    return LateUpload(world)


@pytest.mark.parametrize('arrives', ['before', 'words moved', 'marked', 'after'])
def test_a_late_upload_follows_two_merges_to_the_living_conversation(phone, monkeypatch, arrives):
    sent = []

    def then_upload(module, name, first=False):
        real = getattr(module, name)

        def wrapped(*args, **kwargs):
            if first and not sent:
                sent.append(phone.late())
            result = real(*args, **kwargs)
            if not first and not sent:
                sent.append(phone.late())
            return result

        monkeypatch.setattr(module, name, wrapped)

    if arrives == 'before':
        assert phone.late() == phone.s
    if arrives == 'words moved':
        then_upload(merge.merged_sources, 'claim', first=True)
    if arrives == 'marked':
        then_upload(merge.merged_sources, 'claim')
    merged = phone.world.merge(phone.s, 'c')
    assert phone.mark.get().to_dict()['sync_merged_into'] == merged
    if arrives == 'after':
        assert phone.late() == merged
    assert phone.late() == merged  # The phone sends it again.
    assert phone.times_said(merged) == 1
    assert not phone.world.documents.document('late').get().exists


def test_a_late_upload_from_another_time_starts_its_own_conversation(phone):
    merged = phone.world.merge(phone.s, 'c')
    assert phone.late(start=90000) == 'late' and phone.times_said(merged) == 0


@pytest.mark.parametrize('deleted', ['the source', 'the result'])
def test_a_late_upload_is_refused_after_the_owner_deletes(phone, deleted):
    if deleted == 'the source':
        phone.delete(phone.x)
    merged = phone.world.merge(phone.s, 'c')
    if deleted == 'the result':
        phone.delete(merged)
    assert phone.refused()


def test_a_mark_that_does_not_say_where_the_words_are_is_the_owners(phone):
    phone.world.merge(phone.s, 'c')
    phone.mark.update({'sync_merged_into': DELETE_FIELD})
    assert phone.refused()


@pytest.mark.parametrize('then', ['kept', 'the job is gone', 'the owner deletes the last one'])
def test_a_late_upload_follows_a_third_merge_by_its_job(phone, then):
    merged = phone.world.merge(phone.s, 'c')
    phone.other('d', 2100)
    last = phone.world.merge(merged, 'd')
    if then == 'kept':
        assert phone.late() == last and phone.times_said(last) == 1
        return
    if then == 'the job is gone':
        jobs = get_firestore_client().collection(conversation_merge_jobs.COLLECTION)
        for job in jobs.where(filter=FieldFilter('merge_target_id', '==', last)).stream():
            job.reference.delete()
    else:
        phone.delete(last)
    assert phone.refused()

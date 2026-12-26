"""Two merges in a row through the admitted merge job on a loopback Firestore: no source audio is lost.

Admission, lease, merge, correction seal, claim transfer, source retraction, erasure and playback assembly are
real. Objects live in the local storage adapter; vectors, search and push delivery are off.
"""

import asyncio
import os
from uuid import uuid4

import pytest

from database import (
    batch_go_privacy,
    conversation_merge_jobs,
    conversation_tombstones,
    conversations,
    hidden_speech_deletions,
)
from database._client import get_firestore_client
from tests.unit.test_merge_own_audio import RATE, CaptureSegment, Storage, World
from utils import notification_dispatch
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


def test_a_persons_deletion_names_what_both_merges_took_in(world, monkeypatch):
    told = []
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://workerd.invalid')
    monkeypatch.setattr(
        batch_go_privacy, 'push_hidden_speech_deletion', lambda _uid, ids: told.append(set(ids)) or True
    )
    for index, cid in enumerate('abc'):
        world.ordinary(cid, (300 * index, 10, index + 1))
    world.rows['a']['sync_merged_from'] = ['donor']
    world.seed()
    world.documents.document('donor').set({'id': 'donor', 'deleted': True, 'sync_merged_into': 'a'})

    first = world.merge('a', 'b')
    second = world.merge(first, 'c')
    merge = world.documents.document(second).get().to_dict()['external_data']['merge_metadata']
    assert merge['earlier_source_ids'] == ['a', 'b']  # what an app is answered by
    hidden_speech_deletions.reconcile()
    assert told == []

    conversation_tombstones.record_deletion(world.uid, second, by_owner=True)
    hidden_speech_deletions.reconcile()
    assert told == [{second, first, 'a', 'b', 'c', 'donor'}]

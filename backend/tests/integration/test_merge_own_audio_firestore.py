"""Two merges in a row through the admitted merge job on a loopback Firestore: no source audio is lost.

Admission, lease, merge, correction seal, claim transfer, source retraction, erasure and playback assembly are
real. Objects live in the local storage adapter; vectors, search and push delivery are off.
"""

import asyncio
import os
from uuid import uuid4

import pytest

from database.action_item_refresh_policy import RECEIPT
from database import conversation_merge_jobs, conversation_tombstones, conversations, review_overlay_merge
from database._client import get_firestore_client
from models.structured import ActionItem, Structured
from tests.unit.test_merge_own_audio import RATE, CaptureSegment, Storage, World
from utils import notification_dispatch
from utils.batch_pipeline import record_wal_erasure
from utils.conversations import merge_conversations as merge
from utils.conversations import merge_conversations_job as coordinator
from utils.conversations import process_conversation as processing
from utils.conversations import summary_delivery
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
        # A source leaves a redirect without content, or nothing when it was a v3 card.
        rows = [self.documents.document(cid).get().to_dict() for cid in sources]
        assert all(row is None or row['deleted'] and 'transcript_segments' not in row for row in rows)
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


def test_every_source_of_two_merges_leads_to_the_result_until_its_owner_deletes_it(world):
    for cid, offset in (('a', 0), ('b', 100), ('c', 200)):
        world.ordinary(cid, (offset, 10, 1))
    world.seed()
    first = world.merge('a', 'b')
    second = world.merge(first, 'c')

    def deleted(cid):
        return conversation_tombstones.is_deleted(world.uid, cid)

    sources = ['a', 'b', 'c', first]
    # The phone may still hold audio of any of them. A tombstone would make it drop that audio.
    assert [world.documents.document(cid).get().get('sync_merged_into') for cid in sources] == [second] * 4
    assert not any(deleted(cid) for cid in sources)

    merge.delete_conversation_with_sync_sources(world.uid, second)

    assert not any(world.documents.document(cid).get().exists for cid in [*sources, second])
    assert all(deleted(cid) for cid in sources)


def test_a_merge_keeps_the_title_summary_star_and_folder_a_person_chose(world, monkeypatch):
    for cid, offset in (('a', 0), ('b', 100)):
        world.ordinary(cid, (offset, 10, 1))
    world.rows['b'] |= {'user_overview': 'My summary.', 'starred': True, 'folder_id': 'mine', 'folder_user_set': True}
    world.seed()
    reindexed = []
    monkeypatch.setattr(conversations, '_sync_conversation_search_index', lambda _uid, cid: reindexed.append(cid))
    retract = merge.fence_record_audio_removal

    def rename_while_merging(uid, cid):
        # The merge has already copied and sealed this source.
        if cid == 'a':
            world.documents.document('a').update({'user_title': 'My title', 'structured.title': 'My title'})
        return retract(uid, cid)

    monkeypatch.setattr(merge, 'fence_record_audio_removal', rename_while_merging)
    merged = world.merge('a', 'b')
    row = conversations.get_conversation(world.uid, merged)
    assert (row['structured']['title'], row['structured']['overview']) == ('My title', 'My summary.')
    assert (row['starred'], row['folder_id'], row['folder_user_set']) == (True, 'mine', True)
    assert merged in reindexed


@pytest.mark.parametrize('reprocess', [False, True])
def test_a_merge_keeps_every_task_as_the_person_left_it(world, monkeypatch, reprocess):
    for cid, offset in (('a', 0), ('b', 100)):
        world.ordinary(cid, (offset, 10, 1))
        world.rows[cid]['structured'] = {'title': 'Plans', 'overview': 'Plans were made.'}
    world.seed()
    tasks = world.documents.parent.collection('action_items')
    kept = {
        'done': {'description': 'Send the report', 'completed': True, 'status': 'completed', 'conversation_id': 'a'},
        'edited': {'description': 'Call the garage on Friday', 'exported': True, 'conversation_id': 'a'},
        'typed': {'description': 'Buy paint', 'source': 'manual', 'conversation_id': 'b'},
        'other': {'description': 'Water the plants', 'conversation_id': 'elsewhere'},
    }
    for task_id, row in kept.items():
        tasks.document(task_id).set(row)

    def notes(uid, _language, conversation, *, trigger, **_kw):
        said = ('Send the report', 'Call the garage', 'A task the person deleted')
        conversation.structured = Structured(action_items=[ActionItem(description=text) for text in said])
        processing._save_action_items(uid, conversation, (), trigger)
        return conversation

    monkeypatch.setattr(processing, 'process_conversation', notes)
    merged = world.merge('a', 'b', reprocess=reprocess)
    expected = {i: {**row, 'conversation_id': 'elsewhere' if i == 'other' else merged} for i, row in kept.items()}
    assert {snapshot.id: snapshot.to_dict() for snapshot in tasks.stream()} == expected


@pytest.mark.parametrize('kind', ['ordinary', 'v3 pass never began', 'v3 pass failed'])
def test_a_merge_whose_notes_failed_owes_them(world, monkeypatch, kind):
    world.ordinary('a', (0, 10, 1))
    world.ordinary('b', (100, 10, 1)) if kind == 'ordinary' else world.v3('b', 'rec', 100, 10, 1)
    world.seed()

    def fail(uid, _language, conversation, **_kw):
        if kind == 'v3 pass failed':  # utils.conversations.v3.processing settles its own failures
            world.documents.document(conversation.id).update({'tile_state': 'failed', 'v3_process_pending': False})
        raise RuntimeError('no notes')

    monkeypatch.setattr(processing, 'process_conversation', fail)
    row = world.documents.document(world.merge('a', 'b', reprocess=True)).get().to_dict()
    if kind == 'ordinary':
        # The list shows its first words instead of nothing, and the summary repair will find it.
        assert (row['status'], row['structured']['title']) == ('completed', 'Synthetic line a.')
        assert row['summary_due_at'] and summary_delivery.refusal(row) is None
    else:  # The v3 sweep queries the second field. Without it the card says "writing" for ever.
        never_began = kind == 'v3 pass never began'
        assert (row['tile_state'], bool(row.get('v3_process_pending'))) == (
            ('writing', True) if never_began else ('failed', False)
        )


def test_a_source_cannot_be_deleted_once_a_running_merge_holds_its_words(world, monkeypatch):
    for cid, offset in (('a', 0), ('b', 100)):
        world.ordinary(cid, (offset, 10, 1))
    world.seed()
    cleanup, refused = merge._delete_conversation_and_related_data, []

    def delete_first(uid, cid, **kwargs):
        for write in (conversation_tombstones.record_deletion, conversation_tombstones.accept_deletion):
            with pytest.raises(
                conversation_tombstones.ConversationDeleteTargetChanged
            ):  # The app gets 409 and retries.
                write(uid, cid, expected_exists=True)
            refused.append(cid)
        cleanup(uid, cid, **kwargs)

    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', delete_first)
    world.merge('a', 'b')
    assert refused == ['a', 'a', 'b', 'b']


def test_a_merge_does_not_take_words_whose_owner_deleted_them_while_it_ran(world, monkeypatch):
    for cid, offset in (('a', 0), ('b', 100)):
        world.ordinary(cid, (offset, 10, 1))
    world.seed()
    seal = review_overlay_merge.transfer

    def delete_after_the_last_checkpoint(*args, **kwargs):
        marks = world.documents.parent.collection(conversation_tombstones.COLLECTION)
        marks.document('a').set({'conversation_id': 'a'})  # The row itself is removed later in the request.
        return seal(*args, **kwargs)

    monkeypatch.setattr(review_overlay_merge, 'transfer', delete_after_the_last_checkpoint)
    job = conversation_merge_jobs.admit(world.uid, ['a', 'b'], False)
    assert asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation'])) != 'completed'
    assert not world.documents.document('a').get().to_dict().get('transcript_corrections_moved_to')


def test_deleting_the_merged_conversation_during_cleanup_also_deletes_the_sources_left(world, monkeypatch):
    for cid, offset in (('a', 0), ('b', 100)):
        world.ordinary(cid, (offset, 10, 1))
    world.seed()
    cleanup = merge._delete_conversation_and_related_data

    def delete_target_after_a(uid, cid, **kwargs):
        if cid == 'b':
            merge.delete_conversation_with_sync_sources(uid, kwargs['merged_into'])
            conversation_tombstones.record_deletion(uid, kwargs['merged_into'])
        cleanup(uid, cid, **kwargs)

    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', delete_target_after_a)
    removed, marked = conversations.delete_conversation, []

    def remove(uid, cid, **kwargs):
        removed(uid, cid, **kwargs)
        if cid == 'b':  # Late audio can arrive before the next step.
            marked.append(conversation_tombstones.is_deleted(uid, cid))

    monkeypatch.setattr(conversations, 'delete_conversation', remove)
    job = conversation_merge_jobs.admit(world.uid, ['a', 'b'], False)
    asyncio.run(coordinator.run(job['job_id'], job['dispatch_generation']))
    assert not any(world.documents.document(cid).get().exists for cid in ('a', 'b', job['merge_target_id']))
    assert all(conversation_tombstones.is_deleted(world.uid, cid) for cid in ('a', 'b')) and marked == [True]


def test_the_merged_conversation_knows_the_tasks_that_were_deleted_from_its_sources(world):
    for cid, offset in (('a', 0), ('b', 100)):
        world.ordinary(cid, (offset, 10, 1))
    world.seed()
    receipts = {'a': {'paint': ['deleted-task']}, 'b': {'paint': ['task'], 'plumber': ['other']}}
    for cid, keys in receipts.items():
        world.documents.document(cid).update({RECEIPT: {'generation': 0, 'keys': keys}})
    target = world.documents.document(world.merge('a', 'b')).get().to_dict()
    assert target[RECEIPT] == {'generation': 0, 'keys': {'paint': ['deleted-task', 'task'], 'plumber': ['other']}}


def test_the_merged_conversation_cannot_be_deleted_before_its_sources_are_ready_to_go(world, monkeypatch):
    for cid, offset in (('a', 0), ('b', 100)):
        world.ordinary(cid, (offset, 10, 1))
    world.seed()
    seal, tried = review_overlay_merge.transfer, []

    def delete_target_first(uid, sources, target, **kwargs):
        for write in (conversation_tombstones.record_deletion, conversation_tombstones.accept_deletion):
            with pytest.raises(
                conversation_tombstones.ConversationDeleteTargetChanged
            ):  # The app gets 409 and retries.
                write(uid, target, expected_exists=True)
            tried.append(target)
        return seal(uid, sources, target, **kwargs)

    monkeypatch.setattr(review_overlay_merge, 'transfer', delete_target_first)
    target = world.merge('a', 'b')
    assert tried == [target, target]
    conversation_tombstones.record_deletion(world.uid, target, expected_exists=True)
    assert conversation_tombstones.is_deleted(world.uid, target)

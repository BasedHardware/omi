"""Merge cleanup and list reads of a long transcript stored in parts, on the Firestore emulator."""

import random
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from database import transcript_multipart, transcript_part_retirement, transcript_pointer
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401

pytestmark = pytest.mark.integration
AT = datetime(2026, 12, 20, 15, tzinfo=timezone.utc)
JOB = {'uid': 'owner', 'job_id': 'job', 'lease_epoch': 1, 'merge_target_id': 'target', 'conversation_ids': ['source']}
UNREADABLE = transcript_pointer.MultipartTranscriptUnreadable


@pytest.fixture(autouse=True)
def fresh_reads(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')
    transcript_pointer.clear_memo()


def store(plane, cid, *, long, **fields):
    noise = random.Random(cid)
    turns = [
        {'id': f'{cid}-{i}', 'start': i, 'end': i + 0.5, 'text': noise.randbytes(60_000 if long else 100).hex()}
        for i in range(12)
    ]
    row = {
        'id': cid,
        'status': 'completed',
        'discarded': False,
        'has_photos': False,
        'created_at': AT,
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=12),
        'structured': {'title': 'Synthetic', 'overview': 'Synthetic'},
        'data_protection_level': 'standard',
        'transcript_segments': turns,
        **fields,
    }
    ref = plane.client.document(f'users/{plane.uid}/conversations/{cid}')
    if not long:
        ref.set(row)
        return ref
    write = transcript_multipart.prepare_write(plane.uid, row, {}, row, prepared=True)
    live = transcript_part_retirement.live_ids(write['manifest'], cid=cid)
    ref.set(
        {
            **row,
            'transcript_segments': write['manifest'],
            'transcript_segments_compressed': True,
            'transcript_parts_present': True,
            transcript_part_retirement.TRACKED_FIELD: transcript_part_retirement.live_fingerprint(live),
        }
    )
    parts = ref.collection(transcript_multipart.COLLECTION)
    for key, blob in write['writes'].items():
        parts.document(key).set({'blob': blob})
    # One replaced part still waits for the sweep.
    parts.document('f' * 64).set({'blob': b'replaced'})
    parts.document('_retirement').set({'parts': {'f' * 64: AT}})
    return ref


def parts_of(ref):
    return sorted(doc.id for doc in ref.collection(transcript_multipart.COLLECTION).list_documents())


def lose_parts(ref):
    for doc in ref.collection(transcript_multipart.COLLECTION).list_documents():
        doc.delete()
    transcript_pointer.clear_memo()


def words(plane, cid):
    from database import conversations

    transcript_pointer.clear_memo()
    return [line['text'] for line in conversations.get_conversation(plane.uid, cid)['transcript_segments']]


def merge_source(plane, *, long, held=True):
    """A copied source, and the cleanup claim of its merge job. ``held`` False: the job lost its lease."""
    from database import conversation_merge_jobs as jobs

    now = datetime.now(timezone.utc)
    job = {**JOB, 'uid': plane.uid, 'kind': jobs.KIND, 'status': 'leased', 'phase': 'source_cleanup'}
    plane.client.document(f'{jobs.COLLECTION}/job').set(
        {**job, 'lease_expires_at': now + timedelta(minutes=5 if held else -5), 'listen_audio_revisions': {'source': 0}}
    )
    ref = store(
        plane, 'source', long=long, status='merging', merge_job_id='job', transcript_corrections_moved_to='target'
    )
    return ref, jobs.CleanupClaim('job', 1, 'target')


@pytest.mark.parametrize('long', [False, True])
def test_a_refused_merge_delete_keeps_every_word(plane, long):  # noqa: F811
    from database import conversations

    ref, claim = merge_source(plane, long=long, held=False)
    before, stored = words(plane, 'source'), parts_of(ref)
    assert bool(stored) is long

    with pytest.raises(RuntimeError, match='claim changed'):
        conversations.delete_conversation(plane.uid, 'source', merged_into='target', merge_claim=claim)

    assert parts_of(ref) == stored and words(plane, 'source') == before


def test_an_accepted_merge_delete_leaves_no_part_if_it_stops_after_the_commit(plane, monkeypatch):  # noqa: F811
    from database import conversations

    ref, claim = merge_source(plane, long=True)
    assert parts_of(ref)

    def stopped(*_args, **_kwargs):
        raise RuntimeError('stopped')

    monkeypatch.setattr(conversations, 'stop_quiet_check_for_conversation', stopped)
    with pytest.raises(RuntimeError, match='stopped'):
        conversations.delete_conversation(plane.uid, 'source', merged_into='target', merge_claim=claim)

    assert not ref.get().exists and parts_of(ref) == []


def test_a_normal_delete_leaves_no_part_when_it_is_retried(plane, monkeypatch):  # noqa: F811
    from database import conversations

    ref = store(plane, 'long', long=True)
    with monkeypatch.context() as patch:
        patch.setattr(
            conversations, 'stop_quiet_check_for_conversation', MagicMock(side_effect=RuntimeError('stopped'))
        )
        with pytest.raises(RuntimeError, match='stopped'):
            conversations.delete_conversation(plane.uid, 'long')
    # A writer committed one more part before the parent went.
    ref.collection(transcript_multipart.COLLECTION).document('e' * 64).set({'blob': b'late'})

    conversations.delete_conversation(plane.uid, 'long')

    assert not ref.get().exists and parts_of(ref) == []


@pytest.mark.parametrize('card', [False, True])
def test_merge_cleanup_finishes_for_a_source_that_lost_its_parts(plane, monkeypatch, card):  # noqa: F811
    from utils import notification_dispatch
    from utils.conversations import merge_conversations, merge_conversations_job

    monkeypatch.setattr(merge_conversations_job, 'checkpoint', lambda *_: None)
    for name in ('delete_conversation_audio_files', 'delete_vector'):
        monkeypatch.setattr(merge_conversations, name, MagicMock())
    announced = MagicMock()
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', announced)
    store(plane, 'target', long=False)
    ref, _ = merge_source(plane, long=True)
    recording = ref.parent.document('recording')
    if card:  # Its recording passes to the merged conversation before the card goes.
        claim = {'conversation_id': 'source', 'start': 0, 'end': 60}
        recording.set({'recording': True, 'claims': [claim]})
        ref.update({'v3_derived': True, 'v3_recording_ids': ['recording']})
    lose_parts(ref)

    assert merge_conversations_job.resume_source_cleanup(
        {**JOB, 'uid': plane.uid, 'listen_audio_revisions': {'source': 0}}
    )

    assert not ref.get().exists and parts_of(ref) == []
    announced.assert_called_once_with(plane.uid, 'target', ['source'])
    if card:
        assert [claim['conversation_id'] for claim in recording.get().get('claims')] == ['target']


def test_one_unreadable_card_costs_lists_and_summaries_only_itself(plane):  # noqa: F811
    from database import conversations
    from utils.conversations.v3 import service

    pending = {'v3_process_pending': True, 'v3_derived': True, 'v3_process_attempts': 0}
    for cid in ('first', 'last'):
        store(plane, cid, long=False, **pending)
    ref = store(plane, 'long', long=True, **pending)

    def listed():
        transcript_pointer.clear_memo()
        pages = [read(plane.uid, limit=10) for read in readers]
        return [sorted(row['id'] for row in rows) for rows in pages]

    readers = (conversations.get_conversations, conversations.get_conversations_without_photos)
    assert listed() == [['first', 'last', 'long']] * 2
    assert len(service.pending_processing(plane.uid)) == 3

    lose_parts(ref)

    assert listed() == [['first', 'last']] * 2
    assert sorted(row['id'] for row in service.pending_processing(plane.uid)) == ['first', 'last']
    assert ref.get().get('v3_process_pending') is True
    # A read of the conversation itself never looks complete. A deleted one is not exported.
    with pytest.raises(UNREADABLE):
        conversations.get_conversation(plane.uid, 'long')
    with pytest.raises(UNREADABLE):
        list(conversations.iter_all_conversations(plane.uid))
    ref.update({'deleted': True})
    assert sorted(row['id'] for row in conversations.iter_all_conversations(plane.uid)) == ['first', 'last']

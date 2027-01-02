"""Loopback admission, worker, playback and recovery with synthetic local audio."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi import BackgroundTasks, HTTPException

from database import conversation_merge_jobs as jobs, conversation_tombstones, conversations, review_transcript_changes
from database import conversations_v3
from database._client import get_firestore_client
from models.conversation import MergeConversationsRequest
from routers import conversations as routes
from tests.integration.test_generation_ownership_emulator import (
    outputs as outputs,
    prepare as prepare_sources,
    run as run_with_notes,
)
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_recording_intervals_emulator import client_for, exported
from tests.unit.test_merge_own_audio import AT
from tests.unit.test_conversations_v3_sync_repeats import LIVE_LINE
from utils import cloud_tasks
from utils.conversations import (
    merge_conversations as worker,
    merge_conversations_job as runner,
    process_conversation,
    media_disclosure,
)

pytestmark = pytest.mark.integration
ORDERS = [('plain', 'card'), ('card', 'plain')]


def seed(w, offset=-100):
    w.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    w.ordinary('plain', (offset, 10, 1))
    w.v3('card', 'rec', 0, 10, 7)
    w.seed()


def submit(w, ids, notes=False):
    tasks = BackgroundTasks()
    request = MergeConversationsRequest(conversation_ids=list(ids), reprocess=notes)
    job = routes.merge_conversations(request, tasks, w.uid)
    return job, tasks


def run_merge(w, ids):
    job, tasks = submit(w, ids)
    asyncio.run(tasks())
    assert all(not w.documents.document(cid).get().exists for cid in ids)
    assert job.merged_conversation_id
    return job.merged_conversation_id


@pytest.mark.parametrize('kind', ['plain', 'mixed', 'both'])
@pytest.mark.parametrize('side', ['first', 'second'])
def test_merge_preserves_owner_correction_and_task(world, outputs, monkeypatch, kind, side):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(review_transcript_changes, 'sync_conversations', Mock())
    monkeypatch.setattr(review_transcript_changes, 'sync_transcript_chunks', Mock())
    prepare_sources(world, kind)
    sent, tasks, _, _ = outputs
    correction = 'Corrected by the owner.'
    assert review_transcript_changes.edit_user_segment(world.uid, side, f'{side}-line', correction) == 'ok'

    target, outcome = run_with_notes(world)
    assert outcome == 'completed'
    expected = [correction if key == side else f'Synthetic line {key}.' for key in ('first', 'second')]
    assert sent == [expected]
    row = conversations.get_conversation(world.uid, target)
    assert [line['text'] for line in row['transcript_segments']] == expected
    assert [(item['conversation_id'], item['description']) for item in tasks] == [(target, 'Send the report')]


@pytest.mark.parametrize('ids', ORDERS)
@pytest.mark.parametrize('offset', [-100, 100])
def test_clean_mixed_merge(world, monkeypatch, ids, offset):
    seed(world, offset)
    cid = run_merge(world, ids)
    heard = sorted([(offset, 10, 1), (0, 10, 7)])
    expected = ['plain', 'card'] if offset < 0 else ['card', 'plain']

    async def check():
        world.documents.document(cid).update(
            {'visibility': 'shared', 'structured': {'title': 'Both', 'overview': 'Kept'}}
        )
        assert world.heard(cid) == heard
        async with client_for(world.uid, monkeypatch) as client:
            for suffix in ('/' + cid + '?status_poll=1', '/' + cid + '/shared', '?limit=10&include_discarded=true'):
                response = await client.get('/v1/conversations' + suffix)
                assert response.status_code == 200
                row = response.json()
                if isinstance(row, list):
                    row = next(r for r in row if r['id'] == cid)
                assert [s['text'] for s in row['transcript_segments']] == [f'Synthetic line {key}.' for key in expected]
        row = exported(world.uid, monkeypatch)[cid]
        assert [s['text'] for s in row['transcript_segments']] == [f'Synthetic line {key}.' for key in expected]

    asyncio.run(check())
    world.ordinary('extra', (300, 10, 2))
    world.seed()
    cid = run_merge(world, (cid, 'extra') if ids[0] == 'card' else ('extra', cid))
    heard.append((300, 10, 2))
    expected.append('extra')
    asyncio.run(check())
    conversation_tombstones.record_deletion(world.uid, 'plain')
    assert all(value != 1 for _, _, value in world.heard(cid))


def change(w, cid, field):
    ref = w.documents.document(cid)
    if field == 'marker':
        conversation_tombstones.record_deletion(w.uid, cid)
    elif field == 'missing':
        ref.delete()
    elif field in ('recording', 'is_locked'):
        ref.update({field: True})
    else:
        ref.update({field: [dict(start=AT, end=AT + timedelta(seconds=1), conversation_id='other')]})


@pytest.mark.parametrize('ids', ORDERS)
@pytest.mark.parametrize(
    'cid,field',
    [
        ('plain', 'claims'),
        ('plain', 'deleted_spans'),
        ('plain', 'send_blocked_spans'),
        ('rec', 'deleted_spans'),
        ('rec', 'send_blocked_spans'),
        ('rec', 'is_locked'),
        ('rec', 'missing'),
    ],
)
def test_admission_refuses_whole_set(world, ids, cid, field):
    seed(world)
    change(world, cid, field)
    with pytest.raises(HTTPException):
        submit(world, ids)
    assert all(world.documents.document(key).get().get('status') == 'completed' for key in ids)


@pytest.mark.parametrize('ids', ORDERS)
@pytest.mark.parametrize('stage', ['queued', 'summarizing'])
@pytest.mark.parametrize(
    'cid,field',
    [
        ('plain', 'claims'),
        ('plain', 'recording'),
        ('plain', 'marker'),
        ('rec', 'send_blocked_spans'),
        ('rec', 'deleted_spans'),
    ],
)
def test_preseal_change_rolls_back(world, monkeypatch, ids, stage, cid, field):
    seed(world)
    job, tasks = submit(world, ids, True)
    effects = Mock()

    def summarize(*args, when_permanent, **kwargs):
        when_permanent(effects)
        change(world, cid, field)

    copy = Mock(side_effect=AssertionError('unsafe copy'))
    if stage == 'queued':
        change(world, cid, field)
        monkeypatch.setattr(worker, '_copy_audio_chunks_for_merge', copy)
    summary = Mock(side_effect=summarize)
    monkeypatch.setattr(process_conversation, 'process_conversation', summary)
    asyncio.run(tasks())
    if stage == 'queued':
        copy.assert_not_called()
        summary.assert_not_called()
    else:
        summary.assert_called_once()
    effects.assert_not_called()
    assert not world.documents.document(job.merged_conversation_id).get().exists
    assert all(world.documents.document(key).get().get('status') == 'completed' for key in ids)
    assert world.stored('rec') and world.stored('plain')
    assert world.documents.document('rec').get().get('claims')[0]['conversation_id'] == 'card'


@pytest.mark.parametrize('ids', ORDERS)
@pytest.mark.parametrize('field', ['claims', 'recording', 'deleted_spans', 'send_blocked_spans', 'backing_cut'])
def test_interrupted_sealed_merge_preserves_both_sources(world, monkeypatch, ids, field):
    seed(world)
    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', Mock())
    job, tasks = submit(world, ids)
    with monkeypatch.context() as stopped:
        stopped.setattr(worker, '_delete_conversation_and_related_data', Mock(side_effect=RuntimeError('interrupted')))
        asyncio.run(tasks())
    ref = get_firestore_client().collection(jobs.COLLECTION).document(job.job_id)
    assert ref.get().get('phase') == 'source_cleanup'
    if field == 'backing_cut':
        change(world, 'rec', 'send_blocked_spans')
    else:
        change(world, 'plain', field)
    ref.update({'attempt_count': 4, 'reconcile_after_at': datetime.now(timezone.utc) - timedelta(seconds=1)})
    assert runner.reconcile(ref.id) == 'cleanup_requeued'
    assert asyncio.run(runner.run(ref.id)) == 'cleanup_owed'
    assert all(world.documents.document(key).get().exists for key in ids)
    assert world.stored('rec') and world.stored('plain')
    assert ref.get().get('status') == 'cleanup_owed'


@pytest.mark.parametrize('ids', ORDERS)
@pytest.mark.parametrize('bad', [None, -1, 11, float('nan')])
def test_unsafe_placement_never_creates_target(world, monkeypatch, ids, bad):
    seed(world)
    plain = world.documents.document('plain')
    line = plain.get().get('transcript_segments')[0]
    plain.update({'transcript_segments': [dict(line, end=bad)]})
    copy = Mock()
    monkeypatch.setattr(worker, '_copy_audio_chunks_for_merge', copy)
    job, tasks = submit(world, ids)
    asyncio.run(tasks())
    copy.assert_not_called()
    assert not world.documents.document(job.merged_conversation_id).get().exists
    assert all(world.documents.document(key).get().get('status') == 'completed' for key in ids)


@pytest.mark.parametrize('ids', ORDERS)
def test_worker_interrupted_before_transfer(world, monkeypatch, ids):
    seed(world)
    job, tasks = submit(world, ids)
    ref = get_firestore_client().collection(jobs.COLLECTION).document(job.job_id)

    class Interrupted(BaseException):
        pass

    def stop(*args, **kwargs):
        change(world, 'plain', 'send_blocked_spans')
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(worker.lifecycle_service, 'complete', stop)
        with pytest.raises(Interrupted):
            asyncio.run(tasks())
    assert ref.get().get('phase') == 'target_started'
    assert world.documents.document(job.merged_conversation_id).get().exists
    ref.update({'reconcile_after_at': datetime.now(timezone.utc) - timedelta(seconds=1)})
    assert runner.reconcile(ref.id) == 'rolled_back'
    assert not world.documents.document(job.merged_conversation_id).get().exists
    assert world.documents.document('plain').get().get('send_blocked_spans')
    assert all(world.documents.document(key).get().get('status') == 'completed' for key in ids)
    assert world.stored('rec') and world.stored('plain')


@pytest.mark.parametrize('ids', ORDERS)
@pytest.mark.parametrize('stage', ['admit', 'read'])
def test_deleted_sync_copy(world, ids, stage):
    world.documents.parent.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    seed(world)
    plain = world.documents.document('plain')
    row = plain.get().to_dict()
    line = dict(row['transcript_segments'][0], text=LIVE_LINE, speaker_id_scope='sync:wal')
    plain.update({'transcript_segments': [line], 'source': 'phone', 'sync_content_revision': 2})

    def cut():
        original = dict(
            row,
            id='other',
            recording=True,
            v3_pending=False,
            transcript_segments=[dict(line, speaker_id_scope='socket:0')],
            deleted_spans=[dict(start=row['started_at'], end=row['finished_at'], conversation_id='part')],
        )
        world.documents.document('other').set(original)

    if stage == 'admit':
        cut()
        with pytest.raises(HTTPException):
            submit(world, ids)
        return
    cid = run_merge(world, ids)
    merged = conversations.get_conversation(world.uid, cid)
    assert merged and merged['has_sync_speech'] is True and merged['sync_live_target'] is False
    assert LIVE_LINE in [s['text'] for s in merged['transcript_segments']]
    cut()
    read = media_disclosure.read_card(world.uid, cid, merged, owner=True)
    assert read.cut and read.view and [s['text'] for s in read.view['transcript_segments']] == ['Synthetic line card.']
    assert world.heard(cid) == [(-95, 5, 1), (0, 10, 7)]


@pytest.mark.parametrize('ids', ORDERS)
@pytest.mark.parametrize('source', ['phone', 'workflow', None])
def test_ordinary_sources(world, ids, source):
    seed(world)
    plain = world.documents.document('plain')
    row = plain.get().to_dict()
    if source == 'workflow':
        row.pop('audio_files')
        for blob in list(world.bucket.list_blobs(prefix=f'chunks/{world.uid}/plain/')):
            blob.delete()
    if source:
        row['source'] = source
    else:
        row.pop('source')
    plain.set(row)
    cid = run_merge(world, ids)
    target = conversations.get_conversation(world.uid, cid)
    assert target and target['has_sync_speech'] is True
    view = media_disclosure.read_card(world.uid, cid, target, owner=True).view
    assert view and [s['text'] for s in view['transcript_segments']] == [
        'Synthetic line plain.',
        'Synthetic line card.',
    ]


@pytest.mark.parametrize('kind', ['zero', 'missing', 'late', 'legacy', 'float'])
def test_ordinary_only_legacy_merge(world, kind):
    world.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    world.ordinary('a', (0, 10, 1))
    world.ordinary('b', (100, 10, 2))
    world.seed()
    a = world.documents.document('a')
    if kind == 'zero':
        a.update({'finished_at': AT, 'transcript_segments': []})
    elif kind == 'missing':
        a.update({'finished_at': None})
    elif kind == 'late':
        a.update({'finished_at': AT + timedelta(seconds=4.9)})
    elif kind == 'legacy':
        a.update(
            {
                'external_data': {
                    'merge_metadata': dict(
                        source_conversation_ids=['p', 'q'],
                        source_details=[
                            dict(id=k, started_at=AT.isoformat(), finished_at=(AT + timedelta(seconds=5)).isoformat())
                            for k in 'pq'
                        ],
                    )
                }
            }
        )
    else:
        set_clock(world, 'b', None)
    cid = run_merge(world, ('a', 'b'))
    details = world.documents.document(cid).get().get('external_data.merge_metadata.source_details')
    if kind == 'float':
        assert [d['speech'] for d in details] == ['ordinary', 'ordinary']
    else:
        assert all('speech' not in d for d in details)


@pytest.mark.parametrize('recording_first', [False, True])
def test_ordinary_merge_then_recording(world, recording_first):
    world.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    world.ordinary('a', (0, 10, 1))
    world.ordinary('b', (100, 10, 2))
    world.v3('c', 'rec', 200, 10, 7)
    world.seed()
    pair = run_merge(world, ('a', 'b'))
    cid = run_merge(world, ('c', pair) if recording_first else (pair, 'c'))
    row = conversations.get_conversation(world.uid, cid)
    assert row
    detail = media_disclosure.read_card(world.uid, cid, row, owner=True).view
    (home,) = media_disclosure.visible_cards(world.uid, [row], owner=True)
    for view in [detail, home]:
        assert view and [s['text'] for s in view['transcript_segments']] == [f'Synthetic line {k}.' for k in 'abc']
    assert world.heard(cid) == [(0, 10, 1), (100, 10, 2), (200, 10, 7)]


@pytest.mark.parametrize('failure', ['gap', 'limit'])
@pytest.mark.parametrize('mixed', [False, True])
def test_repeated_merge_requires_valid_placements_and_origins_for_typed_metadata(world, monkeypatch, failure, mixed):
    world.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    world.ordinary('a', (0, 10, 1))
    world.ordinary('b', (100, 10, 2))
    if mixed:
        world.v3('c', 'rec', 200, 10, 7)
    else:
        world.ordinary('c', (200, 10, 7))
    world.seed()
    pair = run_merge(world, ('a', 'b'))
    source = world.documents.document(pair)
    if failure == 'gap':
        row = conversations.get_conversation(world.uid, pair)
        assert row
        lines = row['transcript_segments']
        lines[1].update(start=50, end=55)
        source.update({'transcript_segments': lines})
    else:
        # The pair fits, but the next merge would need four distinct origins.
        monkeypatch.setattr(worker.merge_speech, 'LIMIT', 3)
    if mixed:
        job, tasks = submit(world, (pair, 'c'))
        asyncio.run(tasks())
        assert not world.documents.document(job.merged_conversation_id).get().exists
        assert all(world.documents.document(k).get().get('status') == 'completed' for k in (pair, 'c'))
    else:
        cid = run_merge(world, (pair, 'c'))
        details = world.documents.document(cid).get().get('external_data.merge_metadata.source_details')
        assert all('speech' not in d for d in details)


@pytest.mark.parametrize('ids', ORDERS)
def test_ordinary_source_clock_noise(world, ids):
    seed(world)
    plain = world.documents.document('plain')
    source = plain.get()
    line = source.get('transcript_segments')[0]
    plain.update(
        dict(
            finished_at=source.get('started_at') + timedelta(seconds=28.8),
            transcript_segments=[dict(line, end=28.800000000000004)],
        )
    )
    cid = run_merge(world, ids)
    row = conversations.get_conversation(world.uid, cid)
    assert row and media_disclosure.read_card(world.uid, cid, row, owner=True).view is row
    assert [s['text'] for s in row['transcript_segments']] == ['Synthetic line plain.', 'Synthetic line card.']
    assert row['transcript_segments'][0]['end'] == 28.8


def set_clock(w, cid, rid):
    start = AT + timedelta(seconds=7636.85)
    end = start + timedelta(seconds=28.8)
    w.documents.document(cid).update(
        dict(
            started_at=start,
            finished_at=end,
            transcript_segments=[dict(id='edge', text='Edge', start=0, end=28.8, is_user=True)],
        )
    )
    if rid:
        w.documents.document(rid).update(
            dict(started_at=start, finished_at=end, claims=[dict(conversation_id=cid, start=start, end=end)])
        )


@pytest.mark.parametrize('ids', ORDERS)
@pytest.mark.parametrize('both', [False, True])
def test_exact_finish_on_merged_clock(world, ids, both):
    world.documents.parent.set({'data_protection_level': 'standard', 'time_zone': 'UTC'})
    if both:
        world.v3('plain', 'first', 0, 10, 1)
    else:
        world.ordinary('plain', (0, 10, 1))
    world.v3('card', 'rec', 7636, 10, 7)
    world.seed()
    set_clock(world, 'card', 'rec')
    cid = run_merge(world, ids)
    row = conversations.get_conversation(world.uid, cid)
    assert row and media_disclosure.read_card(world.uid, cid, row, owner=True).view is row
    assert [s['text'] for s in row['transcript_segments']] == ['Synthetic line plain.', 'Edge']


@pytest.mark.parametrize('ids', ORDERS)
def test_owner_delete_after_seal_with_late_cut(world, monkeypatch, ids):
    seed(world)
    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', Mock())
    job, tasks = submit(world, ids)
    with monkeypatch.context() as patch:
        patch.setattr(worker, '_delete_conversation_and_related_data', Mock(side_effect=RuntimeError('interrupted')))
        asyncio.run(tasks())
    ref = get_firestore_client().collection(jobs.COLLECTION).document(job.job_id)
    assert ref.get().get('phase') == 'source_cleanup'
    change(world, 'plain', 'deleted_spans')
    assert job.merged_conversation_id
    conversation_tombstones.accept_deletion(world.uid, job.merged_conversation_id)
    ref.update({'reconcile_after_at': datetime.now(timezone.utc) - timedelta(seconds=1)})
    assert runner.reconcile(ref.id) == 'cleanup_requeued'
    asyncio.run(runner.run(ref.id))
    assert all(conversation_tombstones.is_deleted(world.uid, cid) for cid in ids)


@pytest.mark.parametrize('ids', ORDERS)
def test_refuse_seal_if_ordinary_overlaps_unclaimed_recording(world, ids):
    seed(world, 6)
    world.documents.document('rec').update(
        {'claims': [dict(conversation_id='card', start=AT, end=AT + timedelta(seconds=5))]}
    )
    job, tasks = submit(world, ids)
    asyncio.run(tasks())
    assert not world.documents.document(job.merged_conversation_id).get().exists
    assert all(world.documents.document(cid).get().get('status') == 'completed' for cid in ids)


def test_mcp_list_rechecks_the_original_before_showing_notes(world):
    from utils.mcp_server.handlers.conversations import conversation_cards_page_core

    seed(world)
    cid = run_merge(world, ORDERS[0])
    world.documents.document(cid).update({'structured': {'title': 'Both', 'overview': 'Kept'}})

    def listed():
        rows, _ = conversation_cards_page_core(world.uid, limit=10, cursor_kind='rest_get_conversations')
        card = next(row for row in rows if row['id'] == cid)
        assert 'merge_metadata' not in (card.get('external_data') or {})
        assert 'merge_target_job_id' not in card
        return card['structured']

    assert listed()['title'] == 'Both'
    conversation_tombstones.record_deletion(world.uid, 'plain')
    notes = listed()
    assert not notes['title'] and not notes['overview']


@pytest.mark.parametrize('ids', ORDERS)
def test_changed_claim_after_projection_rolls_back(world, monkeypatch, ids):
    from database import review_overlay_merge

    seed(world)
    job, tasks = submit(world, ids)
    transfer = review_overlay_merge.transfer

    def change_claim(*args, **kwargs):
        world.documents.document('rec').update(
            {'claims': [dict(conversation_id='card', start=AT, end=AT + timedelta(seconds=1))]}
        )
        return transfer(*args, **kwargs)

    hook = Mock(side_effect=change_claim)
    monkeypatch.setattr(review_overlay_merge, 'transfer', hook)
    asyncio.run(tasks())
    assert hook.called
    assert not world.documents.document(job.merged_conversation_id).get().exists
    assert all(world.documents.document(cid).get().get('status') == 'completed' for cid in ids)
    assert world.stored('rec') and world.stored('plain')


@pytest.mark.parametrize('ids', ORDERS)
def test_refuse_admission_when_backing_recording_is_v3_pending(world, ids):
    seed(world)
    world.documents.document('rec').update({'v3_pending': True})
    with pytest.raises(HTTPException) as err:
        submit(world, ids)
    assert err.value.status_code == 409
    assert jobs.admit(world.uid, ids, False) is None
    assert all(world.documents.document(cid).get().get('status') == 'completed' for cid in ids)


@pytest.mark.parametrize('ids', ORDERS)
def test_late_v3_pending_on_backing_recording_rolls_back_before_transfer(world, monkeypatch, ids):
    from database import review_overlay_merge

    seed(world)
    job, tasks = submit(world, ids)
    transfer = review_overlay_merge.transfer

    def mark_pending(*args, **kwargs):
        world.documents.document('rec').update({'v3_pending': True})
        return transfer(*args, **kwargs)

    hook = Mock(side_effect=mark_pending)
    monkeypatch.setattr(review_overlay_merge, 'transfer', hook)
    asyncio.run(tasks())
    assert hook.called
    assert not world.documents.document(job.merged_conversation_id).get().exists
    assert all(world.documents.document(cid).get().get('status') == 'completed' for cid in ids)
    assert world.stored('rec') and world.stored('plain')


def test_held_task_accepts_only_recordings_appended_by_claim_transfer(world, outputs, monkeypatch):
    prepare_sources(world, 'mixed')
    _, tasks, delayed, controls = outputs
    controls['later'] = True
    transfer = conversations_v3.transfer_claims
    remove = worker._delete_conversation_and_related_data

    def move(uid, sources, target):
        # A sync reader discovered another recording after the job took its snapshots.
        extra = world.documents.document('right').get().to_dict()
        world.documents.document('extra').set(dict(extra, id='extra'))
        world.documents.document('second').update({'v3_recording_ids': ['right', 'extra']})
        return transfer(uid, sources, target)

    def cleanup(*args, **kwargs):
        # Run the held worker after the transaction, while the pending verifier is still active.
        while delayed:
            delayed.pop(0)()
        return remove(*args, **kwargs)

    monkeypatch.setattr(worker, '_delete_conversation_and_related_data', cleanup)
    monkeypatch.setattr(conversations_v3, 'transfer_claims', move)
    cid, outcome = run_with_notes(world)
    assert outcome == 'completed'
    assert world.documents.document(cid).get().get('v3_recording_ids') == ['right', 'extra']
    assert [task['description'] for task in tasks] == ['Send the report']


def test_transfer_claims_refuses_v3_pending_recording(world):

    seed(world)
    card = world.documents.document('card').get().to_dict()
    assert card is not None
    world.documents.document('target').set(
        {'id': 'target', 'v3_derived': True, 'v3_recording_ids': ['rec'], 'merge_target_job_id': 'job-1'}
    )
    world.documents.document('rec').update({'v3_pending': True})
    with pytest.raises(conversations_v3.Conflict, match='merge_recording_unavailable'):
        conversations_v3.transfer_claims(world.uid, [card], {'id': 'target'})
    assert world.documents.document('rec').get().get('claims')[0]['conversation_id'] == 'card'

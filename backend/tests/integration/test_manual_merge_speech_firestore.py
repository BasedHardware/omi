"""Loopback admission, worker, playback and recovery with synthetic local audio."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi import BackgroundTasks, HTTPException

from database import conversation_merge_jobs as jobs, conversation_tombstones, conversations
from database._client import get_firestore_client
from models.conversation import MergeConversationsRequest
from routers import conversations as routes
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

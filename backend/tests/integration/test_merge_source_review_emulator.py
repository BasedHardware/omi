"""A sealed merge can finish while the archive worker still has work."""

import asyncio
from datetime import timedelta
from unittest.mock import Mock

import pytest
from google.cloud import firestore

from database import conversation_merge_jobs as jobs, conversation_tombstones, merge_cleanup
from database import conversations, privacy_check_metrics as metrics, review_transcript_changes
from database._client import get_firestore_client
from tests.integration.test_merged_original_proof_emulator import merged, world  # noqa: F401
from utils import notification_dispatch
from utils.conversations import merge_conversations, merge_conversations_job as coordinator

pytestmark = pytest.mark.integration


def due(ref):
    ref.update({'reconcile_after_at': jobs._now() - timedelta(seconds=1)})
    return coordinator.reconcile(ref.id)


def prepare(w, monkeypatch):
    job = jobs.admit(w.uid, ['a', 'b'], False)
    ref = get_firestore_client().collection(jobs.COLLECTION).document(job['job_id'])
    notice = Mock()
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', notice)
    with monkeypatch.context() as stop:
        stop.setattr(merge_conversations, 'delete_conversation_audio_files', Mock(side_effect=OSError('offline')))
        assert asyncio.run(coordinator.run(ref.id)) == 'recovery_pending'
    assert ref.get().get('phase') == 'source_cleanup'
    ref.update({'attempt_count': 4})
    assert due(ref) == 'cleanup_requeued'
    blob = w.bucket.blob(f'chunks/{w.uid}/a/1790000000.000.opus')
    blob.upload_from_string(b'data')
    return ref, job['merge_target_id'], notice, blob


@pytest.mark.parametrize('owner_deleted', [False, True])
def test_previously_ended_job_is_untouched(merged, monkeypatch, owner_deleted):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    ref.update(
        {
            'status': 'dead_letter',
            'failure_code': 'merge_cleanup_exhausted',
            'attempt_count': 5,
            'reconcile_after_at': firestore.DELETE_FIELD,
        }
    )
    if owner_deleted:
        conversation_tombstones.accept_deletion(merged.uid, target, expected_exists=True, voice_samples_too=True)
    calls = Mock()
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', calls.audio)
    monkeypatch.setattr(merge_conversations, 'delete_vector', calls.vector)
    monkeypatch.setattr(merge_conversations.conversations_db, '_delete_conversation_search_index', calls.search)
    monkeypatch.setattr(coordinator, '_accept_owner_delete', calls.owner_delete)
    refs = (ref, merged.documents.document('a'), merged.documents.document('b'))

    def snapshots():
        return [(snap.update_time, snap.to_dict()) for snap in (item.get() for item in refs)]

    before = snapshots()
    count = owner_debts()
    today = jobs._now()
    for day in (0, 1, 2):
        monkeypatch.setattr(jobs, '_now', lambda: today + timedelta(days=day))
        assert coordinator.reconcile(ref.id) == 'fenced'
    assert owner_debts() == count
    assert coordinator.reconcile(ref.id, owner_epoch=ref.get().get('lease_epoch')) == 'fenced'
    assert asyncio.run(coordinator.run(ref.id)) == 'fenced'
    assert before == snapshots()
    assert not calls.mock_calls and blob.exists()
    notice.assert_not_called()


def owner_debts():
    metrics.observe_merge_cleanup(get_firestore_client(), jobs._now() + timedelta(hours=2))
    return metrics.ORIGINALS_OWED.labels('merge_owner_deleted')._value.get()


def assert_returned(w, cid):
    row = w.documents.document(cid).get().to_dict()
    assert row['status'] == 'completed' and 'merge_job_id' not in row
    assert not any(
        row.get(key)
        for key in ('deleted', 'discarded', 'dream_duplicate', 'dream_duplicate_of', 'transcript_corrections_moved_to')
    )
    assert conversations.get_conversation(w.uid, cid)['transcript_segments']


def expire(ref):
    job = jobs.claim(ref.id)
    assert job['attempt_count'] == 5
    return due(ref)


@pytest.mark.parametrize(
    'reason', ['refused_listing', 'refused_destination', 'refused_claims', 'refused_merge', 'error']
)
def test_source_return_is_a_single_transition(merged, monkeypatch, reason):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    source = merged.documents.document('a')
    merges = merge_cleanup.OUTCOMES.labels('visible_merges')
    sources = merge_cleanup.OUTCOMES.labels('visible_sources')
    before = (merges._value.get(), sources._value.get())
    if reason == 'refused_listing':
        merged.documents.document('d').update({'sync_merged_from': ['a']})
    elif reason == 'refused_destination':
        source.update({'sync_merged_into': 'd'})
    elif reason == 'refused_claims':
        source.update({'claims': [{'conversation_id': f'card{i}'} for i in range(65)]})
    elif reason == 'refused_merge':
        ref.parent.document().set(dict(uid=merged.uid, kind=jobs.KIND, status='queued', conversation_ids=['a']))
    else:
        monkeypatch.setattr(
            merge_conversations, 'delete_conversation_audio_files', Mock(side_effect=OSError('offline'))
        )
    assert asyncio.run(coordinator.run(ref.id)) == 'completed'
    row = ref.get().to_dict()
    assert row['cleanup_reason'] == reason and merge_cleanup.SINCE not in row and 'reconcile_after_at' not in row
    assert coordinator.reconcile(ref.id) == 'fenced'
    assert asyncio.run(coordinator.run(ref.id)) == 'fenced'
    for cid in 'ab':
        assert_returned(merged, cid)
    assert (merges._value.get(), sources._value.get()) == (before[0] + 1, before[1] + 2)
    assert merged.documents.document(target).get().exists and blob.exists()
    notice.assert_called_once_with(merged.uid, target, ['a', 'b'])


def test_another_job_owns_one_source(merged, monkeypatch):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    source = merged.documents.document('a')
    source.update({'merge_job_id': 'another-job'})
    before = source.get().update_time
    count = merge_cleanup.OUTCOMES.labels('binding_changed')._value.get()
    assert expire(ref) == 'completed'
    assert source.get().update_time == before
    assert merge_cleanup.OUTCOMES.labels('binding_changed')._value.get() == count + 1
    assert_returned(merged, 'b')
    assert blob.exists()


@pytest.mark.parametrize(
    'case', ['missing', 'missing_next', 'foreign', 'onward', 'merging', 'loop', 'limit', 'deleted', 'onward_deleted']
)
def test_where_the_result_went(merged, monkeypatch, case):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    card = merged.documents.document(target)
    result = target
    if case in ('missing', 'foreign'):
        card.delete()
        if case == 'foreign':
            merged.documents.parent.parent.document(merged.uid + '-other').collection('conversations').document(
                target
            ).set({'status': 'completed'})
    elif case == 'merging':
        card.update({'status': 'merging'})
    elif case in ('onward', 'onward_deleted'):
        result = merged.merge(target, 'c')
        notice.reset_mock()
    elif case != 'deleted':
        previous = card
        for index in range(merge_cleanup.MAX_RESULTS if case == 'limit' else 1):
            cid = f'move-{index}'
            previous.set({'deleted': True, 'sync_merged_into': cid})
            previous = merged.documents.document(cid)
        if case == 'loop':
            previous.set({'deleted': True, 'sync_merged_into': target})
        if case == 'limit':
            previous.set({'status': 'completed'})
    if case in ('deleted', 'onward_deleted'):
        conversation_tombstones.accept_deletion(merged.uid, result, expected_exists=True, voice_samples_too=True)
    count = owner_debts()
    before = [merged.documents.document(cid).get().update_time for cid in 'ab']
    status = asyncio.run(coordinator.run(ref.id)) if case in ('deleted', 'merging') else expire(ref)
    assert coordinator.reconcile(ref.id) == 'fenced'
    assert blob.exists()
    if case == 'onward':
        notice.assert_called_once_with(merged.uid, result, ['a', 'b'])
    else:
        notice.assert_not_called()
    if case in ('missing', 'missing_next', 'foreign', 'onward'):
        assert status == ('completed' if case == 'onward' else 'dead_letter')
        assert merge_cleanup.SINCE not in ref.get().to_dict()
        for cid in 'ab':
            assert_returned(merged, cid)
        assert jobs.admit(merged.uid, ['a', 'b'], False)
        return
    assert status == 'cleanup_owed'
    assert [merged.documents.document(cid).get().update_time for cid in 'ab'] == before
    row = ref.get().to_dict()
    if case in ('deleted', 'onward_deleted'):
        assert 'reconcile_after_at' not in row and owner_debts() == count + 1
        assert metrics.ORIGINALS_OWED_AGE.labels('merge_owner_deleted')._value.get() > 3600
        later = jobs._now() + timedelta(days=2)
        monkeypatch.setattr(jobs, '_now', lambda: later)
        assert coordinator.reconcile(ref.id) == 'fenced'
        assert [merged.documents.document(cid).get().update_time for cid in 'ab'] == before
    else:
        assert row['reconcile_after_at'] - row[merge_cleanup.SINCE] == timedelta(days=1)
        if case == 'merging':
            card.update({'status': 'completed'})
            assert due(ref) == 'completed'
            for cid in 'ab':
                assert_returned(merged, cid)
        else:
            assert due(ref) == 'cleanup_owed'
    assert blob.exists()


@pytest.mark.parametrize('case', ['reserve', 'return', 'read', 'notice', 'lost_reply'])
def test_interruptions(merged, monkeypatch, case):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    stale = jobs.claim(ref.id)
    if case == 'notice':
        notice.side_effect = OSError('lost')
        assert due(ref) == 'completed'
    elif case == 'lost_reply':
        pending = jobs.begin_recovery(ref.id, owner_epoch=stale['lease_epoch'])
        assert merge_cleanup.end(get_firestore_client(), pending)['status'] == 'completed'
        assert merge_cleanup.end(get_firestore_client(), pending) is None
    else:
        with monkeypatch.context() as stop:
            fail = Mock(side_effect=OSError('interrupted'))
            if case == 'reserve':
                stop.setattr(merge_cleanup, 'reserve', fail)
            elif case == 'read':
                stop.setattr(merge_cleanup, 'destination', fail)
            else:
                real = merge_cleanup._release
                stop.setattr(
                    merge_cleanup,
                    '_release',
                    Mock(
                        side_effect=[
                            real(merged.documents.document('a').get().to_dict(), merged.uid, target, jobs._now()),
                            OSError('interrupted'),
                        ]
                    ),
                )
            with pytest.raises(OSError):
                due(ref)
        assert ref.get().get('status') == ('leased' if case == 'reserve' else 'cleanup_owed')
        for cid in 'ab':
            assert merged.documents.document(cid).get().get('status') == 'merging'
        assert due(ref) == 'completed'
    assert not jobs.finish(ref.id, stale['lease_epoch'])
    assert coordinator.reconcile(ref.id) == 'fenced'
    assert notice.call_count == (0 if case == 'lost_reply' else 1)
    assert blob.exists()
    for cid in 'ab':
        assert_returned(merged, cid)


def test_a_returned_conversation_accepts_new_edits_and_merges(merged, monkeypatch):
    monkeypatch.setattr(review_transcript_changes, 'repair_user_segment_vectors', lambda *a, **k: True)

    def edit(text):
        assert review_transcript_changes.edit_user_segment(merged.uid, 'a', 'a-line', text) == 'ok'

    def words(cid):
        return [s['text'] for s in conversations.get_conversation(merged.uid, cid)['transcript_segments']]

    edit('First edit')
    ref, target, notice, blob = prepare(merged, monkeypatch)
    assert expire(ref) == 'completed'
    assert words(target).count('First edit') == 1
    assert words('a') == ['Synthetic line a.']
    edit('Second edit')
    assert words('a') == ['Second edit']
    second = jobs.admit(merged.uid, ['a', 'c'], False)
    later = second['merge_target_id']
    # The first result still lists this source, so the second job also has to retain its audio.
    assert asyncio.run(coordinator.run(second['job_id'])) == 'recovery_pending'
    second_ref = ref.parent.document(second['job_id'])
    second_ref.update({'attempt_count': 4})
    assert due(second_ref) == 'cleanup_requeued'
    assert asyncio.run(coordinator.run(second['job_id'])) == 'completed'
    assert words(later).count('Second edit') == 1 and 'First edit' not in words(later)
    assert words(target).count('First edit') == 1


def test_deletion_after_a_return(merged, monkeypatch):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    assert expire(ref) == 'completed'
    conversation_tombstones.accept_deletion(merged.uid, 'a', expected_exists=True, voice_samples_too=True)
    assert conversation_tombstones.is_deleted(merged.uid, 'a')
    assert merged.documents.document(target).get().exists


@pytest.mark.parametrize('status', ['failed', 'processing', 'completed', 'merging'])
def test_return_preserves_a_status_chosen_elsewhere(merged, monkeypatch, status):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    source = merged.documents.document('a')
    source.update({'status': status})
    other = merged.documents.document('b')
    other.update({'dream_duplicate_of': 'another', 'dream_duplicate': True})
    assert expire(ref) == 'completed'
    row = source.get().to_dict()
    assert row['status'] == ('completed' if status == 'merging' else status)
    assert not any(
        row.get(key) for key in ('merge_job_id', 'dream_duplicate_of', 'dream_duplicate', 'deleted', 'discarded')
    )
    assert other.get().get('dream_duplicate_of') == 'another' and other.get().get('dream_duplicate')
    assert blob.exists()


@pytest.mark.parametrize('onward', [False, True])
def test_owner_delete_wins_during_the_return(merged, monkeypatch, onward):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    from google.api_core.exceptions import Aborted
    from google.cloud.firestore_v1.document import DocumentReference
    from google.cloud.firestore_v1.transaction import Transaction

    ref, target, notice, blob = prepare(merged, monkeypatch)
    result = merged.merge(target, 'c') if onward else target
    notice.reset_mock()
    job = jobs.claim(ref.id)
    pending = jobs.begin_recovery(ref.id, owner_epoch=job['lease_epoch'])
    before = [merged.documents.document(cid).get().update_time for cid in 'ab']
    read = DocumentReference.get
    original = Transaction._commit
    paths = {}
    raced = []

    def watch(doc, *args, **kwargs):
        tx = kwargs.get('transaction')
        if tx is not None:
            paths.setdefault(id(tx), set()).add(doc.path)
        return read(doc, *args, **kwargs)

    def commit(tx):
        if not raced:
            raced.append(True)
            for cid in {target, result}:
                assert merged.documents.document(cid).path in paths[id(tx)]
                assert merged.documents.parent.collection('deleted_conversations').document(cid).path in paths[id(tx)]
            with ThreadPoolExecutor(max_workers=1) as pool:
                deletion = pool.submit(
                    conversation_tombstones.accept_deletion,
                    merged.uid,
                    result,
                    expected_exists=True,
                    voice_samples_too=True,
                )
                try:
                    deletion.result(timeout=2)
                except TimeoutError:
                    # Pessimistic emulator transactions hold the read locks until rollback.
                    tx._rollback()
                    deletion.result(timeout=30)
                    raise Aborted('retry behind the owner delete')
        return original(tx)

    monkeypatch.setattr(DocumentReference, 'get', watch)
    monkeypatch.setattr(Transaction, '_commit', commit)
    assert merge_cleanup.end(get_firestore_client(), pending)['result_state'] == 'deleted'
    assert raced and conversation_tombstones.is_deleted(merged.uid, result)
    assert ref.get().get('status') == 'cleanup_owed'
    assert 'reconcile_after_at' not in ref.get().to_dict()
    assert [merged.documents.document(cid).get().update_time for cid in 'ab'] == before
    assert blob.exists()
    notice.assert_not_called()

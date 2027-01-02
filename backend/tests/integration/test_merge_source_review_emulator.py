"""A sealed merge retains its source bindings during review."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import timedelta
from unittest.mock import Mock

import pytest
from google.cloud import firestore

from database import conversation_merge_jobs as jobs, conversation_tombstones, merge_cleanup
from database import archive_links, conversations, go_conversation_purge, privacy_check_metrics as metrics
from database import conversation_batch_purge_jobs as queue, session_audio_purge_jobs as audio
from database._client import get_firestore_client
from tests.integration.test_merged_original_proof_emulator import delete, expire, merged, world  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import _pass
from tests.support.purge_dispatch import purge_tasks  # noqa: F401
from utils.batch_pipeline import archive_followup
from utils import notification_dispatch
from utils.conversations import merge_conversations, merge_conversations_job as coordinator

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolated_jobs(merged):
    yield
    # These fixtures share short conversation IDs. Clear only this synthetic account's global jobs.
    expire(merged)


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


def sources(w):
    return [w.documents.document(cid).get().to_dict() for cid in 'ab']


def assert_bound(w, ref):
    for row in sources(w):
        assert row['status'] == 'merging' and row['merge_job_id'] == ref.id
        assert not conversations.is_visible_conversation(row, include_discarded=False)


def assert_result(w, target):
    from routers import conversations as api
    from tests.unit.test_merge_own_audio import RATE
    from utils.other import storage

    result = api.get_conversation_by_id(
        target, source=None, include_discarded=False, uid=w.uid, include_translations=False, translation_cursor=None
    )
    assert result['status'] == 'completed'
    assert [line['text'] for line in result['transcript_segments']] == ['Synthetic line a.', 'Synthetic line b.']
    w.assert_every_file_readable(target)
    timestamps = [stamp for item in result['audio_files'] for stamp in item['chunk_timestamps']]
    pcm = storage.download_audio_chunks_and_merge(w.uid, target, timestamps, fill_gaps=False, sample_rate=RATE)
    assert pcm == b'\x01' * (20 * RATE) + b'\x02' * (20 * RATE)


@pytest.mark.parametrize(
    'reason', ['refused_listing', 'refused_destination', 'refused_claims', 'refused_merge', 'error']
)
def test_review_keeps_the_seal_and_announces_the_result_once(merged, monkeypatch, reason):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    source = merged.documents.document('a')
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
    assert asyncio.run(coordinator.run(ref.id)) == 'cleanup_owed'
    row = ref.get().to_dict()
    assert row['cleanup_reason'] == reason and row['cleanup_result'] == 'live'
    assert row['phase'] == 'source_cleanup' and 'expires_at' not in row
    assert_bound(merged, ref)
    assert_result(merged, target)
    before = sources(merged)
    assert due(ref) == 'cleanup_owed'
    assert sources(merged) == before and blob.exists()
    assert ref.get().get(merge_cleanup.SINCE) == row[merge_cleanup.SINCE]
    assert asyncio.run(coordinator.run(ref.id)) == 'fenced'
    notice.assert_called_once_with(merged.uid, target, ['a', 'b'])


@pytest.mark.parametrize(
    'case', ['live', 'missing', 'deleted', 'onward', 'onward_deleted', 'merging', 'incomplete', 'locked', 'kept']
)
def test_destination_at_first_review(merged, monkeypatch, case):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    result = merged.merge(target, 'c') if case.startswith('onward') else target
    notice.reset_mock()
    card = merged.documents.document(result)
    if case == 'missing':
        card.delete()
    elif case == 'merging':
        card.update({'status': 'merging'})
    elif case == 'locked':
        card.update({'is_locked': True})
    elif case == 'kept':
        merged.documents.parent.collection('deleted_conversations').document(result).set({'kept_by_merge': True})
    elif case == 'incomplete':
        card.update({'status': 'processing'})
    elif case.endswith('deleted'):
        conversation_tombstones.accept_deletion(merged.uid, result, expected_exists=True, voice_samples_too=True)
    before = sources(merged)
    deleted = owner_debts()
    absent = metrics.ORIGINALS_OWED.labels('merge_result_missing')._value.get()
    pending = metrics.ORIGINALS_OWED.labels('merge_cleanup')._value.get()
    stale = jobs.claim(ref.id)
    assert due(ref) == 'cleanup_owed'
    assert not jobs.finish(ref.id, stale['lease_epoch'])
    assert sources(merged) == before and blob.exists()
    assert owner_debts() == deleted + int(case.endswith('deleted'))
    assert metrics.ORIGINALS_OWED.labels('merge_result_missing')._value.get() == absent + int(case == 'missing')
    assert metrics.ORIGINALS_OWED.labels('merge_cleanup')._value.get() == pending + 1
    row = ref.get().to_dict()
    if case in ('live', 'onward'):
        notice.assert_called_once_with(merged.uid, result, ['a', 'b'])
    else:
        notice.assert_not_called()
    if case.endswith('deleted'):
        assert 'reconcile_after_at' not in row
        assert row[merge_cleanup.DELETED] == row[merge_cleanup.SINCE]
    elif case == 'missing':
        assert row[merge_cleanup.MISSING] == row[merge_cleanup.SINCE]
        card.set({'status': 'completed'})
        assert due(ref) == 'cleanup_owed'
        assert merge_cleanup.MISSING not in ref.get().to_dict()
        notice.assert_not_called()


@pytest.mark.parametrize('case', ['late_error', 'owner_delete', 'missing', 'stalled'])
def test_fifth_attempt_at_the_document_commit(merged, monkeypatch, case):
    ref, target, notice, _ = prepare(merged, monkeypatch)
    real = go_conversation_purge.delete_document
    observed = []

    def pause(*args, **kwargs):
        if not observed:
            if case == 'owner_delete':
                conversation_tombstones.accept_deletion(
                    merged.uid, target, expected_exists=True, voice_samples_too=True
                )
            if case == 'missing':
                merged.documents.document(target).delete()
            observed.append((sources(merged), [merged.stored(cid) for cid in 'ab']))
            if case != 'stalled':
                raise OSError('interrupted')
            assert due(ref) == 'cleanup_owed'
        return real(*args, **kwargs)

    monkeypatch.setattr(go_conversation_purge, 'delete_document', pause)
    assert asyncio.run(coordinator.run(ref.id)) == ('fenced' if case == 'stalled' else 'cleanup_owed')
    assert ref.get().get('status') == 'cleanup_owed'
    assert observed == [(sources(merged), [merged.stored(cid) for cid in 'ab'])]
    assert_bound(merged, ref)
    if case in ('owner_delete', 'missing'):
        assert ref.get().get('cleanup_result') == ('deleted' if case == 'owner_delete' else 'missing')
        notice.assert_not_called()
    else:
        assert_result(merged, target)
        notice.assert_called_once_with(merged.uid, target, ['a', 'b'])


def test_final_check_of_result_before_completion(merged, monkeypatch):
    ref, target, notice, _ = prepare(merged, monkeypatch)
    finish = jobs.finish

    def check(*args, **kwargs):
        merged.documents.document(target).delete()
        return finish(*args, **kwargs)

    monkeypatch.setattr(jobs, 'finish', check)
    assert asyncio.run(coordinator.run(ref.id)) == 'cleanup_owed'
    assert ref.get().get('cleanup_result') == 'missing'
    notice.assert_not_called()


def test_only_one_sweep_can_announce(merged, monkeypatch):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    jobs.claim(ref.id)
    ref.update({'reconcile_after_at': jobs._now() - timedelta(seconds=1)})
    start = Barrier(2)

    def sweep():
        start.wait(timeout=10)
        return coordinator.reconcile(ref.id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(f.result() for f in [pool.submit(sweep), pool.submit(sweep)]) == ['cleanup_owed', 'fenced']
    assert_bound(merged, ref)
    assert blob.exists()
    notice.assert_called_once_with(merged.uid, target, ['a', 'b'])


def test_first_commit_without_dispatch(merged, monkeypatch):
    ref, _, notice, blob = prepare(merged, monkeypatch)
    stale = jobs.claim(ref.id)
    # Stop after Firestore commits, before the caller dispatches.
    assert jobs.begin_recovery(ref.id, owner_epoch=stale['lease_epoch'])['first_review']
    assert coordinator.reconcile(ref.id, owner_epoch=stale['lease_epoch']) == 'fenced'
    assert due(ref) == 'cleanup_owed'
    assert jobs.claim(ref.id) is None
    assert_bound(merged, ref)
    assert blob.exists()
    notice.assert_not_called()


def test_late_link_with_a_shared_recording(merged, monkeypatch, purge_tasks):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    merged.documents.document('a').update({'sync_merged_from': ['d']})
    merged.documents.document('d').set(
        {'id': 'd', 'deleted': True, 'discarded': True, 'sync_merged_into': 'a', 'started_at': audio._now()}
    )
    client = get_firestore_client()
    blob = merged.bucket.blob(f'raw-mobile-batch/{merged.uid}/late.opus')
    blob.metadata = {'conversation_id': 'unknown'}
    blob.upload_from_string(b'late')
    archive_links.register(merged.uid, 'content', blob.name, None)
    link = archive_links.pending(client, merged.uid, 'content')
    delete(merged, merged.merge('a', 'b'))
    mark = merged.documents.parent.collection('deleted_conversations').document('d').get().to_dict()
    assert mark['kept_by_merge'] and mark[conversation_tombstones.ERASED_WITH] == 'a'
    assert 'sync_merged_into' not in mark
    link.update({'state': 'ready', 'ids': ['d']})
    archive_followup.deliver(client, merged.bucket, link.get())
    collection = client.collection(queue.SESSION_AUDIO_COLLECTION)
    decisions = metrics.ORIGINAL_DECISIONS.labels('missing_claimants')._value
    stock = metrics.ORIGINAL_STOCK.labels('shared')._value
    for cid in ('a', 'd'):
        for name in ('a', 'd'):
            ref = audio.originals_ref(client, merged.uid, name)
            if 'original_due' in (ref.get().to_dict() or {}):
                ref.update({'original_due': audio._now() + timedelta(hours=-1 if name == cid else 1)})
        before = decisions.get()
        _pass(purge_tasks)
    metrics.observe_session_audio_overdue(collection, audio._now())
    assert blob.exists() and audio.originals_ref(client, merged.uid, 'd').get().get('last_outcome') == 'shared'
    assert decisions.get() > before and stock.get() >= 1


@pytest.mark.parametrize('attempt', [2, 3, 4, 5])
def test_successful_cleanup_notice_order(merged, monkeypatch, attempt):
    ref, target, notice, _ = prepare(merged, monkeypatch)
    ref.update({'attempt_count': attempt - 1})
    at_dispatch = []
    notice.side_effect = lambda *_: at_dispatch.append(ref.get().get('status'))
    assert asyncio.run(coordinator.run(ref.id)) == 'completed'
    assert at_dispatch == ['completed' if attempt == 5 else 'leased']
    notice.assert_called_once_with(merged.uid, target, ['a', 'b'])


def test_review_tracks_a_later_owner_deletion(merged, monkeypatch):
    ref, target, notice, blob = prepare(merged, monkeypatch)
    jobs.claim(ref.id)
    assert due(ref) == 'cleanup_owed'
    earlier = ref.get().get(merge_cleanup.SINCE) - timedelta(hours=2)
    ref.update({merge_cleanup.SINCE: earlier})
    before = sources(merged)
    count = owner_debts()
    conversation_tombstones.accept_deletion(merged.uid, target, expected_exists=True, voice_samples_too=True)
    assert due(ref) == 'cleanup_owed'
    row = ref.get().to_dict()
    assert owner_debts() == count + 1
    assert 'reconcile_after_at' not in row
    assert row[merge_cleanup.SINCE] == earlier
    assert row[merge_cleanup.DELETED] == row['updated_at'] > earlier
    assert sources(merged) == before and blob.exists()
    notice.assert_called_once_with(merged.uid, target, ['a', 'b'])


@pytest.mark.parametrize('onward', [False, True])
def test_review_observes_owner_deletion_at_commit(merged, monkeypatch, onward):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    from google.api_core.exceptions import Aborted
    from google.cloud.firestore_v1.document import DocumentReference
    from google.cloud.firestore_v1.transaction import Transaction

    ref, target, notice, blob = prepare(merged, monkeypatch)
    result = merged.merge(target, 'c') if onward else target
    notice.reset_mock()
    job = jobs.claim(ref.id)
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
    assert coordinator.reconcile(ref.id, owner_epoch=job['lease_epoch']) == 'cleanup_owed'
    assert ref.get().get('cleanup_result') == 'deleted'
    assert raced and conversation_tombstones.is_deleted(merged.uid, result)
    assert ref.get().get('status') == 'cleanup_owed'
    assert 'reconcile_after_at' not in ref.get().to_dict()
    assert [merged.documents.document(cid).get().update_time for cid in 'ab'] == before
    assert blob.exists()
    notice.assert_not_called()

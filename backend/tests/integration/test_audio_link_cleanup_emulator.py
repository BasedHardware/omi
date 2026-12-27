"""Archive cleanup with the Firestore emulator and local object storage."""

import json
import socket
import time
from datetime import timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import archive_links as links, legal_holds, owner_data_registry
from database import conversation_batch_purge_jobs as queue, session_audio_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database._client import delete_collection_recursive
from database.privacy_check_metrics import ORIGINAL_STOCK, SESSION_AUDIO_PURGE_PASSES
from scripts import list_late_originals
from tests.integration.test_card_delete_atomic_firestore import _sealed_merge
from tests.integration.test_session_audio_purge_emulator import _deliver, _pass, bucket, plane, purge_tasks, route, sent
from utils.batch_pipeline import archive_followup as follow
from utils.conversations.deletion_batch_purge import deferred_batch_purges
from utils.other import storage
from utils.other.local_storage import LocalBlob

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'true')
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'true')
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    monkeypatch.setattr(LocalBlob, 'time_created', follow._FIRST_CREATION, raising=False)


def original(plane, bucket, cid='c', name='file', prefix='raw-mobile-batch', **fields):
    blob = bucket.blob(f'{prefix}/{plane.uid}/{name}')
    blob.metadata = {'conversation_id': cid, **fields}
    blob.upload_from_string(b'synthetic')
    return blob


def register(plane, blob):
    links.register(plane.uid, 'content', blob.name, None)
    return links.pending(plane.client, plane.uid, 'content')


def records(plane):
    return [
        s.reference
        for s in plane.client.collection(queue.SESSION_AUDIO_COLLECTION).stream()
        if s.to_dict().get('originals')
    ]


def due(ref):
    ref.update({'original_due': jobs._now() - timedelta(seconds=1)})


def mark_of(plane, cid):
    return plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}')


def sweep(plane, cid='c'):
    if not mark_of(plane, cid).get().exists:  # The route has written it by now, from the card.
        now = jobs._now()
        mark_of(plane, cid).set({'deleted_at': now, 'created_at': now, 'erases_voice_samples': True})
    storage.delete_privacy_conversation_audio(plane.uid, cid, owner_delete=True, keep_shared_originals=True)


@pytest.mark.parametrize('target', ['c', 'n'])
def test_link_settlement(plane, bucket, sent, target, monkeypatch):
    blob = original(plane, bucket)
    ref = register(plane, blob)
    plane.client.document(f'users/{plane.uid}/conversations/n').set({'deleted': False})
    sweep(plane)
    (job,) = records(plane)
    before = job.get().to_dict()
    assert timedelta(minutes=10) == before['original_due'] - before['armed_at']
    assert 'due_at' not in before and 'overdue_at' not in before and 'uid' not in before
    assert before['original_overdue_at'] == before['original_due'] + jobs.OVERDUE_AFTER
    sweep(plane)
    assert blob.exists() and job.get().get('original_due') == before['original_due']
    assert records(plane) == [job]
    due(job)
    assert '"open"' in _pass(sent)[0][1]
    previous = sent[-1]
    assert 'superseded' in _deliver(previous)[1]
    assert job.get().get('original_due') > jobs._now() + timedelta(minutes=19)
    ref.update({'state': 'ready', 'ids': [target]})
    follow.deliver(plane.client, bucket, ref.get())
    assert not ref.get().exists
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'false')
    due(job)
    outcome = _pass(sent)[0][1]
    if target == 'n':
        assert 'shared' in outcome and blob.exists()
        assert job.get().get('last_outcome') == 'shared'
        assert 'original_due' not in job.get().to_dict() and _pass(sent) == []
    else:
        assert 'erased' in outcome and not blob.exists() and not job.get().exists
    assert _deliver(previous)[0] == 200


@pytest.mark.parametrize('why', ['slow', 'error', 'limit', 'malformed'])
def test_inconclusive_lookup(plane, bucket, monkeypatch, why):
    a = original(plane, bucket)
    b = original(plane, bucket, prefix='raw-sync')
    if why == 'limit':
        register(plane, a)
        monkeypatch.setattr(links, 'LINK_LIMIT', 1)
    elif why == 'malformed':
        register(plane, a).update({'paths': 'invalid'})
    elif why == 'error':
        monkeypatch.setattr(links, 'open_paths', Mock(side_effect=RuntimeError('unavailable')))
    start = time.monotonic()
    if why == 'slow':
        with socket.create_server(('127.0.0.1', 0)) as silent, monkeypatch.context() as patch:
            patch.setenv('FIRESTORE_EMULATOR_HOST', f'127.0.0.1:{silent.getsockname()[1]}')
            stalled = firestore.Client(project=plane.client.project, credentials=AnonymousCredentials())
            patch.setattr(links, 'get_firestore_client', lambda: stalled)
            sweep(plane)
        assert time.monotonic() - start > 1.5
    else:
        sweep(plane)
    assert time.monotonic() - start < 3.5
    assert a.exists() and b.exists()
    (job,) = records(plane)
    assert job.get().get('last_outcome') == 'open'


def left_waiting(plane, blob, state, days, **fields):
    """A link that nothing has moved for so many days."""
    when = time.time() - days * 86400
    ref = register(plane, blob)
    ref.update({'state': state, 'registered': when, 'since': when, **fields})
    return ref


@pytest.mark.parametrize('state', ['waiting', 'ready', 'unresolved'])
@pytest.mark.parametrize('days, reason', [(8, 'record_jobs_missing'), (15, 'other'), (400, 'answered_success')])
def test_time_alone_allows_no_erasure(plane, bucket, sent, state, days, reason):
    blob = original(plane, bucket)
    card(plane, 'c')
    link = left_waiting(plane, blob, state, days, wait_reason=reason)
    owner_deletes(plane, 'c')
    (job,) = records(plane)
    job.update({'armed_at': jobs._now() - timedelta(days=days), 'round': 30})
    for _ in range(2):  # The owner's delete stays owed, and shows as overdue.
        due(job)
        assert '"open"' in _pass(sent)[0][1] and blob.exists()
        assert job.get().get('original_open') == job.get().get('armed_at')
        assert job.get().get('original_due') <= jobs._now() + timedelta(days=1)
    link.delete()
    due(job)
    assert '"erased"' in _pass(sent)[0][1] and not blob.exists() and not records(plane)


@pytest.mark.parametrize('state', ['waiting', 'ready', 'unresolved'])
@pytest.mark.parametrize('order', ['c link n', 'c n link', 'n c link', 'link c n', 'link n c', 'n link c'])
def test_words_that_come_late_are_waited_for(plane, bucket, sent, state, order):
    """The file still names only ``c``. Some of its words go to ``n`` in the end, long after it was sent."""
    for cid in 'cn':
        card(plane, cid)
    blob = original(plane, bucket)
    link = left_waiting(plane, blob, state, 30)
    for step in order.split():
        assert blob.exists()
        if step == 'link':
            link.update({'state': 'ready', 'ids': ['c', 'n']})
            follow.deliver(plane.client, bucket, link.get())
            assert not link.get().exists
        else:
            owner_deletes(plane, step)
        for row in records(plane):
            if row.get().get('last_outcome') == 'open':
                due(row)
                _pass(sent)
        if step != order.split()[-1] and not link.get().exists and 'c' in order.split()[: order.split().index(step)]:
            assert [row.get().get('last_outcome') for row in records(plane)] == ['shared']
    assert not blob.exists() and not records(plane)


def test_a_pause_keeps_what_is_owed(plane, bucket, sent, monkeypatch):
    for cid in 'cz':
        card(plane, cid)
    blob = original(plane, bucket)
    link = register(plane, blob)
    owner_deletes(plane, 'c')
    (job,) = records(plane)
    link.delete()
    monkeypatch.delenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED')  # On by default.
    for wait in (timedelta(minutes=19), timedelta(minutes=39)):
        due(job)
        assert '"paused"' in _pass(sent)[0][1] and blob.exists()
        row = job.get().to_dict()
        assert row['last_outcome'] == 'paused' and row['original_open'] == row['armed_at']
        assert row['original_due'] > jobs._now() + wait
    alone = original(plane, bucket, cid='z', name='alone')
    owner_deletes(plane, 'z')
    assert not alone.exists() and blob.exists(), 'a delete of its owner goes on'
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    due(job)
    assert '"erased"' in _pass(sent)[0][1] and not blob.exists() and not records(plane)


def test_fenced_registration_and_replay(plane, bucket):
    blob = original(plane, bucket)
    gate = dict(kind='audio_conversation_deletion', token='peer')
    legal_holds.acquire_destructive_operation(plane.uid, **gate)
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        register(plane, blob)
    assert not links.pending(plane.client, plane.uid, 'content').get().exists
    legal_holds.finish_destructive_operation(plane.uid, **gate, outcome='completed')
    ref = register(plane, blob)
    ref.update({'state': 'ready', 'ids': ['n'], 'due': 1})
    register(plane, original(plane, bucket, name='second'))
    assert ref.get().get('ids') == ['n'] and ref.get().get('due') == 1
    assert len(ref.get().get('paths')) == 2


def test_hold_busy_and_resume(plane, bucket, sent):
    blob = original(plane, bucket)
    ref = register(plane, blob)
    sweep(plane)
    (job,) = records(plane)
    ref.delete()
    gate = dict(kind='audio_conversation_deletion', token='peer')
    legal_holds.acquire_destructive_operation(plane.uid, **gate)
    due(job)
    assert '"busy"' in _pass(sent)[0][1]
    legal_holds.finish_destructive_operation(plane.uid, **gate, outcome='completed')
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
    due(job)
    assert '"held"' in _pass(sent)[0][1] and blob.exists()
    assert 'original_open' not in job.get().to_dict()
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', active=False)
    due(job)
    assert '"erased"' in _pass(sent)[0][1] and not blob.exists()


def test_wipe_and_chunk_scope(plane, bucket, sent):
    blob = original(plane, bucket)
    register(plane, blob)
    sweep(plane)
    (job,) = records(plane)
    chunk = jobs.owe(plane.uid, 'c', due_in_seconds=0)
    owner_data_registry.erase_owner_records(plane.uid, plane.client, delete_collection_recursive)
    assert not job.get().exists
    assert plane.client.collection(queue.SESSION_AUDIO_COLLECTION).document(chunk).get().exists
    assert '"erased"' in _pass(sent)[0][1] and blob.exists()


@pytest.mark.parametrize('order', [('c', 'n'), ('n', 'c')])
def test_shared_ownership(plane, bucket, sent, order):
    card(plane, 'x')
    blob = original(plane, bucket, conversation_ids='["c","n"]', final_conversation_ids='["c","x"]')
    for cid in order:
        sweep(plane, cid)
    assert len(records(plane)) == 2 and blob.exists() and not _pass(sent)


def test_retry_child_and_overdue(plane, bucket, sent):
    blob = original(plane, bucket)
    ref = register(plane, blob)
    ref.update({'state': 'unresolved', 'generation': 123})
    sweep(plane)
    (job,) = records(plane)
    overdue = SESSION_AUDIO_PURGE_PASSES.labels('overdue')._value
    before = overdue.get()
    job.update({'original_open': jobs._now() - timedelta(days=14)})
    assert not _pass(sent)
    assert overdue.get() == before
    job.update({'original_open': jobs._now() - timedelta(days=16)})
    assert not _pass(sent)
    assert overdue.get() == before + 1
    job.update({'original_open': jobs._now(), 'original_overdue_at': jobs._now()})
    assert not _pass(sent)
    assert overdue.get() == before + 2
    ref.delete()
    due(job)
    assert 'erased' in _pass(sent)[0][1]


@pytest.mark.parametrize('other', [True, False])
@pytest.mark.parametrize('case', ['resent', 'discovered', 'covered', 'partial', 'cut'])
def test_finished_links(plane, bucket, case, other):
    blob = original(plane, bucket)
    ref = register(plane, blob)
    if case == 'resent':
        register(plane, blob)
    if case == 'partial':
        follow.patch(blob, plane.uid, ['c'], True, incomplete=True)
    follow.patch(
        blob,
        plane.uid,
        ['c', 'n'] if other else ['c'],
        case in ('discovered', 'resent'),
        incomplete=case in ('covered', 'cut'),
    )
    if case == 'covered':
        ref.set({'owner': plane.uid, 'state': 'covered', 'path': blob.name, 'generation': blob.generation})
    else:
        ref.delete()
    sweep(plane)
    assert blob.exists() == other
    assert [r.get().get('last_outcome') for r in records(plane)] == (['shared'] if other else [])


@pytest.mark.parametrize('cancel', [False, True])
def test_unlinked_upload_has_its_own_lifecycle(plane, bucket, cancel):
    blob = original(plane, bucket, cid='unknown', sync_job_id='job')
    register(plane, blob)
    if cancel:
        with storage.audio_purge_gate(plane.uid):
            assert storage.delete_unlinked_upload_archives(plane.uid, 'job', (blob.name,)) == 1
    else:
        storage.delete_rejected_upload_archives(plane.uid, 'job', [blob.name])
    assert not blob.exists() and not records(plane)


def test_shared_inventory_includes_large_link_sets(plane, bucket, sent):
    owners = [f'owner{i}' for i in range(65)]
    blob = original(plane, bucket, conversation_ids=json.dumps(owners))
    sweep(plane)
    (job,) = records(plane)
    assert job.get().get('last_outcome') == 'shared' and not _pass(sent) and blob.exists()


@pytest.mark.parametrize('before', [True, False])
def test_interrupted_owner_sweep(plane, bucket, sent, monkeypatch, before):
    card(plane, 'c')
    blob = original(plane, bucket)
    link = register(plane, blob)
    with deferred_batch_purges(plane.uid):
        tombstones.record_deletion(plane.uid, 'c', owes=tombstones.DeleteScope.CONVERSATION)
    parent = queue.erasure_job_ref(plane.client, plane.uid, 'c', collection=queue.PARTIAL_ERASURE_COLLECTION)
    owe = jobs.owe_originals

    def stop(*args):
        if not before:
            owe(*args)
        raise InterruptedError()

    with monkeypatch.context() as patch:
        patch.setattr(jobs, 'owe_originals', stop)
        with pytest.raises(InterruptedError):
            sweep(plane)
    assert parent.get().exists and bool(records(plane)) != before
    sweep(plane)
    (job,) = records(plane)
    link.delete()
    due(job)
    assert 'erased' in _pass(sent)[0][1] and not blob.exists()


def test_earlier_dispatch_and_recreated_record(plane, bucket, sent):
    blob = original(plane, bucket)
    ref = register(plane, blob)
    sweep(plane)
    (job,) = records(plane)
    due(job)
    stale, _ = queue.claim_dispatch(job.id, collection=queue.SESSION_AUDIO_COLLECTION)
    due(job)
    current, _ = queue.claim_dispatch(job.id, collection=queue.SESSION_AUDIO_COLLECTION)
    assert 'generation' not in job.get().to_dict()
    assert job.get().get('original_generation') == current
    ref.delete()
    assert 'superseded' in _deliver(dict(job_id=job.id, generation=stale))[1] and blob.exists()
    assert 'erased' in _deliver(dict(job_id=job.id, generation=current))[1]
    blob = original(plane, bucket)
    register(plane, blob)
    sweep(plane)
    assert 'superseded' in _deliver(dict(job_id=job.id, generation=current))[1] and blob.exists()


def test_chunk_passes_do_not_revisit_originals(plane, bucket, sent):
    for cid in ['source', 'rollback', 'automatic']:
        blob = original(plane, bucket, cid=cid, name=cid)
        batch = plane.client.batch()
        jobs.schedule(batch, plane.client, plane.uid, [], cid, [])
        batch.commit()
        job = jobs._delete_ref(plane.client, plane.uid, cid)
        job.update({'due_at': jobs._now(), 'armed_at': jobs._now() - timedelta(days=2)})
        assert 'erased' in _pass(sent)[0][1] and blob.exists() and not job.get().exists


def test_mixed_inventory_finishes_with_shared_work(plane, bucket, sent):
    waiting = original(plane, bucket)
    shared = original(plane, bucket, name='shared', final_conversation_ids='["n"]')
    link = register(plane, waiting)
    sweep(plane)
    (job,) = records(plane)
    assert job.get().get('last_outcome') == 'open'
    link.delete()
    due(job)
    assert 'shared' in _pass(sent)[0][1]
    assert not waiting.exists() and shared.exists() and not _pass(sent)
    assert job.get().get('last_outcome') == 'shared'


def test_replay_preserves_live_and_redirected_targets(plane, bucket, sent):
    blob = original(plane, bucket)
    link = register(plane, blob)
    sweep(plane)
    (job,) = records(plane)
    link.delete()
    mark_of(plane, 'c').delete()
    target = plane.client.document(f'users/{plane.uid}/conversations/c')
    for row in [{'deleted': False}, {'deleted': True, 'sync_merged_into': 'survivor'}]:
        target.set(row)
        due(job)
        assert 'open' in _pass(sent)[0][1] and blob.exists()
    job.update({'armed_at': jobs._now() - timedelta(days=16)})
    due(job)
    assert 'shared' in _pass(sent)[0][1] and blob.exists()
    assert not {'original_due', 'original_overdue_at', 'original_open'} & set(job.get().to_dict())


def test_finished_receipts_do_not_use_the_lookup_limit(plane, bucket, monkeypatch):
    monkeypatch.setattr(links, 'LINK_LIMIT', 3)
    for index in range(5):
        path = f'raw-mobile-batch/{plane.uid}/covered{index}'
        links.pending(plane.client, plane.uid, path).set(
            {'owner': plane.uid, 'state': 'covered', 'path': path, 'generation': 1}
        )
    blob = original(plane, bucket)
    sweep(plane)
    assert not blob.exists() and not records(plane)


storage_targets = storage.owner_storage_targets
NAMED = {
    'old links': dict(cid='multiple', conversation_ids='["c","n"]'),
    'final links': dict(cid='c', final_conversation_ids='["c","n"]'),
    'only the final link of the other': dict(cid='c', final_conversation_ids='["n"]'),
    'sent before a conversation was known': dict(cid='unknown', final_conversation_ids='["c","n"]'),
    'both kinds': dict(cid='multiple', conversation_ids='["c","n"]', final_conversation_ids='["n"]'),
}


def card(plane, cid, **row):
    plane.client.document(f'users/{plane.uid}/conversations/{cid}').set({'created_at': jobs._now(), **row})


def owner_deletes(plane, cid):
    """The mark, the row, then the sweep, as the route does it."""
    with deferred_batch_purges(plane.uid):
        tombstones.record_deletion(plane.uid, cid, owes=tombstones.DeleteScope.CONVERSATION)
    plane.client.document(f'users/{plane.uid}/conversations/{cid}').delete()
    sweep(plane, cid)


@pytest.mark.parametrize('order', ['cn', 'nc'])
@pytest.mark.parametrize('names', NAMED.values(), ids=NAMED)
def test_the_last_delete_takes_the_original(plane, bucket, sent, names, order):
    for cid in 'cnz':
        card(plane, cid)
    blob = original(plane, bucket, **names)
    alone = original(plane, bucket, cid='z', name='alone')
    owner_deletes(plane, order[0])
    assert blob.exists() and [row.get().get('last_outcome') for row in records(plane)] in (['shared'], [])
    owner_deletes(plane, order[1])
    assert not blob.exists() and not records(plane) and not _pass(sent)
    assert alone.exists()


@pytest.mark.parametrize('order', ['cnx', 'xnc', 'nxc'])
@pytest.mark.parametrize(
    'names', [dict(cid='multiple', conversation_ids='["c","n","x"]'), dict(final_conversation_ids='["c","n","x"]')]
)
def test_a_living_conversation_keeps_the_original(plane, bucket, sent, names, order):
    for cid in 'cnxz':
        card(plane, cid)
    blob = original(plane, bucket, **names)
    for cid in order[:2] + 'z':
        owner_deletes(plane, cid)
        assert blob.exists() and not _pass(sent)
    assert {row.get().get('original_id') for row in records(plane)} == set(order[:2])
    owner_deletes(plane, order[2])
    assert not blob.exists() and not records(plane)


@pytest.mark.parametrize('order', ['cn', 'nc', 'n'])
@pytest.mark.parametrize('how', ['row', 'mark', 'by hand'])
def test_merged_conversations_count_as_one(plane, bucket, sent, how, order):
    """``m`` went into ``n``. What says so is its row, its mark, or only the job of a merge by hand."""
    for cid in 'cn':
        card(plane, cid)
    if how == 'row':
        card(plane, 'm', deleted=True, sync_merged_into='n')
    elif how == 'mark':
        plane.client.document(f'users/{plane.uid}/deleted_conversations/m').set({'sync_merged_into': 'n'})
    else:
        job = dict(uid=plane.uid, kind='conversation_merge', status='completed', phase='done', merge_target_id='n')
        plane.client.document('conversation_finalization_jobs/merge').set({**job, 'conversation_ids': ['m']})
    names = ['n', 'm'] if order == 'n' else ['c', 'm']
    blob = original(plane, bucket, cid='multiple', conversation_ids=json.dumps(names))
    owner_deletes(plane, order[0])
    assert blob.exists() == (order != 'n')
    for cid in order[1:]:
        owner_deletes(plane, cid)
    assert not blob.exists() and not records(plane) and not _pass(sent)


@pytest.mark.parametrize(
    'mark',
    [
        {'created_at': None, 'started_at': None, 'erases_voice_samples': True},
        {'created_at': 1, 'erases_voice_samples': True, 'kept_by_merge': True},
        {'created_at': 1, 'erases_voice_samples': True, 'sync_merged_into': 'n'},
        {'created_at': 1},
        None,
        'circle',
    ],
    ids=['gone before', 'removed by a merge', 'its mark leads back', 'says not who', 'unknown', 'its row leads back'],
)
def test_only_the_owners_own_delete_counts(plane, bucket, mark):
    card(plane, 'c')
    if mark == 'circle':
        card(plane, 'n', sync_merged_into='n')
    elif mark:
        plane.client.document(f'users/{plane.uid}/deleted_conversations/n').set(mark)
    blob = original(plane, bucket, final_conversation_ids='["c","n"]')
    owner_deletes(plane, 'c')
    assert blob.exists() and [row.get().get('last_outcome') for row in records(plane)] == ['shared']


@pytest.mark.parametrize('what', ['resolve', 'shared_originals', 'open_paths'])
def test_a_failed_look_erases_nothing_and_is_repeated(plane, bucket, sent, monkeypatch, what):
    for cid in 'cn':
        card(plane, cid)
    blob = original(plane, bucket, cid='multiple', conversation_ids='["c","n"]')
    alone = original(plane, bucket, cid='n', name='alone')
    owner_deletes(plane, 'c')
    with monkeypatch.context() as patch:
        patch.setattr(jobs if what == 'shared_originals' else links, what, Mock(side_effect=RuntimeError('down')))
        owner_deletes(plane, 'n')
    assert blob.exists() == alone.exists() == (what != 'shared_originals')
    waiting = [row for row in records(plane) if row.get().get('last_outcome') == 'open']
    assert [row.get().get('original_id') for row in waiting] == ['n']
    due(waiting[0])
    assert '"erased"' in _pass(sent)[0][1]
    assert not blob.exists() and not alone.exists() and not records(plane)


def test_a_legal_hold_keeps_what_an_earlier_delete_left(plane, bucket, sent):
    for cid in 'cn':
        card(plane, cid)
    blob = original(plane, bucket, final_conversation_ids='["c","n"]')
    owner_deletes(plane, 'c')
    (row,) = records(plane)
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
    with pytest.raises(legal_holds.LegalHoldActive):
        owner_deletes(plane, 'n')
    assert blob.exists() and row.get().get('last_outcome') == 'shared' and not _pass(sent)
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', active=False)
    sweep(plane, 'n')
    assert not blob.exists() and not records(plane)


def test_nothing_is_erased_without_a_new_delete(plane, bucket, sent):
    """Both were deleted before the last one could take the file. It waits for the next delete of its owner."""
    for cid in 'cnz':
        card(plane, cid)
    blob = original(plane, bucket, final_conversation_ids='["c","n"]')
    owner_deletes(plane, 'c')
    with deferred_batch_purges(plane.uid):
        tombstones.record_deletion(plane.uid, 'n', owes=tombstones.DeleteScope.CONVERSATION)
    plane.client.document(f'users/{plane.uid}/conversations/n').delete()
    assert not _pass(sent) and blob.exists() and len(records(plane)) == 1
    stranger = plane.client.collection(queue.SESSION_AUDIO_COLLECTION).document('stranger')
    stranger.set({**records(plane)[0].get().to_dict(), 'original_owner': 'somebody else'})
    owner_deletes(plane, 'z')
    assert not blob.exists() and [row.id for row in records(plane)] == [stranger.id]
    stranger.delete()


def test_with_the_switch_off_an_open_row_asks_only_for_itself(plane, bucket, sent, monkeypatch):
    for cid in 'cnz':
        card(plane, cid)
    left = original(plane, bucket, name='left', final_conversation_ids='["c","n"]')
    owner_deletes(plane, 'c')
    with deferred_batch_purges(plane.uid):
        tombstones.record_deletion(plane.uid, 'n', owes=tombstones.DeleteScope.CONVERSATION)
    plane.client.document(f'users/{plane.uid}/conversations/n').delete()
    waiting = original(plane, bucket, cid='z')
    link = register(plane, waiting)
    owner_deletes(plane, 'z')
    assert not left.exists() and waiting.exists()
    link.delete()
    left = original(plane, bucket, name='left', final_conversation_ids='["c","n"]')
    jobs.owe_originals(plane.uid, 'c', 'shared')
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'false')
    for row in records(plane):
        if row.get().get('original_id') == 'z':
            due(row)
    assert '"erased"' in _pass(sent)[0][1] and not waiting.exists() and left.exists()


def test_a_row_that_was_armed_again_is_not_retired(plane):
    jobs.owe_originals(plane.uid, 'c', 'shared')
    ((name, seen),) = jobs.shared_originals(plane.uid).items()
    jobs.owe_originals(plane.uid, 'c', 'open')
    jobs.settle_shared(seen)
    (row,) = records(plane)
    assert name == 'c' and row.get().get('last_outcome') == 'open' and not jobs.shared_originals(plane.uid)


def test_an_unreadable_original_keeps_itself_and_every_row(plane, bucket):
    for cid in 'cn':
        card(plane, cid)
    blob = original(plane, bucket, final_conversation_ids='{')
    owner_deletes(plane, 'c')
    owner_deletes(plane, 'n')
    (row,) = records(plane)
    assert blob.exists() and row.get().get('original_id') == 'c' and row.get().get('last_outcome') == 'shared'


def test_an_account_wipe_takes_shared_originals_whoever_lives(plane, bucket, monkeypatch):
    for cid in 'cn':
        card(plane, cid)
    blobs = [original(plane, bucket, name=str(at), **names) for at, names in enumerate(NAMED.values())]
    owner_deletes(plane, 'c')
    assert all(blob.exists() for blob in blobs)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')  # A local wipe leaves the storage alone.
    monkeypatch.setattr(storage, 'owner_storage_targets', lambda uid: storage_targets(uid)[1:2])
    storage.delete_all_user_storage_objects(plane.uid, before_page=lambda: None)
    assert not any(blob.exists() for blob in blobs)


@pytest.fixture
def tap(plane, bucket, sent, route, monkeypatch):
    """The delete of the app, by its real route. The audio purge runs after the answer, as in production."""
    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    monkeypatch.delenv(
        'CONVERSATIONS_V3_AUDIO_PURGE_PAUSED'
    )  # On by default. It covers the removal of a merged source.

    def delete(cid, *, query='?cascade=true', headers={'x-delete-intent': 'person'}):
        with TestClient(route.app) as client:
            assert client.delete(f'/v1/conversations/{cid}{query}', headers=headers).status_code == 204

    return delete


def whole(plane, *cids, **row):
    for cid in cids:
        card(plane, cid, id=cid, status='completed', started_at=jobs._now(), **row)


def merge_takes(plane, monkeypatch, cid, *, known=True):
    """A merge by hand has the words of this source in ``merged``, and has not cleaned the source up yet."""
    resume = _sealed_merge(monkeypatch, plane, cid)
    plane.client.document(f'users/{plane.uid}/conversations/{cid}').update({'status': 'merging'})
    job = dict(uid=plane.uid, kind='conversation_merge', status='leased', phase='source_cleanup')
    if known:
        job = {**job, 'merge_target_id': 'merged', 'conversation_ids': [cid]}
        plane.client.document('conversation_finalization_jobs/merge-job').set(job)
    return resume


@pytest.mark.parametrize('known', [True, False], ids=['its job is known', 'its job is gone'])
@pytest.mark.parametrize('names', ['cm', 'm'])
@pytest.mark.parametrize('order', ['cm', 'mc'])
def test_a_source_that_a_merge_took_over_still_counts(plane, bucket, tap, monkeypatch, order, names, known):
    """Its owner deletes ``m`` from an old list. The words of it are in the merged conversation, which lives."""
    whole(plane, 'c', 'm', 'z')
    blob = original(plane, bucket, cid='multiple' if names == 'cm' else 'm', conversation_ids=json.dumps([*names]))
    if order == 'cm':
        tap('c')
    resume = merge_takes(plane, monkeypatch, 'm', known=known)
    tap('m')
    assert resume() and blob.exists()
    for cid in 'cz' if order == 'mc' else 'z':
        tap(cid)
    merged = plane.client.document(f'users/{plane.uid}/conversations/merged').get()
    assert merged.exists and not merged.to_dict().get('deleted') and blob.exists()
    tap('merged')
    assert blob.exists() != known and bool(records(plane)) != known


@pytest.mark.parametrize('order', ['cn', 'nc'])
@pytest.mark.parametrize('how', [{}, {'headers': {}}, {'query': ''}], ids=['tapped', 'by a program', 'without cascade'])
def test_the_route_takes_it_after_an_automatic_merge(plane, bucket, tap, order, how):
    """``d`` went into ``n``. The delete of ``n`` removes the row of ``d``, and nothing else says where it went."""
    whole(plane, 'c')
    whole(plane, 'n', sync_merged_from=['d'])
    whole(plane, 'd', sync_merged_into='n', deleted=True)
    blob = original(plane, bucket, cid='multiple', conversation_ids='["c","d"]')
    tap(order[0], **how)
    assert blob.exists()
    tap(order[1], **how)
    assert not plane.client.document(f'users/{plane.uid}/conversations/d').get().exists
    assert not blob.exists() and not records(plane)


def test_the_merged_source_of_one_that_was_taken_over(plane, bucket, tap, monkeypatch):
    whole(plane, 'c')
    whole(plane, 'm', sync_merged_from=['d'])
    whole(plane, 'd', sync_merged_into='m', deleted=True)
    blob = original(plane, bucket, cid='multiple', conversation_ids='["c","d"]')
    resume = merge_takes(plane, monkeypatch, 'm')
    tap('m')
    assert resume()
    tap('c')
    assert blob.exists()
    tap('merged')
    assert not blob.exists() and not records(plane)


@pytest.mark.parametrize('days, kept', [(1, True), (-1, False)])
def test_an_older_mark_cannot_say_who_deleted(plane, bucket, days, kept):
    """It is trusted for the conversation that is deleted right now, and for no other one."""
    when = storage.audio_purge.MARKS_SAY_WHO + timedelta(days=days)
    marks = plane.client.collection(f'users/{plane.uid}/deleted_conversations')
    for cid in 'cn':
        marks.document(cid).set({'created_at': when, 'deleted_at': when})
    alone = original(plane, bucket, name='alone')
    both = original(plane, bucket, final_conversation_ids='["c","n"]')
    sweep(plane)
    assert alone.exists() == kept and both.exists()


def test_a_stalled_look_does_not_hold_the_account(plane, bucket, sent, monkeypatch):
    for cid in 'cn':
        card(plane, cid)
    blobs = [original(plane, bucket, name=n, final_conversation_ids=json.dumps(['c', n])) for n in 'nmopq']
    with socket.create_server(('127.0.0.1', 0)) as silent, monkeypatch.context() as patch:
        patch.setenv('FIRESTORE_EMULATOR_HOST', f'127.0.0.1:{silent.getsockname()[1]}')
        stalled = firestore.Client(project=plane.client.project, credentials=AnonymousCredentials())
        patch.setattr(storage.audio_purge, 'get_firestore_client', lambda: stalled)
        start = time.monotonic()
        owner_deletes(plane, 'c')
        assert time.monotonic() - start < 6
    assert all(blob.exists() for blob in blobs)
    assert [row.get().get('last_outcome') for row in records(plane)] == ['open']


@pytest.mark.parametrize(
    'state',
    [
        'its card lives',
        {'conversation_id': 'c'},
        {'deleted_at': None},
        {'deleted_at': 'yesterday'},
        {'deleted_at': 1},
    ],
    ids=['lives', 'no time', 'empty time', 'words for a time', 'a number for a time'],
)
def test_the_deleted_conversation_itself_must_be_deleted_for_sure(plane, bucket, state):
    """A living card, or a mark that says neither who deleted it nor when, keeps the file."""
    if isinstance(state, dict):
        mark_of(plane, 'c').set({'created_at': jobs._now(), **state})
    else:
        card(plane, 'c')
    blob = original(plane, bucket)
    storage.delete_privacy_conversation_audio(plane.uid, 'c', owner_delete=True, keep_shared_originals=True)
    assert blob.exists() and [row.get().get('last_outcome') for row in records(plane)] == ['shared']


@pytest.mark.parametrize('jobs_known', [2, 11], ids=['two targets', 'more than can be read'])
@pytest.mark.parametrize('own', [True, False])
def test_merges_that_disagree_keep_only_their_own_file(plane, bucket, jobs_known, own):
    """Nobody can say where the words of ``m`` went. That is no failed look: every other file is still decided."""
    job = dict(uid=plane.uid, kind='conversation_merge', status='completed', phase='done', conversation_ids=['m'])
    for index in range(jobs_known):
        target = f'n{index}' if jobs_known == 2 else 'n'
        plane.client.document(f'conversation_finalization_jobs/merge{index}').set({**job, 'merge_target_id': target})
    if not own:
        card(plane, 'c')
    kept = original(plane, bucket, cid='m', name='a', final_conversation_ids='["c"]')
    alone = original(plane, bucket, name='b')
    owner_deletes(plane, 'm' if own else 'c')
    assert kept.exists() and alone.exists() == own
    assert [row.get().get('last_outcome') for row in records(plane)] == ['shared']


def merged_by_hand(plane, cid, *targets):
    job = dict(uid=plane.uid, kind='conversation_merge', status='completed', phase='done', conversation_ids=[cid])
    for index, target in enumerate(targets):
        plane.client.document(f'conversation_finalization_jobs/{cid}{index}').set({**job, 'merge_target_id': target})


@pytest.mark.parametrize('why', ['nothing', 'its card was gone', 'two targets', 'more merges than can be read'])
def test_what_an_older_mark_of_this_delete_proves(plane, bucket, sent, why):
    """It takes the file only when it had a card, and when no merge is known or the merges can all be read."""
    when = storage.audio_purge.MARKS_SAY_WHO - timedelta(hours=1)
    mark_of(plane, 'c').set({'deleted_at': when, 'created_at': None if why == 'its card was gone' else when})
    merged_by_hand(plane, 'c', *{'two targets': ['n', 'm'], 'more merges than can be read': [None] * 11}.get(why, []))
    blob = original(plane, bucket)
    sweep(plane)
    assert blob.exists() == (why != 'nothing')
    assert [row.get().get('last_outcome') for row in records(plane)] == ['shared'] * blob.exists()
    assert links.manual_target(plane.client, plane.uid, 'c', None) is None  # Only the one that must be sure raises.


@pytest.mark.parametrize('row', [{}, {'deleted': True}], ids=['lives', 'hidden without a mark'])
def test_a_conversation_that_is_still_there_is_not_followed(plane, bucket, sent, row):
    """An earlier merge of ``n`` proves nothing while its row is there, although the target was deleted since."""
    for cid in 'cm':
        card(plane, cid)
    card(plane, 'n', **row)
    merged_by_hand(plane, 'n', 'm')
    blob = original(plane, bucket, final_conversation_ids='["c","n"]')
    for cid in 'mc':
        owner_deletes(plane, cid)
        assert blob.exists()


@pytest.mark.parametrize('known', [True, False], ids=['its job is known', 'its job is gone'])
@pytest.mark.parametrize('order', ['cs', 'sc'])
@pytest.mark.parametrize('how', [{}, {'query': ''}], ids=['tapped', 'without cascade'])
def test_a_source_that_a_merge_removed_is_no_deleted_one(plane, bucket, tap, monkeypatch, known, order, how):
    """An old list still shows ``s``. Its card is gone, so the mark of its delete has no times."""
    whole(plane, 'c', 's')
    blob = original(plane, bucket, cid='multiple', conversation_ids='["c","s"]')
    assert merge_takes(plane, monkeypatch, 's', known=known)()
    assert not plane.client.document(f'users/{plane.uid}/conversations/s').get().exists
    for cid in order:
        tap(cid, **how)
        assert blob.exists()
    tap('merged')
    assert blob.exists() != known  # Without its job nobody knows where the words of ``s`` went.


@pytest.mark.parametrize('hours', [39, 1, -1])
@pytest.mark.parametrize('merged', [True, False])
def test_an_older_delete_that_is_still_owed(plane, bucket, sent, hours, merged):
    """Marks did not say then who deleted. A known merge comes first, and otherwise the owed delete takes the file."""
    when = storage.audio_purge.MARKS_SAY_WHO - timedelta(hours=hours)
    mark_of(plane, 'c').set({'deleted_at': when, 'created_at': when, 'started_at': when})
    if merged:
        card(plane, 'n')
        job = dict(uid=plane.uid, kind='conversation_merge', status='leased', phase='source_cleanup')
        job.update(merge_target_id='n', conversation_ids=['c'])
        plane.client.document('conversation_finalization_jobs/merge').set(job)
    blob = original(plane, bucket)
    jobs.owe_originals(plane.uid, 'c', 'open')
    (row,) = records(plane)
    due(row)
    kept = merged or hours < 0
    assert ('"shared"' if kept else '"erased"') in _pass(sent)[0][1] and blob.exists() == kept


def test_the_link_of_another_file_is_not_waited_for(plane, bucket, sent):
    """``z`` has nothing to do with the file of ``c`` and ``n``. Only the last of those two waits for its link."""
    for cid in 'cnz':
        card(plane, cid)
    blob = original(plane, bucket, final_conversation_ids='["c","n"]')
    owner_deletes(plane, 'c')
    link = register(plane, blob)
    owner_deletes(plane, 'z')
    assert [row.get().get('original_id') for row in records(plane)] == ['c']
    owner_deletes(plane, 'n')
    outcomes = {row.get().get('original_id'): row.get().get('last_outcome') for row in records(plane)}
    assert outcomes == {'c': 'shared', 'n': 'open'} and blob.exists()
    link.delete()
    for row in records(plane):
        if row.get().get('last_outcome') == 'open':
            due(row)
    assert '"erased"' in _pass(sent)[0][1] and not blob.exists() and not records(plane)


def test_a_link_that_alone_holds_an_earlier_original_is_waited_for(plane, bucket, sent):
    """``m`` went into ``n``. The file names only ``c`` and ``m``, so the delete of ``n`` finds it by the row of ``c``."""
    for cid in 'cn':
        card(plane, cid)
    card(plane, 'm', deleted=True, sync_merged_into='n')
    blob = original(plane, bucket, final_conversation_ids='["c","m"]')
    owner_deletes(plane, 'c')
    link = register(plane, blob)
    owner_deletes(plane, 'n')
    outcomes = {row.get().get('original_id'): row.get().get('last_outcome') for row in records(plane)}
    assert outcomes == {'c': 'shared', 'n': 'open'} and blob.exists()
    link.delete()
    (row,) = [row for row in records(plane) if row.get().get('last_outcome') == 'open']
    due(row)
    assert '"erased"' in _pass(sent)[0][1] and not blob.exists() and not records(plane)


def test_looking_at_earlier_originals_has_an_end(plane, bucket, sent, monkeypatch):
    for cid in ['c', 'n', 'z', 'y']:
        card(plane, cid)
    card(plane, 'm', deleted=True, sync_merged_into='z')
    earlier = original(plane, bucket, name='a', final_conversation_ids='["c","m"]')
    own = original(plane, bucket, cid='z', name='b', final_conversation_ids='["n"]')
    owner_deletes(plane, 'c')
    owner_deletes(plane, 'n')
    monkeypatch.setattr(storage.audio_purge, '_EARLIER_SECONDS', -1)
    owner_deletes(plane, 'z')  # Its own file is still decided. The one that an earlier delete left stays as it was.
    assert earlier.exists() and not own.exists()
    assert [row.get().get('original_id') for row in records(plane)] == ['c']
    monkeypatch.setattr(storage.audio_purge, '_EARLIER_SECONDS', 10)
    owner_deletes(plane, 'y')
    assert not earlier.exists() and not records(plane)


@pytest.mark.parametrize('final', ['["c","d"]', '["c"]', '["d"]', 'unreadable'])
@pytest.mark.parametrize('how', [{}, {'query': ''}], ids=['tapped', 'without cascade'])
@pytest.mark.parametrize('order', ['nc', 'cn'])
def test_a_merged_source_does_not_take_what_its_words_left_to_another(plane, bucket, tap, final, how, order):
    """``d`` went into ``n``. Some words of its file are in ``c``, and only the final links say so."""
    whole(plane, 'c')
    whole(plane, 'n', sync_merged_from=['d'])
    whole(plane, 'd', sync_merged_into='n', deleted=True)
    blob = original(plane, bucket, cid='d', final_conversation_ids=final)
    for index, cid in enumerate(order):
        tap(cid, **how)
        if final == '["d"]':
            assert blob.exists() == (order == 'cn' and not index)
        else:
            assert blob.exists() == (not index or final == 'unreadable')


@pytest.mark.parametrize('sent_to', ['unknown', 'n'])
@pytest.mark.parametrize('others', ['none', 'lives', 'deleted later'])
def test_a_delete_before_the_file_named_it_is_not_forgotten(plane, bucket, sent, monkeypatch, sent_to, others):
    monkeypatch.setattr(follow, '_OWES_SINCE', 0)
    for cid in 'cn':
        card(plane, cid)
    blob = original(plane, bucket, cid=sent_to)
    link = left_waiting(plane, blob, 'waiting', 30)
    owner_deletes(plane, 'c')
    if others == 'none':
        owner_deletes(plane, 'n')
    link.update({'state': 'ready', 'ids': ['c'] if sent_to == 'n' else ['c', 'n']})
    before = {row.id for row in records(plane)}
    follow.deliver(plane.client, bucket, link.get())
    assert not link.get().exists and blob.exists()
    owed = [row.get().get('original_id') for row in records(plane) if row.id not in before]
    assert 'c' in owed and set(owed) <= {'c', 'n'}
    for row in records(plane):
        due(row)
        _pass(sent)
    assert blob.exists() == (others != 'none')
    assert [row.get().get('last_outcome') for row in records(plane)] == ([] if others == 'none' else ['shared'])
    if others == 'deleted later':
        owner_deletes(plane, 'n')
        assert not blob.exists() and not records(plane)


@pytest.mark.parametrize('how', ['switch off', 'an older upload', 'paused', 'nobody knows who deleted'])
def test_what_a_late_link_records_erases_nothing_by_itself(plane, bucket, sent, monkeypatch, how):
    monkeypatch.setattr(follow, '_OWES_SINCE', time.time() + (60 if how == 'an older upload' else -60))
    card(plane, 'c')
    blob = original(plane, bucket, cid='unknown')
    link = register(plane, blob)
    if how == 'nobody knows who deleted':
        plane.client.document(f'users/{plane.uid}/conversations/c').delete()
        plane.client.document(f'users/{plane.uid}/deleted_conversations/c').set({'deleted_at': jobs._now()})
    else:
        owner_deletes(plane, 'c')
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', str(how != 'switch off').lower())
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', str(how == 'paused').lower())
    link.update({'state': 'ready', 'ids': ['c']})
    follow.deliver(plane.client, bucket, link.get())
    assert not link.get().exists and len(records(plane)) == (how not in ('switch off', 'an older upload'))
    for row in records(plane):
        due(row)
        assert ('"paused"' if how == 'paused' else '"shared"') in _pass(sent)[0][1]
    assert blob.exists()


@pytest.mark.parametrize('hours, owed', [(1, False), (0, False), (-1, True), (None, False)])
@pytest.mark.parametrize('merged', [True, False])
def test_a_link_records_no_delete_whose_mark_cannot_say_who(plane, bucket, sent, monkeypatch, hours, owed, merged):
    """``d`` went into ``m`` by itself, and ``m`` into another one by hand. That merge left such a mark for ``d``."""
    monkeypatch.setattr(follow, '_OWES_SINCE', 0)
    when = None if hours is None else storage.audio_purge.MARKS_SAY_WHO - timedelta(hours=hours)
    if merged:
        card(plane, 'd', started_at=when, sync_merged_into='m', deleted=True)
        tombstones.record_deletion(plane.uid, 'd', voice_samples_too=None)
        mark_of(plane, 'd').update({'deleted_at': when})
        plane.client.document(f'users/{plane.uid}/conversations/d').delete()
        merged_by_hand(plane, 'm', 'n')
    else:
        mark_of(plane, 'd').set({'deleted_at': when, 'created_at': when})
    blob = original(plane, bucket, cid='unknown')
    link = register(plane, blob)
    link.update({'state': 'ready', 'ids': ['d']})
    follow.deliver(plane.client, bucket, link.get())
    assert not link.get().exists and len(records(plane)) == owed
    for row in records(plane):
        due(row)
        assert '"shared"' in _pass(sent)[0][1]
    assert blob.exists()


def test_late_originals_are_counted_and_listed(plane, bucket, sent, monkeypatch, capsys):
    stock = lambda state: ORIGINAL_STOCK.labels(state)._value.get()
    now = jobs._now()
    for index, days in enumerate([14, 16, 40, 20]):
        cid = f'talk{index}'
        card(plane, cid)
        left_waiting(plane, original(plane, bucket, cid=cid, name=cid), 'waiting', days, wait_reason='private words')
        owner_deletes(plane, cid)
        (row,) = [row for row in records(plane) if row.get().get('original_id') == cid]
        row.update({'original_open': now - timedelta(days=days, minutes=1), 'round': days})
    links.pending(plane.client, plane.uid, 'other').set(
        {'owner': plane.uid, 'state': 'unresolved', 'paths': [f'raw-sync/{plane.uid}/x']}
    )
    links.pending(plane.client, plane.uid, 'done').set({'owner': plane.uid, 'state': 'covered'})
    assert not _pass(sent)
    assert (stock('open'), stock('late')) == (4, 3)

    monkeypatch.setattr(list_late_originals.firestore, 'Client', lambda **target: plane.client)
    list_late_originals.main(['--project', plane.client.project, '--most', '2'])
    out = capsys.readouterr().out
    first, *listed = map(json.loads, out.splitlines())
    assert first == {'late': 3, 'listed': 2, 'limit_days': 15}
    assert [(row['days'], row['asked'], row['answer']) for row in listed] == [(40, 40, 'open'), (20, 20, 'open')]
    assert all(row['links'] == {'unresolved': 1, 'waiting:other': 1} for row in listed)
    assert not any(word in out for word in (plane.uid, 'talk', 'raw-', 'private'))
    assert len(records(plane)) == 4


def test_the_list_has_an_end_and_reads_only_the_links_of_its_owner(plane, monkeypatch):
    now = jobs._now()
    for index in range(3):
        row = {'originals': True, 'original_owner': plane.uid, 'original_open': now - timedelta(days=20 + index)}
        plane.client.collection(queue.SESSION_AUDIO_COLLECTION).document(f'late{index}').set(row)
    for owner, state in [(plane.uid, 'ready'), (plane.uid, 'unresolved'), ('someone else', 'waiting')]:
        links.pending(plane.client, owner, state).set({'owner': owner, 'state': state})
    monkeypatch.setattr(list_late_originals, 'MOST', 2)
    total, listed = list_late_originals.late(plane.client, now, 5)
    assert total == 3 and [row['days'] for row in listed] == [22, 21]
    assert all(row['links'] == {'ready': 1, 'unresolved': 1} for row in listed)
    monkeypatch.setattr(list_late_originals, 'LINKS', 1)
    assert [sum(row['links'].values()) for row in list_late_originals.late(plane.client, now, 5)[1]] == [1, 1]

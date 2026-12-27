"""Archive cleanup with the Firestore emulator and local object storage."""

import json
import socket
import time
from datetime import timedelta
from unittest.mock import Mock

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import archive_links as links, legal_holds, owner_data_registry
from database import conversation_batch_purge_jobs as queue, session_audio_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database._client import delete_collection_recursive
from database.privacy_check_metrics import ORIGINALS_OWED, ORIGINALS_OWED_AGE, SESSION_AUDIO_PURGE_PASSES
from tests.integration.test_session_audio_purge_emulator import _deliver, _pass, bucket, plane, sent, purge_tasks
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


def sweep(plane, cid='c'):
    storage.delete_privacy_conversation_audio(plane.uid, cid, owner_delete=True, keep_shared_originals=True)


@pytest.mark.parametrize('target', ['c', 'n'])
def test_link_settlement(plane, bucket, sent, target, monkeypatch):
    blob = original(plane, bucket)
    ref = register(plane, blob)
    plane.client.document(f'users/{plane.uid}/deleted_conversations/c').set({'deleted': True})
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


@pytest.mark.parametrize('paused', ['true', 'false'])
def test_a_delete_that_waits_is_counted_with_its_age(plane, bucket, sent, monkeypatch, paused):
    """The owner's own delete waits for a link that never settles. It stays owed and in the count, however often asked."""
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', paused)
    card(plane, 'c')
    blob = original(plane, bucket)
    link = left_waiting(plane, blob, 'waiting', 30)
    owner_deletes(plane, 'c')
    (job,) = records(plane)
    then = jobs._now() - timedelta(days=20)
    job.update({'armed_at': then, 'original_open': then})
    for _ in range(3):
        due(job)
        assert len(_pass(sent)) == 1 and blob.exists()
        assert not _pass(sent)
        assert ORIGINALS_OWED.labels('waiting')._value.get() == 1
        assert 20 * 86400 <= ORIGINALS_OWED_AGE.labels('waiting')._value.get() < 21 * 86400
    link.delete()
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    due(job)
    assert '"erased"' in _pass(sent)[0][1] and not blob.exists() and not _pass(sent)
    assert ORIGINALS_OWED.labels('waiting')._value.get() == ORIGINALS_OWED_AGE.labels('waiting')._value.get() == 0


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
    blob = original(plane, bucket, conversation_ids='["c","n"]', final_conversation_ids='["c"]')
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


def card(plane, cid, **row):
    plane.client.document(f'users/{plane.uid}/conversations/{cid}').set({'created_at': jobs._now(), **row})


def owner_deletes(plane, cid):
    """The mark, the row, then the sweep, as the route does it."""
    with deferred_batch_purges(plane.uid):
        tombstones.record_deletion(plane.uid, cid, owes=tombstones.DeleteScope.CONVERSATION)
    plane.client.document(f'users/{plane.uid}/conversations/{cid}').delete()
    sweep(plane, cid)

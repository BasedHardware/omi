"""Archive cleanup with the Firestore emulator and local object storage."""

import json
import socket
import time
from datetime import timedelta
from unittest.mock import Mock

import pytest

from database import recording_purge_proof as release_proof
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import archive_links as links, kept_originals, legal_holds, merged_sources, owner_data_registry
from database import conversation_batch_purge_jobs as queue, session_audio_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database._client import delete_collection_recursive
from database.privacy_check_metrics import ORIGINALS_OWED, ORIGINALS_OWED_AGE, SESSION_AUDIO_PURGE_PASSES
from tests.integration.test_card_delete_atomic_firestore import _sealed_merge
from tests.integration.test_session_audio_purge_emulator import _deliver, _pass, bucket, plane, purge_tasks, route, sent
from utils.batch_pipeline import archive_followup as follow
from utils.conversations.deletion_batch_purge import deferred_batch_purges
from utils.other import storage
from utils.conversations.v3 import purge_manifest
from utils.other.local_storage import LocalBlob

pytestmark = pytest.mark.integration
PAUSED_REPLAY_OUTCOME = 'shared'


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
    card(plane, 'c')
    tombstones.record_deletion(plane.uid, 'c')
    plane.client.document(f'users/{plane.uid}/conversations/c').delete()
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


@pytest.mark.parametrize('why', ['slow', 'error', 'limit', 'malformed', 'clock'])
def test_inconclusive_lookup(plane, bucket, monkeypatch, why):
    a = original(plane, bucket)
    b = original(plane, bucket, prefix='raw-sync')
    if why == 'limit':
        register(plane, a)
        monkeypatch.setattr(links, 'LINK_LIMIT', 1)
    elif why == 'malformed':
        register(plane, a).update({'paths': 'invalid'})
    elif why == 'clock':
        register(plane, a).update({'since': 'yesterday'})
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


@pytest.mark.parametrize(
    'reason, age, kept', [('record_jobs_missing', 8, True), ('answered_success', 8, True), ('other', 15, True)]
)
def test_upload_activity_window(plane, bucket, reason, age, kept):
    blob = original(plane, bucket)
    when = time.time() - age * 86400
    register(plane, blob).update({'registered': when, 'since': when, 'wait_reason': reason})
    sweep(plane)
    assert blob.exists() == kept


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
    blob.reload()
    assert blob.metadata[links.UNCERTAIN] == 'true' and records(plane)
    # A complete projection of the same destinations now permits the earlier deletes to finish.
    blob.metadata = {key: value for key, value in blob.metadata.items() if key != links.UNCERTAIN}
    blob.patch()
    sweep(plane)
    assert not blob.exists() and not records(plane)


@pytest.mark.parametrize('reason', ['settled', 'living', 'unknown', 'open', 'unreadable', 'incomplete'])
def test_a_pause_requires_proof_for_a_waiting_delete(plane, bucket, sent, monkeypatch, reason):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    card(plane, 'c')
    blob = original(plane, bucket)
    link = register(plane, blob)
    owner_deletes(plane, 'c')
    (job,) = records(plane)
    if reason in ('living', 'unknown', 'incomplete'):
        if reason != 'unknown':
            card(plane, 'n')
        blob.metadata = {**blob.metadata, links.FINAL: '["c","n"]'}
        if reason == 'incomplete':
            blob.metadata[links.UNCERTAIN] = links.INCOMPLETE
            owner_deletes(plane, 'n')
        blob.patch()
    if reason == 'unreadable':
        link.update({'paths': 'unreadable'})
    elif reason != 'open':
        link.delete()
    due(job)
    outcome = _pass(sent)[0][1]
    if reason == 'settled':
        assert '"erased"' in outcome and not blob.exists() and not records(plane)
    elif reason in ('living', 'unknown', 'incomplete'):
        assert '"shared"' in outcome and blob.exists() and 'original_due' not in job.get().to_dict()
    else:
        assert '"paused"' in outcome and blob.exists()
        row = job.get().to_dict()
        assert row['original_open'] == row['armed_at']
        assert row['original_due'] > jobs._now() + timedelta(minutes=19)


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


def test_hold_busy_and_resume(plane, bucket, sent, monkeypatch):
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
    row = job.get().to_dict()
    assert 'original_open' not in row and row['original_held'] == row['armed_at']
    job.update({'armed_at': jobs._now() - timedelta(days=20), 'original_held': jobs._now() - timedelta(days=20)})
    assert not _pass(sent)
    owed = {
        why: (ORIGINALS_OWED.labels(why)._value.get(), ORIGINALS_OWED_AGE.labels(why)._value.get() // 86400)
        for why in ('waiting', 'held')
    }
    assert owed == {'waiting': (0, 0), 'held': (1, 20)}
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', active=False)
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    due(job)
    assert '"erased"' in _pass(sent)[0][1] and not blob.exists() and not job.get().exists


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


def test_retry_child_and_overdue(plane, bucket, sent, monkeypatch):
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
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    assert not _pass(sent) and overdue.get() == before + 2
    job.update({'original_overdue_at': jobs._now()})
    assert not _pass(sent) and overdue.get() == before + 3
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    job.update({'original_open': jobs._now(), 'original_overdue_at': jobs._now()})
    assert not _pass(sent)
    assert overdue.get() == before + 4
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
    'old links': dict(
        cid='multiple',
        conversation_ids='["c","n"]',
        final_conversation_ids='["c"]',
    ),
    'final links': dict(cid='c', final_conversation_ids='["c","n"]'),
    'only the final link of the other': dict(cid='c', final_conversation_ids='["n"]'),
    'sent before a conversation was known': dict(cid='unknown', final_conversation_ids='["c","n"]'),
    'both kinds': dict(
        cid='multiple',
        conversation_ids='["c","n"]',
        final_conversation_ids='["n"]',
    ),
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
    'names',
    [
        dict(
            cid='multiple',
            conversation_ids='["c","n","x"]',
            final_conversation_ids='["c"]',
        ),
        dict(final_conversation_ids='["c","n","x"]'),
    ],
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
        plane.client.document(f'users/{plane.uid}/deleted_conversations/m').set(
            {'sync_merged_into': 'n', 'recording_claimants': []}
        )
    else:
        job = dict(uid=plane.uid, kind='conversation_merge', status='completed', phase='done', merge_target_id='n')
        plane.client.document('conversation_finalization_jobs/merge').set({**job, 'conversation_ids': ['m']})
    names = ['n', 'm'] if order == 'n' else ['c', 'm']
    blob = original(
        plane, bucket, cid='multiple', conversation_ids=json.dumps(names), final_conversation_ids=json.dumps(names)
    )
    if how == 'by hand':
        card(plane, 'm')
        kept_originals.leave(bucket, plane.uid, 'm', 'n')
        plane.client.document(f'users/{plane.uid}/conversations/m').delete()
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
    blob = original(plane, bucket, cid='multiple', conversation_ids='["c","n"]', final_conversation_ids='["c","n"]')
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


def test_a_legal_hold_protects_shared_originals(plane, bucket, sent):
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
    """Only the same account can settle a shared record."""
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
    monkeypatch.delenv('PROVIDER_MODE', raising=False)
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
    blob = original(
        plane,
        bucket,
        cid='multiple' if names == 'cm' else 'm',
        conversation_ids=json.dumps([*names]),
        final_conversation_ids=json.dumps([*names]),
    )
    if order == 'cm':
        tap('c')
    resume = merge_takes(plane, monkeypatch, 'm', known=known)
    tap('m')
    assert resume() and blob.exists()
    if known:
        plane.client.document('conversation_finalization_jobs/merge-job').update(
            {'status': 'completed', 'phase': 'done'}
        )
    for cid in 'cz' if order == 'mc' else 'z':
        tap(cid)
    merged = plane.client.document(f'users/{plane.uid}/conversations/merged').get()
    assert merged.exists and not merged.to_dict().get('deleted') and blob.exists()
    tap('merged')
    assert not blob.exists() and not records(plane)  # The resumed cleanup recorded its destination.


@pytest.mark.parametrize('order', ['cn', 'nc'])
@pytest.mark.parametrize('how', [{}, {'headers': {}}, {'query': ''}], ids=['tapped', 'by a program', 'without cascade'])
def test_the_route_takes_it_after_an_automatic_merge(plane, bucket, tap, order, how):
    """``d`` went into ``n``. The delete of ``n`` removes the row of ``d``, and nothing else says where it went."""
    whole(plane, 'c')
    whole(plane, 'n', sync_merged_from=['d'])
    whole(plane, 'd', sync_merged_into='n', deleted=True)
    blob = original(plane, bucket, cid='multiple', conversation_ids='["c","d"]', final_conversation_ids='["c","d"]')
    tap(order[0], **how)
    assert blob.exists()
    tap(order[1], **how)
    assert not plane.client.document(f'users/{plane.uid}/conversations/d').get().exists
    assert not blob.exists() and not records(plane)


@pytest.mark.parametrize('how', [{}, {'headers': {}}, {'query': ''}], ids=['tapped', 'by a program', 'without cascade'])
@pytest.mark.parametrize('target', ['d', 'n'])
def test_a_link_that_settles_after_the_delete(plane, bucket, tap, sent, target, how):
    """The upload names no conversation yet. Its link resolves to ``n`` or to its merged source ``d``."""
    whole(plane, 'z')
    whole(plane, 'n', sync_merged_from=['d'])
    whole(plane, 'd', sync_merged_into='n', deleted=True)
    blob = original(plane, bucket, cid='unknown')
    alone = original(plane, bucket, cid='z', name='alone')
    ref = register(plane, blob)
    tap('n', **how)
    assert blob.exists() and not records(plane)
    ref.update({'state': 'ready', 'ids': [target]})
    follow.deliver(plane.client, bucket, ref.get())
    (job,) = records(plane)
    assert job.get().get('original_id') == target and blob.exists()
    due(job)
    assert 'erased' in _pass(sent)[0][1]
    assert not blob.exists() and not records(plane) and alone.exists()


def test_the_merged_source_of_one_that_was_taken_over(plane, bucket, tap, sent, monkeypatch):
    whole(plane, 'c')
    whole(plane, 'm', sync_merged_from=['d'])
    whole(plane, 'd', sync_merged_into='m', deleted=True)
    blob = original(plane, bucket, cid='multiple', conversation_ids='["c","d"]', final_conversation_ids='["c","d"]')
    resume = merge_takes(plane, monkeypatch, 'm')
    tap('m')
    assert resume()
    plane.client.document('conversation_finalization_jobs/merge-job').update({'status': 'completed', 'phase': 'done'})
    # A lookup of the donor before the live partner schedules a retry while the merge is leased.
    for ref in records(plane):
        if ref.get().to_dict().get('original_due'):
            due(ref)
            assert json.dumps(PAUSED_REPLAY_OUTCOME) in _pass(sent)[0][1]
    tap('c')
    assert blob.exists()
    tap('merged')
    assert not blob.exists() and not records(plane)


@pytest.mark.parametrize('days, kept', [(1, True), (-1, False)])
def test_an_older_mark_cannot_say_who_deleted(plane, bucket, days, kept):
    """It is trusted for the conversation that is deleted right now, and for no other one."""
    when = storage.audio_purge._MARKS_SAY_WHO + timedelta(days=days)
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


@pytest.mark.parametrize('known', [True, False], ids=['its job is known', 'its job is gone'])
@pytest.mark.parametrize('order', ['cs', 'sc'])
@pytest.mark.parametrize('how', [{}, {'query': ''}], ids=['tapped', 'without cascade'])
def test_a_source_that_a_merge_removed_is_no_deleted_one(plane, bucket, tap, monkeypatch, known, order, how):
    """An old list still shows ``s``. Its card is gone, so the mark of its delete has no times."""
    whole(plane, 'c', 's')
    blob = original(plane, bucket, cid='multiple', conversation_ids='["c","s"]', final_conversation_ids='["c","s"]')
    assert merge_takes(plane, monkeypatch, 's', known=known)()
    if known:
        plane.client.document('conversation_finalization_jobs/merge-job').update(
            {'status': 'completed', 'phase': 'done'}
        )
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
    when = storage.audio_purge._MARKS_SAY_WHO - timedelta(hours=hours)
    mark_of(plane, 'c').set({'deleted_at': when, 'created_at': when, 'started_at': when})
    if merged:
        card(plane, 'n')
        job = dict(uid=plane.uid, kind='conversation_merge', status='leased', phase='source_cleanup')
        job = {**job, 'merge_target_id': 'n', 'conversation_ids': ['c']}
        plane.client.document('conversation_finalization_jobs/merge').set(job)
    blob = original(plane, bucket)
    jobs.owe_originals(plane.uid, 'c', 'open')
    (row,) = records(plane)
    due(row)
    kept = merged or hours < 0
    expected = '"open"' if merged else '"shared"' if kept else '"erased"'
    assert expected in _pass(sent)[0][1] and blob.exists() == kept
    if merged:
        plane.client.document('conversation_finalization_jobs/merge').update({'status': 'completed', 'phase': 'done'})
        due(row)
        assert '"shared"' in _pass(sent)[0][1] and blob.exists()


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
    owner_deletes(plane, 'z')  # The owner path has its own proof budget.
    assert earlier.exists() and not own.exists()
    assert [row.get().get('original_id') for row in records(plane)] == ['c']
    monkeypatch.setattr(storage.audio_purge, '_EARLIER_SECONDS', 10)
    owner_deletes(plane, 'y')
    assert not earlier.exists() and not records(plane)


@pytest.mark.parametrize('final', ['["c","d"]', '["c"]', '["d"]', 'unreadable'])
@pytest.mark.parametrize('how', [{}, {'query': ''}], ids=['tapped', 'without cascade'])
@pytest.mark.parametrize('order', ['nc', 'cn'])
@pytest.mark.parametrize('paused', ['true', 'false'])
def test_a_merged_source_respects_other_destinations(plane, bucket, tap, monkeypatch, final, how, order, paused):
    """``d`` went into ``n``. Some words of its file are in ``c``, and only the final links say so."""
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', paused)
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


ALL_SOURCES = {
    'its owner and final links': dict(cid='d', final_conversation_ids='["d","e"]'),
    'only final links': dict(cid='unknown', final_conversation_ids='["d","e"]'),
    'old links': dict(
        cid='multiple',
        conversation_ids='["d","e"]',
        final_conversation_ids='["d"]',
    ),
}


@pytest.mark.parametrize('names', ALL_SOURCES.values(), ids=ALL_SOURCES)
@pytest.mark.parametrize('how', [{}, {'query': ''}], ids=['tapped', 'without cascade'])
@pytest.mark.parametrize('paused', ['true', 'false'])
@pytest.mark.parametrize('open_link', [True, False], ids=['its link is open', 'settled'])
def test_an_original_that_names_only_sources_goes_with_them(
    plane, bucket, tap, sent, monkeypatch, names, how, paused, open_link
):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', paused)
    whole(plane, 'n', sync_merged_from=['d', 'e'])
    whole(plane, 'd', 'e', sync_merged_into='n', deleted=True)
    whole(plane, 'z')
    blob = original(plane, bucket, **names)
    alone = original(plane, bucket, cid='z', name='alone')
    link = left_waiting(plane, blob, 'waiting', 30) if open_link else None
    earlier = Mock(wraps=jobs.shared_originals)
    monkeypatch.setattr(jobs, 'shared_originals', earlier)
    tap('n', **how)
    assert earlier.call_count == 1  # For the whole account, and not again for each source.
    if link:
        assert blob.exists()
        assert {row.get().get('original_id') for row in records(plane)} <= {'d', 'e'} and records(plane)
        assert {row.get().get('last_outcome') for row in records(plane)} == {'open'}
        link.delete()
        monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
        for row in records(plane):
            due(row)
        _pass(sent)
    assert not blob.exists() and not records(plane) and alone.exists()


@pytest.mark.parametrize('field', merged_sources.LISTS)
def test_a_source_that_a_living_conversation_lists_later_is_needed(plane, bucket, tap, field):
    """Nobody listed ``lost`` when it was erased with ``n``. Its words are in ``x`` after all."""
    whole(plane, 'c')
    whole(plane, 'n', sync_merged_from=['lost'])
    blob = original(
        plane, bucket, cid='multiple', conversation_ids='["c","lost"]', final_conversation_ids='["c","lost"]'
    )
    tap('n')
    mark = mark_of(plane, 'lost').get().to_dict()
    assert mark['erased_with'] == 'n' and mark['erased_unlisted'] and blob.exists()
    listed = ['lost']
    for name in reversed(field.split('.')):
        listed = {name: listed}
    whole(plane, 'x', **listed)
    tap('c')
    assert blob.exists() and {row.get().get('last_outcome') for row in records(plane)} == {'shared'}
    tap('x')
    assert not blob.exists() and not records(plane)


@pytest.mark.parametrize('why', ['a merge of it runs', 'a read fails'])
def test_a_source_is_not_given_up_while_nobody_can_say(plane, bucket, sent, monkeypatch, why):
    card(plane, 'c')
    now = jobs._now()
    mark = {'created_at': now, 'deleted_at': now, 'erases_voice_samples': True, 'recording_claimants': []}
    mark_of(plane, 'n').set(mark)
    mark_of(plane, 'lost').set({**mark, 'erased_with': 'n', 'erased_unlisted': True})
    blob = original(
        plane, bucket, cid='multiple', conversation_ids='["c","lost"]', final_conversation_ids='["c","lost"]'
    )
    merge = plane.client.document('conversation_finalization_jobs/merge')
    with monkeypatch.context() as patch:
        if why == 'a read fails':
            patch.setattr(
                storage.audio_purge.merged_sources, 'listed_by_a_living', Mock(side_effect=RuntimeError('unavailable'))
            )
        else:
            merge.set(dict(uid=plane.uid, kind='conversation_merge', status='leased', conversation_ids=['lost']))
        owner_deletes(plane, 'c')
        (job,) = records(plane)
        assert blob.exists() and job.get().get('last_outcome') == 'open'
        due(job)
        assert '"open"' in _pass(sent)[0][1] and blob.exists()
    merge.delete()
    due(job)
    assert '"erased"' in _pass(sent)[0][1] and not blob.exists() and not records(plane)


def test_a_new_look_keeps_what_a_merge_and_a_delete_wrote(plane, bucket):
    """The record of a source says where its words went and since when it is owed. A delete that waits adds to that."""
    then = jobs._now() - timedelta(days=40)
    row = jobs.originals_ref(plane.client, plane.uid, 'c')
    says = {'original_merged_into': 'm', 'original_owed_at': then}
    row.set(
        dict(originals=True, original_owner=plane.uid, original_id='c', armed_at=then, last_outcome='shared', **says)
    )
    blob = original(plane, bucket)
    left_waiting(plane, blob, 'waiting', 30)
    sweep(plane)
    found = row.get().to_dict()
    assert found['last_outcome'] == 'open' and found['original_open'] and says.items() <= found.items()


def test_every_look_for_a_living_conversation_has_a_limit(plane, monkeypatch):
    """The account is held meanwhile, so none of its reads may wait or repeat for long."""
    whole(plane, 'x', v3_recording_ids=['lost'], sync_merged_into='y', deleted=True, merge_job_id='job')
    whole(plane, 'y', sync_merged_into='n', deleted=True)
    limits, asked = storage.audio_purge._LOOKUP, []
    for kind, read in ((firestore.Query, 'stream'), (firestore.DocumentReference, 'get')):

        def look(self, *args, _read=getattr(kind, read), _kind=kind, **options):
            asked.append((_kind, {name: options.get(name, 'not said') for name in limits}))
            return _read(self, *args, **options)

        monkeypatch.setattr(kind, read, look)
    assert not merged_sources.listed_by_a_living(plane.client, plane.uid, 'lost', 'n', **limits)
    assert {kind for kind, _ in asked} == {firestore.Query, firestore.DocumentReference}
    assert len(asked) > 2 * len(merged_sources.LISTS) and all(said == limits for _, said in asked)


def test_a_merged_source_respects_shared_ownership_with_the_switch_off(plane, bucket, tap, monkeypatch):
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'false')
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    whole(plane, 'c')
    whole(plane, 'n', sync_merged_from=['d'])
    whole(plane, 'd', sync_merged_into='n', deleted=True)
    both = original(plane, bucket, cid='d', conversation_ids='["c","d"]')
    own = original(plane, bucket, cid='d', name='own')
    tap('n')
    assert both.exists() and not own.exists()


@pytest.mark.parametrize('state', ['cascade', 'merged', 'listed'])
def test_link_delivery_after_merging_a_source(plane, bucket, tap, sent, state):
    whole(plane, 'n', sync_merged_from=['d'])
    mark = plane.client.document(f'users/{plane.uid}/deleted_conversations/d')
    mark.set({'kept_by_merge': True, 'recording_claimants': [], 'sync_merged_into': 'n'})
    blob = original(plane, bucket, cid='unknown')
    ref = register(plane, blob)
    if state == 'cascade':
        tap('n')
        saved = mark.get().to_dict()
        assert saved['kept_by_merge'] and saved[tombstones.ERASED_WITH] == 'n'
    elif state == 'listed':
        mark.update({tombstones.ERASED_WITH: 'n'})
    assert blob.exists() and not records(plane)
    ref.update({'state': 'ready', 'ids': ['d']})
    follow.deliver(plane.client, bucket, ref.get())
    if state == 'merged':
        assert blob.exists() and not records(plane)
        return
    (job,) = records(plane)
    assert job.get().get('original_id') == 'd'
    due(job)
    assert _pass(sent)
    assert blob.exists() == (state == 'listed')


@pytest.mark.parametrize(
    'redirect, cascade',
    [('x', 'live'), ('live', 'x'), ('x', 'via'), ('x', 'unknown'), ('x', ['bad']), ('', 'x'), ('x', 'y')],
)
@pytest.mark.parametrize('with_row', [False, True])
def test_archive_review_checks_both_mark_destinations(plane, bucket, redirect, cascade, with_row):
    whole(plane, 'live')
    whole(plane, 'via', deleted=True, sync_merged_into='live')
    if with_row:
        whole(plane, 'd', deleted=True, sync_merged_into='x')
    for dead in ('x', 'y'):
        mark_of(plane, dead).set({'created_at': jobs._now(), 'recording_claimants': [], 'erases_voice_samples': True})
    mark_of(plane, 'd').set(
        {
            'kept_by_merge': True,
            'recording_claimants': [],
            'sync_merged_into': redirect,
            tombstones.ERASED_WITH: cascade,
        }
    )
    blob = original(plane, bucket, cid='d')
    sweep(plane, 'd')
    assert blob.exists() == (cascade != 'y')


def test_controlled_inventory_rejects_shared_upload_before_any_delete(plane, bucket, monkeypatch):
    monkeypatch.delenv('OMI_LOCAL_STORAGE_ROOT', raising=False)
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    own = original(plane, bucket)
    shared = original(plane, bucket, name='shared', conversation_ids='["c","other"]')
    with pytest.raises(release_proof.Refused, match='shared'):
        purge_manifest.inventory(plane.client, plane.uid, 'c', protected={'c'})
    assert own.exists() and shared.exists()

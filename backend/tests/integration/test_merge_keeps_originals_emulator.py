"""Merge custody during the audio purge pause."""

import json
import socket
import time
from datetime import timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import archive_links as links, conversation_tombstones as tombstones, kept_originals, legal_holds
from database import conversation_merge_jobs as merge_jobs, session_audio_purge_jobs as jobs
from database.privacy_check_metrics import ORIGINALS_OWED, ORIGINALS_OWED_AGE
from tests.integration.test_audio_link_cleanup_emulator import PAUSED_REPLAY_OUTCOME
from tests.integration.test_audio_link_cleanup_emulator import original, records, register, setup, sweep  # noqa: F401
from tests.integration.test_card_delete_atomic_firestore import _sealed_merge
from tests.integration.test_session_audio_purge_emulator import (  # noqa: F401 -- fixtures
    _deliver,
    _pass,
    _store,
    bucket,
    merge,
    plane,
    purge_tasks,
    route,
    sent,
)
from utils.conversations import deletion_batch_purge, merge_conversations_job
from utils.conversations.deletion_batch_purge import deferred_batch_purges
from utils.other import storage

pytestmark = pytest.mark.integration
PAUSE = 'CONVERSATIONS_V3_AUDIO_PURGE_PAUSED'
NAMED = {
    'only the source': {'cid': 'a'},
    'only the source, sent as several': {'cid': 'multiple', 'conversation_ids': '["a"]'},
    'another one as well': {'cid': 'a', 'conversation_ids': '["a","x"]'},
    'the source in the final links only': {'cid': 'unknown', 'final_conversation_ids': '["a"]'},
    'links that cannot be read': {'cid': 'a', 'conversation_ids': '{', 'final_conversation_ids': '{'},
}


@pytest.fixture(autouse=True)
def world(plane, merge, monkeypatch):  # noqa: F811
    monkeypatch.delenv(PAUSE, raising=False)  # Paused by default.
    for cid in 'abxm':
        card(plane, cid)


def card(plane, cid, **row):  # noqa: F811
    ref = plane.client.document(f'users/{plane.uid}/conversations/{cid}')
    ref.set({'id': cid, 'status': 'completed', 'created_at': jobs._now(), **row})


def sealed(plane, merge, cid='a', target='m'):
    """A leased cleanup, including the destination that already lists this source."""
    source = plane.client.document(f'users/{plane.uid}/conversations/{cid}')
    source.update(dict(status='merging', merge_job_id=cid, transcript_corrections_moved_to=target))
    ref = plane.client.collection(merge_jobs.COLLECTION).document(cid)
    ref.set(
        dict(
            uid=plane.uid,
            kind=merge_jobs.KIND,
            status='leased',
            phase='source_cleanup',
            conversation_ids=[cid],
            merge_target_id=target,
            lease_epoch=1,
            lease_expires_at=jobs._now() + timedelta(minutes=1),
        )
    )
    merge.delete_merged_source(plane.uid, cid, target, merge_claim=merge_jobs.CleanupClaim(cid, 1, target))
    ref.update({'status': 'completed', 'phase': 'done'})


def destinations(plane):  # noqa: F811
    rows = [row.get().to_dict() for row in records(plane)]
    assert all(row['last_outcome'] in ('shared', 'lineage') and 'original_due' not in row for row in rows)
    assert all(row['original_owner'] == plane.uid for row in rows)
    return {row['original_id']: row['original_merged_into'] for row in rows}


def decisions():
    return [kept_originals.ORIGINAL_DECISIONS.labels(outcome)._value.get() for outcome in ('opened', 'shared')]


def owner_deletes(plane, cid):  # noqa: F811
    """The mark, the row, then the sweep, as the route does it."""
    with deferred_batch_purges(plane.uid):
        tombstones.record_deletion(plane.uid, cid, owes=tombstones.DeleteScope.CONVERSATION)
    plane.client.document(f'users/{plane.uid}/conversations/{cid}').delete()
    sweep(plane, cid)


@pytest.mark.parametrize('switch', ['true', 'false'])
@pytest.mark.parametrize('prefix', ['raw-mobile-batch', 'raw-sync'])
@pytest.mark.parametrize('link', [None, 'waiting', 'ready', 'unresolved'])
@pytest.mark.parametrize('names', NAMED.values(), ids=NAMED)
def test_merge_records_each_source(plane, bucket, merge, monkeypatch, names, link, prefix, switch):  # noqa: F811
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', switch)
    blob, copy = original(plane, bucket, prefix=prefix, **names), _store(plane, bucket, 'a')
    if link:
        register(plane, blob).update({'state': link, 'since': time.time()})
    before = [(b.name, b.metadata) for b in bucket.list_blobs(prefix='raw-')]
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and [(b.name, b.metadata) for b in bucket.list_blobs(prefix='raw-')] == before
    assert destinations(plane) == {'a': 'm'}
    # The rest of the cleanup is as before: the source's own copy and its row go.
    assert not copy.exists() and not plane.client.document(f'users/{plane.uid}/conversations/a').get().exists


@pytest.mark.parametrize('value', ['', 'true', 'flase', 'false'])
def test_a_merge_records_custody_in_both_states(plane, bucket, merge, monkeypatch, value):  # noqa: F811
    monkeypatch.setenv(PAUSE, value)
    blob = original(plane, bucket, cid='a')
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and destinations(plane) == {'a': 'm'}


def test_a_source_is_recorded_before_its_first_upload(plane, bucket, merge):  # noqa: F811
    others = original(plane, bucket, cid='x'), original(plane, bucket, cid='multiple', name='n', conversation_ids='{')
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert all(blob.exists() for blob in others) and destinations(plane) == {'a': 'm'}
    assert not jobs.shared_originals(plane.uid) and not jobs.shared_page(plane.client, jobs._now())


def test_words_that_reach_a_living_conversation_after_the_merge(plane, bucket, merge):  # noqa: F811
    """The original names only the source, and its link is not finished. Then its words land in ``x``, which lives."""
    blob = original(plane, bucket, cid='a')
    link = register(plane, blob)
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and links.open_paths(plane.uid) == {blob.name}
    blob.metadata = {**blob.metadata, 'final_conversation_ids': json.dumps(['x'])}
    blob.patch()
    link.delete()
    owner_deletes(plane, 'm')
    assert blob.exists() and 'a' in destinations(plane)


@pytest.mark.parametrize('names', NAMED.values(), ids=NAMED)
def test_the_owner_deletes_the_merged_conversation(plane, bucket, sent, merge, names):  # noqa: F811
    """The record is no obstacle to the delete, no dispatcher acts on it, and it goes only together with the file."""
    blob = original(plane, bucket, **names)
    for source in 'ab':
        merge.delete_merged_source(plane.uid, source, 'm')
    assert destinations(plane) == {'a': 'm', 'b': 'm'} and _pass(sent) == [] and blob.exists()
    owner_deletes(plane, 'm')
    assert _pass(sent) == [] and tombstones.is_deleted(plane.uid, 'm')
    assert blob.exists() == ('a' in destinations(plane))


def test_repeats_and_later_merges(plane, bucket, merge):  # noqa: F811
    blob, decided = original(plane, bucket, cid='a'), decisions()
    merge.delete_merged_source(plane.uid, 'a', 'm')
    (first,) = [row.get().to_dict() for row in records(plane)]
    card(plane, 'a')  # The clean-up stopped before the row was gone, and runs again.
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert [row.get().to_dict() for row in records(plane)] == [first] and blob.exists()
    assert decisions() == [count + 1 for count in decided]
    merge.delete_merged_source(plane.uid, 'm', 'n')  # The original does not name ``m``.
    assert destinations(plane) == {'a': 'm', 'm': 'n'}
    for _ in range(2):
        card(plane, 'a')
        merge.delete_merged_source(plane.uid, 'a', 'other')
        assert destinations(plane) == {'a': 'm', 'm': 'n'} and blob.exists()
        assert jobs.originals_ref(plane.client, plane.uid, 'a').get().get('original_conflict')


@pytest.mark.parametrize('outcome', ['shared', 'open', 'busy', 'held'])
def test_the_record_of_an_earlier_delete_waits_no_more(plane, bucket, merge, outcome):  # noqa: F811
    blob = original(plane, bucket, cid='a')
    jobs.owe_originals(plane.uid, 'a', 'shared' if outcome == 'shared' else 'open')
    (ref,) = records(plane)
    held = {'original_held': jobs._now()} if outcome == 'held' else {}
    ref.update({'last_outcome': outcome, 'dispatched_at': jobs._now(), **held})
    before, decided = ref.get().to_dict(), decisions()
    merge.delete_merged_source(plane.uid, 'a', 'm')
    clocks = {'original_due', 'original_overdue_at', 'original_open', 'original_held', 'dispatched_at'}
    kept = {field: value for field, value in before.items() if field not in clocks}
    assert [row.id for row in records(plane)] == [ref.id] and blob.exists() and destinations(plane) == {'a': 'm'}
    assert ref.get().to_dict() == {
        **kept,
        'last_outcome': 'shared',
        'original_merged_into': 'm',
        'original_claimants': [],
    }
    assert decisions() == [decided[0], decided[1] + (outcome != 'shared')]


def test_a_later_delete_of_the_source_keeps_where_its_words_went(plane, bucket, merge):  # noqa: F811
    blob = original(plane, bucket, cid='a')
    register(plane, blob)
    merge.delete_merged_source(plane.uid, 'a', 'm')
    owner_deletes(plane, 'a')  # Its request was on the way. The link is not finished.
    (row,) = [row.get().to_dict() for row in records(plane)]
    assert row['last_outcome'] == 'open' and row['original_due'] and row['original_merged_into'] == 'm'


@pytest.mark.parametrize('taken', [False, True], ids=['due', 'task on its way'])
def test_a_look_that_a_delete_still_owed_erases_nothing(plane, bucket, sent, merge, taken):  # noqa: F811
    """The owner deletes the source while its merge runs, and its link is not finished. The merge has its words."""
    blob = original(plane, bucket, cid='a')
    link = register(plane, blob)
    owner_deletes(plane, 'a')
    (ref,) = records(plane)
    assert ref.get().to_dict()['last_outcome'] == 'open' and blob.exists()
    link.delete()
    ref.update({'original_due': jobs._now() - timedelta(seconds=1)})
    if taken:
        sent.clear()
        deletion_batch_purge.reconcile_conversation_batch_purges()
        assert ref.get().to_dict()['dispatched_at']
    tasks = [task for task in sent if task.get('session_audio')] if taken else []
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert len(tasks) == taken and all('superseded' in _deliver(task)[1] for task in tasks)
    assert _pass(sent) == [] and blob.exists() and destinations(plane) == {'a': 'm'}


@pytest.mark.parametrize('paused', [True, False])
@pytest.mark.parametrize('claims', [False, True], ids=['no audio claim', 'audio claim'])
def test_a_resumed_cleanup_settles_a_source_whose_row_is_gone(
    plane, bucket, sent, monkeypatch, claims, paused
):  # noqa: F811
    """The worker is lost before it reaches ``a``, and the owner deletes ``a`` while its link is not finished."""
    blob = original(plane, bucket, cid='a')
    link = register(plane, blob)
    resume = _sealed_merge(monkeypatch, plane, 'a')
    monkeypatch.setattr(merge_conversations_job, 'enforces_audio', lambda job: claims)
    monkeypatch.setenv(PAUSE, str(paused).lower())
    owner_deletes(plane, 'a')
    (ref,) = records(plane)
    assert ref.get().to_dict()['last_outcome'] == 'open' and blob.exists()
    assert resume() and resume()
    link.delete()
    assert destinations(plane) == {'a': 'merged'} and _pass(sent) == [] and blob.exists()


@pytest.mark.parametrize('error', [ServiceUnavailable('down'), RuntimeError('unknown')], ids=['down', 'unknown'])
def test_cleanup_retries_the_custody_write(plane, bucket, merge, monkeypatch, error):  # noqa: F811
    monkeypatch.setattr(kept_originals, 'run_in_transaction', Mock(side_effect=error))
    blob, copy = original(plane, bucket, cid='a'), _store(plane, bucket, 'a')
    failed = kept_originals.KEPT.labels('failed')._value.get()
    with pytest.raises(type(error)):
        merge.delete_merged_source(plane.uid, 'a', 'm')
    assert (
        blob.exists() and destinations(plane) == {} and kept_originals.KEPT.labels('failed')._value.get() == failed + 1
    )
    assert copy.exists() and plane.client.document(f'users/{plane.uid}/conversations/a').get().exists


def test_an_account_that_is_being_deleted_gets_no_record(plane, bucket, monkeypatch):  # noqa: F811
    waits = Mock()
    monkeypatch.setattr(kept_originals.time, 'sleep', waits)
    blob = original(plane, bucket, cid='a')
    legal_holds.acquire_destructive_operation(plane.uid, kind='account_deletion', token='wipe')
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        kept_originals.leave(bucket, plane.uid, 'a', 'm')
    assert blob.exists() and destinations(plane) == {} and [call.args[0] for call in waits.call_args_list] == [1, 3, 6]


def test_a_delete_that_is_over_soon_is_waited_for(plane, bucket, merge, monkeypatch):  # noqa: F811
    blob, peer = original(plane, bucket, cid='a'), dict(kind='audio_conversation_deletion', token='peer')
    legal_holds.acquire_destructive_operation(plane.uid, **peer)
    ends = lambda seconds: legal_holds.finish_destructive_operation(plane.uid, **peer, outcome='completed')
    monkeypatch.setattr(kept_originals.time, 'sleep', ends)
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and destinations(plane) == {'a': 'm'}


def test_a_legal_hold_changes_nothing(plane, bucket, merge):  # noqa: F811
    """A hold permits recording custody and stops prefix removal."""
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
    blob = original(plane, bucket, cid='a')
    with pytest.raises(legal_holds.LegalHoldActive):
        merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and destinations(plane) == {'a': 'm'}


def owed(why='merged'):
    return ORIGINALS_OWED.labels(why)._value.get(), ORIGINALS_OWED_AGE.labels(why)._value.get()


@pytest.mark.parametrize('listed', ['source_conversation_ids', 'earlier_source_ids', 'joined_source_ids'])
def test_what_a_later_delete_owes_is_counted_with_its_age(plane, bucket, sent, merge, listed):  # noqa: F811
    """The owner deletes the conversation that a merge had put the words into, or one that took it in later."""
    named = {'external_data': {'merge_metadata': {listed: ['a', 'b', 'gone']}}}
    card(plane, 'm', **named)
    blob = original(plane, bucket, cid='a')
    sealed(plane, merge)
    assert _pass(sent) == [] and owed() == (0, 0)  # Its words live in ``m``.
    card(plane, 'n', external_data={'merge_metadata': {'source_conversation_ids': ['m'], 'earlier_source_ids': ['a']}})
    sealed(plane, merge, 'm', 'n')
    assert _pass(sent) == [] and owed() == (0, 0)  # A merge deletes for nobody.
    with deferred_batch_purges(plane.uid):
        tombstones.record_deletion(plane.uid, 'n', owes=tombstones.DeleteScope.CONVERSATION)
    merge.delete_conversation_with_sync_sources(plane.uid, 'n')
    row = jobs.originals_ref(plane.client, plane.uid, 'a')
    assert {ref.get().get('original_id') for ref in records(plane)} == {'a', 'm'}
    assert all(ref.get().get('original_due') and ref.get().get('original_owed_at') for ref in records(plane))
    row.update({'original_owed_at': jobs._now() - timedelta(days=9)})
    merge.delete_conversation_with_sync_sources(plane.uid, 'n', conversation_row=named)  # A repeat keeps the age.
    assert _pass(sent) == [] and blob.exists()
    assert owed() == (0, 0)
    row.delete()
    assert _pass(sent) == [] and owed() == (0, 0)


@pytest.fixture
def app_deletes(plane, bucket, sent, route, monkeypatch):  # noqa: F811
    """The delete of the app, by its real route. The audio purge runs after the answer, as in production."""
    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)

    def delete(cid, headers={'x-delete-intent': 'person'}):
        with TestClient(route.app) as client:
            assert client.delete(f'/v1/conversations/{cid}?cascade=true', headers=headers).status_code == 204

    return delete


@pytest.mark.parametrize('ended', [False, True], ids=['during the pause', 'after the pause'])
def test_a_repeated_delete_keeps_what_is_owed(  # noqa: F811
    plane, bucket, sent, merge, app_deletes, monkeypatch, ended  # noqa: F811
):
    """The source is deleted as well, after the conversation that has its words. Its link is not finished."""
    card(plane, 'm', external_data={'merge_metadata': {'source_conversation_ids': ['a']}})
    blob = original(plane, bucket, cid='a')
    link = register(plane, blob)
    sealed(plane, merge)
    app_deletes('m')
    ref = jobs.originals_ref(plane.client, plane.uid, 'a')
    since = jobs._now() - timedelta(days=9)
    ref.update({'original_owed_at': since})
    if ended:
        monkeypatch.setenv(PAUSE, 'false')
    app_deletes('a')
    row = ref.get().to_dict()
    assert row['last_outcome'] == 'open' and (row['original_owed_at'], row['original_merged_into']) == (since, 'm')
    link.delete()
    blob.metadata = {**blob.metadata, links.FINAL: '["x"]'}
    blob.patch()
    ref.update({'original_due': jobs._now() - timedelta(seconds=1)})
    _pass(sent)
    row = ref.get().to_dict()
    assert blob.exists() and row['last_outcome'] == ('shared' if ended else PAUSED_REPLAY_OUTCOME)
    assert row['original_owed_at'] == since
    _pass(sent)
    assert owed() == (0, 0)


@pytest.mark.parametrize('order', ['am', 'ma'])
def test_the_record_goes_with_its_original(plane, bucket, sent, merge, app_deletes, order):  # noqa: F811
    card(plane, 'm', external_data={'merge_metadata': {'source_conversation_ids': ['a']}})
    job = dict(uid=plane.uid, kind='conversation_merge', status='completed', phase='done', merge_target_id='m')
    plane.client.document('conversation_finalization_jobs/merge').set({**job, 'conversation_ids': ['a']})
    blob = original(plane, bucket, cid='a')
    sealed(plane, merge)
    for cid in order:
        app_deletes(cid)
    assert not blob.exists() and records(plane) == []
    assert _pass(sent) == [] and owed() == (0, 0)


@pytest.mark.parametrize('by', ['its owner', 'a merge'])
def test_a_cleanup_after_the_delete_of_the_merged_conversation(plane, bucket, sent, merge, by):  # noqa: F811
    blob = original(plane, bucket, cid='a')
    tombstones.record_deletion(plane.uid, 'm', **({'kept_by_merge': True} if by == 'a merge' else {}))
    for _ in range(2):
        card(plane, 'a')
        sealed(plane, merge)
        (row,) = [row.get().to_dict() for row in records(plane)]
        assert (
            blob.exists()
            and row['original_merged_into'] == 'm'
            and ('original_owed_at' in row) == (by == 'its owner')
            and ('original_due' in row) == (by == 'its owner')
        )
        assert _pass(sent) == [] and owed() == (0, 0)


@pytest.mark.parametrize('why', ['down', 'silent', 'silent at the write', 'closed at the write', 'an unreadable list'])
def test_a_delete_retries_until_the_ancestor_is_armed(  # noqa: F811
    plane, bucket, merge, app_deletes, monkeypatch, why  # noqa: F811
):
    unreadable = why == 'an unreadable list'
    listed = {'source_conversation_ids': ['a'], 'earlier_source_ids': 7 if unreadable else []}
    card(plane, 'm', external_data={'merge_metadata': listed})
    blob, failed = original(plane, bucket, cid='a'), kept_originals.KEPT.labels('uncounted')._value.get()
    others, copy = original(plane, bucket, cid='x', name='others'), _store(plane, bucket, 'x')
    sealed(plane, merge)
    with socket.create_server(('127.0.0.1', 0)) as silent, monkeypatch.context() as patch:
        port = 1 if why == 'closed at the write' else silent.getsockname()[1]
        patch.setenv('FIRESTORE_EMULATOR_HOST', f'127.0.0.1:{port}')
        stalled = firestore.Client(project=plane.client.project, credentials=AnonymousCredentials())

        ref = jobs.originals_ref(plane.client, plane.uid, 'a')
        run = kept_originals.run_in_transaction

        def interrupt(client, body, *args, **options):
            def attempt(tx):
                if why == 'down':
                    raise ServiceUnavailable('down')
                if why == 'silent':
                    stalled.document(ref.path).get(timeout=2, retry=None)
                body(tx, *args)
                if 'at the write' in why:
                    stalled.document(ref.path).update({'original_owed_at': jobs._now()}, timeout=2, retry=None)

            return run(client, attempt, **options)

        patch.setattr(kept_originals, 'run_in_transaction', interrupt)
        start = time.monotonic()
        error = TypeError if unreadable else DeadlineExceeded if why.startswith('silent') else ServiceUnavailable
        with pytest.raises(error):
            app_deletes('m', **({'headers': {}} if unreadable else {}))
        assert time.monotonic() - start < 12
    target = plane.client.document(f'users/{plane.uid}/conversations/m')
    assert target.get().exists and 'original_due' not in ref.get().to_dict()
    assert plane.client.document(f'users/{plane.uid}/conversations/x').get().exists
    assert others.exists() and copy.exists()
    if unreadable:
        target.update({'external_data.merge_metadata.earlier_source_ids': []})
    merge.delete_conversation_with_sync_sources(plane.uid, 'm')
    assert not target.get().exists and ref.get().get('original_due') and blob.exists()
    assert kept_originals.KEPT.labels('uncounted')._value.get() == failed + 1

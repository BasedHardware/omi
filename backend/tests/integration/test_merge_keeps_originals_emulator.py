"""The cleanup of a merge erases no upload original while the audio purge is paused, and records what it leaves."""

import json
import time
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import archive_links as links, conversation_tombstones as tombstones, kept_originals, legal_holds
from database import session_audio_purge_jobs as jobs
from tests.integration.test_audio_link_cleanup_emulator import original, records, register, setup, sweep  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import (  # noqa: F401 -- fixtures
    _pass,
    _store,
    bucket,
    merge,
    plane,
    purge_tasks,
    sent,
)
from utils.conversations.deletion_batch_purge import deferred_batch_purges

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


def left(plane):  # noqa: F811
    rows = [row.get().to_dict() for row in records(plane)]
    assert all(row['last_outcome'] == 'shared' and 'original_due' not in row for row in rows)
    assert all(row['original_owner'] == plane.uid for row in rows)
    return {row['original_id']: row['original_merged_into'] for row in rows}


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
def test_every_original_stays_and_is_recorded(
    plane, bucket, merge, monkeypatch, names, link, prefix, switch
):  # noqa: F811
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', switch)
    blob, copy = original(plane, bucket, prefix=prefix, **names), _store(plane, bucket, 'a')
    if link:
        register(plane, blob).update({'state': link, 'since': time.time()})
    before = [(b.name, b.metadata) for b in bucket.list_blobs(prefix='raw-')]
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and [(b.name, b.metadata) for b in bucket.list_blobs(prefix='raw-')] == before
    assert left(plane) == {'a': 'm'}
    # The rest of the cleanup is as before: the source's own copy and its row go.
    assert not copy.exists() and not plane.client.document(f'users/{plane.uid}/conversations/a').get().exists


@pytest.mark.parametrize('value, stays', [('', True), ('true', True), ('flase', True), ('false', False)])
def test_only_a_clear_no_ends_the_pause(plane, bucket, merge, monkeypatch, value, stays):  # noqa: F811
    monkeypatch.setenv(PAUSE, value)
    blob = original(plane, bucket, cid='a')
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() is stays and left(plane) == ({'a': 'm'} if stays else {})


def test_a_source_without_originals_is_not_recorded(plane, bucket, merge):  # noqa: F811
    others = original(plane, bucket, cid='x'), original(plane, bucket, cid='multiple', name='n', conversation_ids='{')
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert all(blob.exists() for blob in others) and left(plane) == {}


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
    assert blob.exists() and 'a' in left(plane)


@pytest.mark.parametrize('names', NAMED.values(), ids=NAMED)
def test_the_owner_deletes_the_merged_conversation(plane, bucket, sent, merge, names):  # noqa: F811
    """The record is no obstacle to the delete, no dispatcher acts on it, and it goes only together with the file."""
    blob = original(plane, bucket, **names)
    for source in 'ab':
        merge.delete_merged_source(plane.uid, source, 'm')
    assert left(plane) == {'a': 'm'} and _pass(sent) == [] and blob.exists()
    owner_deletes(plane, 'm')
    assert _pass(sent) == [] and tombstones.is_deleted(plane.uid, 'm')
    assert blob.exists() == ('a' in left(plane))


def test_repeats_and_later_merges(plane, bucket, merge):  # noqa: F811
    blob = original(plane, bucket, cid='a')
    merge.delete_merged_source(plane.uid, 'a', 'm')
    (first,) = [row.get().to_dict() for row in records(plane)]
    card(plane, 'a')  # The clean-up stopped before the row was gone, and runs again.
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert [row.get().to_dict() for row in records(plane)] == [first] and blob.exists()
    merge.delete_merged_source(plane.uid, 'm', 'n')  # The original does not name ``m``.
    assert left(plane) == {'a': 'm'}
    for _ in range(2):
        card(plane, 'a')
        merge.delete_merged_source(plane.uid, 'a', 'other')
        assert left(plane) == {'a': 'a'} and blob.exists()  # Two merges took it, so the record says nothing.


@pytest.mark.parametrize('outcome', ['shared', 'open'])
def test_the_record_of_an_earlier_delete_only_learns_where_the_words_went(plane, bucket, merge, outcome):  # noqa: F811
    blob = original(plane, bucket, cid='a')
    jobs.owe_originals(plane.uid, 'a', outcome)
    (ref,) = records(plane)
    before = ref.get().to_dict()
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert [row.id for row in records(plane)] == [ref.id] and blob.exists()
    assert ref.get().to_dict() == {**before, 'original_merged_into': 'm'}


@pytest.mark.parametrize('error', [ServiceUnavailable('down'), RuntimeError('unknown')], ids=['down', 'unknown'])
def test_a_record_that_cannot_be_written_does_not_stop_the_merge(
    plane, bucket, merge, monkeypatch, error  # noqa: F811
):
    monkeypatch.setattr(kept_originals, 'run_in_transaction', Mock(side_effect=error))
    blob, copy = original(plane, bucket, cid='a'), _store(plane, bucket, 'a')
    failed = kept_originals.KEPT.labels('failed')._value.get()
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and left(plane) == {} and kept_originals.KEPT.labels('failed')._value.get() == failed + 1
    assert not copy.exists() and not plane.client.document(f'users/{plane.uid}/conversations/a').get().exists


def test_an_account_that_is_being_deleted_gets_no_record(plane, bucket, monkeypatch):  # noqa: F811
    waits = Mock()
    monkeypatch.setattr(kept_originals.time, 'sleep', waits)
    blob = original(plane, bucket, cid='a')
    legal_holds.acquire_destructive_operation(plane.uid, kind='account_deletion', token='wipe')
    kept_originals.leave(bucket, plane.uid, 'a', 'm')
    assert blob.exists() and left(plane) == {} and [call.args[0] for call in waits.call_args_list] == [1, 3, 6]


def test_a_delete_that_is_over_soon_is_waited_for(plane, bucket, merge, monkeypatch):  # noqa: F811
    blob, peer = original(plane, bucket, cid='a'), dict(kind='audio_conversation_deletion', token='peer')
    legal_holds.acquire_destructive_operation(plane.uid, **peer)
    ends = lambda seconds: legal_holds.finish_destructive_operation(plane.uid, **peer, outcome='completed')
    monkeypatch.setattr(kept_originals.time, 'sleep', ends)
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and left(plane) == {'a': 'm'}


def test_a_legal_hold_changes_nothing(plane, bucket, merge):  # noqa: F811
    """The merge itself is not a delete. What it leaves is recorded under a hold too, and stays."""
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
    blob = original(plane, bucket, cid='a')
    merge.delete_merged_source(plane.uid, 'a', 'm')
    assert blob.exists() and left(plane) == {'a': 'm'}

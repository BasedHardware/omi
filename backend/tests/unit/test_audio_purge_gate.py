"""Process loss and late-owner races on the real deletion gate and prefix sweep."""

import asyncio
import json
from contextvars import Context
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Forbidden, NotFound, PreconditionFailed, ServiceUnavailable
from prometheus_client import REGISTRY

from database import audio_purge, legal_holds as holds, raw_live_route_writes as routes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.other import storage

UID = 'owner'
GATE = (holds.LEGAL_HOLD_DELETION_GATES_COLLECTION, UID)
KIND = holds.AUDIO_GATE_KIND


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.at

    @classmethod
    def advance(cls, seconds):
        cls.at += timedelta(seconds=seconds)


@pytest.fixture
def db(monkeypatch):
    client = StrictFirestore(require_begun=True)
    Clock.at = Clock(2026, 12, 21, tzinfo=timezone.utc)
    monkeypatch.setattr(holds, 'datetime', Clock)
    monkeypatch.setattr(audio_purge, 'datetime', Clock)
    monkeypatch.setattr(holds, 'account_deletion_firestore_client', lambda **kwargs: client)
    monkeypatch.delenv('OMI_LOCAL_STORAGE_ROOT', raising=False)
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.setattr(routes, 'get_firestore_client', lambda: client)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    gcs = Mock()
    monkeypatch.setattr(client, 'gcs', gcs, raising=False)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: gcs)
    monkeypatch.setattr('time.sleep', Mock())
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage, 'canonical_regional_bucket', lambda: '')

    # Return even early/stale scan results to exercise the transactional due check.
    def due(*a, **kw):
        ref = client.document('/'.join(GATE))
        snapshot = ref.get()
        snapshot.reference = ref
        return [snapshot]

    monkeypatch.setattr(audio_purge, 'due', due)
    return client


def write(db):
    with holds.external_write_fence(UID, firestore_client=db):
        return 'admitted'


def excluded(db):
    with pytest.raises(holds.DestructiveOperationInProgress):
        Context().run(write, db)
    with pytest.raises(holds.DestructiveOperationInProgress):
        holds.place_legal_hold(UID, issuer='admin', firestore_client=db)


def blob(path='raw-live/owner/c/pack'):
    obj = Mock(generation=17, metageneration=3, metadata={'conversation_id': 'c'})
    obj.name, obj.bucket.name = path, 'private'
    return obj


def test_process_loss_before_first_delete_no_finally(db):
    holds.acquire_destructive_operation(UID, kind=KIND, token='lost', recoverable_audio=True)
    start = Clock.now()
    Clock.advance(89)
    storage.reconcile_audio_purges()
    excluded(db)
    path = 'raw-live/owner/new/pack'
    with pytest.raises(holds.DestructiveOperationInProgress):
        routes.reserve(UID, 'new', path, lambda: 'regional')
    Clock.advance(1)
    storage.reconcile_audio_purges()
    assert routes.reserve(UID, 'new', path, lambda: 'regional')['path'] == path
    assert write(db) == 'admitted'
    assert db.rows[GATE]['finished_at'] - start == timedelta(seconds=90)
    assert db.rows[GATE]['state'] == 'failed'
    db.rows['account_deletions', UID] = {'wipe_status': 'running'}
    with pytest.raises(holds.DestructiveOperationInProgress, match='account deletion'):
        write(db)


@pytest.mark.parametrize('kind', [KIND, 'account_deletion', 'explicit_memory_deletion'])
def test_legacy_and_unbounded_gates_keep_their_window(db, kind):
    holds.acquire_destructive_operation(UID, kind=kind, token='old')
    Clock.advance(3600)
    storage.reconcile_audio_purges()
    excluded(db)
    assert 'audio_recover_at' not in db.rows[GATE]


@pytest.mark.parametrize('failure', [RuntimeError, asyncio.CancelledError])
def test_nested_gate_failure_releases_only_outer_owner(db, failure):
    with pytest.raises(failure):
        with storage.audio_purge_gate(UID) as token:
            with storage.audio_purge_gate(UID) as nested:
                assert nested == token
            excluded(db)
            raise failure()
    assert db.rows[GATE]['state'] == 'failed'
    assert write(db) == 'admitted'


def test_unavailable_finalizer_recovers_and_preserves_cancellation(db, monkeypatch):
    monkeypatch.setattr(holds, 'finish_destructive_operation', Mock(side_effect=TimeoutError))
    with pytest.raises(asyncio.CancelledError):
        with storage.audio_purge_gate(UID):
            raise asyncio.CancelledError
    excluded(db)
    Clock.advance(90)
    storage.reconcile_audio_purges()
    assert write(db) == 'admitted'


def test_live_sweep_renews_across_every_prefix(db, monkeypatch):
    bucket = Mock()
    bucket.name = 'private'
    prefixes = (
        'chunks',
        'audio',
        'merged',
        'playback',
        'raw-live',
        'audio-outbox',
        'record-wal',
        'raw-sync',
        'raw-mobile-batch',
    )
    pending = {f'{p}/owner/c/pack' for p in prefixes}
    seen = set()

    def listing(prefix, **kwargs):
        Clock.advance(12)
        storage.reconcile_audio_purges()
        excluded(db)
        found = []
        for path in pending:
            if path.startswith(prefix):
                item = blob(path)
                item.delete.side_effect = lambda path=path, **kw: remove(path, **kw)
                found.append(item)
        return found

    def remove(path, **kwargs):
        assert kwargs == dict(if_generation_match=17, if_metageneration_match=3, timeout=10, retry=None)
        assert db.rows[GATE]['remote_inflight']
        seen.add(db.rows[GATE]['token'])
        excluded(db)
        pending.remove(path)

    bucket.list_blobs.side_effect = listing
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
    db.gcs.bucket.return_value = bucket
    storage.delete_privacy_conversation_audio(UID, 'c')
    gate = db.rows[GATE]
    assert not pending and seen == {gate['token']}
    assert gate['finished_at'] - gate['started_at'] > holds.AUDIO_RECOVERY_DELAY
    assert gate['state'] == 'completed' and 'audio_recover_at' not in gate


@pytest.mark.parametrize('kept', [True, False])
def test_a_delete_can_leave_an_original_that_other_conversations_are_linked_to(db, monkeypatch, kept):
    """Without the option, as account erasure and operator erasures call it, every linked original goes."""
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'false')
    links = {
        'chunks/owner/c/pack': None,
        'chunks/owner/other/pack': None,
        'raw-sync/owner/own': ['c'],
        'raw-sync/owner/shared': ['c', 'other'],
        'raw-mobile-batch/owner/shared': ['c', 'other'],
        'raw-sync/owner/foreign': ['other'],
    }
    items = {}
    for path, ids in links.items():
        items[path] = blob(path)
        items[path].metadata = (
            {}
            if ids is None
            else {'conversation_id': ids[0] if len(ids) == 1 else 'multiple', 'conversation_ids': json.dumps(ids)}
        )
    bucket = Mock()
    bucket.name = 'private'
    bucket.list_blobs.side_effect = lambda prefix, **_: [
        item for path, item in items.items() if path.startswith(prefix) and not item.delete.called
    ]
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
    db.gcs.bucket.return_value = bucket

    storage.delete_privacy_conversation_audio(UID, 'c', **({'keep_shared_originals': True} if kept else {}))

    erased = {path for path, item in items.items() if item.delete.called}
    shared = {'raw-sync/owner/shared', 'raw-mobile-batch/owner/shared'}
    assert erased == {'chunks/owner/c/pack', 'raw-sync/owner/own'} | (set() if kept else shared)
    # What a kept original still owes can be read from its own links.
    assert all(json.loads(items[path].metadata['conversation_ids']) == ['c', 'other'] for path in shared)


@pytest.mark.parametrize(
    'metadata, shared',
    [
        ({'conversation_id': 'c'}, False),
        ({'conversation_id': 'c', 'conversation_ids': '["c"]'}, False),
        ({'conversation_ids': '["c"]'}, False),
        ({'conversation_id': 'other', 'conversation_ids': '["c"]'}, True),
        ({'conversation_id': 'c', 'conversation_ids': '["other"]'}, True),
        ({'conversation_id': 'c', 'conversation_ids': 'not json'}, True),
        ({'conversation_id': 'c', 'conversation_ids': ''}, True),
        ({'conversation_id': 'c', 'conversation_ids': '"c"'}, True),
        ({'conversation_id': 'c', 'conversation_ids': '{"c": 1}'}, True),
        ({'conversation_id': 'c', 'conversation_ids': 'null'}, True),
        ({'conversation_id': 'c', 'conversation_ids': '["c", 1]'}, True),
    ],
)
@pytest.mark.parametrize('keep_shared', [True, False])
def test_an_original_is_only_left_when_another_conversation_may_need_it(metadata, shared, keep_shared):
    item = blob('raw-sync/owner/original')
    item.metadata = metadata
    bucket = Mock()
    bucket.list_blobs.side_effect = lambda prefix, **_: [item] if prefix.startswith('raw-sync/') else []

    audio_purge.delete_linked_originals(bucket, UID, 'c', real_gcs=False, keep_shared=keep_shared)

    assert item.delete.called is not (shared and keep_shared)


@pytest.mark.parametrize(
    'final, kept',
    [
        ('["c"]', False),
        ('["c", "other"]', True),
        ('["other"]', True),
        ('["c", "merged"]', False),
        ('["c", "merged twice"]', False),
        ('["c", "merged by hand"]', False),
        ('["c", "merged with it"]', False),
        ('["c", "merged with it, deleted"]', False),
        ('["c", "merged by hand elsewhere"]', True),
        ('["c", "round by hand"]', True),
        ('["c", "merged elsewhere"]', True),
        ('["c", "round"]', True),
        ('["c", "deleted too"]', False),
        ('["c", "merged, then deleted"]', False),
        ('["c", "deleted too", "other"]', True),
        ('["c", "removed by a merge"]', True),
        ('["c", "unknown"]', True),
        ('not json', True),
        ('"c"', True),
        ('["c", 1]', True),
    ],
)
def test_the_conversations_that_got_words_of_an_original_count(db, monkeypatch, final, kept):
    """It was sent to this one, and its words can have gone to another one too."""
    into = {'merged': 'c', 'merged twice': 'merged', 'merged elsewhere': 'other', 'round': 'round'}
    into['merged, then deleted'] = 'deleted too'
    db.rows.update({('users', UID, 'conversations', cid): {'sync_merged_into': end} for cid, end in into.items()})
    db.rows['users', UID, 'conversations', 'other'] = {'status': 'completed'}
    db.rows['users', UID, 'conversations', 'c'] = {'deleted': True}
    db.rows['users', UID, 'deleted_conversations', 'c'] = {'conversation_id': 'c'}
    db.rows['users', UID, 'deleted_conversations', 'deleted too'] = {'conversation_id': 'deleted too'}
    db.rows['users', UID, 'deleted_conversations', 'removed by a merge'] = {'kept_by_merge': True}
    monkeypatch.setattr(audio_purge, 'get_firestore_client', lambda: db)
    # Its row is gone, or a source is not cleaned up yet. The job of that merge says where it went.
    db.rows['users', UID, 'conversations', 'merged with it'] = {'status': 'merging'}
    db.rows['users', UID, 'conversations', 'joined'] = {'status': 'completed'}
    db.rows['users', UID, 'deleted_conversations', 'merged with it, deleted'] = {'kept_by_merge': True}
    by_hand = {'merged by hand': 'c', 'merged with it': 'joined', 'merged with it, deleted': 'joined'}
    by_hand |= {'merged by hand elsewhere': 'other', 'round by hand': 'round by hand'}
    if 'merged with it' in final:
        by_hand['c'] = 'joined'
    monkeypatch.setattr(audio_purge.archive_links, 'manual_target', lambda client, uid, cid, tx: by_hand.get(cid))
    item = blob('raw-mobile-batch/owner/original')
    item.metadata = {'conversation_id': 'c', 'final_conversation_ids': final}
    bucket = Mock()
    bucket.list_blobs.side_effect = lambda prefix, **_: [item] if prefix.startswith('raw-mobile-batch/') else []

    audio_purge.delete_linked_originals(bucket, UID, 'c', real_gcs=False, keep_shared=True)
    assert item.delete.called is not kept
    audio_purge.delete_linked_originals(bucket, UID, 'c', real_gcs=False)
    assert item.delete.called, 'account erasure and operator erasures leave nothing'


def test_a_merge_takes_the_original_of_what_it_joins(db, monkeypatch):
    """Nobody deleted anything: the conversation it was joined to has the words and its own copy of the sound."""
    db.rows['users', UID, 'conversations', 'joined'] = {'sync_merged_into': 'c'}
    db.rows['users', UID, 'conversations', 'c'] = {'status': 'completed'}
    monkeypatch.setattr(audio_purge, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(audio_purge.archive_links, 'manual_target', lambda *_: None)
    item = blob('raw-mobile-batch/owner/original')
    item.metadata = {'conversation_id': 'joined', 'final_conversation_ids': '["c", "joined"]'}
    bucket = Mock()
    bucket.list_blobs.side_effect = lambda prefix, **_: [item] if prefix.startswith('raw-mobile-batch/') else []

    audio_purge.delete_linked_originals(bucket, UID, 'joined', real_gcs=False, keep_shared=True)
    assert item.delete.called


def test_a_link_that_cannot_be_looked_up_keeps_only_its_own_original(monkeypatch):
    links = ['["c", "y"]', '["c", "x"]', '["c"]', '["c", "x"]', '["c", "y"]', '["c", "gone", "y"]']
    items = [blob(f'raw-mobile-batch/owner/{at}') for at in range(len(links))]
    for item, final in zip(items, links):
        item.metadata = {'conversation_id': 'c', 'final_conversation_ids': final}
    bucket = Mock()
    bucket.list_blobs.side_effect = lambda prefix, **_: items if prefix.startswith('raw-mobile-batch/') else []
    asked = []

    def resolve(client, uid, cid):
        asked.append(cid)
        if cid == 'y':
            raise ServiceUnavailable('down')
        return ('c' if cid == 'gone' else cid), 'live'

    monkeypatch.setattr(audio_purge, 'get_firestore_client', Mock())
    monkeypatch.setattr(audio_purge.archive_links, 'resolve', resolve)
    monkeypatch.setattr(audio_purge.archive_links, 'manual_target', lambda *_: None)
    failed = audio_purge.delete_linked_originals(bucket, UID, 'c', real_gcs=False, keep_shared=True)
    assert isinstance(failed, ServiceUnavailable)
    assert [item.delete.called for item in items] == [False, False, True, False, False, False]
    assert asked.count('x') == asked.count('y') == 1, 'one look for each conversation'


def test_a_link_that_surely_needs_the_original_answers_for_one_that_cannot_be_looked_up():
    def is_another(link):
        if link == 'y':
            raise ServiceUnavailable('down')
        return link == 'x'

    # A set has no order, so the one that fails is asked first in some of these.
    for link in ('y', *(f'z{at}' for at in range(20))):
        metadata = {'final_conversation_ids': f'["c", "y", "{link}", "x"]'}
        assert audio_purge._has_words_of_another(metadata, 'c', is_another)
    with pytest.raises(ServiceUnavailable):
        audio_purge._has_words_of_another({'final_conversation_ids': '["c", "y", "z"]'}, 'c', is_another)


def test_stale_scan_cannot_send_next_delete_or_finish_successor(db):
    stale = blob()
    with pytest.raises(holds.DestructiveGateTakeover):
        with storage.audio_purge_gate(UID):
            Clock.advance(90)
            storage.reconcile_audio_purges()
            holds.acquire_destructive_operation(UID, kind=KIND, token='successor')
            audio_purge.delete_generation(stale)
    stale.delete.assert_not_called()
    assert db.rows[GATE]['token'] == 'successor' and db.rows[GATE]['state'] == 'running'


def test_outstanding_delete_blocks_until_generation_proof_even_if_worker_resumes(db):
    original, replay = blob(), blob()
    bucket = Mock()
    bucket.blob.return_value = replay
    db.gcs.bucket.return_value = bucket
    replay.delete.side_effect = [TimeoutError(), PreconditionFailed('generation advanced')]

    def paused(**kwargs):
        Clock.advance(90)
        storage.reconcile_audio_purges()
        excluded(db)
        assert db.rows[GATE]['remote_inflight']
        Clock.advance(90)
        storage.reconcile_audio_purges()
        assert Context().run(write, db) == 'admitted'
        holds.acquire_destructive_operation(UID, kind=KIND, token='successor')

    original.delete.side_effect = paused
    with pytest.raises(holds.DestructiveGateTakeover):
        with storage.audio_purge_gate(UID):
            audio_purge.delete_generation(original)
    bucket.blob.assert_called_with(original.name, generation=17)
    assert replay.delete.call_count == 2
    assert all(call == original.delete.call_args for call in replay.delete.call_args_list)
    assert db.rows[GATE]['token'] == 'successor' and db.rows[GATE]['state'] == 'running'


def test_cancel_during_unknown_delete_keeps_hold_and_write_out(db, caplog):
    caplog.set_level('INFO', logger=audio_purge.__name__)
    item = blob()
    item.delete.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        with storage.audio_purge_gate(UID):
            audio_purge.delete_generation(item)
    excluded(db)
    Clock.advance(90)
    storage.reconcile_audio_purges()
    replay = db.gcs.bucket.return_value.blob.return_value
    replay.delete.assert_called_once()
    replay.reload.assert_not_called()
    assert [record.message for record in caplog.records if record.name == audio_purge.__name__] == [
        'event=audio_purge_gcs_delete reason=conversation_purge outcome=unknown objects=1 bytes=unknown',
        'event=audio_purge_gcs_delete reason=recovery outcome=deleted objects=1 bytes=unknown',
    ]
    assert write(db) == 'admitted'


def test_generic_outer_gate_cannot_be_shortened_by_nested_prefixes(db):
    with holds.destructive_operation_gate(UID, kind=KIND) as token:
        with storage.audio_purge_gate(UID) as inner:
            assert token == inner and holds.audio_purge_authority() is None
        Clock.advance(120)
        storage.reconcile_audio_purges()
        excluded(db)
    assert db.rows[GATE]['state'] == 'completed'


def test_reclaimed_gate_cannot_erase_routes_after_listing(db, monkeypatch):
    route = db.document('users/owner/raw_live_routes/key')
    route.create({'conversation_id': 'c'})
    collection = Mock()

    def stale_page(**kwargs):
        Clock.advance(90)
        storage.reconcile_audio_purges()
        holds.place_legal_hold(UID, issuer='admin')
        return [Mock(reference=route)]

    collection.where.return_value.limit.return_value.stream.side_effect = stale_page
    monkeypatch.setattr(routes, 'route_collection', lambda *args: collection)
    with pytest.raises(holds.LegalHoldActive):
        with storage.audio_purge_gate(UID):
            routes.delete_conversation_routes(UID, 'c')
    assert route.get().exists


def test_worker_loss_with_outstanding_delete_needs_no_original_process(db):
    holds.acquire_destructive_operation(UID, kind=KIND, token='lost', recoverable_audio=True)
    holds.mark_remote_erasure(
        UID,
        kind=KIND,
        token='lost',
        inflight=True,
        firestore_client=db,
        target='["private", "record-wal/owner/c/wal", 17, 3]',
    )
    client = Mock()
    start = Clock.now()
    Clock.advance(89)
    audio_purge.reconcile(lambda: client, {'private'}, firestore_client=db)
    client.bucket.assert_not_called()
    excluded(db)
    Clock.advance(60)
    audio_purge.reconcile(lambda: client, {'private'}, firestore_client=db)
    client.bucket.return_value.blob.assert_called_once_with('record-wal/owner/c/wal', generation=17)
    assert db.rows[GATE]['finished_at'] - start == timedelta(seconds=149)
    assert write(db) == 'admitted'


def test_definitive_rejection_releases_failed_gate(db, caplog):
    caplog.set_level('INFO', logger=audio_purge.__name__)
    item = blob()
    item.delete.side_effect = Forbidden('protected', response=Mock())
    with pytest.raises(Forbidden):
        with storage.audio_purge_gate(UID):
            audio_purge.delete_generation(item)
    assert 'outcome=rejected objects=1 bytes=unknown' in caplog.text
    assert db.rows[GATE]['state'] == 'failed'
    assert not db.rows[GATE]['remote_inflight']
    assert write(db) == 'admitted'


def busy():
    return ServiceUnavailable('busy', response=Mock())


def test_one_storage_503_does_not_lock_the_account(db):
    item = blob()

    def delete(**kwargs):
        if item.delete.call_count == 1:
            raise busy()
        # The longest retry still ends before recovery may claim this delete.
        Clock.advance(60)
        storage.reconcile_audio_purges()
        excluded(db)

    item.delete.side_effect = delete
    with storage.audio_purge_gate(UID):
        audio_purge.delete_generation(item)
    first, second = item.delete.call_args_list
    assert first == second
    assert first.kwargs['if_generation_match'] == 17 and first.kwargs['if_metageneration_match'] == 3
    assert db.rows[GATE]['state'] == 'completed'
    assert write(db) == 'admitted'


def test_missing_version_after_unanswered_delete_counts_as_deleted(db):
    item, following = blob(), blob('raw-live/owner/c/next')
    item.delete.side_effect = [busy(), NotFound('gone', response=Mock())]
    with storage.audio_purge_gate(UID):
        audio_purge.delete_generation(item)
        audio_purge.delete_generation(following)
    following.delete.assert_called_once()
    assert db.rows[GATE]['state'] == 'completed'
    assert write(db) == 'admitted'


def test_changed_version_after_unanswered_delete_is_never_deleted(db, caplog):
    caplog.set_level('INFO', logger=audio_purge.__name__)
    item = blob()
    item.delete.side_effect = [busy(), PreconditionFailed('newer version', response=Mock())]
    with pytest.raises(PreconditionFailed):
        with storage.audio_purge_gate(UID):
            audio_purge.delete_generation(item)
    assert 'outcome=precondition_failed objects=1 bytes=unknown' in caplog.text
    assert item.delete.call_count == 2
    assert all(call.kwargs['if_generation_match'] == 17 for call in item.delete.call_args_list)
    assert write(db) == 'admitted'


def test_other_rejection_cannot_settle_an_unanswered_delete(db):
    item = blob()
    item.delete.side_effect = [busy(), Forbidden('protected', response=Mock())]
    with pytest.raises(Forbidden):
        with storage.audio_purge_gate(UID):
            audio_purge.delete_generation(item)
    excluded(db)


def test_retry_time_is_shared_by_the_whole_sweep(db, monkeypatch):
    elapsed = [0.0]
    monkeypatch.setattr('time.monotonic', lambda: elapsed[0])
    items = [blob(f'raw-live/owner/c/{n}') for n in range(5)]

    def slow(outcomes):
        def delete(**kwargs):
            elapsed[0] += 10
            if outcome := outcomes.pop(0):
                raise outcome

        return delete

    for item in items:
        item.delete.side_effect = slow([busy(), None])
    with pytest.raises(ServiceUnavailable):
        with storage.audio_purge_gate(UID):
            for item in items:
                audio_purge.delete_generation(item)
    # The first delete spends 20 seconds, the second reaches 30 and may not retry.
    assert [item.delete.call_count for item in items] == [2, 1, 0, 0, 0]
    assert elapsed[0] == 30
    excluded(db)


def test_due_scan_from_prior_owner_cannot_retire_replacement(db, monkeypatch):
    with storage.audio_purge_gate(UID):
        Clock.advance(90)
        old_scan = audio_purge.due(Clock.now())
    with storage.audio_purge_gate(UID) as token:
        Clock.advance(90)
        monkeypatch.setattr(audio_purge, 'due', lambda *a, **kw: old_scan)
        storage.reconcile_audio_purges()
        excluded(db)
        assert db.rows[GATE]['token'] == token


def test_recovery_rejects_cross_owner_target(db):
    holds.acquire_destructive_operation(UID, kind=KIND, token='lost', recoverable_audio=True)
    holds.mark_remote_erasure(
        UID,
        kind=KIND,
        token='lost',
        inflight=True,
        firestore_client=db,
        target='["private", "raw-live/other/c/pack", 17, 3]',
    )
    client = Mock()
    Clock.advance(90)
    audio_purge.reconcile(client, {'private'}, firestore_client=db)
    client.assert_not_called()
    excluded(db)


@pytest.mark.parametrize('inflight', [True, False])
def test_delegated_cancellation_preserves_only_unresolved_work(db, inflight):
    item = blob()
    item.delete.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        with holds.destructive_operation_gate(UID, kind=KIND, delegate_audio_prefixes=True):
            with holds.delegated_audio_prefixes(UID):
                if inflight:
                    audio_purge.delete_generation(item)
                raise asyncio.CancelledError
    if inflight:
        excluded(db)
        Clock.advance(90)
        storage.reconcile_audio_purges()
        db.gcs.bucket.return_value.blob.assert_called_once_with(item.name, generation=17)
    assert db.rows[GATE]['state'] == 'failed' and write(db) == 'admitted'


def test_observe_each_attempt_without_attributing_a_lost_response(db, caplog):
    caplog.set_level('INFO', logger=audio_purge.__name__)
    item = blob()
    item.size = 1234
    item.delete.side_effect = [busy(), NotFound('private path', response=Mock())]
    following = blob('raw-live/owner/c/next')
    following.size = 0

    def counts():
        return [
            REGISTRY.get_sample_value(
                'omi_audio_purge_gcs_delete_attempts_total', {'reason': 'conversation_purge', 'outcome': outcome}
            )
            or 0
            for outcome in ('unknown', 'not_found', 'deleted')
        ]

    before = counts()
    with storage.audio_purge_gate(UID):
        audio_purge.delete_generation(item)
        audio_purge.delete_generation(following)
    assert counts() == [value + 1 for value in before]
    assert [record.message for record in caplog.records if record.name == audio_purge.__name__] == [
        'event=audio_purge_gcs_delete reason=conversation_purge outcome=unknown objects=1 bytes=1234',
        'event=audio_purge_gcs_delete reason=conversation_purge outcome=not_found objects=1 bytes=1234',
        'event=audio_purge_gcs_delete reason=conversation_purge outcome=deleted objects=1 bytes=0',
    ]


def test_telemetry_failure_neither_retries_nor_masks_delete(db, monkeypatch):
    monkeypatch.setattr(audio_purge.GCS_DELETES, 'labels', Mock(side_effect=RuntimeError))
    monkeypatch.setattr(audio_purge.logger, 'info', Mock(side_effect=RuntimeError))
    first, second = blob(), blob()
    refused = Forbidden('protected', response=Mock())
    second.delete.side_effect = refused
    with pytest.raises(Forbidden) as failure:
        with storage.audio_purge_gate(UID):
            audio_purge.delete_generation(first)
            audio_purge.delete_generation(second)
    assert failure.value is refused
    first.delete.assert_called_once()
    second.delete.assert_called_once()

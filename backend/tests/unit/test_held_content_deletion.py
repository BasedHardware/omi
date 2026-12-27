"""Hermetic held-custody deletion: real cleanup code, injected storage/DB boundaries."""

from collections import deque
from contextvars import Context
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from google.api_core.exceptions import Cancelled, Forbidden, NotFound, PreconditionFailed, ServiceUnavailable
from google.cloud.firestore_v1 import transactional

from database import batch_pipeline_purge, legal_holds, user_data_deletion
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.observability import held_content
from utils.other import storage
from utils.sync import cap_hold_recovery as recovery, cap_hold_redrive as redrive
from utils.sync.cap_hold_erasure import terminal_receipts
from database import owner_data_registry


@pytest.fixture(autouse=True)
def _no_declared_root_stores(monkeypatch):
    # The fakes here model users/{uid} only; test_owner_data_registry_emulator covers the declared stores.
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: ())


@pytest.fixture
def authority(monkeypatch):
    client = StrictFirestore(require_begun=True)
    monkeypatch.setattr(legal_holds, 'account_deletion_firestore_client', lambda **kwargs: client)
    return client


ERASE_GATE = ('go_session_erase_gates', 'synthetic')
ACCOUNT_GATE = ('legal_hold_deletion_gates', 'synthetic')
ACTIVE_HOLD = {'schema_version': 'legal_hold.v1', 'active': True, 'issuer': 'admin'}
ERASE_LIMITS = {'timeout': legal_holds.ERASE_RPC_SECONDS, 'retry': None}


def _expire(authority):
    authority.rows[ERASE_GATE]['expires_at'] -= timedelta(seconds=60)


def _live_write(authority):
    """The owner's own audio, stored by a different worker."""
    with legal_holds.external_write_fence('synthetic', firestore_client=authority):
        pass

    @transactional
    def publish(tx):
        with legal_holds.external_write_fence('synthetic', firestore_client=authority, transaction=tx):
            pass

    publish(authority.transaction())


@pytest.fixture
def artifacts(monkeypatch, authority):
    prefix = 'chunks/synthetic/cap-held/'
    row = {
        'audio_path': prefix + 'source.enc',
        'metadata_path': prefix + 'metadata.enc',
        'audio_parts': [prefix + 'legacy-part.enc'],
        'stage_parts': [{'id': 'fragment', 'audio_path': prefix + 'fragment.enc'}],
        'piece_plan': {'piece': {'audio_path': prefix + 'frozen.enc', 'metadata_path': prefix + 'context.enc'}},
    }
    paths = {prefix + name + '.enc' for name in ('source', 'metadata', 'legacy-part', 'fragment', 'frozen', 'context')}
    objects = set(paths)
    fault = SimpleNamespace(path=None)

    def blob(path):
        def delete():
            if path == fault.path:
                raise RuntimeError('synthetic storage unavailable')
            if path not in objects:
                raise NotFound('synthetic missing object')
            objects.remove(path)

        return SimpleNamespace(delete=delete)

    monkeypatch.setattr(recovery.cap_hold, 'get_private_cloud_sync_bucket', lambda: SimpleNamespace(blob=blob))
    reference = Mock()
    reference.get.return_value.to_dict.side_effect = lambda: dict(row)
    snapshot = SimpleNamespace(reference=reference)
    return row, paths, objects, fault, snapshot


@pytest.mark.parametrize('version', [3, 4])
def test_erasure_removes_source_fragments_frozen_pieces_and_sidecars_before_manifest(artifacts, version):
    row, paths, objects, fault, snapshot = artifacts
    row['live_custody_version'] = version
    recovery._erase('synthetic', snapshot, row)
    assert not objects
    if version == 4:
        snapshot.reference.delete.assert_not_called()
        snapshot.reference.set.assert_called_once_with(
            {
                'state': 'purged',
                'live_custody_version': 4,
                'terminal_receipts': terminal_receipts(row),
                'stage_fragment_ids': ['fragment'],
                'next_attempt_at': recovery.cap_hold.RETAINED_NEXT_ATTEMPT_AT,
            },
            **ERASE_LIMITS,
        )
    else:
        snapshot.reference.delete.assert_called_once_with(**ERASE_LIMITS)
        snapshot.reference.set.assert_not_called()
    # Repeating after a lost cleanup reply tolerates already removed objects.
    recovery._erase('synthetic', snapshot, row)
    assert not objects


def test_erasure_failure_retains_manifest_and_retry_removes_remaining_objects(artifacts, authority):
    row, paths, objects, fault, snapshot = artifacts
    fault.path = row['metadata_path']
    with pytest.raises(RuntimeError, match='storage unavailable'):
        recovery._erase('synthetic', snapshot, row)
    snapshot.reference.delete.assert_not_called()
    snapshot.reference.set.assert_not_called()
    assert fault.path in objects
    fault.path = None
    # The failed delete may still land, so the gate keeps a hold and a retry out until it expires.
    for blocked in (
        lambda: legal_holds.place_legal_hold('synthetic', issuer='admin'),
        lambda: recovery._erase('synthetic', snapshot, row),
    ):
        with pytest.raises(legal_holds.DestructiveOperationInProgress):
            blocked()
    _expire(authority)
    recovery._erase('synthetic', snapshot, row)
    assert not objects
    snapshot.reference.delete.assert_called_once_with(**ERASE_LIMITS)


def test_erasure_never_deletes_another_owners_object(artifacts):
    row, paths, objects, fault, snapshot = artifacts
    row['piece_plan']['foreign'] = {'audio_path': 'chunks/other/cap-held/foreign.enc'}
    objects.add('chunks/other/cap-held/foreign.enc')
    with pytest.raises(ValueError, match='owner mismatch'):
        recovery._erase('synthetic', snapshot, row)
    assert 'chunks/other/cap-held/foreign.enc' in objects
    snapshot.reference.delete.assert_not_called()
    snapshot.reference.set.assert_not_called()


class _VersionedBucket:
    """GCS with object versioning: a delete without a generation only makes the live copy noncurrent."""

    def __init__(self, generations):
        self.live = {(name, generation): live for name, generation, live in generations}
        self.deletes = []
        self.vanish_on_list = None

    def blob(self, name):
        return SimpleNamespace(name=name, delete=lambda **kwargs: self._delete(name, None, **kwargs))

    def list_blobs(self, *, prefix, versions=False):
        listed = [
            SimpleNamespace(
                name=name,
                generation=generation,
                metageneration=1,
                temporary_hold=False,
                bucket=SimpleNamespace(name='private'),
                delete=lambda name=name, generation=generation, **kwargs: self._delete(name, generation, **kwargs),
            )
            for (name, generation), live in sorted(self.live.items())
            if name.startswith(prefix) and (versions or live)
        ]
        # Another eraser removes this generation between our listing and delete.
        if self.vanish_on_list is not None and prefix == self.vanish_on_list[0]:
            self.live.pop(self.vanish_on_list, None)
        return listed

    def _delete(self, name, generation, if_generation_match=None, if_metageneration_match=None, **kwargs):
        assert if_metageneration_match == 1
        self.deletes.append((name, generation, if_generation_match))
        if generation is None:
            current = [key for key, live in self.live.items() if key[0] == name and live]
            if not current:
                raise NotFound('synthetic missing object')
            self.live[current[0]] = False
            return
        if (name, generation) not in self.live:
            raise NotFound('synthetic missing generation', response=Mock())
        if if_generation_match is not None and if_generation_match != generation:
            raise PreconditionFailed('synthetic generation mismatch')
        del self.live[(name, generation)]


@pytest.mark.parametrize('version', [3, 4])
def test_erasure_deletes_every_stored_generation_not_only_the_live_copy(monkeypatch, version, authority):
    prefix = 'chunks/synthetic/cap-held/'
    row = {
        'live_custody_version': version,
        'audio_path': prefix + 'source.enc',
        'metadata_path': prefix + 'metadata.enc',
        'piece_plan': {'piece': {'audio_path': prefix + 'frozen.enc'}},
    }
    sibling = prefix + 'source.enc.retry'
    bucket = _VersionedBucket(
        [
            (prefix + 'source.enc', 1, False),
            (prefix + 'source.enc', 2, True),
            (prefix + 'metadata.enc', 3, True),
            # Already hidden by an earlier plain delete; only versioned listing finds it.
            (prefix + 'frozen.enc', 4, False),
            (sibling, 5, False),
            (sibling, 6, True),
        ]
    )
    bucket.vanish_on_list = (prefix + 'metadata.enc', 3)
    monkeypatch.setattr(recovery.cap_hold, 'get_private_cloud_sync_bucket', lambda: bucket)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _bucket: True)
    reference = Mock()
    reference.get.return_value.to_dict.side_effect = lambda: dict(row)

    recovery._erase('synthetic', SimpleNamespace(reference=reference), row)

    assert set(bucket.live) == {(sibling, 5), (sibling, 6)}
    assert (row['metadata_path'], 3, 3) in bucket.deletes
    assert all(generation is not None and match == generation for _, generation, match in bucket.deletes)
    assert not any(name == sibling for name, _, _ in bucket.deletes)


def test_account_storage_purge_covers_held_orphans_and_preserves_neighbour(monkeypatch):
    # Exercise cloud-prefix selection with an injected bucket, never a cloud client.
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.delenv('PROVIDER_MODE', raising=False)
    for name in ('BUCKET_CANONICAL_AUDIO', 'BUCKET_AUDIO_DERIVED'):
        monkeypatch.delenv(name, raising=False)
    for name in ('speech_profiles_bucket', 'syncing_local_bucket', 'chat_files_bucket'):
        monkeypatch.setattr(storage, name, None)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'synthetic-private')
    objects = {
        'chunks/synthetic/cap-held/source.enc',
        'chunks/synthetic/cap-held/orphan-fragment.enc',
        'chunks/synthetic/cap-held/frozen-piece.enc',
        'chunks/synthetic-other/cap-held/keep.enc',
    }

    def listing(*, prefix, **kwargs):
        return [
            SimpleNamespace(name=path, delete=lambda path=path: objects.remove(path))
            for path in sorted(objects)
            if path.startswith(prefix)
        ]

    bucket = SimpleNamespace(list_blobs=listing)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    assert storage.delete_all_user_storage_objects('synthetic', before_page=lambda: None) == 3
    assert objects == {'chunks/synthetic-other/cap-held/keep.enc'}
    assert storage.delete_all_user_storage_objects('synthetic', before_page=lambda: None) == 0


@pytest.mark.parametrize('root_exists', [False, True])
def test_account_wipe_enumerates_custody_and_choice_subcollections_even_without_root(monkeypatch, root_exists):
    # This mock checks subcollection enumeration and the legacy root delete.
    # The real SDK root-delete transaction is covered by the writer emulator.
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false')
    names = ['stt_cap_holds', 'stt_cap_hold_summary', 'processing_backlog', 'budget_choice']
    subcollections = [SimpleNamespace(id=name) for name in names]
    user = Mock()
    user.get.return_value.exists = root_exists
    user.collections.return_value = subcollections
    user.collection.return_value.list_documents.side_effect = lambda: iter(())
    client = Mock()
    client.collection.return_value.document.return_value = user
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda uid: None)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: MagicMock())
    monkeypatch.setattr(user_data_deletion, 'read_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset())
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    monkeypatch.setattr(user_data_deletion, '_creator_owned_apps', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, '_creator_drafts', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'reviewed_app_ids_by_uid', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda _key: None)
    recursive = Mock()
    retirements = []
    monkeypatch.setattr(
        user_data_deletion,
        'purge_finalization_jobs',
        lambda uid, client: retirements.append((uid, client)),
    )
    assert user_data_deletion.purge_user_subtree('synthetic', client, recursive)['status'] == 'ok'
    assert retirements == [('synthetic', client)]
    assert [call.args[0].id for call in recursive.call_args_list] == names
    assert all(call.kwargs == {'client': client} for call in recursive.call_args_list)
    assert user.delete.call_count == int(root_exists)


def test_v4_purge_reads_new_ingest_proofs_and_repeated_tombstone_keeps_barrier(artifacts):
    row, _, objects, _, snapshot = artifacts
    row.update(live_custody_version=4, seconds=0.01, piece_plan={})
    current = {
        **row,
        'piece_ingests': {
            'piece': {
                'state': 'transcribed',
                'has_content': True,
                'conversation_id': 'destination',
                'seconds': 0.01,
                'attempt': 1,
                'provider': 'modulate',
            }
        },
    }
    snapshot.reference.get.return_value.to_dict.side_effect = lambda: dict(current)
    recovery._erase('synthetic', snapshot, row)
    tombstone = snapshot.reference.set.call_args.args[0]
    assert tombstone['terminal_receipts']['conversation_ids'] == ['destination']
    assert tombstone['terminal_receipts']['pieces'][0]['outcome'] == 'transcribed'
    assert tombstone['stage_fragment_ids'] == ['fragment']
    assert not any(
        key in tombstone for key in ('audio_path', 'metadata_path', 'metadata', 'piece_ingests', 'piece_plan')
    )
    current.clear()
    current.update(tombstone)
    recovery._erase('synthetic', snapshot, tombstone)
    assert snapshot.reference.set.call_args.args[0] == tombstone


@pytest.mark.parametrize(
    'condition',
    ['active', 'unavailable', 'busy', 'account_gate', 'late', 'late_error', 'temporary', 'expired', 'taken', 'slow'],
)
def test_recovery_keeps_source_and_manifest_when_deletion_is_blocked(artifacts, authority, monkeypatch, condition):
    row, _, _, _, snapshot = artifacts
    path = row['audio_path']
    monkeypatch.setattr(recovery, '_storage_disabled', lambda _: True)
    row = {'state': 'completed', 'audio_path': path, 'settled': True}
    bucket = _VersionedBucket([(path, 1, True)])
    listing = bucket.list_blobs

    def list_versions(**kwargs):
        versions = listing(**kwargs)
        if condition == 'late':
            # Simulate a hold becoming visible after admission but before the generation is deleted.
            authority.rows[('legal_holds', 'synthetic')] = dict(ACTIVE_HOLD)
        if condition == 'late_error':
            monkeypatch.setattr(
                legal_holds,
                '_background_erase_transaction',
                Mock(side_effect=NotFound('authority missing', response=Mock())),
            )
        if condition == 'expired':
            _expire(authority)
        if condition == 'taken':
            authority.rows[ERASE_GATE]['token'] = 'go'
        if condition == 'slow':
            clock = Mock(monotonic=Mock(side_effect=[0, 11]))
            monkeypatch.setattr(legal_holds, 'time', clock)
        if condition == 'temporary':
            versions[0].temporary_hold = True
        return versions

    monkeypatch.setattr(bucket, 'list_blobs', list_versions)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
    monkeypatch.setattr(recovery.cap_hold, 'get_private_cloud_sync_bucket', lambda: bucket)
    if condition == 'active':
        legal_holds.place_legal_hold('synthetic', issuer='admin')
    if condition == 'unavailable':
        monkeypatch.setattr(authority, 'transaction', Mock(side_effect=RuntimeError('unavailable')))
    if condition == 'busy':
        legal_holds._hold_background_erase_gate('synthetic', 'go', authority, renew=False)
    if condition == 'account_gate':
        legal_holds.acquire_destructive_operation('synthetic', kind='account_deletion', token='wipe')
    recovery._settle_and_erase('synthetic', snapshot, row)
    assert not bucket.deletes
    assert (path, 1) in bucket.live
    snapshot.reference.delete.assert_not_called()
    snapshot.reference.set.assert_not_called()
    snapshot.reference.update.assert_not_called()


def test_background_cleanup_refuses_a_new_hold_but_not_the_owners_live_audio(artifacts, authority, monkeypatch):
    row, _, _, _, snapshot = artifacts
    path = row['audio_path']
    bucket = _VersionedBucket([(path, 1, False), (path, 2, True)])
    original, expiries = bucket._delete, []

    def delete(name, generation, **kwargs):
        Context().run(_live_write, authority)
        with pytest.raises(legal_holds.DestructiveOperationInProgress):
            legal_holds.place_legal_hold('synthetic', issuer='admin')
        assert kwargs['timeout'] == legal_holds.ERASE_RPC_SECONDS and kwargs['retry'] is None
        expiries.append(authority.rows[ERASE_GATE]['expires_at'])
        original(name, generation, **kwargs)

    monkeypatch.setattr(bucket, '_delete', delete)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
    monkeypatch.setattr(recovery.cap_hold, 'get_private_cloud_sync_bucket', lambda: bucket)
    recovery._erase('synthetic', snapshot, {'audio_path': path})
    assert not bucket.live and expiries[1] > expiries[0]  # Every delete renews the gate.
    snapshot.reference.delete.assert_called_once_with(**ERASE_LIMITS)
    assert ACCOUNT_GATE not in authority.rows and ERASE_GATE not in authority.rows
    legal_holds.place_legal_hold('synthetic', issuer='admin')


@pytest.mark.parametrize(
    'error, answered',
    [
        (None, True),
        (Forbidden('retained'), True),
        (Cancelled('lost'), False),
        (ServiceUnavailable('lost'), False),
        (TimeoutError('lost'), False),
    ],
)
def test_refused_object_does_not_block_the_owners_next_cleanup(authority, monkeypatch, error, answered):
    # These two cleanups are authorized. Exercise the storage gate after that decision.
    monkeypatch.setattr(recovery, '_storage_disabled', lambda _: True)
    first, second = ('chunks/synthetic/cap-held/' + name for name in ('a.enc', 'b.enc'))
    bucket = _VersionedBucket([(first, 1, True), (second, 2, True)])
    listing, original = bucket.list_blobs, bucket._delete

    def list_blobs(**kwargs):
        versions = listing(**kwargs)
        for blob in versions:
            blob.temporary_hold = error is None and blob.name == first
        return versions

    def delete(name, generation, **kwargs):
        if name == first:
            raise error
        original(name, generation, **kwargs)

    monkeypatch.setattr(bucket, 'list_blobs', list_blobs)
    monkeypatch.setattr(bucket, '_delete', delete)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
    monkeypatch.setattr(recovery.cap_hold, 'get_private_cloud_sync_bucket', lambda: bucket)
    assert not recovery._erase_after_processing('synthetic', SimpleNamespace(reference=Mock()), {'audio_path': first})
    # A request that got no answer may still land, so only that one keeps the gate until it expires.
    assert (ERASE_GATE not in authority.rows) is answered
    cleaned = recovery._erase_after_processing('synthetic', SimpleNamespace(reference=Mock()), {'audio_path': second})
    assert bool(cleaned) is answered and (first, 1) in bucket.live


def test_retry_over_many_erased_paths_keeps_its_gate(authority, monkeypatch):
    def list_blobs(**kwargs):
        # Each listing takes 15 of the gate's 20 seconds.
        authority.rows[ERASE_GATE]['expires_at'] -= timedelta(seconds=15)
        return []

    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
    monkeypatch.setattr(
        recovery.cap_hold, 'get_private_cloud_sync_bucket', lambda: SimpleNamespace(list_blobs=list_blobs)
    )
    snapshot = SimpleNamespace(reference=Mock())
    row = {'piece_plan': {str(n): {'audio_path': f'chunks/synthetic/cap-held/{n}.enc'} for n in range(4)}}
    recovery._erase('synthetic', snapshot, row)
    snapshot.reference.delete.assert_called_once_with(**ERASE_LIMITS)


def test_hold_after_the_last_object_keeps_the_manifest(artifacts, authority, monkeypatch):
    row, _, _, _, snapshot = artifacts

    def list_blobs(**kwargs):
        authority.rows[('legal_holds', 'synthetic')] = dict(ACTIVE_HOLD)
        return []

    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
    monkeypatch.setattr(
        recovery.cap_hold, 'get_private_cloud_sync_bucket', lambda: SimpleNamespace(list_blobs=list_blobs)
    )
    with pytest.raises(legal_holds.LegalHoldActive):
        recovery._erase('synthetic', snapshot, {'audio_path': row['audio_path']})
    snapshot.reference.delete.assert_not_called()


def test_owner_cancellation_still_erases_under_the_account_gate(artifacts, authority, monkeypatch):
    row, _, objects, _, snapshot = artifacts
    with legal_holds.destructive_operation_gate('synthetic', kind=legal_holds.AUDIO_GATE_KIND):
        with pytest.raises(legal_holds.DestructiveOperationInProgress):
            Context().run(_live_write, authority)
        recovery._erase('synthetic', snapshot, row)
        assert ERASE_GATE not in authority.rows
    assert not objects
    snapshot.reference.delete.assert_called_once_with()
    assert authority.rows[ACCOUNT_GATE]['state'] == 'completed'


async def test_hold_after_batch_projection_does_not_report_erasure_or_repeat_recognition(
    artifacts, authority, monkeypatch
):
    row, paths, objects, _, snapshot = artifacts
    monkeypatch.setattr(recovery, '_storage_disabled', lambda _: True)
    row.update(state='batch_admitted', batch_job_id='bp_done')
    snapshot.id = 'synthetic'
    monkeypatch.setattr(recovery.cap_hold_admission, 'projected_result', lambda *_: {'new_memories': ['conversation']})
    release = Mock()
    monkeypatch.setattr(recovery.cap_hold_reservations, 'release_projected', release)
    monkeypatch.setattr(recovery, '_recover_row', Mock(side_effect=AssertionError('STT repeated')))
    legal_holds.place_legal_hold('synthetic', issuer='admin')
    assert not await recovery.finish_handoff('synthetic', snapshot, row)
    release.assert_called_once()
    assert objects == paths
    snapshot.reference.delete.assert_not_called()
    legal_holds.place_legal_hold('synthetic', issuer='admin', active=False)
    assert await recovery.finish_handoff('synthetic', snapshot, row)
    assert not objects


def test_deferred_cleanup_counter_and_rolling_threshold(artifacts, authority, monkeypatch, caplog):
    row, _, _, _, snapshot = artifacts
    legal_holds.place_legal_hold('synthetic', issuer='admin')
    monkeypatch.setattr(recovery, '_storage_disabled', lambda _: True)
    monkeypatch.setattr(held_content, '_deferred_times', deque(maxlen=10))
    monkeypatch.setattr(held_content, 'time', SimpleNamespace(monotonic=Mock(side_effect=[0] + [901] * 10)))
    count = held_content.ERASURE.labels(outcome='deferred')
    before = count._value.get()
    for _ in range(10):
        assert not recovery._erase_after_processing('synthetic', snapshot, row)
    assert 'deferred_threshold' not in caplog.text
    assert not recovery._erase_after_processing('synthetic', snapshot, row)
    assert caplog.text.count('deferred_threshold') == 1
    assert count._value.get() == before + 11


async def test_settled_cleanup_resumes_through_sweep_after_release(artifacts, authority, monkeypatch):
    row, paths, objects, _, snapshot = artifacts
    monkeypatch.setattr(recovery, '_storage_disabled', lambda _: True)
    row.update(state='completed', finalized=True)
    snapshot.reference.path = 'users/synthetic/stt_cap_holds/hold'
    snapshot.reference.update.side_effect = lambda fields, **kwargs: row.update(fields)
    snapshot.to_dict = lambda: dict(row)
    monkeypatch.setattr(recovery.cap_hold, 'metadata', lambda *_: {})
    monkeypatch.setattr(redrive, 'enabled', lambda: True)
    monkeypatch.setattr(redrive, 'execution_admission_configured', lambda: False)
    monkeypatch.setattr(redrive, '_schedule_fleet_snapshot', lambda: None)
    monkeypatch.setattr(redrive, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(
        redrive.store,
        'discover',
        lambda kind, **kw: [snapshot] if kind == 'handoff' and row['state'] in redrive.store.KINDS[kind][1] else [],
    )
    monkeypatch.setattr(recovery, '_recover_row', Mock(side_effect=AssertionError('STT repeated')))
    legal_holds.place_legal_hold('synthetic', issuer='admin')
    recovery._settle_and_erase('synthetic', snapshot, row)
    assert row.get('cleanup_pending') and row.get('settled')
    assert not (await redrive.sweep()).get('handoffs_erased')
    assert objects == paths
    legal_holds.place_legal_hold('synthetic', issuer='admin', active=False)
    assert (await redrive.sweep())['handoffs_erased'] == 1
    assert not objects
    snapshot.reference.delete.assert_called_once()


@pytest.mark.parametrize(
    'change',
    [
        {'retain_audio': True},
        {'settled': False},
        {'cleanup_pending': False},
        {'state': 'purged'},
        {'failed_reconciliation': True},
    ],
)
async def test_stale_cleanup_discovery_cannot_erase_retained_audio(artifacts, change, monkeypatch):
    monkeypatch.setattr(recovery, '_storage_disabled', lambda _: True)
    row, paths, objects, _, snapshot = artifacts
    row.update(state='completed', settled=True, cleanup_pending=True)
    stale = dict(row)
    row.update(change)
    assert not await recovery.finish_handoff('synthetic', snapshot, stale)
    assert objects == paths
    snapshot.reference.delete.assert_not_called()


@pytest.fixture
def settled_source(artifacts, monkeypatch):
    monkeypatch.setenv('CAP_HOLD_SOURCE_RETENTION_ENABLED', 'true')
    row, _, _, _, snapshot = artifacts
    snapshot.id = 'hold'
    snapshot.to_dict = lambda: dict(row)
    snapshot.reference.update.side_effect = lambda fields, **kwargs: row.update(fields)
    owner = Mock()
    owner.get.return_value.to_dict.return_value = {'private_cloud_sync_enabled': True}
    client = Mock()
    client.collection.return_value.document.return_value = owner
    monkeypatch.setattr(recovery.cap_hold, 'get_firestore_client', lambda: client)
    return owner


@pytest.mark.parametrize(
    'outcomes,saved,whole,expected',
    [
        (['silence', 'silence'], False, True, 'retained_no_copy'),
        (['saved', 'silence'], False, True, 'retained_no_copy'),
        (['saved', 'silence'], True, True, 'retained_unknown'),
        (['saved'], True, False, 'retained_unknown'),  # only a gap was submitted
        (['saved'], 'true', True, 'retained_unknown'),
        ([], None, False, 'retained_unknown'),  # earlier worker
        (['saved', 'saved'], True, True, 'erased'),
    ],
)
async def test_projected_audio_requires_complete_copy(
    artifacts, settled_source, monkeypatch, outcomes, saved, whole, expected
):
    row, paths, objects, _, snapshot = artifacts
    parts = {f'{i:064x}': value for i, value in enumerate(outcomes)}
    job = recovery.go_session.upload_handle(sorted(parts) or ['0' * 64])
    row.update(state='batch_admitted', batch_job_id=job)
    if whole:
        row['whole_audio_job'] = job
        row['whole_audio_segments'] = len(parts)
    receipt = dict(job_id=job, projected=True, cancelled=False, purged_count=0, seconds=5 if 'saved' in outcomes else 0)
    if saved is not None:
        receipt.update(segments=len(parts), audio_parts=parts, remaining_audio_saved=saved)
    monkeypatch.setattr(recovery.go_backfill, 'terminal_hold', lambda *_: receipt)
    status = {
        'status': 'completed',
        'total_segments': len(parts),
        'result': {'updated_memories': ['conversation'], 'total_segments': len(parts)},
    }
    status['job_id'] = job
    monkeypatch.setattr(recovery.go_session, '_call', lambda *a, **kw: status if 'saved' in outcomes else None)
    debit = Mock(return_value=True)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'settle_go', debit)
    count = recovery.SOURCE_CLEANUP.labels(expected)
    before = count._value.get()
    assert await recovery.finish_handoff('synthetic', snapshot) is (expected == 'erased')
    assert count._value.get() == before + 1
    if expected == 'erased':
        assert not objects
    else:
        assert row['state'] == 'retained' and row['retention_reason'] == expected
        if 'saved' in outcomes:
            assert row['retained_conversation_ids'] == ['conversation']
        else:
            assert 'retained_conversation_ids' not in row
        assert not row['cleanup_pending'] and row['next_attempt_at'] == recovery.cap_hold.RETAINED_NEXT_ATTEMPT_AT
        assert objects == paths
        assert not await recovery.finish_handoff('synthetic', snapshot)
        assert await recovery.recover_selected('synthetic', snapshot)
        with legal_holds.destructive_operation_gate('synthetic', kind=legal_holds.AUDIO_GATE_KIND):
            recovery._erase('synthetic', snapshot, row)
        assert not objects
    debit.assert_called_once()


@pytest.mark.parametrize('setting', [False, True, None, 0, 'false', 'error'])
@pytest.mark.parametrize('covered', [True, False])
async def test_covered_and_previous_cleanup_require_copy_or_explicit_opt_out(
    artifacts, settled_source, monkeypatch, setting, covered
):
    row, paths, objects, _, snapshot = artifacts
    if setting == 'error':
        settled_source.get.side_effect = RuntimeError('offline')
    else:
        settled_source.get.return_value.to_dict.return_value = {'private_cloud_sync_enabled': setting}
    row.update(state='completed', finalized=True)
    if covered:
        row['text_coverage'] = True
        monkeypatch.setattr(recovery.cap_hold, 'metadata', lambda *_: {})
        recovery._settle_and_erase('synthetic', snapshot, dict(row))
    else:
        row.update(settled=True, cleanup_pending=True)
        await recovery.finish_handoff('synthetic', snapshot)
    assert row['settled']
    if setting is False:
        assert not objects
    else:
        assert row['state'] == 'retained' and objects == paths
        assert not row['cleanup_pending'] and row['retain_audio']


async def test_projected_python_source_survives_and_concurrent_purge_wins(artifacts, settled_source, monkeypatch):
    row, paths, objects, _, snapshot = artifacts
    row.update(state='batch_admitted', batch_job_id='bp_python', metadata='encrypted', started_at=123)
    monkeypatch.setattr(recovery.cap_hold_admission, 'projected_result', lambda *_: {'new_memories': ['conversation']})
    release = Mock()
    monkeypatch.setattr(recovery.cap_hold_reservations, 'release_projected', release)
    stale = dict(row)
    assert not await recovery.finish_handoff('synthetic', snapshot)
    release.assert_called_once()
    assert row['state'] == 'retained' and objects == paths
    assert row['retained_conversation_ids'] == ['conversation']
    assert row['metadata'] == 'encrypted' and row['started_at'] == 123
    row.update(state='purged')
    assert not await recovery.finish_handoff('synthetic', snapshot, stale)
    assert row['state'] == 'purged'
    snapshot.reference.update.assert_called_once()


async def test_unreadable_copy_evidence_after_settlement_keeps_source(artifacts, settled_source, monkeypatch):
    row, paths, objects, _, snapshot = artifacts
    row.update(state='completed', settled=True, cleanup_pending=True)
    monkeypatch.setattr(recovery, '_copy_confirmed', Mock(side_effect=RuntimeError('unavailable')))
    assert not await recovery.finish_handoff('synthetic', snapshot)
    assert row['state'] == 'retained' and row['retention_reason'] == 'retained_unknown'
    assert objects == paths


async def test_old_worker_silence_honors_explicit_opt_out_and_late_hold(
    artifacts, settled_source, authority, monkeypatch
):
    row, paths, objects, _, snapshot = artifacts
    row.update(state='batch_admitted', batch_job_id='bp_go_' + 'b' * 64)
    settled_source.get.return_value.to_dict.return_value = {'private_cloud_sync_enabled': False}
    monkeypatch.setattr(recovery.go_backfill, 'terminal_hold', lambda *_: {'projected': True, 'seconds': 0})
    monkeypatch.setattr(recovery.cap_hold_reservations, 'settle_go', lambda *_: True)
    legal_holds.place_legal_hold('synthetic', issuer='admin')
    assert not await recovery.finish_handoff('synthetic', snapshot)
    assert objects == paths
    legal_holds.place_legal_hold('synthetic', issuer='admin', active=False)
    assert await recovery.finish_handoff('synthetic', snapshot)
    assert not objects


@pytest.fixture
def retained_case(artifacts, monkeypatch):
    from datetime import datetime, timezone
    from utils.sync import retained_sources as retained

    row, _, objects, fault, snap = artifacts
    row.update(
        state='retained',
        retention_reason='retained_unknown',
        retained_at=datetime.now(timezone.utc),
        retain_audio=True,
        cleanup_pending=False,
        whole_audio_job='bp_go_' + '1' * 64,
        batch_job_id='bp_go_' + '1' * 64,
        retained_segments=2,
        whole_audio_segments=2,
        retained_links_complete=True,
        retained_conversation_ids=['a', 'b'],
    )
    objects.remove(row.pop('audio_parts')[0])
    snap.reference.path = 'users/synthetic/stt_cap_holds/h1'
    snap.update_time = snap.reference.get.return_value.update_time = row['retained_at']
    snap.reference.get.return_value.exists = True
    snap.to_dict = lambda: dict(row)
    disabled = Mock(return_value=False)
    deleted = Mock(return_value=set())
    monkeypatch.setattr(retained, '_off_for_day', disabled)
    monkeypatch.setattr(retained, '_deleted', deleted)
    monkeypatch.setattr(retained, 'account_deletion_blocks_user_work', lambda uid, **kw: False)
    return SimpleNamespace(
        module=retained, row=row, snap=snap, objects=objects, fault=fault, disabled=disabled, deleted=deleted
    )


def test_retained_partial_or_undone_delete_is_not_authority(retained_case):
    c = retained_case
    for carried_out in (set(), {'a'}):
        c.deleted.return_value = carried_out
        assert c.module._visit(c.snap, {}, {}) == ('partial' if carried_out else 'kept')
        assert c.objects
    c.deleted.side_effect = [{'a', 'b'}, {'a'}]
    assert c.module._visit(c.snap, {}, {}) == 'changed'
    assert c.objects
    c.deleted.side_effect = None
    c.deleted.return_value = {'a', 'b'}
    assert c.module._visit(c.snap, {}, {}) == 'erased'
    assert not c.objects


@pytest.mark.parametrize(
    'patch',
    [
        {'whole_audio_job': None},
        {'retained_conversation_ids': []},
        {'retained_conversation_ids': ['a', 'bad/name']},
        {'retained_segments': 3},
        {'retained_links_complete': False},
        {'retained_segments': True},
        {'source_slice': {'low': 1}},
        {'audio_parts': ['p']},
        {'text_coverage': True},
    ],
)
def test_retained_unknown_link_never_authorizes_erasure(retained_case, patch):
    c = retained_case
    c.row.update(patch)
    c.deleted.return_value = {'a', 'b'}
    assert c.module._visit(c.snap, {}, {}) == 'unknown_link'
    c.deleted.assert_not_called()
    assert c.objects


def test_retained_late_opt_out_is_fresh_and_survives_legal_hold(retained_case, authority):
    c = retained_case
    c.row.pop('retained_conversation_ids')
    c.disabled.side_effect = [True, False]
    assert c.module._visit(c.snap, {}, {}) == 'changed'
    c.disabled.side_effect = None
    c.disabled.return_value = True
    authority.rows[('legal_holds', 'synthetic')] = dict(ACTIVE_HOLD)
    c.module._check([c.snap])
    assert c.objects
    del authority.rows[('legal_holds', 'synthetic')]
    c.module._check([c.snap])
    assert not c.objects


def test_retained_version_owner_and_record_type_fences(retained_case):
    c = retained_case
    c.disabled.return_value = True
    assert c.module._visit(c.snap, {}, {}, 'other') == 'invalid'
    c.snap.reference.get.return_value.update_time = c.snap.update_time + timedelta(seconds=1)
    assert c.module._visit(c.snap, {}, {}) == 'changed'
    c.row['failed_reconciliation'] = True
    assert c.module._visit(c.snap, {}, {}) == 'other'
    assert c.objects


def test_daily_recheck_resumes_after_interrupted_owner_pass(retained_case, monkeypatch, authority):
    c = retained_case
    c.disabled.return_value = True
    c.fault.path = c.row['audio_path']
    c.module._check([c.snap])
    assert c.fault.path in c.objects
    c.fault.path = None
    # A lost GCS response keeps the gate until the original request can no longer land.
    c.module._check([c.snap])
    assert c.row['audio_path'] in c.objects
    _expire(authority)
    client = Mock()
    cursor = client.collection.return_value.document.return_value
    progress = cursor.get.return_value
    progress.to_dict.return_value = {'after': 'users/synthetic/stt_cap_holds/h0'}
    page = Mock(return_value=[c.snap])
    monkeypatch.setattr(c.module.store, 'retained_page', page)
    monkeypatch.setattr(c.module.cap_hold, 'get_firestore_client', lambda: client)
    c.module.daily_page()
    assert not c.objects
    assert page.call_args.kwargs['after'].endswith('/h0')
    progress.to_dict.return_value = client.batch.return_value.update.call_args.args[1]
    assert progress.to_dict()['completed']
    c.module.daily_page()
    page.assert_called_once()


def test_owner_recheck_uses_only_own_sources_and_retries_unknown_choices(retained_case, monkeypatch):
    c = retained_case
    query = Mock()
    query.where.return_value.limit.return_value.stream.return_value = [c.snap]
    monkeypatch.setattr(c.module.cap_hold, 'holds', lambda uid: query)
    c.disabled.side_effect = RuntimeError('owner-triggered checks never erase by preference')
    c.module.recheck_owner('synthetic')
    assert c.objects
    c.disabled.assert_not_called()
    assert query.where.call_args.kwargs['filter'].field_path == 'retained_at'
    c.disabled.side_effect = None
    c.deleted.return_value = {'a', 'b'}
    c.module.recheck_owner('other', 'b')
    assert c.objects
    c.module.recheck_owner('synthetic', 'b')
    assert not c.objects
    f = query.where.call_args.kwargs['filter']
    assert (f.field_path, f.op_string, f.value) == ('retained_conversation_ids', 'array_contains', 'b')


def test_daily_cursor_does_not_skip_unvisited_rows(retained_case, monkeypatch):
    c = retained_case
    client = Mock()
    cursor = client.collection.return_value.document.return_value
    cursor.get.return_value.to_dict.return_value = {}
    second = Mock()
    second.reference.path = 'users/synthetic/stt_cap_holds/h2'
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(c.module, 'time', SimpleNamespace(monotonic=lambda: clock.now))

    def consume_page(*args):
        clock.now += c.module.SECONDS
        return set()

    c.deleted.side_effect = consume_page
    monkeypatch.setattr(c.module.store, 'retained_page', lambda *a, **kw: [c.snap, second])
    monkeypatch.setattr(c.module.cap_hold, 'get_firestore_client', lambda: client)
    c.module.daily_page()
    fields = client.batch.return_value.update.call_args.args[1]
    assert fields['after'] == {'path': c.snap.reference.path, 'at': c.row['retained_at']}
    assert fields['before'] and fields['completed'] is None
    second.to_dict.assert_not_called()


def test_daily_index_not_ready_does_not_advance_or_fail_recovery(retained_case, monkeypatch, caplog):
    c = retained_case
    client = Mock()
    cursor = client.collection.return_value.document.return_value
    cursor.get.return_value.to_dict.return_value = {}
    page = Mock(side_effect=c.module.FailedPrecondition('missing index'))
    monkeypatch.setattr(c.module.store, 'retained_page', page)
    monkeypatch.setattr(c.module.cap_hold, 'get_firestore_client', lambda: client)
    c.module.daily_page()
    assert 'outcome=index_unavailable' in caplog.text
    assert set(cursor.update.call_args.args[0]) == {'before'}
    client.batch.assert_not_called()
    assert c.objects


def test_full_delete_proof_is_independent_of_unavailable_preference(retained_case):
    c = retained_case
    c.disabled.side_effect = RuntimeError('unavailable')
    c.deleted.return_value = {'a', 'b'}
    assert c.module._visit(c.snap, {}, {}) == 'erased'
    assert not c.objects

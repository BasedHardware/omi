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
    row.update(state='batch_admitted', batch_job_id='bp_done')
    snapshot.id = 'synthetic'
    monkeypatch.setattr(recovery.cap_hold_admission, 'projected_destinations', lambda *_: ())

    def retain(*args):
        row.update(state='retained', python_projected=True, settled=True)
        return True

    release = Mock(side_effect=retain)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'retain_python', release)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'private_cloud_sync_explicitly_disabled', lambda uid: True)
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
    row.update(state='completed', finalized=True)
    snapshot.reference.path = 'users/synthetic/stt_cap_holds/hold'
    snapshot.reference.update.side_effect = row.update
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
async def test_stale_cleanup_discovery_cannot_erase_retained_audio(artifacts, change):
    row, paths, objects, _, snapshot = artifacts
    row.update(state='completed', settled=True, cleanup_pending=True)
    stale = dict(row)
    row.update(change)
    assert not await recovery.finish_handoff('synthetic', snapshot, stale)
    assert objects == paths
    snapshot.reference.delete.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('policy', [False, True, None, 0, 'false', 'absent', 'unreadable'])
@pytest.mark.parametrize('legacy', [False, True])
async def test_go_handoff_owner_policy_and_late_hold(monkeypatch, artifacts, authority, policy, legacy):
    from utils.batch_pipeline import go_session

    row, paths, objects, _, snapshot = artifacts
    snapshot.id = 'source'
    handle = 'bp_go_' + 'b' * 64
    row.update(state='awaiting_audio', batch_job_id=handle, go_usage_job=handle)
    receipt = dict(
        content_id=recovery.cap_hold_admission.held_content_id('synthetic', snapshot.id),
        job_id=handle,
        found=True,
        projected=True,
        seconds=0,
        remaining_audio_saved=False,
    )
    monkeypatch.setattr(go_session, '_call', lambda *args: receipt)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'settle_go', lambda *args: pytest.fail('repeated debit'))
    if policy == 'unreadable':
        monkeypatch.setattr(recovery.cap_hold_reservations, 'get_firestore_client', Mock(side_effect=TimeoutError))
    else:
        monkeypatch.setattr(recovery.cap_hold_reservations, 'get_firestore_client', lambda: authority)
        if policy != 'absent':
            authority.rows[('users', 'synthetic')] = {'private_cloud_sync_enabled': policy}
    receipt['remaining_audio_saved'] = None
    assert not await recovery.finish_handoff('synthetic', snapshot, row)
    assert objects == paths
    if legacy:
        del receipt['remaining_audio_saved']
    else:
        receipt['remaining_audio_saved'] = False
    if policy is not False:
        assert not await recovery.finish_handoff('synthetic', snapshot, row)
        assert objects == paths
        receipt['remaining_audio_saved'] = True
    # A hold arriving after the receipt also blocks an explicit opt-out.
    authority.rows[('legal_holds', 'synthetic')] = dict(ACTIVE_HOLD)
    assert not await recovery.finish_handoff('synthetic', snapshot, row)
    assert objects == paths
    del authority.rows[('legal_holds', 'synthetic')]
    if policy is False:
        with monkeypatch.context() as patch:
            patch.setattr(
                recovery.cap_hold_reservations,
                'private_cloud_sync_explicitly_disabled',
                Mock(side_effect=[True, False]),
            )
            assert not await recovery.finish_handoff('synthetic', snapshot, row)
            assert objects == paths
    assert await recovery.finish_handoff('synthetic', snapshot, row)
    assert not objects


@pytest.mark.asyncio
async def test_owner_purge_wins_while_go_save_receipt_is_in_flight(monkeypatch, authority):
    from database import batch_pipeline_backfill_usage
    from utils.batch_pipeline import go_session

    handle = 'bp_go_' + 'd' * 64
    ref = authority.collection('users').document('synthetic').collection('stt_cap_holds').document('original')
    authority.rows[ref.path] = {'state': 'batch_admitted', 'batch_job_id': handle}
    snap = ref.get()

    reservations = recovery.cap_hold_reservations._ref('synthetic', authority)
    authority.rows[reservations.path] = {'entries': {snap.id: {'batch_job_id': handle}}}
    saved = False

    def reply(*args):
        if saved:
            authority.rows[ref.path] = {'state': 'purged'}
        return dict(
            content_id=recovery.cap_hold_admission.held_content_id('synthetic', snap.id),
            job_id=handle,
            found=True,
            projected=True,
            seconds=0.5,
            remaining_audio_saved=saved,
        )

    monkeypatch.setattr(go_session, '_call', reply)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'get_firestore_client', lambda: authority)
    monkeypatch.setattr(
        batch_pipeline_backfill_usage, 'publish', lambda c, u, write: transactional(write)(c.transaction())
    )
    erase = Mock()
    monkeypatch.setattr(recovery.cap_hold, 'get_private_cloud_sync_bucket', erase)
    steps = Mock()
    monkeypatch.setattr(recovery.cap_hold_reservations.speech_steps, 'record_speech_steps', steps)
    for _ in range(2):
        assert not await recovery.finish_handoff('synthetic', ref.get())
        assert authority.rows[reservations.path] == {'entries': {}}
        assert authority.rows[ref.path]['go_usage_job'] == handle
        assert authority.rows[ref.path]['state'] == 'awaiting_audio'
    steps.assert_called_once()
    saved = True
    assert not await recovery.finish_handoff('synthetic', ref.get())
    assert authority.rows[ref.path] == {'state': 'purged'}
    steps.assert_called_once()
    erase.assert_not_called()


@pytest.mark.asyncio
async def test_projected_conversation_purge_releases_waiting_original(monkeypatch, artifacts):
    from utils.batch_pipeline import go_session

    row, paths, objects, _, snapshot = artifacts
    snapshot.id = 'source'
    handle = 'bp_go_' + 'e' * 64
    row.update(state='awaiting_audio', batch_job_id=handle, go_usage_job=handle)
    receipt = dict(
        content_id=recovery.cap_hold_admission.held_content_id('synthetic', snapshot.id),
        job_id=handle,
        found=True,
        projected=True,
        seconds=3.25,
        cancelled=True,
        purge_terminal=False,
        remaining_audio_saved=False,
    )
    monkeypatch.setattr(go_session, '_call', lambda *args: receipt)
    assert not await recovery.finish_handoff('synthetic', snapshot, row)
    assert objects == paths
    # TestBackfillPurgedReceiptWaitsForSurvivors exercises this receipt with purged_count == len(keys).
    receipt.update(purge_terminal=True, remaining_audio_saved=True)
    assert await recovery.finish_handoff('synthetic', snapshot, row)
    assert not objects


@pytest.mark.asyncio
async def test_python_retention_only_releases_on_fresh_opt_out(monkeypatch, artifacts):
    row, paths, objects, _, snapshot = artifacts
    row.update(state='retained', settled=True, python_projected=True, batch_job_id='bp_job')
    policy = Mock(side_effect=[False, True, False, True, True])
    monkeypatch.setattr(recovery.cap_hold_reservations, 'private_cloud_sync_explicitly_disabled', policy)
    for _ in range(2):
        assert not await recovery.finish_handoff('synthetic', snapshot, row)
        assert objects == paths
    assert await recovery.finish_handoff('synthetic', snapshot, row)
    assert not objects


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'outcome', ['silence', 'no_words', 'sync_off', 'row_sync_off', 'staged_missing', 'no_retained_text']
)
async def test_pre_binding_partial_purge_blocks_whole_source_but_not_full_owner_purge(monkeypatch, authority, outcome):
    from database import batch_pipeline_backfill_usage
    from utils.batch_pipeline import go_session

    handle = 'bp_go_' + 'a' * 64
    ref = authority.collection('users').document('synthetic').collection('stt_cap_holds').document('source')
    authority.rows[ref.path] = {'state': 'awaiting_audio', 'batch_job_id': handle, 'go_usage_job': handle}
    receipt = dict(
        content_id=recovery.cap_hold_admission.held_content_id('synthetic', ref.id),
        job_id=handle,
        found=True,
        projected=True,
        seconds=0,
        cancelled=True,
        purge_terminal=True,
        purged_count=1,
        segments=2,
        audio_parts={'left': outcome},
        remaining_audio_saved=False,
    )
    monkeypatch.setattr(go_session, '_call', lambda *args: receipt)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'get_firestore_client', lambda: authority)
    monkeypatch.setattr(
        batch_pipeline_backfill_usage, 'publish', lambda c, u, write: transactional(write)(c.transaction())
    )
    erase = Mock()
    monkeypatch.setattr(recovery, '_erase', erase)
    for _ in range(2):
        assert not await recovery.finish_handoff('synthetic', ref.get())
        assert authority.rows[ref.path]['partial_audio_blocked']
        assert authority.rows[ref.path]['source_cut']['complete'] is False
        assert authority.rows[ref.path]['source_cut']['revision'] == 1
    erase.assert_not_called()
    receipt.update(purged_count=2, audio_parts={}, remaining_audio_saved=True)
    assert await recovery.finish_handoff('synthetic', ref.get())
    erase.assert_called_once()


@pytest.mark.asyncio
async def test_opt_out_after_covered_retention_rechecks_owner_and_hold(artifacts, authority, monkeypatch):
    from utils.sync import cap_hold_redrive as redrive

    row, paths, objects, _, snapshot = artifacts
    row.update(state='retained', text_coverage=True, settled=True, retain_audio=True)
    snapshot.reference.path = 'users/synthetic/stt_cap_holds/source'
    snapshot.to_dict = lambda: dict(row)
    monkeypatch.setattr(recovery.cap_hold, 'get_firestore_client', lambda: authority)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'get_firestore_client', lambda: authority)
    monkeypatch.setattr(redrive, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(redrive.store, 'owner_audio_page', lambda uid, after: [snapshot])
    monkeypatch.setattr(
        recovery.cap_hold_reservations, 'settle_go', Mock(side_effect=AssertionError('second settlement'))
    )
    authority.rows['users', 'synthetic'] = {'private_cloud_sync_enabled': False}
    authority.rows['legal_holds', 'synthetic'] = dict(ACTIVE_HOLD)
    await redrive.recheck_opt_out('synthetic')
    assert objects == paths
    del authority.rows['legal_holds', 'synthetic']
    with monkeypatch.context() as patch:
        patch.setattr(recovery.cap_hold, 'keep_covered_audio', Mock(side_effect=[False, True]))
        await redrive.recheck_opt_out('synthetic')
        assert objects == paths
    await redrive.recheck_opt_out('synthetic')
    assert not objects
    snapshot.reference.delete.assert_called_once()


@pytest.mark.asyncio
async def test_python_release_requires_every_linked_deletion_twice(monkeypatch, artifacts):
    from database import conversation_sources

    row, paths, objects, _, snapshot = artifacts
    row.update(
        state='awaiting_python',
        settled=True,
        python_projected=True,
        batch_job_id='bp_job',
        python_full_source=True,
        python_conversation_ids=['a', 'b'],
    )
    monkeypatch.setattr(recovery.cap_hold_reservations, 'private_cloud_sync_explicitly_disabled', lambda uid: False)
    markers = Mock(side_effect=[{'a'}, {'a', 'b'}, {'b'}, {'a', 'b'}, {'a', 'b'}])
    monkeypatch.setattr(conversation_sources, 'deletions_carried_out', markers)
    for _ in range(2):
        assert not await recovery.finish_handoff('synthetic', snapshot, row)
        assert objects == paths
    assert await recovery.finish_handoff('synthetic', snapshot, row)
    assert not objects

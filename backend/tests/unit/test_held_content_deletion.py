"""Hermetic held-custody deletion: real cleanup code, injected storage/DB boundaries."""

from collections import deque
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from google.api_core.exceptions import NotFound, PreconditionFailed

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
            }
        )
    else:
        snapshot.reference.delete.assert_called_once_with()
        snapshot.reference.set.assert_not_called()
    # Repeating after a lost cleanup reply tolerates already removed objects.
    recovery._erase('synthetic', snapshot, row)
    assert not objects


def test_erasure_failure_retains_manifest_and_retry_removes_remaining_objects(artifacts):
    row, paths, objects, fault, snapshot = artifacts
    fault.path = row['metadata_path']
    with pytest.raises(RuntimeError, match='storage unavailable'):
        recovery._erase('synthetic', snapshot, row)
    snapshot.reference.delete.assert_not_called()
    snapshot.reference.set.assert_not_called()
    assert fault.path in objects
    fault.path = None
    recovery._erase('synthetic', snapshot, row)
    assert not objects
    snapshot.reference.delete.assert_called_once_with()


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

    def list_blobs(self, *, prefix, versions=False, fields=None):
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


@pytest.mark.parametrize('version', [3, 4])
@pytest.mark.parametrize('failure', ['late_generation', 'listing_failed'])
def test_erasure_rechecks_the_whole_group_before_retiring_the_manifest(artifacts, monkeypatch, version, failure):
    row, paths, _, _, snapshot = artifacts
    row['live_custody_version'] = version
    bucket = _VersionedBucket([(name, 1, True) for name in paths])
    monkeypatch.setattr(recovery.cap_hold, 'get_private_cloud_sync_bucket', lambda: bucket)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _bucket: True)
    delete, listing = bucket._delete, bucket.list_blobs

    def delete_then_race(*args, **kwargs):
        delete(*args, **kwargs)
        if len(bucket.deletes) == len(paths):
            first = bucket.deletes[0][0]
            bucket.live[(first + '.retry', 3)] = True
            if failure == 'late_generation':
                # A writer races the last delete after the first name was already emptied.
                bucket.live[(first, 2)] = False

    def list_versions(**kwargs):
        yield from listing(**kwargs)
        if failure == 'listing_failed' and len(bucket.deletes) == len(paths):
            raise RuntimeError('sensitive provider detail: ' + kwargs['prefix'])

    monkeypatch.setattr(bucket, '_delete', delete_then_race)
    monkeypatch.setattr(bucket, 'list_blobs', list_versions)
    with pytest.raises(RuntimeError, match='^held object erasure unverified$') as caught:
        recovery._erase('synthetic', snapshot, row)
    assert caught.value.__cause__ is None
    snapshot.reference.delete.assert_not_called()
    snapshot.reference.set.assert_not_called()
    assert len(bucket.deletes) == len(paths)
    first = bucket.deletes[0][0]
    if failure == 'late_generation':
        assert (first, 2) in bucket.live

    # The normal retry can finish, and a longer sibling is never an erasure target.
    monkeypatch.setattr(bucket, 'list_blobs', listing)
    recovery._erase('synthetic', snapshot, row)
    assert bucket.live == {(first + '.retry', 3): True}
    if version == 4:
        snapshot.reference.set.assert_called_once()
        assert snapshot.reference.set.call_args.args[0]['state'] == 'purged'
    else:
        snapshot.reference.delete.assert_called_once_with()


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
    assert storage.delete_all_user_storage_objects('synthetic') == 3
    assert objects == {'chunks/synthetic-other/cap-held/keep.enc'}
    assert storage.delete_all_user_storage_objects('synthetic') == 0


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
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    monkeypatch.setattr(user_data_deletion, 'search_apps_db', lambda _uid, my_apps: [])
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


@pytest.mark.parametrize('condition', ['active', 'unavailable', 'late', 'late_error', 'temporary'])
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
            authority.rows[('legal_holds', 'synthetic')] = {
                'schema_version': 'legal_hold.v1',
                'active': True,
                'issuer': 'admin',
            }
        if condition == 'late_error':
            monkeypatch.setattr(
                legal_holds, 'mark_remote_erasure', Mock(side_effect=NotFound('authority missing', response=Mock()))
            )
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
    recovery._settle_and_erase('synthetic', snapshot, row)
    assert not bucket.deletes
    assert (path, 1) in bucket.live
    snapshot.reference.delete.assert_not_called()
    snapshot.reference.set.assert_not_called()
    snapshot.reference.update.assert_not_called()


async def test_hold_after_batch_projection_does_not_report_erasure_or_repeat_recognition(
    artifacts, authority, monkeypatch
):
    row, paths, objects, _, snapshot = artifacts
    row.update(state='batch_admitted', batch_job_id='bp_done')
    snapshot.id = 'synthetic'
    monkeypatch.setattr(recovery.cap_hold_admission, 'handoff_projected', lambda *_: True)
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

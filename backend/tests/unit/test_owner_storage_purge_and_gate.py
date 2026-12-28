from contextlib import contextmanager, nullcontext
import datetime
import threading
from types import SimpleNamespace
import struct
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import Forbidden, PreconditionFailed

from utils.other import storage as storage_mod
from database import account_deletion_operational_holds
from utils.retrieval import frame_request_storage


class _Blob:
    def __init__(self, bucket, name):
        self.bucket = bucket
        self.name = name

    def upload_from_string(self, data, **kwargs):
        self.bucket.names.add(self.name)

    @contextmanager
    def open(self, mode, **kwargs):
        stream = MagicMock()
        yield stream
        self.bucket.names.add(self.name)

    def delete(self):
        self.bucket.names.remove(self.name)

    def exists(self):
        return self.name in self.bucket.names


class _Bucket:
    def __init__(self, names):
        self.names = set(names)
        self.location = "us-central1"
        self.versioning_enabled = False
        self.soft_delete_policy = SimpleNamespace(retention_duration_seconds=0)

    def reload(self):
        pass

    def blob(self, name):
        return _Blob(self, name)

    def list_blobs(self, *, prefix, **kwargs):
        return [_Blob(self, name) for name in sorted(self.names) if name.startswith(prefix)]


class _LateDirectVoiceBucket(_Bucket):
    def __init__(self, names, late_name):
        super().__init__(names)
        self.late_name = late_name
        self.late_pending = True

    def list_blobs(self, *, prefix, **kwargs):
        result = super().list_blobs(prefix=prefix, **kwargs)
        if self.late_pending and prefix == '/tmp/user_':
            self.late_pending = False
            self.names.add(self.late_name)
        return result


class _Client:
    def __init__(self, buckets):
        self.buckets = buckets

    def bucket(self, name):
        return self.buckets[name]


def test_owner_prefix_purge_removes_private_and_non_private_uid_objects(monkeypatch):
    uid = 'uid1'
    buckets = {
        'speech': _Bucket({f'{uid}/speech.wav', 'other/speech.wav'}),
        'private': _Bucket(
            {
                f'chunks/{uid}/conv/a.opus',
                f'raw-mobile-batch/{uid}/digest/audio.bin',
                f'audio/{uid}/conv/a.wav',
                f'merged/{uid}/conv/a.wav',
                f'playback/{uid}/conv/a.mp3',
                'chunks/other/keep.opus',
            }
        ),
        'sync': _Bucket(
            {
                f'syncing/{uid}/job/input.bin',
                'syncing/other/job/input.bin',
                f'_incident-hold-1022/syncing/{uid}/job/held.bin',
                '_incident-hold-1022/syncing/other/job/held.bin',
                f'/tmp/{uid}_request.wav',
                '/tmp/other_request.wav',
            }
        ),
        'chat': _Bucket({f'{uid}/chat.txt', 'other/chat.txt'}),
        'frames': _Bucket({f'{uid}/frame1.jpg', 'other/frame1.jpg'}),
        'glass': _Bucket({f'{uid}/photo1.jpg', 'other/photo1.jpg'}),
    }
    monkeypatch.setattr(storage_mod, 'speech_profiles_bucket', 'speech')
    monkeypatch.setattr(storage_mod, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage_mod, 'syncing_local_bucket', 'sync')
    monkeypatch.setattr(storage_mod, 'chat_files_bucket', 'chat')
    monkeypatch.setattr(storage_mod, 'screen_frames_bucket', 'frames')
    monkeypatch.setattr(storage_mod, 'omiglass_bucket', 'glass')
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client(buckets))

    deleted = storage_mod.delete_all_user_storage_objects(uid, before_page=lambda: None)

    assert deleted == 12
    assert buckets['speech'].names == {'other/speech.wav'}
    assert buckets['private'].names == {'chunks/other/keep.opus'}
    assert buckets['sync'].names == {
        'syncing/other/job/input.bin',
        '_incident-hold-1022/syncing/other/job/held.bin',
        '/tmp/other_request.wav',
    }
    assert buckets['chat'].names == {'other/chat.txt'}
    assert buckets['frames'].names == {'other/frame1.jpg'}
    assert buckets['glass'].names == {'other/photo1.jpg'}


def test_incident_hold_prefix_in_syncing_local_deletes_unheld_and_fails_closed_if_held(monkeypatch):
    from database import account_deletion_operational_holds as op_holds
    from database.account_deletion_operational_holds import OperationalStorageHoldBlocked
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    uid = 'uid-incident'
    marker_db = StrictFirestore({('account_deletions', uid): {'wipe_status': 'running'}})
    monkeypatch.setattr(op_holds, 'account_deletion_firestore_client', lambda **_kw: marker_db)

    class _SyncingBlob:
        def __init__(self, bucket, name, *, temporary_hold: bool = False):
            self._bucket = bucket
            self.name = name
            self.generation = 1
            self.temporary_hold = temporary_hold
            self.event_based_hold = False
            self.retention_expiration_time = None

        def delete(self):
            self._bucket.blobs.pop(self.name, None)

    class _SyncingLocalBucket:
        def __init__(self, blobs: dict[str, bool]):
            self.name = 'syncing-local'
            self.blobs = {name: _SyncingBlob(self, name, temporary_hold=held) for name, held in blobs.items()}

        def list_blobs(self, prefix: str = '', versions: bool = False):
            return [blob for name, blob in sorted(self.blobs.items()) if name.startswith(prefix)]

    monkeypatch.setattr(storage_mod, 'speech_profiles_bucket', None)
    monkeypatch.setattr(storage_mod, 'private_cloud_sync_bucket', None)
    monkeypatch.setattr(storage_mod, 'chat_files_bucket', None)
    monkeypatch.setattr(storage_mod, 'screen_frames_bucket', None)
    monkeypatch.setattr(storage_mod, 'omiglass_bucket', None)
    monkeypatch.setattr(storage_mod, 'syncing_local_bucket', 'syncing-local')
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.delenv('BUCKET_CHAT_FILES', raising=False)
    monkeypatch.delenv('BUCKET_OMIGLASS', raising=False)
    monkeypatch.delenv('BUCKET_SCREEN_FRAMES', raising=False)

    # Unheld objects under _incident-hold-1022/syncing/{uid}/ are purged cleanly.
    unheld_bucket = _SyncingLocalBucket(
        {
            f'_incident-hold-1022/syncing/{uid}/a.bin': False,
            '_incident-hold-1022/syncing/other/keep.bin': False,
        }
    )
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'syncing-local': unheld_bucket}))
    assert storage_mod.delete_all_user_storage_objects(uid, before_page=lambda: None) == 1
    assert set(unheld_bucket.blobs) == {'_incident-hold-1022/syncing/other/keep.bin'}

    # If a temporary hold were ever placed under _incident-hold-1022/syncing/{uid}/, purge fails closed.
    held_bucket = _SyncingLocalBucket({f'_incident-hold-1022/syncing/{uid}/held.bin': True})
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'syncing-local': held_bucket}))
    with pytest.raises(OperationalStorageHoldBlocked):
        storage_mod.delete_all_user_storage_objects(uid, before_page=lambda: None)


def test_owner_prefix_purge_removes_diagnostic_ticket_lookup(monkeypatch):
    ticket = 'ABCDEF123456'
    bucket = _Bucket(
        {
            f'diagnostics/uid1/{ticket}.json',
            f'diagnostics/tickets/{ticket}.json',
            'diagnostics/other/keep.json',
        }
    )
    monkeypatch.setattr(storage_mod, 'speech_profiles_bucket', None)
    monkeypatch.setattr(storage_mod, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage_mod, 'syncing_local_bucket', None)
    monkeypatch.setattr(storage_mod, 'chat_files_bucket', None)
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'private': bucket}))

    assert storage_mod.delete_all_user_storage_objects('uid1', before_page=lambda: None) == 2
    assert bucket.names == {'diagnostics/other/keep.json'}


def test_account_purge_releases_approved_hold_before_generation_bound_delete(monkeypatch):
    calls = []
    blob = SimpleNamespace(name='syncing/uid1/a', temporary_hold=True, generation=123, metageneration=2)
    bucket = SimpleNamespace(name='syncing-local')
    bucket.list_blobs = MagicMock(side_effect=[[blob], []])
    monkeypatch.setattr(storage_mod, 'uses_real_gcs_bucket', lambda value: True)

    def release(uid, held_blob):
        assert uid == 'uid1' and held_blob is blob
        calls.append('release')
        blob.temporary_hold = False
        blob.metageneration = 3

    def delete(**kwargs):
        assert blob.temporary_hold is False
        assert kwargs == {'if_generation_match': 123, 'if_metageneration_match': 3}
        calls.append('delete')

    blob.delete = delete
    monkeypatch.setattr(account_deletion_operational_holds, 'release_operational_hold_for_account_deletion', release)
    deleted = storage_mod._delete_owner_bucket_prefix(
        bucket, 'syncing/uid1/', account_deletion_uid='uid1', before_page=lambda: None
    )
    assert deleted == 1
    assert calls == ['release', 'delete']


def test_account_purge_keeps_required_failure_when_hold_is_unapproved(monkeypatch):
    blob = SimpleNamespace(name='syncing/uid1/a', temporary_hold=True, delete=MagicMock())
    bucket = SimpleNamespace(name='syncing-local', list_blobs=MagicMock(return_value=[blob]))
    monkeypatch.setattr(
        account_deletion_operational_holds,
        'release_operational_hold_for_account_deletion',
        MagicMock(side_effect=RuntimeError('unapproved hold')),
    )
    with pytest.raises(RuntimeError, match='unapproved hold'):
        storage_mod._delete_owner_bucket_prefix(
            bucket, 'syncing/uid1/', account_deletion_uid='uid1', before_page=lambda: None
        )
    blob.delete.assert_not_called()


@pytest.mark.parametrize(
    'name',
    ['uid1/speech.wav', 'chunks/uid1/conv/a.opus', 'diagnostics/uid1/ABCDEF123456.json', '/tmp/uid1_request.wav'],
)
def test_a_refused_page_deletes_nothing_wherever_the_file_lives(monkeypatch, name):
    kept = {name, 'diagnostics/tickets/ABCDEF123456.json'}
    bucket = _Bucket(kept)
    for target in ('speech_profiles_bucket', 'private_cloud_sync_bucket', 'syncing_local_bucket'):
        monkeypatch.setattr(storage_mod, target, 'only')
    monkeypatch.setattr(storage_mod, 'chat_files_bucket', None)
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'only': bucket}))
    with pytest.raises(RuntimeError, match='hold placed'):
        storage_mod.delete_all_user_storage_objects(
            'uid1', before_page=MagicMock(side_effect=RuntimeError('hold placed'))
        )
    assert bucket.names == kept


def test_an_account_wipe_offers_every_page_to_the_pool(monkeypatch):
    bucket = _Bucket({'chunks/uid1/conv/a.opus', '/tmp/uid1_request.wav'})
    pages = []
    monkeypatch.setattr(storage_mod, 'account_purge_pool', lambda uid: lambda: pages.append(uid))
    for target in ('private_cloud_sync_bucket', 'syncing_local_bucket'):
        monkeypatch.setattr(storage_mod, target, 'only')
    for target in ('speech_profiles_bucket', 'chat_files_bucket'):
        monkeypatch.setattr(storage_mod, target, None)
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'only': bucket}))
    assert storage_mod.delete_all_user_storage_objects('uid1', before_page=lambda: None) == 2
    assert pages == ['uid1', 'uid1']


@pytest.mark.parametrize(
    'rule,age,parallel',
    [
        (None, 0.0, False),
        ({'active': False}, 0.0, False),
        ({'active': True}, 0.0, True),
        ({'active': True}, 301.0, False),
        ({'active': True}, float('inf'), False),
    ],
)
def test_only_a_fresh_flag_store_opens_the_purge_pool(monkeypatch, rule, age, parallel):
    from utils.other import account_purge_pool as pool_mod

    flags = pool_mod.omi_flags
    key = 'account_purge_parallel'
    rules = {key: flags.FlagRule(key, allow_uids=frozenset({'uid1'}), **rule)} if rule else {}
    monkeypatch.setattr(flags, 'snapshot', lambda: flags.Snapshot(1, rules))
    monkeypatch.setattr(flags, 'snapshot_age_seconds', lambda: age)

    submit = pool_mod.account_purge_pool('uid1')()
    assert (submit is not None) is parallel
    if submit:
        assert submit(lambda: threading.current_thread().name).result(5).startswith('account-purge')
    assert pool_mod.account_purge_pool('uid2')() is None
    assert pool_mod.account_purge_pool(None) is None


def test_a_failed_pool_delete_logs_no_file_name(caplog):
    from utils.other import account_purge_pool as pool_mod

    listening, finished = threading.Event(), threading.Event()

    def fail():
        assert listening.wait(5)
        raise PreconditionFailed('DELETE https://storage.googleapis.com/b/private/o/chunks%2Fuid1%2Fconv')

    with caplog.at_level('DEBUG'):
        future = pool_mod._run_in_pool(fail)
        future.add_done_callback(lambda _: finished.set())  # Runs after any callback the submit added.
        listening.set()
        assert finished.wait(5)
    assert isinstance(future.exception(), PreconditionFailed)
    assert 'uid1' not in caplog.text


def test_frame_prefix_purge_covers_both_tiers(monkeypatch):
    uid = 'uid1'
    temporary = _Bucket({f'frame-requests/{uid}/temporary', 'frame-requests/other/keep'})
    permanent = _Bucket({f'frame-requests/{uid}/permanent', 'frame-requests/other/keep'})
    client = _Client({'temporary': temporary, 'permanent': permanent})
    monkeypatch.setenv('BUCKET_FRAME_REQUESTS_TEMPORARY', 'temporary')
    monkeypatch.setenv('BUCKET_FRAME_REQUESTS', 'permanent')
    monkeypatch.setattr(frame_request_storage, '_get_storage_client', lambda: client)

    deleted = frame_request_storage.delete_all_frame_request_pixels_for_user(uid)

    assert deleted == 2
    assert temporary.names == {'frame-requests/other/keep'}
    assert permanent.names == {'frame-requests/other/keep'}


def test_frame_prefix_yields_between_tiers_and_resumes(monkeypatch):
    from database import account_wipe_budget

    temporary = _Bucket({'frame-requests/u/a'})
    permanent = _Bucket({'frame-requests/u/b', 'frame-requests/other/keep'})
    client = _Client({'temporary': temporary, 'permanent': permanent})
    monkeypatch.setenv('BUCKET_FRAME_REQUESTS_TEMPORARY', 'temporary')
    monkeypatch.setenv('BUCKET_FRAME_REQUESTS', 'permanent')
    monkeypatch.setattr(frame_request_storage, '_get_storage_client', lambda: client)
    check = MagicMock(side_effect=[None, account_wipe_budget.ContinueWipe()])
    with account_wipe_budget.file_walks(check), pytest.raises(account_wipe_budget.ContinueWipe):
        frame_request_storage.delete_all_frame_request_pixels_for_user('u')
    assert not temporary.names and 'frame-requests/u/b' in permanent.names
    assert frame_request_storage.delete_all_frame_request_pixels_for_user('u') == 1
    assert permanent.names == {'frame-requests/other/keep'}


def test_real_gcs_owner_write_is_blocked_before_mutation(monkeypatch):
    monkeypatch.setattr(storage_mod, 'uses_real_gcs_bucket', lambda value: True)

    @contextmanager
    def blocked_gate(uid, *, firestore_client=None):
        raise RuntimeError('account deletion owns gate')
        yield  # pragma: no cover

    monkeypatch.setattr(storage_mod, 'external_write_fence', blocked_gate)
    with pytest.raises(RuntimeError, match='owns gate'):
        with storage_mod.owner_storage_write_gate('uid1', _Bucket(set())):
            pytest.fail('write must be fenced')


def test_local_owner_write_keeps_offline_fake_provider_behavior(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    with storage_mod.owner_storage_write_gate('uid1', _Bucket(set())):
        pass


def test_uid_scoped_temporary_sync_upload_is_fenced(monkeypatch):
    bucket = _Bucket(set())
    client = _Client({'sync': bucket})
    blob = bucket.blob('syncing/uid1/job/input.bin')
    upload = MagicMock()
    monkeypatch.setattr(blob, 'upload_from_filename', upload, raising=False)
    monkeypatch.setattr(bucket, 'blob', lambda name: blob)
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage_mod, 'syncing_local_bucket', 'sync')
    monkeypatch.setattr(storage_mod, 'uses_real_gcs_bucket', lambda value: True)

    @contextmanager
    def blocked_gate(uid, *, firestore_client=None):
        raise RuntimeError('account deletion owns gate')
        yield  # pragma: no cover

    monkeypatch.setattr(storage_mod, 'external_write_fence', blocked_gate)

    with pytest.raises(RuntimeError, match='owns gate'):
        storage_mod.upload_syncing_temporal_file('syncing/uid1/job/input.bin')
    upload.assert_not_called()


def test_account_purge_covers_chat_voice_layouts_in_both_temporary_buckets(monkeypatch):
    uid = 'user'
    owned = {f'syncing/{uid}/job/input.wav', f'/tmp/{uid}_request.wav'}
    other = {'syncing/user_admin/job/input.wav', '/tmp/user_admin_request.wav', '/tmp/other_request.wav'}
    buckets = {'sync': _Bucket(owned | other), 'derived': _Bucket(owned | other)}
    monkeypatch.setattr(storage_mod, 'speech_profiles_bucket', None)
    monkeypatch.setattr(storage_mod, 'private_cloud_sync_bucket', None)
    monkeypatch.setattr(storage_mod, 'syncing_local_bucket', 'sync')
    monkeypatch.setattr(storage_mod, 'chat_files_bucket', None)
    monkeypatch.setenv('BUCKET_AUDIO_DERIVED', 'derived')
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client(buckets))

    assert storage_mod.delete_all_user_storage_objects(uid, before_page=lambda: None) == 4
    assert buckets['sync'].names == other
    assert buckets['derived'].names == other


def test_direct_voice_purge_never_reexpands_an_owned_name_as_a_prefix():
    bucket = _Bucket(
        {
            '/tmp/user_abc.wav',
            '/tmp/user_abc.wav_def.wav',
        }
    )

    assert storage_mod._delete_direct_chat_voice_objects(bucket, 'user', lambda: None) == 1
    assert bucket.names == {'/tmp/user_abc.wav_def.wav'}


def test_direct_voice_purge_preserves_generation_bound_hold_checks(monkeypatch):
    owned = SimpleNamespace(
        name='/tmp/user_abc.wav',
        temporary_hold=True,
        generation=123,
        metageneration=2,
        metadata={},
        delete=MagicMock(),
    )
    other = SimpleNamespace(
        name='/tmp/user_abc.wav_def.wav',
        temporary_hold=False,
        generation=456,
        metageneration=1,
        metadata={},
        delete=MagicMock(),
    )
    bucket = SimpleNamespace(name='sync')
    bucket.list_blobs = MagicMock(side_effect=[[owned, other], [other]])
    releases = []

    def release(uid, blob):
        releases.append((uid, blob))
        blob.temporary_hold = False
        blob.metageneration = 3

    monkeypatch.setattr(storage_mod, 'uses_real_gcs_bucket', lambda value: True)
    monkeypatch.setattr(account_deletion_operational_holds, 'release_operational_hold_for_account_deletion', release)

    assert storage_mod._delete_direct_chat_voice_objects(bucket, 'user', lambda: None) == 1
    assert releases == [('user', owned)]
    owned.delete.assert_called_once_with(if_generation_match=123, if_metageneration_match=3)
    other.delete.assert_not_called()


def test_direct_voice_purge_retries_a_late_upload_without_touching_uid_prefix_collision():
    bucket = _LateDirectVoiceBucket(
        {'/tmp/user_first.wav', '/tmp/user_admin_request.wav'},
        '/tmp/user_second.wav',
    )

    with pytest.raises(RuntimeError, match='left objects under the owner prefix'):
        storage_mod._delete_direct_chat_voice_objects(bucket, 'user', lambda: None)

    assert bucket.names == {'/tmp/user_second.wav', '/tmp/user_admin_request.wav'}
    assert storage_mod._delete_direct_chat_voice_objects(bucket, 'user', lambda: None) == 1
    assert bucket.names == {'/tmp/user_admin_request.wav'}


def test_direct_multipart_voice_upload_is_fenced_for_its_owner(monkeypatch):
    bucket = _Bucket(set())
    blob = bucket.blob('/tmp/user_admin_request.wav')
    upload = MagicMock()
    monkeypatch.setattr(blob, 'upload_from_filename', upload, raising=False)
    monkeypatch.setattr(bucket, 'blob', lambda name: blob)
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'sync': bucket}))
    monkeypatch.setattr(storage_mod, 'syncing_local_bucket', 'sync')
    monkeypatch.setattr(storage_mod, 'uses_real_gcs_bucket', lambda value: True)

    @contextmanager
    def blocked_gate(uid, *, firestore_client=None):
        assert uid == 'user_admin'
        raise RuntimeError('account deletion owns gate')
        yield  # pragma: no cover

    monkeypatch.setattr(storage_mod, 'external_write_fence', blocked_gate)

    with pytest.raises(RuntimeError, match='owns gate'):
        storage_mod.get_syncing_file_temporal_signed_url_with_receipt('/tmp/user_admin_request.wav', 'user_admin')
    upload.assert_not_called()


def test_signed_url_receipt_binds_uploaded_generation_and_cleans_sign_failure(monkeypatch):
    bucket = MagicMock()
    bucket.blob.return_value.generation = 321
    client = MagicMock()
    client.bucket.return_value = bucket
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage_mod, 'syncing_local_bucket', 'sync')
    regional = MagicMock()
    monkeypatch.setattr(storage_mod.audio_archive, 'regional_bucket', regional)
    monkeypatch.setattr(storage_mod, '_get_signed_url', MagicMock(side_effect=RuntimeError('signing unavailable')))
    schedule = MagicMock()
    monkeypatch.setattr(storage_mod, 'schedule_syncing_temporal_file_deletion', schedule)
    before = datetime.datetime.now(datetime.timezone.utc)

    with pytest.raises(RuntimeError, match='signing unavailable'):
        storage_mod.get_syncing_file_temporal_signed_url_with_receipt('syncing/uid1/job/input.wav', 'uid1')

    after = datetime.datetime.now(datetime.timezone.utc)
    regional.assert_not_called()
    assert (
        before + datetime.timedelta(days=1)
        <= bucket.blob.return_value.custom_time
        <= after + datetime.timedelta(days=1)
    )
    (stored,) = bucket.blob.call_args.args
    assert stored.startswith('syncing/uid1/job/') and stored.endswith('/input.wav')
    schedule.assert_called_once_with(storage_mod.SyncingTemporalFileReceipt(stored, 'uid1', 'sync', 321))


def test_receipt_cleanup_pins_generation_and_ignores_a_replacement(monkeypatch):
    bucket = MagicMock()
    client = MagicMock()
    client.bucket.return_value = bucket
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: client)
    receipt = storage_mod.SyncingTemporalFileReceipt('syncing/uid1/job/input.wav', 'uid1', 'sync', 321)

    storage_mod.delete_syncing_temporal_file(receipt)
    bucket.blob.return_value.delete.assert_called_once_with(if_generation_match=321)

    bucket.blob.return_value.delete.reset_mock()
    bucket.blob.return_value.delete.side_effect = PreconditionFailed('replacement generation')
    storage_mod.delete_syncing_temporal_file(receipt)
    bucket.blob.return_value.delete.assert_called_once_with(if_generation_match=321)


def test_account_wipe_removes_packs_intents_and_receipts_with_flag_off(monkeypatch):
    prefixes = (
        storage_mod.audio_packs.SOURCE_PREFIX,
        storage_mod.audio_packs.PACK_PREFIX,
        storage_mod.audio_packs.INDEX_PREFIX,
    )
    names = {f'{p}uid1/day/object' for p in prefixes}
    names.add(f'{storage_mod.audio_packs.INDEX_PREFIX}uid1/captures/receipt.json')
    other = {f'{p}other/day/object' for p in prefixes}
    canonical = _Bucket(names | other)
    monkeypatch.setenv('AUDIO_CANONICAL_PACKING_ENABLED', 'false')
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    monkeypatch.setattr(storage_mod, 'speech_profiles_bucket', None)
    monkeypatch.setattr(storage_mod, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage_mod, 'syncing_local_bucket', None)
    monkeypatch.setattr(storage_mod, 'chat_files_bucket', None)
    monkeypatch.setattr(
        storage_mod, '_get_storage_client', lambda: _Client({'canonical': canonical, 'private': _Bucket(set())})
    )
    assert storage_mod.delete_all_user_storage_objects('uid1', before_page=lambda: None) == 4
    assert canonical.names == other


def test_canonical_bucket_rejects_retained_generations(monkeypatch):
    bucket = _Bucket(set())
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'canonical': bucket}))
    bucket.versioning_enabled = True
    with pytest.raises(RuntimeError, match='versioning off'):
        storage_mod.get_canonical_audio_bucket()
    bucket.versioning_enabled = False
    bucket.soft_delete_policy.retention_duration_seconds = 604800
    with pytest.raises(RuntimeError, match='soft delete off'):
        storage_mod.get_canonical_audio_bucket()


def test_merge_cleanup_preserves_canonical_and_explicit_privacy_calls_erase(monkeypatch):
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    private = _Bucket(set())
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'private': private}))
    monkeypatch.setattr(storage_mod, 'private_cloud_sync_bucket', 'private')
    erased = MagicMock()
    linked = MagicMock()
    monkeypatch.setattr(storage_mod.audio_packs, 'delete_conversation', erased)
    monkeypatch.setattr(storage_mod.audio_packs, 'link_conversations', linked)
    monkeypatch.setattr(storage_mod, 'get_canonical_audio_bucket', lambda: private)

    @contextmanager
    def gate(*args, **kwargs):
        yield

    monkeypatch.setattr(storage_mod, 'destructive_operation_gate', gate)
    storage_mod.delete_conversation_audio_files('u', 'c')
    erased.assert_not_called()
    storage_mod.delete_conversation_audio_files('u', 'c', merged_into='merged')
    linked.assert_called_once_with(private, 'u', ['c'], 'merged')
    erased.assert_not_called()
    storage_mod.delete_privacy_conversation_audio('u', 'merged')
    erased.assert_called_once_with(private, 'u', 'merged')


def test_conversation_purge_attempts_other_prefixes_when_some_generations_are_protected(monkeypatch):
    protected = {'chunks/u/c/held', 'raw-live/u/c/held'}
    other = 'playback/u/c/deletable'
    wal = 'record-wal/u/c/original'
    private = _Bucket(protected | {other, wal})
    private.name = 'private'
    delete = _Blob.delete

    def delete_with_hold(blob):
        if blob.name in protected:
            raise Forbidden('protected', errors=[{'reason': 'objectUnderActiveHold'}])
        delete(blob)

    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'private': private}))
    monkeypatch.setattr(storage_mod, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage_mod, 'destructive_operation_gate', lambda *_a, **_kw: nullcontext())
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.setattr(_Blob, 'generation', 1, raising=False)
    monkeypatch.setattr(_Blob, 'delete', delete_with_hold)

    for _ in range(2):
        with pytest.raises(account_deletion_operational_holds.StoragePrefixPurgeBlocked) as error:
            storage_mod.delete_privacy_conversation_audio('u', 'c')
        assert error.value.objects == {('private', name, 1): 'objectUnderActiveHold' for name in protected}
        assert private.names == protected | {wal}


def _prepare_playback(monkeypatch):
    private = _Bucket(set())
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client({'private': private}))
    monkeypatch.setattr(storage_mod, 'private_cloud_sync_bucket', 'private')

    @contextmanager
    def gate(*args, **kwargs):
        yield

    monkeypatch.setattr(storage_mod, 'owner_storage_write_gate', gate)
    return private


def test_canonical_bucket_policy_cached_until_expiry(monkeypatch):
    bucket = _Bucket(set())
    bucket.reload = MagicMock()
    client = _Client({'canonical': bucket})
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage_mod, '_canonical_bucket_cache', None)
    now = [100]
    monkeypatch.setattr(storage_mod.time, 'monotonic', lambda: now[0])
    assert storage_mod.get_canonical_audio_bucket() is bucket
    assert storage_mod.get_canonical_audio_bucket() is bucket
    bucket.reload.assert_called_once()
    now[0] += 301
    storage_mod.get_canonical_audio_bucket()
    assert bucket.reload.call_count == 2


def test_privacy_erases_snapshotted_bridge_donors_only_at_explicit_boundary(monkeypatch):
    private = _prepare_playback(monkeypatch)
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    monkeypatch.setattr(storage_mod, 'get_canonical_audio_bucket', lambda: private)
    erased = MagicMock()
    monkeypatch.setattr(storage_mod.audio_packs, 'delete_conversation', erased)
    # A listed source that moved to another living conversation is not this one's to erase.
    monkeypatch.setattr('database.merged_sources.claim', lambda uid, cid, listed: sorted({*listed} - {'moved'}))

    @contextmanager
    def gate(*args, **kwargs):
        yield

    monkeypatch.setattr(storage_mod, 'destructive_operation_gate', gate)
    storage_mod.delete_privacy_conversation_audio('u', 'survivor', source_ids=['donor', 'donor', 'moved'])
    assert erased.call_count == 2
    assert {call.args for call in erased.call_args_list} == {(private, 'u', 'survivor'), (private, 'u', 'donor')}

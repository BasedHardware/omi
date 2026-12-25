"""Without BUCKET_PRIVATE_CLOUD_SYNC nothing falls back to a named bucket, and no erasure reports success."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

from google.auth.credentials import AnonymousCredentials
from google.cloud import storage as gcs
import pytest

from config import audio_archive, record_seal_repair, record_wal_storage
from config.record_wal_storage import PrivateArchiveBucketUnset
from diarizer import batch_pipeline_runtime
from services.users import account_deletion_recheck as recheck
from tests.unit.test_owner_storage_purge_and_gate import _Bucket, _Client
from utils.batch_pipeline import record_seal_sweeper, record_wal_erasure
from utils.other import storage

WAL_ENTRY = {'file_id': 'file', 'name': 'recording.bin', 'size': 2, 'codec': 'pcm16'}


@pytest.fixture(params=[None, '', ' '])
def unset(monkeypatch, request):
    if request.param is None:
        monkeypatch.delenv('BUCKET_PRIVATE_CLOUD_SYNC', raising=False)
    else:
        monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', request.param)
    for name in ('BUCKET_AUDIO_DERIVED', 'BUCKET_CANONICAL_AUDIO', 'BUCKET_AUDIO_CANONICAL_REGIONAL'):
        monkeypatch.delenv(name, raising=False)
    # The same expression runs when the module is imported.
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', record_wal_storage.private_archive_bucket())


@pytest.fixture
def offline_gcs(monkeypatch):
    """A real client whose transport records every request instead of sending it."""
    session = Mock()
    session.request.side_effect = AssertionError('no bucket may be called')
    client = gcs.Client(project='synthetic', credentials=AnonymousCredentials(), _http=session)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    yield client
    session.request.assert_not_called()


def test_unset_has_no_default_bucket(unset):
    assert storage.private_cloud_sync_bucket is None
    assert record_wal_storage.private_archive_bucket() is None
    assert record_wal_storage.canonical_regional_bucket() == ''
    assert record_wal_storage.configured_archive_buckets() == ()


@pytest.mark.parametrize(
    'save',
    [
        lambda: storage.upload_audio_chunk(b'\0\0', 'owner', 'record', 1.0, data_protection_level='enhanced'),
        lambda: storage.upload_audio_chunks_batch(
            [{'data': b'\0\0', 'timestamp': 1.0}], 'owner', 'record', data_protection_level='enhanced'
        ),
        lambda: storage.archive_record_wal_bytes('owner', 'record', b'\0\0', WAL_ENTRY, 'enhanced'),
    ],
)
def test_unset_saving_fails_without_a_bucket_call(unset, offline_gcs, save):
    with pytest.raises(PrivateArchiveBucketUnset, match='BUCKET_PRIVATE_CLOUD_SYNC is not configured'):
        save()


@pytest.mark.parametrize(
    'read',
    [
        lambda: storage.list_audio_chunks('owner', 'record'),
        lambda: storage.list_audio_chunks('owner', 'record', require_archive=True),
        lambda: storage.download_speaker_embedding_cache('owner', 'record'),
    ],
)
def test_unset_reading_fails_locally_instead_of_looking_empty(unset, offline_gcs, read):
    with pytest.raises(ValueError, match='without bucket name'):
        read()


@pytest.mark.parametrize(
    'playback',
    [
        lambda: storage.get_or_create_merged_audio('owner', 'record', 'file', [1.0], bytes),
        lambda: storage.get_merged_audio_signed_url('owner', 'record', 'file'),
        lambda: storage.delete_cached_merged_audio('owner', 'record'),
        lambda: storage.download_legacy_merged_wav('owner', 'record', 'file'),
        lambda: storage.get_playback_artifact_signed_url('owner', 'record', 'file'),
        lambda: storage.mark_playback_unavailable('owner', 'record', 'file', 'chunks_missing'),
        lambda: storage.get_conversation_playback_signed_url('owner', 'record'),
        lambda: storage.mark_conversation_playback_unavailable('owner', 'record', 'print', 'chunks_missing'),
    ],
)
def test_unset_playback_is_not_answered_from_the_derived_bucket(monkeypatch, unset, offline_gcs, playback):
    monkeypatch.setenv('BUCKET_AUDIO_DERIVED', 'derived')
    monkeypatch.setenv('AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED', 'true')
    monkeypatch.setenv('AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT', '100')
    assert audio_archive.regional_bucket('owner', None) == 'derived'
    with pytest.raises(PrivateArchiveBucketUnset):
        playback()


@pytest.mark.parametrize(
    'erase',
    [
        lambda: storage.delete_conversation_audio_files('owner', 'record'),
        lambda: storage.delete_privacy_conversation_audio('owner', 'record'),
        lambda: storage.delete_audio_chunks('owner', 'record', [1.0]),
        lambda: storage.delete_conversation_chunks('owner', 'record'),
        lambda: storage.count_retained_raw_conversation_objects('owner', 'record'),
        lambda: storage.delete_owner_prompt_embedding_cache('owner', 'record'),
        lambda: record_wal_erasure.purge_record_wal_owner('owner'),
        lambda: record_wal_erasure.purge_record_wal_owner('owner', 'record'),
    ],
)
def test_unset_erasure_never_reports_success(monkeypatch, unset, offline_gcs, erase):
    monkeypatch.setattr(storage, 'audio_purge_gate', lambda _uid: nullcontext())
    monkeypatch.setattr(storage, 'delegated_audio_prefixes', lambda _uid: nullcontext())
    monkeypatch.setattr(record_wal_erasure, 'create_storage_client', lambda: offline_gcs)
    with pytest.raises(PrivateArchiveBucketUnset):
        erase()


def _wipe_stores(monkeypatch, buckets):
    monkeypatch.setattr(storage, '_get_storage_client', lambda: _Client(buckets))
    monkeypatch.setattr(storage, 'owner_storage_targets', lambda uid: [
        (storage.private_cloud_sync_bucket, (f'chunks/{uid}/',)),
        ('chat', (f'{uid}/',)),
    ])  # fmt: skip
    for name in ('OMI_ENV_STAGE', 'PROVIDER_MODE', 'BUCKET_CANONICAL_AUDIO'):
        monkeypatch.delenv(name, raising=False)


def test_unset_account_wipe_sweeps_the_other_stores_then_stays_incomplete(monkeypatch, unset):
    chat = _Bucket({'owner/a.txt', 'other/b.txt'})
    _wipe_stores(monkeypatch, {'chat': chat})
    with pytest.raises(PrivateArchiveBucketUnset):
        storage.delete_all_user_storage_objects('owner')
    assert chat.names == {'other/b.txt'}


def test_set_account_wipe_is_unchanged(monkeypatch):
    buckets = {'chat': _Bucket({'owner/a.txt'}), 'private': _Bucket({'chunks/owner/c.opus', 'chunks/other/c.opus'})}
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    _wipe_stores(monkeypatch, buckets)
    assert storage.delete_all_user_storage_objects('owner') == 2
    assert buckets['private'].names == {'chunks/other/c.opus'}


@pytest.mark.parametrize('bucket, unreadable', [(None, ['gcs:private_audio:not_configured']), ('private', [])])
def test_deletion_recheck_is_not_clean_without_the_bucket(monkeypatch, bucket, unreadable):
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace())
    for name in ('OMI_ENV_STAGE', 'PROVIDER_MODE'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(recheck, '_storage_targets', lambda *_a, **_kw: [])
    assert recheck._check_storage('owner', include_expiring=False) == ([], [], unreadable)


def test_repair_runtime_refuses_to_start_without_the_bucket(monkeypatch, unset):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    with pytest.raises(PrivateArchiveBucketUnset):
        record_seal_repair.require_runtime()


def test_sweeper_refuses_to_run_without_the_bucket(monkeypatch, unset):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    for name in ('FIRESTORE_EMULATOR_HOST', 'RECORD_SEAL_SWEEPER_ENABLED'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('RECORD_SEAL_SWEEPER_MODE', 'read-after-the-bucket-check')
    with pytest.raises(PrivateArchiveBucketUnset):
        record_seal_sweeper.run()
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'configured-bucket')
    with pytest.raises(ValueError, match='invalid sweep mode'):
        record_seal_sweeper.run()


def test_batch_worker_refuses_to_start_without_the_bucket(monkeypatch, unset):
    class Started(Exception):
        """The worker got past its start checks."""

    monkeypatch.setenv('BATCH_PIPELINE_WORKER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_PROCESSES', '1')
    monkeypatch.setenv('BATCH_PIPELINE_NAMESPACE', 'batch_pipeline_prod')
    monkeypatch.setenv('BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED', 'false')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('OMI_FIRESTORE_DATA_PLANE_PROJECT', 'synthetic')
    for name in (batch_pipeline_runtime.PROCESS_INDEX_ENV, batch_pipeline_runtime.LIVE_EMBEDDING_PORT_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(batch_pipeline_runtime, 'create_storage_client', Mock(side_effect=Started))
    with pytest.raises(PrivateArchiveBucketUnset):
        batch_pipeline_runtime.main()
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'configured-bucket')
    with pytest.raises(Started):
        batch_pipeline_runtime.main()


def test_set_name_is_used_as_configured(monkeypatch):
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'configured-bucket')
    monkeypatch.delenv('BUCKET_AUDIO_CANONICAL_REGIONAL', raising=False)
    assert record_wal_storage.required_private_archive_bucket() == 'configured-bucket'
    assert record_wal_storage.canonical_archive_buckets() == ('configured-bucket',)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', record_wal_storage.private_archive_bucket())
    monkeypatch.setattr(storage, '_get_storage_client', lambda: _Client({'configured-bucket': 'opened'}))
    assert storage.get_private_cloud_sync_bucket() == 'opened'

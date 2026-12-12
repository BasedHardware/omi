import errno
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from utils.other.local_storage import LocalStorageClient, local_storage_root_from_env
from google.api_core.exceptions import PreconditionFailed
from utils.other import local_storage as local_storage_module
from utils.other import storage as storage_helpers


def _configure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    state_root = tmp_path / 'harness'
    storage_root = state_root / 'services' / 'storage'
    monkeypatch.setenv('OMI_HARNESS_STATE_ROOT', str(state_root))
    monkeypatch.setenv('OMI_LOCAL_STORAGE_ROOT', str(storage_root))
    monkeypatch.setenv('OMI_LOCAL_STORAGE_BASE_URL', 'http://127.0.0.1:8000/_local/storage')
    monkeypatch.setenv('FIREBASE_PROJECT_ID', 'demo-omi-local')
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', '127.0.0.1:8085')
    return storage_root


@pytest.mark.skipif(not hasattr(local_storage_module, 'msvcrt'), reason='Windows file locking only')
def test_windows_file_lock_keeps_waiting_after_crt_retry_window(monkeypatch, tmp_path):
    crt = local_storage_module.msvcrt
    lock = Mock(side_effect=[OSError(errno.EDEADLK, 'CRT retry window exhausted'), None])
    monkeypatch.setattr(crt, 'locking', lock)
    with (tmp_path / 'session-state').open('w+') as file:
        local_storage_module._lock_file(file)
        assert lock.call_args_list == [call(file.fileno(), crt.LK_LOCK, 1)] * 2


@pytest.mark.skipif(not hasattr(local_storage_module, 'msvcrt'), reason='Windows file locking only')
def test_windows_file_lock_propagates_permission_errors(monkeypatch, tmp_path):
    lock = Mock(side_effect=[PermissionError(errno.EACCES, 'access denied'), None])
    monkeypatch.setattr(local_storage_module.msvcrt, 'locking', lock)
    with (tmp_path / 'session-state').open('w+') as file, pytest.raises(PermissionError):
        local_storage_module._lock_file(file)
    lock.assert_called_once()


def test_local_storage_round_trip_and_http_url(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    storage_root = _configure(monkeypatch, tmp_path)
    client = LocalStorageClient.from_env()
    assert client is not None

    blob = client.bucket('speech-profiles').blob('user-1/speech profile.wav')
    blob.upload_from_string(b'voice-bytes', content_type='audio/wav')

    assert blob.download_as_bytes() == b'voice-bytes'
    assert blob.size == len(b'voice-bytes')
    assert blob.generate_signed_url() == (
        'http://127.0.0.1:8000/_local/storage/speech-profiles/user-1/speech%20profile.wav'
    )
    assert (storage_root / 'speech-profiles' / 'user-1' / 'speech profile.wav').read_bytes() == b'voice-bytes'


def test_local_archive_create_only_metadata_and_generation_survive_client_restart(monkeypatch, tmp_path):
    root = _configure(monkeypatch, tmp_path)
    client = LocalStorageClient(root)
    blob = client.bucket('audio').blob('raw-live/owner/frame.bin')
    blob.metadata = {'sha256': 'fixture-digest', 'codec': 'pcm16'}
    blob.upload_from_string(b'\x01\x00', if_generation_match=0)
    generation = blob.generation
    restarted = LocalStorageClient(root).bucket('audio')
    pinned = restarted.blob(blob.name, generation=generation)
    pinned.reload()
    assert pinned.metadata == {'sha256': 'fixture-digest', 'codec': 'pcm16'}
    assert pinned.download_as_bytes(if_generation_match=generation) == b'\x01\x00'
    assert [item.name for item in restarted.list_blobs('raw-live/owner/')] == [blob.name]
    with pytest.raises(PreconditionFailed):
        restarted.blob(blob.name).upload_from_string(b'other', if_generation_match=0)
    with pytest.raises(PreconditionFailed):
        restarted.blob(blob.name, generation=generation + 1).download_as_bytes()


def test_production_storage_helper_returns_reachable_local_url(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    source = tmp_path / 'profile.wav'
    source.write_bytes(b'profile-audio')
    monkeypatch.setattr(storage_helpers, 'storage_client', None)
    monkeypatch.setattr(storage_helpers, 'speech_profiles_bucket', 'speech-profiles')

    url = storage_helpers.upload_profile_audio(str(source), 'user-1')

    assert url == 'http://127.0.0.1:8000/_local/storage/speech-profiles/user-1/speech_profile.wav'
    assert (tmp_path / 'harness/services/storage/speech-profiles/user-1/speech_profile.wav').read_bytes() == (
        b'profile-audio'
    )


def test_static_production_url_does_not_resolve_cloud_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('OMI_LOCAL_STORAGE_ROOT', raising=False)
    monkeypatch.setattr(storage_helpers, 'app_thumbnails_bucket', 'app-thumbnails')
    monkeypatch.setattr(
        storage_helpers,
        '_get_storage_client',
        lambda: pytest.fail('static URL generation must not construct a credentialed storage client'),
    )

    assert storage_helpers.get_app_thumbnail_url('thumbnail-1') == (
        'https://storage.googleapis.com/app-thumbnails/thumbnail-1.jpg'
    )


def test_local_storage_supports_streaming_copy_and_listing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    client = LocalStorageClient.from_env()
    assert client is not None
    source_bucket = client.bucket('sync-temporal')
    source = source_bucket.blob('user/chunk.bin')
    with source.open('wb') as handle:
        handle.write(b'chunk')

    destination_bucket = client.bucket('omi-private-cloud-sync')
    copied = source_bucket.copy_blob(source, destination_bucket, 'user/archive/chunk.bin')

    assert copied.download_as_bytes() == b'chunk'
    assert [blob.name for blob in destination_bucket.list_blobs(prefix='user/')] == ['user/archive/chunk.bin']


def test_local_storage_conditional_copy_matches_the_sync_bridge_contract(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The sync bridge copies donor audio with GCS's conditional-copy arguments."""
    _configure(monkeypatch, tmp_path)
    client = LocalStorageClient.from_env()
    assert client is not None
    bucket = client.bucket('omi-private-cloud-sync')
    source = bucket.blob('user/donor/chunk.bin')
    with source.open('wb') as handle:
        handle.write(b'chunk')

    assert bucket.get_blob('user/target/chunk.bin', retry=None) is None
    # Generation 0 means create-only, exactly as the bridge sends it.
    copied = bucket.copy_blob(source, bucket, 'user/target/chunk.bin', if_generation_match=0, retry=None)
    assert copied.download_as_bytes() == b'chunk'
    winner = bucket.get_blob('user/target/chunk.bin', retry=None)
    assert winner is not None and winner.crc32c == source.crc32c

    with pytest.raises(PreconditionFailed):
        bucket.copy_blob(source, bucket, 'user/target/chunk.bin', if_generation_match=0, retry=None)
    # Replacing exactly the listed version is allowed; a stale generation is not.
    bucket.copy_blob(source, bucket, 'user/target/chunk.bin', if_generation_match=winner.generation, retry=None)
    with pytest.raises(PreconditionFailed):
        bucket.copy_blob(source, bucket, 'user/target/chunk.bin', if_generation_match=1, retry=None)


def test_local_storage_rejects_non_harness_and_traversal_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    storage_root = _configure(monkeypatch, tmp_path)
    monkeypatch.setenv('OMI_LOCAL_STORAGE_ROOT', str(tmp_path / 'outside'))
    with pytest.raises(RuntimeError, match='must be a child'):
        local_storage_root_from_env()

    monkeypatch.setenv('OMI_LOCAL_STORAGE_ROOT', str(storage_root))
    client = LocalStorageClient.from_env()
    assert client is not None
    with pytest.raises(ValueError, match='Unsafe'):
        client.bucket('speech-profiles').blob('../escape')


def test_local_download_refuses_destination_outside_owned_roots(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr('utils.other.owned_paths.tempfile.gettempdir', lambda: str(tmp_path / 'system-temp'))
    client = LocalStorageClient.from_env()
    blob = client.bucket('profiles').blob('user.wav')
    blob.upload_from_string(b'profile')
    with pytest.raises(ValueError, match='outside owned scratch'):
        blob.download_to_filename(str(tmp_path / 'private.wav'))
    assert not (tmp_path / 'private.wav').exists()
    destination = tmp_path / 'harness/export/profile.wav'
    blob.download_to_filename(str(destination))
    assert destination.read_bytes() == b'profile'


def test_local_upload_refuses_source_outside_owned_roots(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr('utils.other.owned_paths.tempfile.gettempdir', lambda: str(tmp_path / 'system-temp'))
    source = tmp_path / 'private.wav'
    source.write_bytes(b'private')
    client = LocalStorageClient.from_env()
    blob = client.bucket('profiles').blob('user.wav')
    with pytest.raises(ValueError, match='outside owned scratch'):
        blob.upload_from_filename(str(source))
    assert not blob.exists()
    allowed = tmp_path / 'harness/profile.wav'
    allowed.write_bytes(b'profile')
    blob.upload_from_filename(str(allowed))
    assert blob.download_as_bytes() == b'profile'


@pytest.mark.parametrize('finish', [True, False])
def test_resumable_session_survives_client_restart_and_is_terminal(tmp_path, finish):
    client = LocalStorageClient(tmp_path)
    blob = client.bucket('lake').blob('owner/transcript')
    blob.metadata = {'stamp': 'original'}
    uri = blob.create_resumable_upload_session(
        content_type='application/octet-stream', size=7, if_generation_match=0, timeout=(1, 1), retry=None
    )
    assert not blob.exists()
    status_headers = {'Content-Length': '0', 'Content-Range': 'bytes */*'}
    restarted = LocalStorageClient(tmp_path)
    assert restarted._http.request('PUT', uri, headers=status_headers).status_code == 308
    if finish:
        blob.metadata = {'stamp': 'changed after initiation'}
        assert restarted._http.request('PUT', uri, data=b'payload').status_code == 200
        current = restarted.bucket('lake').blob(blob.name)
        current.reload()
        assert current.metadata == {'stamp': 'original'}
        assert current.download_as_bytes() == b'payload'
        current.delete()
    for _ in range(2):
        restarted._http.request('DELETE', uri)
        assert restarted._http.request('PUT', uri, headers=status_headers).status_code == (200 if finish else 499)
        assert 400 <= restarted._http.request('PUT', uri, data=b'payload').status_code < 500
        assert not blob.exists()
    assert not list(restarted.bucket('lake').list_blobs())


def test_two_sessions_finalize_with_generation_zero_precondition(tmp_path):
    client = LocalStorageClient(tmp_path)
    blob = client.bucket('lake').blob('owner/transcript')
    kwargs = dict(content_type='application/octet-stream', size=7, if_generation_match=0, timeout=(1, 1), retry=None)
    one = blob.create_resumable_upload_session(**kwargs)
    two = blob.create_resumable_upload_session(**kwargs)
    assert one != two
    assert client._http.request('PUT', one, data=b'payload').status_code == 200
    assert client._http.request('PUT', two, data=b'changed').status_code == 412
    assert blob.download_as_bytes() == b'payload'

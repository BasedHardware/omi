"""GCS request counts and expiry behavior for merged audio."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from utils.other import storage


@pytest.fixture
def cache(monkeypatch):
    client = Mock()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda uid, phase: phase == 'COALESCE')
    return client.bucket.return_value.blob.return_value


@pytest.mark.parametrize('state', ['missing', 'expired', 'valid'])
def test_signed_wav_url_uses_one_metadata_read(cache, monkeypatch, state):
    sign = Mock(return_value='signed')
    monkeypatch.setattr(storage, '_get_signed_url', sign)
    if state == 'missing':
        cache.reload.side_effect = storage.NotFound('missing')
    else:
        expiry = datetime.now(timezone.utc) + timedelta(days=1 if state == 'valid' else -1)
        cache.metadata = {'expires_at': expiry.isoformat()}

    result = storage.get_merged_audio_signed_url('u', 'c', 'f')
    cache.exists.assert_not_called()
    cache.reload.assert_called_once_with()
    if state == 'valid':
        sign.assert_called_once_with(cache, 60)
        assert result == 'signed'
    else:
        sign.assert_not_called()
        assert result is None


def test_valid_wav_is_read_once_without_rebuilding(cache):
    cache.metadata = {'expires_at': (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}
    cache.download_as_bytes.return_value = b'wav'
    assert storage.get_or_create_merged_audio('u', 'c', 'f', [1.0], bytes) == (b'wav', True)
    cache.exists.assert_not_called()
    cache.reload.assert_called_once_with()
    cache.delete.assert_not_called()


@pytest.mark.parametrize('state', ['missing', 'expired', 'unversioned', 'gone', 'replaced'])
def test_wav_rebuild_only_deletes_expired_generation_and_stamps_expiry(cache, monkeypatch, state):
    cache.generation = None if state == 'unversioned' else 7
    cache.metadata = {'expires_at': (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()}
    if state == 'missing':
        cache.reload.side_effect = storage.NotFound('missing')
    elif state == 'gone':
        cache.delete.side_effect = storage.NotFound('gone')
    elif state == 'replaced':
        cache.delete.side_effect = storage.PreconditionFailed('replaced')

    def merge(*args, **kwargs):
        if state in ('missing', 'unversioned'):
            cache.delete.assert_not_called()
        else:
            cache.delete.assert_called_once_with(if_generation_match=7)
        return b'pcm'

    monkeypatch.setattr(storage, 'download_audio_chunks_and_merge', merge)
    stamps = []
    cache.upload_from_string.side_effect = lambda *a, **kw: stamps.append((cache.custom_time, cache.metadata))
    before = datetime.now(timezone.utc) + timedelta(days=3)
    assert storage.get_or_create_merged_audio('u', 'c', 'f', [1.0], lambda pcm: b'wav') == (b'wav', False)
    cache.exists.assert_not_called()
    cache.reload.assert_called_once_with()
    cache.upload_from_string.assert_called_once_with(b'wav', content_type='audio/wav')
    [(custom_time, metadata)] = stamps
    assert before <= custom_time <= datetime.now(timezone.utc) + timedelta(days=3)
    assert custom_time.isoformat() == metadata['expires_at']


def test_merge_only_downloads_listed_extensions(cache):
    path = 'chunks/u/c/1.000.bin'
    load = Mock(return_value=b'\x01\x00')
    listed = [{'path': path, 'timestamp': 1.0}]
    assert (
        storage.download_audio_chunks_and_merge('u', 'c', [1.0], listed_chunks=listed, chunk_loader=load) == b'\x01\x00'
    )
    load.assert_called_once_with(path)
    with pytest.raises(FileNotFoundError):
        storage.download_audio_chunks_and_merge('u', 'c', [2.0], listed_chunks=[], chunk_loader=load)
    load.assert_called_once_with(path)

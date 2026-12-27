"""Stamped playback failures report a single cause without exposing the source."""

from unittest.mock import Mock, call

import pytest
from google.api_core.exceptions import NotFound, PreconditionFailed, ServiceUnavailable

from utils.other import storage

MESSAGE = 'stamped playback source could not be read'
PREFIX = 'chunks/private-owner/private-conversation/'


@pytest.fixture
def bucket(monkeypatch):
    client = Mock()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda *_: False)
    return client.bucket.return_value


def merge(*paths):
    listing = [dict(timestamp=1000.0, path=path, generation='7', is_batch='1000-1001' in path) for path in paths]
    return storage.download_audio_chunks_and_merge(
        'private-owner', 'private-conversation', [1000.0], listed_chunks=listing, strict_sources=True
    )


@pytest.mark.parametrize(
    'error,cause',
    [
        (NotFound('missing'), 'not_found'),
        (PreconditionFailed('replaced'), 'generation_changed'),
        (ServiceUnavailable('busy'), 'storage_error'),
    ],
)
def test_stamped_storage_failure(bucket, caplog, error, cause):
    bucket.blob.return_value.download_as_bytes.side_effect = error
    with pytest.raises(RuntimeError, match=f'^{MESSAGE}$'):
        merge(PREFIX + '1000.000.bin')
    assert caplog.messages == [f'{MESSAGE} cause={cause}']


def test_stamped_decode_failure(bucket, monkeypatch, caplog):
    bucket.blob.return_value.download_as_bytes.return_value = b'bad opus'
    monkeypatch.setattr(storage, 'decode_opus_to_pcm', Mock(side_effect=ValueError('invalid audio')))
    with pytest.raises(RuntimeError, match=f'^{MESSAGE}$'):
        merge(PREFIX + '1000.000.opus')
    assert [r.message for r in caplog.records if r.name == storage.logger.name] == [f'{MESSAGE} cause=decode_failed']


def test_missing_preferred_format_still_reads_each_stamped_object_once_in_order(bucket, caplog):
    opus, pcm = PREFIX + '1000.000.opus', PREFIX + '1000.000.bin'
    bucket.blob.return_value.download_as_bytes.side_effect = [NotFound('missing'), b'\x01\x00']
    assert merge(pcm, opus) == b'\x01\x00'
    assert bucket.mock_calls == [
        call.blob(opus),
        call.blob().download_as_bytes(if_generation_match='7'),
        call.blob(pcm),
        call.blob().download_as_bytes(if_generation_match='7'),
    ]
    assert MESSAGE not in caplog.text


def test_stamped_batch_error_does_not_log_source_or_exception(bucket, caplog):
    path = PREFIX + '1000-1001.batch'
    bucket.blob.return_value.download_as_bytes.side_effect = ServiceUnavailable(
        f'private detail gs://secret-bucket/{path}'
    )
    with pytest.raises(RuntimeError, match=f'^{MESSAGE}$'):
        merge(path)
    assert caplog.messages == [f'{MESSAGE} cause=storage_error']
    for detail in ('private-owner', 'private-conversation', '1000-1001', 'secret-bucket', 'private detail'):
        assert detail not in caplog.text


@pytest.mark.parametrize(
    'error,cause',
    [
        (NotFound('missing'), 'not_found'),
        (PreconditionFailed('replaced'), 'generation_changed'),
        (TimeoutError('busy'), 'storage_error'),
        (ValueError('invalid frame'), 'decode_failed'),
    ],
)
def test_stamped_raw_pack_preserves_failure_cause(bucket, monkeypatch, caplog, error, cause):
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda *_: True)
    read = Mock(side_effect=error)
    monkeypatch.setattr(storage, 'read_pack', read)
    with pytest.raises(RuntimeError, match=f'^{MESSAGE}$'):
        merge('raw-live/private-owner/private-conversation/pack')
    read.assert_called_once()
    assert caplog.messages == [f'{MESSAGE} cause={cause}']

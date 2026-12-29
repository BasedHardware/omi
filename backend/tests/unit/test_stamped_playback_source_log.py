"""A failed playback build says which piece could not be read and why, and nothing that leads to the recording."""

import hashlib
import threading
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import (
    DeadlineExceeded,
    Forbidden,
    NotFound,
    PreconditionFailed,
    RetryError,
    ServiceUnavailable,
)
from requests.exceptions import ConnectionError as RequestsConnectionError, ReadTimeout

from utils import encryption
from utils.other import raw_audio_read, storage
from utils.other.audio_raw_read_metrics import (
    ChecksumMismatch,
    CoverageMismatch,
    DecodeError,
    DecryptError,
    GenerationMismatch,
    RouteMismatch,
)

MESSAGE = 'stamped playback source could not be read'
PREFIX = 'chunks/private-owner/private-conversation/'
RAW = 'raw-live/private-owner/private-conversation/'
PRIVATE = ('private-owner', 'private-conversation', '1000', '1060', 'chunks/', 'raw-live', 'secret', 'gs://')


class Bucket:
    """Each stored object by its path: its bytes, or the error of a read."""

    name = 'live'

    def __init__(self):
        self.objects, self.reads = {}, []

    def blob(self, path, generation=None):
        def read(**options):
            self.reads.append((path, options.get('if_generation_match')))
            found = self.objects.get(path, NotFound(f'gs://secret-bucket/{path}'))
            if callable(found):
                found = found()
            if isinstance(found, Exception):
                raise found
            return found

        return Mock(download_as_bytes=read, metadata={}, generation=generation)


@pytest.fixture
def bucket(monkeypatch):
    bucket = Bucket()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: Mock(bucket=lambda _name: bucket))
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda *_: False)
    return bucket


def listed(path, timestamp=1000.0, **fields):
    return dict(timestamp=timestamp, path=path, generation='7', is_batch='.batch' in path, **fields)


def merge(*chunks):
    chunks = [listed(chunk) if isinstance(chunk, str) else chunk for chunk in chunks]
    times = sorted({chunk['timestamp'] for chunk in chunks})
    return storage.download_audio_chunks_and_merge(
        'private-owner', 'private-conversation', times, listed_chunks=chunks, strict_sources=True
    )


def refused(caplog, *chunks):
    """What the build of these chunks logs, once it is refused."""
    caplog.clear()
    with pytest.raises(RuntimeError, match=f'^{MESSAGE}$'):
        merge(*chunks)
    (line,) = [record.message for record in caplog.records if record.message.startswith(MESSAGE)]
    assert not [word for word in PRIVATE if word in caplog.text]
    return line.removeprefix(MESSAGE + ' ')


STORAGE = [
    (NotFound('secret'), 'not_found'),
    (PreconditionFailed('secret'), 'generation_changed'),
    (DeadlineExceeded('secret'), 'timeout'),
    (RetryError('secret', cause=None), 'timeout'),
    (ReadTimeout('secret'), 'timeout'),
    (TimeoutError('secret'), 'timeout'),
    (ServiceUnavailable('secret'), 'storage_error'),
    (Forbidden('secret'), 'storage_error'),
    (RequestsConnectionError('secret'), 'storage_error'),
    (RuntimeError('secret'), 'other'),
]


@pytest.mark.parametrize('path', [PREFIX + '1000.000.bin', PREFIX + '1000.000-1060.000.batch.enc'])
@pytest.mark.parametrize('error, cause', STORAGE)
def test_a_read_that_storage_refuses(bucket, caplog, path, error, cause):
    bucket.objects[path] = error
    assert refused(caplog, path) == f'failed=1 of=1 pieces=1:{cause}'
    assert bucket.reads == [(path, '7')], 'the chosen version is asked for once'


@pytest.mark.parametrize(
    'path, cause',
    [
        (PREFIX + '1000.000.opus', 'decode_error'),
        (PREFIX + '1000.000.enc', 'decrypt_error'),
        (PREFIX + '1000.000-1060.000.batch.enc', 'decrypt_error'),
    ],
)
def test_stored_bytes_that_are_no_sound(bucket, monkeypatch, caplog, path, cause):
    monkeypatch.setattr(storage, 'decode_opus_to_pcm', Mock(side_effect=ValueError('secret')))
    monkeypatch.setattr(encryption, 'decrypt_audio_file', Mock(side_effect=ValueError('secret')))
    bucket.objects[path] = b'bad'
    assert refused(caplog, path) == f'failed=1 of=1 pieces=1:{cause}'


@pytest.mark.parametrize(
    'error, cause',
    [
        *STORAGE,
        (ChecksumMismatch('secret'), 'checksum_mismatch'),
        (CoverageMismatch('secret'), 'coverage_mismatch'),
        (DecryptError('secret'), 'decrypt_error'),
        (DecodeError('secret'), 'decode_error'),
        (RouteMismatch('secret'), 'identity_mismatch'),
        (GenerationMismatch('secret'), 'generation_changed'),
    ],
)
def test_a_live_capture_that_cannot_be_read(bucket, monkeypatch, caplog, error, cause):
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda *_: True)
    read = Mock(side_effect=error)
    monkeypatch.setattr(storage, 'read_pack', read)
    assert refused(caplog, RAW + 'pack') == f'failed=1 of=1 pieces=1:{cause}'
    read.assert_called_once()


def test_a_live_capture_is_not_read_while_that_is_switched_off(bucket, caplog):
    assert refused(caplog, RAW + 'pack') == 'failed=1 of=1 pieces=1:switched_off'


@pytest.mark.parametrize(
    'receipt, cause',
    [
        (dict(path=RAW + 'another', bucket='regional', generation='7'), 'identity_mismatch'),
        (dict(path=RAW + 'pack', bucket='regional', generation='8'), 'generation_changed'),
        (None, 'identity_mismatch'),
    ],
)
def test_a_live_capture_whose_route_does_not_fit(bucket, monkeypatch, caplog, receipt, cause):
    """These end before the read that has a counter of its own."""
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda *_: True)
    monkeypatch.setattr(raw_audio_read, 'canonical_regional_bucket', lambda: bucket.name)
    monkeypatch.setattr(raw_audio_read, 'raw_live_regional_bucket', lambda: None)
    monkeypatch.setattr(raw_audio_read, 'receipt_for_path', lambda *_a, **_k: receipt)
    monkeypatch.setattr(raw_audio_read, 'receipt_bucket', lambda _live, _name: bucket)
    assert refused(caplog, RAW + 'pack') == f'failed=1 of=1 pieces=1:{cause}'
    assert bucket.reads == []


def test_another_stored_format_is_read_when_the_first_is_gone(bucket, monkeypatch, caplog):
    opus, pcm = PREFIX + '1000.000.opus', PREFIX + '1000.000.bin'
    bucket.objects[pcm] = b'\x01\x00'
    assert merge(pcm, opus) == b'\x01\x00'
    assert bucket.reads == [(opus, '7'), (pcm, '7')] and MESSAGE not in caplog.text
    bucket.objects[pcm] = PreconditionFailed('secret')
    assert refused(caplog, pcm, opus) == 'failed=1 of=1 pieces=1:generation_changed'
    monkeypatch.setattr(encryption, 'decrypt_audio_file', Mock(side_effect=ValueError('secret')))
    bucket.objects[PREFIX + '1000.000.enc'] = b'bad'
    parts = PREFIX + '1000.000.opus.enc', PREFIX + '1000.000.enc'
    assert refused(caplog, *parts) == 'failed=1 of=1 pieces=1:decrypt_error', 'the last of its reads'


def test_pieces_are_numbered_by_time_whatever_is_read_first(bucket, monkeypatch, caplog):
    """The batch is the second in time. The last to be read is the first in time, and each keeps its own cause."""
    all_read = storage.wait
    monkeypatch.setattr(storage, 'wait', lambda futures, **_: all_read(futures))
    monkeypatch.setattr(encryption, 'decrypt_audio_file', Mock(side_effect=ValueError('secret')))
    first, batch, fourth = (PREFIX + name for name in ('1000.000.bin', '1010.000-1030.000.batch', '1050.000.enc'))
    later = threading.Event()

    def last():
        assert later.wait(5)
        return NotFound('secret')

    def broken():
        later.set()
        return b'bad'

    bucket.objects = {first: last, batch: b'\x01\x00', PREFIX + '1040.000.bin': b'\x01\x00', fourth: broken}
    chunks = [listed(fourth, 1050.0), listed(PREFIX + '1040.000.bin', 1040.0), listed(first), listed(batch, 1010.0)]
    assert refused(caplog, *chunks) == 'failed=2 of=4 pieces=1:not_found,4:decrypt_error'


def test_a_batch_of_several_parts_is_one_piece_like_a_part_of_its_own(bucket, caplog):
    batch = PREFIX + '1000.000-1002.000.batch'
    chunks = [listed(PREFIX + f'{at:.3f}.bin', at) for at in (1003.0, 1004.0)]
    parts = [b'\x01\x00' * 16000] * 3
    bucket.objects = {batch: b''.join(parts), **{chunk['path']: b'\x02\x00' * 16000 for chunk in chunks}}
    whole = merge(listed(batch), *chunks)
    assert hashlib.sha256(whole).digest() == hashlib.sha256(b''.join(parts) + b'\x02\x00' * 32000).digest()
    bucket.objects[batch] = NotFound('secret')
    assert refused(caplog, listed(batch), *chunks) == 'failed=1 of=3 pieces=1:not_found'


def test_the_line_stays_short_when_nothing_can_be_read(bucket, caplog):
    line = refused(caplog, *[listed(PREFIX + f'{1000 + at:.3f}.bin', 1000.0 + at) for at in range(40)])
    assert line.startswith('failed=40 of=40 pieces=1:not_found,2:not_found,') and line.endswith(',20:not_found')


def test_a_time_that_the_listing_has_no_object_for(bucket, caplog):
    chunk = listed(PREFIX + '1000.000.bin')
    bucket.objects[chunk['path']] = b'\x01\x00'
    with pytest.raises(RuntimeError):
        storage.download_audio_chunks_and_merge('u', 'c', [1000.0, 1060.0], listed_chunks=[chunk], strict_sources=True)
    assert caplog.messages == [f'{MESSAGE} failed=1 of=2 pieces=2:not_listed']


def fragments(path, *samples):
    """Neighbouring parts of one stored pack, each with its own number of samples."""
    at = 0
    for count in samples:
        start = 1000.0 + at / 16000
        span = dict(start=start, end=start + count / 16000, samples=count, sample_rate=16000)
        yield listed(path, start, raw_offset_samples=at, span=span)
        at += count


@pytest.mark.parametrize('stored', [0, 16000, 31999])
def test_a_pack_that_is_too_short_for_its_parts_is_not_called_unlisted(bucket, caplog, stored):
    """It is in the listing and was read, so the line must not say that no object was there."""
    path, single = PREFIX + '1000.000.bin', listed(PREFIX + '1003.000.bin', 1003.0)
    parts = list(fragments(path, 16000, 16000))
    bucket.objects = {path: b'\x01\x00' * 32000, single['path']: b'\x02\x00'}
    assert merge(*parts, single).startswith(b'\x01\x00' * 32000), 'a whole pack is one piece with two parts'
    bucket.objects[path] = b'\x01\x00' * stored
    assert refused(caplog, *parts, single) == 'failed=1 of=2 pieces=1:other'
    bucket.objects[path] = NotFound('secret')
    assert refused(caplog, *parts, single) == 'failed=1 of=2 pieces=1:not_found'


def test_other_builds_keep_their_own_messages(bucket, caplog):
    path = PREFIX + '1000.000.bin'
    with pytest.raises(FileNotFoundError):
        storage.download_audio_chunks_and_merge('u', 'c', [1000.0], listed_chunks=[listed(path)])
    assert MESSAGE not in caplog.text and 'Chunk not found' in caplog.text

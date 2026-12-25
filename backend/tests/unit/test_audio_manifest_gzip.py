"""The custody manifest stored as plain JSON or gzip: both forms read back identically."""

import base64
import gzip
import hashlib
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from config.audio_custody import gzip_manifest
from tests.unit.test_audio_durable_outbox import Blob, remote
from utils import encryption
from utils.batch_pipeline import record_wal_sample
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget
from utils.other import audio_frame_table, audio_outbox, audio_outbox_metrics
from utils.other.audio_manifest_codec import MAX_MANIFEST_BYTES, decode_manifest, encode_manifest

# The Go audio-merge reader runs the same fixture: internal/adapters/playbackworker.
FIXTURE = json.loads(
    (
        Path(__file__).resolve().parents[3] / 'backend-go/internal/adapters/playbackworker/testdata/manifests.json'
    ).read_text()
)
CASES = sorted(FIXTURE['cases'])
PERCENT = 'AUDIO_CUSTODY_MANIFEST_GZIP_PERCENT'


@pytest.fixture
def fixture_secret(monkeypatch):
    monkeypatch.setattr(encryption, 'ENCRYPTION_SECRET', FIXTURE['secret'].encode())
    encryption._DERIVED_KEY_CACHE.clear()
    yield
    encryption._DERIVED_KEY_CACHE.clear()


def commit(protection='standard', **kwargs):
    pcm = base64.b64decode(FIXTURE['pcm'])
    frames = [
        {
            'sequence': i,
            'byte_offset': i * 320,
            'bytes': 320,
            'samples': 160,
            'start': 1000.0 + i,
            'gap_before': bool(i),
            'sha256': hashlib.sha256(pcm[i * 320 : (i + 1) * 320]).hexdigest(),
        }
        for i in range(2)
    ]
    kwargs = {'framed': True, **kwargs}
    return audio_outbox.commit_pcm_window(
        'owner', pcm, 'record', 1000.0, 16000, 'root', 0, frames, data_protection_level=protection, **kwargs
    )


def load(bucket, case):
    objects = []
    for row in case['objects']:
        blob = Blob(row['name'])
        blob.data, blob.generation = base64.b64decode(row['data']), row['generation']
        blob.metadata = dict(row['metadata'])
        blob.stored_metadata = dict(row['metadata'])
        blob.metageneration = 1
        bucket.blobs[blob.name] = blob
        objects.append(blob)
    return objects


@pytest.mark.parametrize('name', CASES)
def test_every_python_reader_accepts_both_forms(remote, fixture_secret, name):
    case = FIXTURE['cases'][name]
    media, manifest = load(remote, case)
    assert ('manifest_encoding' in manifest.metadata) == name.startswith('gzip')
    receipt = audio_outbox.AudioReceipt(**case['receipt'])

    frames, rate = audio_frame_table.receipt_frames(remote, 'owner', case['receipt'])
    assert rate == 16000 and [f['start'] for f in frames] == [1000.0, 1001.0]
    assert audio_frame_table.committed_frames(remote, media, 'owner') == (frames, rate)
    assert audio_outbox.read_pcm('owner', receipt) == base64.b64decode(FIXTURE['pcm'])

    media.metadata['source_layout'] = 'mono'
    budget = ArtifactReadBudget(time.monotonic() + 20, record_wal_sample.MAX_MANIFEST_TOTAL, 14)
    packets = record_wal_sample._manifest(remote, 'owner', 'record', media, manifest, budget, positions=True)
    assert [p.digest for p in packets] == [f['sha256'] for f in frames]
    assert budget.received_bytes == len(manifest.data)  # The read budget still counts stored bytes.


@pytest.mark.parametrize('protection', ['standard', 'enhanced'])
def test_switch_changes_only_the_stored_form(remote, monkeypatch, protection):
    counted = lambda name: (
        audio_outbox_metrics.CUSTODY_MANIFESTS.labels(encoding=name)._value.get(),
        audio_outbox_metrics.CUSTODY_MANIFEST_BYTES.labels(encoding=name, form='plain')._value.get(),
        audio_outbox_metrics.CUSTODY_MANIFEST_BYTES.labels(encoding=name, form='stored')._value.get(),
    )
    stored, plain = {}, {}
    for percent, name in ((None, 'plain'), ('100', 'gzip')):
        remote.blobs.clear()
        monkeypatch.delenv(PERCENT, raising=False)
        if percent:
            monkeypatch.setenv(PERCENT, percent)
        before = counted(name)
        receipt = commit(protection)
        blob = remote.blob(receipt.manifest_path)
        body = encryption.decrypt_audio_file(blob.data, 'owner') if protection == 'enhanced' else blob.data
        plain[name] = gzip.decompress(body) if name == 'gzip' else body
        assert blob.stored_metadata.get('manifest_encoding') == (None if name == 'plain' else 'gzip')
        assert not hasattr(blob, 'content_encoding')
        # The checksum still covers the plain JSON, in the receipt and in metadata.
        assert receipt.manifest_sha256 == hashlib.sha256(plain[name]).hexdigest()
        assert blob.stored_metadata['sha256'] == receipt.manifest_sha256
        assert audio_outbox.read_pcm('owner', receipt) == base64.b64decode(FIXTURE['pcm'])
        after = counted(name)
        assert [b - a for a, b in zip(before, after)] == [1, len(plain[name]), blob.size]
        stored[name] = (receipt, blob.size)
    assert plain['plain'] == plain['gzip'] and stored['plain'][0] == stored['gzip'][0]
    assert stored['gzip'][1] < stored['plain'][1]


@pytest.mark.parametrize('first', ['0', '100'])
def test_retry_across_a_switch_change_keeps_the_first_object_and_receipt(remote, monkeypatch, first):
    monkeypatch.setenv(PERCENT, first)
    receipt = commit()
    original = remote.blob(receipt.manifest_path).data
    monkeypatch.setenv(PERCENT, '0' if first == '100' else '100')
    assert commit() == receipt
    assert remote.blob(receipt.manifest_path).data == original
    assert len(remote.list_blobs('audio-outbox/')) == 1
    assert audio_outbox.read_pcm('owner', receipt)


@pytest.mark.parametrize('value,admitted', [(None, False), ('0', False), ('bad', False), ('101', False), ('100', True)])
def test_percent_defaults_off_and_refuses_invalid_values(monkeypatch, value, admitted):
    monkeypatch.delenv(PERCENT, raising=False)
    if value is not None:
        monkeypatch.setenv(PERCENT, value)
    assert gzip_manifest('owner') is admitted


def test_manifest_past_the_read_bound_falls_back_to_the_plain_form(remote, monkeypatch):
    fallback = MagicMock()
    monkeypatch.setattr(audio_outbox, 'record_fallback', fallback)
    monkeypatch.setattr(audio_outbox, 'MAX_MANIFEST_BYTES', 1)
    monkeypatch.setenv(PERCENT, '100')
    receipt = commit(framed=False)  # Only this form may exceed the bound; framed packs still refuse.
    assert 'manifest_encoding' not in remote.blob(receipt.manifest_path).stored_metadata
    assert fallback.call_args.kwargs['to_mode'] == 'plain_manifest'
    assert audio_outbox.read_pcm('owner', receipt)


def test_oversize_decompression_is_refused_by_every_reader(remote):
    bomb = base64.b64decode(FIXTURE['oversize_gzip'])
    assert len(bomb) < 16 * 1024
    case = FIXTURE['cases']['gzip_standard']
    media, manifest = load(remote, case)
    manifest.data = bomb
    with pytest.raises(ValueError, match='exceeds read bound'):
        audio_frame_table.receipt_frames(remote, 'owner', case['receipt'])
    with pytest.raises(ValueError, match='exceeds read bound'):
        audio_outbox.read_pcm('owner', audio_outbox.AudioReceipt(**case['receipt']))
    media.metadata['source_layout'] = 'mono'
    budget = ArtifactReadBudget(time.monotonic() + 20, record_wal_sample.MAX_MANIFEST_TOTAL, 14)
    with pytest.raises(ValueError, match='exceeds read bound'):
        record_wal_sample._manifest(remote, 'owner', 'record', media, manifest, budget, positions=True)


def test_codec_bound_is_exact_and_damage_is_refused():
    metadata = {'manifest_encoding': 'gzip'}
    exact = b' ' * MAX_MANIFEST_BYTES
    assert decode_manifest(encode_manifest(exact, metadata), metadata) == exact
    encoded = encode_manifest(b'{"a":1}', metadata)
    for damaged in (b'', encoded[:-1], encoded + b'x', encoded + encoded, b'{"a":1}'):
        with pytest.raises(ValueError, match='corrupt'):
            decode_manifest(damaged, metadata)
    with pytest.raises(ValueError, match='unknown'):
        decode_manifest(encoded, {'manifest_encoding': 'zstd'})
    with pytest.raises(ValueError, match='unknown'):
        encode_manifest(b'{}', {'manifest_encoding': 'zstd'})
    assert decode_manifest(b'{"a":1}', {}) == decode_manifest(b'{"a":1}', None) == b'{"a":1}'


def test_sixty_second_pack_compresses_quickly_and_well():
    digest = lambda i: hashlib.sha256(str(i).encode()).hexdigest()
    source = {'capture_root': '00000000-0000-4000-8000-000000000001', 'clock_epoch': 1}
    frames = [
        {
            'sequence': i,
            'byte_offset': i * 84,
            'bytes': 84,
            'start': 1_700_000_000.123 + i * 0.02,
            'samples': 320,
            'gap_before': False,
            'sha256': digest(i),
            'source': {**source, 'source_frame': i},
        }
        for i in range(3000)
    ]
    payload = json.dumps({'frames': frames}, sort_keys=True, separators=(',', ':')).encode()
    elapsed = []
    for _ in range(5):
        started = time.thread_time()
        encoded = encode_manifest(payload, {'manifest_encoding': 'gzip'})
        elapsed.append(time.thread_time() - started)
    assert len(encoded) < len(payload) * 0.3
    # About 10 ms of CPU locally; the margin absorbs slow shared runners.
    assert min(elapsed) < 0.25

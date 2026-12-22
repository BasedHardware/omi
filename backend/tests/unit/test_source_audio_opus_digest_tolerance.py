import ast
import hashlib
import json
import logging
from pathlib import Path
import struct
from unittest.mock import Mock
import urllib.request

import numpy as np
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from prometheus_client import CollectorRegistry
import pytest

from diarizer import batch_pipeline_runtime
from diarizer.batch_pipeline import PipelineWorker
from tests.unit.test_batch_pipeline_worker import Words, setup_worker
from utils.batch_pipeline import live, source_audio, worker_metrics
from utils.batch_pipeline.contracts import FailedWork, Priority, ValidationFailureWork, WorkItem
from utils.batch_pipeline.source_audio import (
    InvalidRetainedManifest,
    MAGIC,
    RetainedPcmDigestChanged,
    decode_source,
    fetch_decode_failure_reason,
    materialize,
)
from utils.metrics import OMI_FALLBACK_TOTAL
from utils.observability.reasons import FetchDecodeFailureReason
from utils.other.audio_opus import _get_opuslib, encode_pcm_to_opus  # type: ignore[reportPrivateUsage]
from utils.other.raw_audio import WAL_FORMAT

try:
    encode_pcm_to_opus(b'\x00' * 640)
    _HAS_LIBOPUS = True
except Exception:
    _HAS_LIBOPUS = False


def _counter_value(counter, *labels, **kwlabels) -> float:
    child = counter.labels(**kwlabels) if kwlabels else counter.labels(*labels)
    return float(child._value.get())


def _wal_pack(packets: list[bytes]) -> bytes:
    return b''.join(struct.pack('<I', len(pkt)) + pkt for pkt in packets)


def _opus_packets_from_pcm(pcm: bytes, sample_rate: int = 16000, channels: int = 1) -> list[bytes]:
    opus = _get_opuslib()
    encoder = opus.Encoder(sample_rate, channels, opus.APPLICATION_VOIP)
    frame_samples = sample_rate * 20 // 1000
    frame_bytes = frame_samples * channels * 2
    packets = []
    for offset in range(0, len(pcm), frame_bytes):
        chunk = pcm[offset : offset + frame_bytes]
        if len(chunk) < frame_bytes:
            chunk = chunk + b'\x00' * (frame_bytes - len(chunk))
        packets.append(encoder.encode(chunk, frame_samples))
    return packets


def _build_manifest(
    *,
    owner_id: str = 'uid-1',
    conversation_id: str = 'conv-1',
    capture_at: float = 100.0,
    path: str = 'raw-live/uid-1/conv-1/100.wal',
    pcm_sha256: str = '0' * 64,
    frames: int = 960,
    extra_ref: dict | None = None,
) -> bytes:
    ref = {
        'bucket': 'omi-test-bucket',
        'path': path,
        'generation': '1',
        'pcm_sha256': pcm_sha256,
        'start_frame': 0,
        'offset_frame': 0,
        'frames': frames,
    }
    if extra_ref:
        ref.update(extra_ref)
    payload = {
        'owner_id': owner_id,
        'conversation_id': conversation_id,
        'capture_at': capture_at,
        'context': {'language': 'en'},
        'references': [ref],
    }
    return MAGIC + json.dumps(payload).encode('utf-8')


def _work_item(*, duration_seconds: float = 0.06, owner_id: str = 'uid-1', conversation_id: str = 'conv-1') -> WorkItem:
    return WorkItem(
        segment_id='seg-opus-1',
        owner_id=owner_id,
        capture_at=100.0,
        audio_uri='gs://bucket/staged.wav',
        duration_seconds=duration_seconds,
        priority=Priority.FRESH,
        conversation_id=conversation_id,
    )


def _perturbed_pcm(pcm: bytes) -> bytes:
    # Flip LSB on the first sample to model minor cross-libopus PCM drift with identical byte length.
    first = int.from_bytes(pcm[:2], 'little', signed=True)
    tweaked = first ^ 1
    return tweaked.to_bytes(2, 'little', signed=True) + pcm[2:]


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
@pytest.mark.parametrize('with_confirm', [False, True])
def test_wal_opus_digest_mismatch_with_valid_checksum_and_length_is_accepted(monkeypatch, caplog, with_confirm):
    pcm_orig = (np.sin(np.arange(960) * 0.1) * 4000).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm_orig, sample_rate=16000, channels=1)
    raw = _wal_pack(packets)
    raw_sha = hashlib.sha256(raw).hexdigest()
    admitted_digest = 'a' * 64  # Different from Bookworm decoded PCM sha256.

    before_accepted = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal')
    before_fallback = _counter_value(
        OMI_FALLBACK_TOTAL,
        component='audio_custody',
        from_mode='pcm_sha256',
        to_mode='raw_sha256',
        reason='retained_digest_changed',
        outcome='recovered',
    )

    ref_extra = {
        'metadata': {
            'format': WAL_FORMAT,
            'sample_rate': '16000',
            'channels': '1',
            'sequence_count': str(len(packets)),
            'sha256': raw_sha,
        }
    }
    body = _build_manifest(pcm_sha256=admitted_digest, frames=960, extra_ref=ref_extra)
    confirm = Mock(side_effect=AssertionError('confirm_mismatch should not be called once verified'))

    def fetch(loaded: dict) -> bytes:
        loaded['metadata'] = dict(ref_extra['metadata'])
        pcm = decode_source(raw, loaded, b'\x00' * 32)
        assert hashlib.sha256(pcm).hexdigest() != admitted_digest
        return pcm

    with caplog.at_level(logging.WARNING):
        wav = materialize(
            body, _work_item(duration_seconds=960 / 16000), fetch, confirm_mismatch=confirm if with_confirm else None
        )

    assert len(wav) > 44
    assert confirm.call_count == 0
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal') == before_accepted + 1
    assert (
        _counter_value(
            OMI_FALLBACK_TOTAL,
            component='audio_custody',
            from_mode='pcm_sha256',
            to_mode='raw_sha256',
            reason='retained_digest_changed',
            outcome='recovered',
        )
        == before_fallback + 1
    )
    assert 'event=batch_retained_opus_pcm_digest_accepted source_kind=raw_live_wal pcm_bytes=1920' in caplog.text


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_wal_frames_opus_digest_mismatch_with_valid_checksum_and_length_is_accepted():
    pcm_orig = b'\x10\x01' * 640
    packets = _opus_packets_from_pcm(pcm_orig, sample_rate=16000, channels=1)
    assert len(packets) == 2
    p0_chunk = struct.pack('<I', len(packets[0])) + packets[0]
    gap_chunk = struct.pack('<I', 0)
    p1_chunk = struct.pack('<I', len(packets[1])) + packets[1]
    raw = p0_chunk + gap_chunk + p1_chunk
    frames = [
        {'byte_offset': 0, 'bytes': len(p0_chunk), 'sha256': hashlib.sha256(packets[0]).hexdigest(), 'samples': 320},
        {
            'byte_offset': len(p0_chunk),
            'bytes': len(gap_chunk),
            'sha256': hashlib.sha256(b'').hexdigest(),
            'samples': 0,
        },
        {
            'byte_offset': len(p0_chunk) + len(gap_chunk),
            'bytes': len(p1_chunk),
            'sha256': hashlib.sha256(packets[1]).hexdigest(),
            'samples': 320,
        },
    ]
    meta = {
        'format': WAL_FORMAT,
        'sample_rate': '16000',
        'channels': '1',
        'sha256': hashlib.sha256(raw).hexdigest(),
    }
    body = _build_manifest(pcm_sha256='b' * 64, frames=640, extra_ref={'metadata': meta})
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_frames')

    wav = materialize(
        body,
        _work_item(duration_seconds=640 / 16000),
        lambda loaded: decode_source(raw, loaded, b'\x00' * 32, frames=frames),
    )

    assert len(wav) > 44
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_frames') == before + 1


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_wal_resampled_opus_digest_mismatch_with_valid_checksum_and_length_is_accepted():
    # 24kHz WAL capture resampled down to 16kHz in decode_capture.
    pcm_24k = (np.sin(np.arange(960) * 0.08) * 3500).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm_24k, sample_rate=24000, channels=1)
    raw = _wal_pack(packets)
    meta = {
        'format': WAL_FORMAT,
        'sample_rate': '24000',
        'channels': '1',
        'sequence_count': str(len(packets)),
        'sha256': hashlib.sha256(raw).hexdigest(),
    }
    expected_16k_samples = 640
    body = _build_manifest(pcm_sha256='c' * 64, frames=expected_16k_samples, extra_ref={'metadata': meta})
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal')

    wav = materialize(
        body,
        _work_item(duration_seconds=expected_16k_samples / 16000),
        lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
    )

    assert len(wav) > 44
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal') == before + 1


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_opus_chunk_with_valid_sha256_and_length_tolerates_pcm_digest_mismatch():
    pcm_orig = (np.sin(np.arange(500) * 0.1) * 5000).astype('<i2').tobytes()
    raw = encode_pcm_to_opus(pcm_orig, sample_rate=16000, channels=1)
    meta = {'sha256': hashlib.sha256(raw).hexdigest(), 'v2_samples': '500'}
    body = _build_manifest(
        path='chunks/uid-1/conv-1/001.opus',
        pcm_sha256='d' * 64,
        frames=500,
        extra_ref={'metadata': meta, 'source_frames': 500},
    )
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk')

    wav = materialize(
        body,
        _work_item(duration_seconds=500 / 16000),
        lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
    )

    assert len(wav) > 44
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk') == before + 1


def test_opus_chunk_without_sha256_does_not_tolerate_pcm_digest_mismatch():
    if not _HAS_LIBOPUS:
        pytest.skip('libopus not available')
    pcm_orig = b'\x20\x00' * 320
    raw = encode_pcm_to_opus(pcm_orig, sample_rate=16000, channels=1)
    body = _build_manifest(path='chunks/uid-1/conv-1/001.opus', pcm_sha256='e' * 64, frames=320)
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk')

    with pytest.raises(ValueError, match='retained PCM digest changed'):
        materialize(
            body,
            _work_item(duration_seconds=320 / 16000),
            lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
        )
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk') == before


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
@pytest.mark.parametrize('switch_value', ['false', 'off', '0', 'no'])
def test_kill_switch_off_restores_strict_pcm_digest_rejection_and_worker_reason(monkeypatch, caplog, switch_value):
    monkeypatch.setenv('BATCH_PIPELINE_RETAINED_OPUS_DIGEST_TOLERANCE_ENABLED', switch_value)
    pcm_orig = (np.sin(np.arange(640) * 0.1) * 4000).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm_orig, sample_rate=16000, channels=1)
    raw = _wal_pack(packets)
    meta = {'format': WAL_FORMAT, 'sample_rate': '16000', 'channels': '1', 'sha256': hashlib.sha256(raw).hexdigest()}
    body = _build_manifest(pcm_sha256='f' * 64, frames=640, extra_ref={'metadata': meta})

    before_accepted = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal')
    worker, _, saved, _, _, failures = setup_worker(
        decode=lambda work: materialize(
            body,
            work,
            lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
        )
    )

    with caplog.at_level(logging.WARNING):
        result = worker.process_batch([_work_item(duration_seconds=640 / 16000)])

    assert not saved
    assert result == [FailedWork('seg-opus-1')]
    assert failures == [('seg-opus-1', 'ValueError')]
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal') == before_accepted
    assert 'event=batch_worker_failed' in caplog.text
    assert 'stage=fetch_decode' in caplog.text
    assert 'reason=retained_pcm_digest_changed' in caplog.text


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_negative_controls_fail_closed_with_distinct_reasons_and_zero_counter_increment(monkeypatch):
    pcm_orig = (np.sin(np.arange(640) * 0.1) * 4000).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm_orig, sample_rate=16000, channels=1)
    raw = _wal_pack(packets)
    raw_sha = hashlib.sha256(raw).hexdigest()
    before = {
        s: _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, s)
        for s in worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES
    }

    # 1. Wrong raw sha256 even if decoder produces matching PCM length.
    meta_bad_sha = {'format': WAL_FORMAT, 'sample_rate': '16000', 'channels': '1', 'sha256': '0' * 64}
    with pytest.raises(ValueError, match='retained capture checksum mismatch') as exc_info:
        decode_source(raw, {'path': 'raw-live/u/c/1.wal', 'metadata': meta_bad_sha}, b'\x00' * 32)
    assert (
        fetch_decode_failure_reason(exc_info.value) == FetchDecodeFailureReason.RETAINED_CAPTURE_CHECKSUM_MISMATCH.value
    )

    # 2. Missing raw sha256 on raw-live/.
    meta_no_sha = {'format': WAL_FORMAT, 'sample_rate': '16000', 'channels': '1'}
    with pytest.raises(ValueError, match='retained capture checksum mismatch') as exc_info:
        decode_source(raw, {'path': 'raw-live/u/c/1.wal', 'metadata': meta_no_sha}, b'\x00' * 32)
    assert (
        fetch_decode_failure_reason(exc_info.value) == FetchDecodeFailureReason.RETAINED_CAPTURE_CHECKSUM_MISMATCH.value
    )

    # 3. Wrong decoded PCM length even when raw sha256 IS valid.
    monkeypatch.setattr(source_audio, 'decode_capture', lambda *a, **k: _perturbed_pcm(pcm_orig[:-2]))
    meta_ok = {'format': WAL_FORMAT, 'sample_rate': '16000', 'channels': '1', 'sha256': raw_sha}
    with pytest.raises(ValueError, match='retained decoded PCM length mismatch') as exc_info:
        decode_source(raw, {'path': 'raw-live/u/c/1.wal', 'metadata': meta_ok}, b'\x00' * 32)
    assert fetch_decode_failure_reason(exc_info.value) == FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH.value

    # 4. Empty decoded PCM with valid raw sha256.
    monkeypatch.setattr(source_audio, 'decode_capture', lambda *a, **k: b'')
    with pytest.raises(ValueError, match='retained decoded PCM length mismatch') as exc_info:
        decode_source(raw, {'path': 'raw-live/u/c/1.wal', 'metadata': meta_ok}, b'\x00' * 32)
    assert fetch_decode_failure_reason(exc_info.value) == FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH.value

    # 5. Wrong sequence_count in WAL metadata even with right raw sha256.
    monkeypatch.undo()
    meta_bad_seq = {
        'format': WAL_FORMAT,
        'sample_rate': '16000',
        'channels': '1',
        'sequence_count': '99',
        'sha256': raw_sha,
    }
    with pytest.raises(ValueError, match='retained decoded PCM length mismatch') as exc_info:
        decode_source(raw, {'path': 'raw-live/u/c/1.wal', 'metadata': meta_bad_seq}, b'\x00' * 32)
    assert fetch_decode_failure_reason(exc_info.value) == FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH.value

    # 6. Lossless pcm16le with valid raw sha256 still fails closed on pcm_sha256 mismatch.
    pcm_raw = b'\x01\x00' * 320
    pcm_meta = {
        'format': 'pcm16le',
        'sample_rate': '16000',
        'channels': '1',
        'sha256': hashlib.sha256(pcm_raw).hexdigest(),
    }
    pcm_body = _build_manifest(
        path='raw-live/uid-1/conv-1/100.pcm', pcm_sha256='1' * 64, frames=320, extra_ref={'metadata': pcm_meta}
    )
    with pytest.raises(ValueError, match='retained PCM digest changed') as exc_info:
        materialize(
            pcm_body,
            _work_item(duration_seconds=320 / 16000),
            lambda loaded: decode_source(pcm_raw, loaded, b'\x00' * 32),
        )
    assert fetch_decode_failure_reason(exc_info.value) == FetchDecodeFailureReason.RETAINED_PCM_DIGEST_CHANGED.value

    # 7. Forged _retained_opus_verified in manifest JSON cannot bypass pcm_sha256 check.
    forged_body = _build_manifest(
        path='raw-live/uid-1/conv-1/100.pcm',
        pcm_sha256='2' * 64,
        frames=320,
        extra_ref={'_retained_opus_verified': {'source_kind': 'raw_live_wal', 'pcm_bytes': len(pcm_raw)}},
    )
    with pytest.raises(ValueError, match='retained PCM digest changed'):
        materialize(forged_body, _work_item(duration_seconds=320 / 16000), lambda _loaded: pcm_raw)

    # 8. Mismatched source_frames on an otherwise verified WAL decode fails closed.
    bad_frames_body = _build_manifest(
        pcm_sha256='3' * 64,
        frames=640,
        extra_ref={'metadata': meta_ok, 'source_frames': 999},
    )
    with pytest.raises(ValueError, match='retained PCM digest changed'):
        materialize(
            bad_frames_body,
            _work_item(duration_seconds=640 / 16000),
            lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
        )

    # 9. Corrupted Opus chunk header / wrong original_pcm_len with updated raw sha256 fails closed.
    opus_raw = encode_pcm_to_opus(b'\x10\x00' * 320, sample_rate=16000, channels=1) + b'\xff\xff'
    opus_meta = {'sha256': hashlib.sha256(opus_raw).hexdigest()}
    with pytest.raises(ValueError, match='retained decoded PCM length mismatch'):
        decode_source(opus_raw, {'path': 'chunks/u/c/1.opus', 'metadata': opus_meta}, b'\x00' * 32)

    # 10. Truncated Opus WAL pack fails closed in decode_capture (not unclassified).
    truncated_wal = raw[:4]
    trunc_meta = {
        'format': WAL_FORMAT,
        'sample_rate': '16000',
        'channels': '1',
        'sha256': hashlib.sha256(truncated_wal).hexdigest(),
    }
    with pytest.raises(ValueError, match='invalid WAL packet') as exc_info:
        decode_source(truncated_wal, {'path': 'raw-live/u/c/1.wal', 'metadata': trunc_meta}, b'\x00' * 32)
    assert fetch_decode_failure_reason(exc_info.value) == FetchDecodeFailureReason.WAL_PACKET_INVALID.value

    for s in worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES:
        assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, s) == before[s]


_WORKER_FETCH_DECODE_FAILURE_CASES = [
    (ValueError('staging requires 16kHz mono PCM16 WAV'), FetchDecodeFailureReason.STAGED_AUDIO_INVALID.value, True),
    (ValueError('invalid staged audio length'), FetchDecodeFailureReason.STAGED_AUDIO_INVALID.value, True),
    (ValueError('truncated staged WAV'), FetchDecodeFailureReason.STAGED_AUDIO_INVALID.value, True),
    (ValueError('retained PCM digest changed'), FetchDecodeFailureReason.RETAINED_PCM_DIGEST_CHANGED.value, False),
    (
        RetainedPcmDigestChanged('retained PCM digest changed'),
        FetchDecodeFailureReason.RETAINED_PCM_DIGEST_CHANGED.value,
        False,
    ),
    (
        ValueError('retained decoded PCM length mismatch'),
        FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH.value,
        False,
    ),
    (
        ValueError('retained capture checksum mismatch'),
        FetchDecodeFailureReason.RETAINED_CAPTURE_CHECKSUM_MISMATCH.value,
        False,
    ),
    (ValueError('invalid retained audio size'), FetchDecodeFailureReason.RETAINED_AUDIO_SIZE_INVALID.value, False),
    (ValueError('truncated encrypted audio length'), FetchDecodeFailureReason.ENCRYPTED_AUDIO_TRUNCATED.value, False),
    (ValueError('invalid encrypted audio frame'), FetchDecodeFailureReason.ENCRYPTED_AUDIO_FRAME_INVALID.value, False),
    (ValueError('invalid retained PCM'), FetchDecodeFailureReason.RETAINED_PCM_INVALID.value, False),
    (
        ValueError('retained audio reference is outside admitted source'),
        FetchDecodeFailureReason.RETAINED_SOURCE_BUCKET_REJECTED.value,
        False,
    ),
    (
        InvalidRetainedManifest('retained audio reference is outside admitted source'),
        FetchDecodeFailureReason.INVALID_RETAINED_MANIFEST.value,
        False,
    ),
    (
        ValueError('retained audio source exceeds size budget'),
        FetchDecodeFailureReason.RETAINED_SOURCE_SIZE_BUDGET.value,
        False,
    ),
    (
        InvalidRetainedManifest('retained audio manifest is not JSON'),
        FetchDecodeFailureReason.INVALID_RETAINED_MANIFEST.value,
        False,
    ),
    (
        InvalidRetainedManifest('malformed retained audio manifest'),
        FetchDecodeFailureReason.INVALID_RETAINED_MANIFEST.value,
        False,
    ),
    (
        InvalidRetainedManifest('retained audio manifest binding mismatch'),
        FetchDecodeFailureReason.INVALID_RETAINED_MANIFEST.value,
        False,
    ),
    (
        InvalidRetainedManifest('invalid retained audio slice'),
        FetchDecodeFailureReason.INVALID_RETAINED_MANIFEST.value,
        False,
    ),
    (
        InvalidRetainedManifest('retained audio slice exceeds capture'),
        FetchDecodeFailureReason.INVALID_RETAINED_MANIFEST.value,
        False,
    ),
    (ValueError('truncated WAL length'), FetchDecodeFailureReason.WAL_PACKET_INVALID.value, False),
    (ValueError('invalid WAL packet'), FetchDecodeFailureReason.WAL_PACKET_INVALID.value, False),
    (ValueError('capture PCM is not sample-aligned'), FetchDecodeFailureReason.CAPTURE_DECODE_INVALID.value, False),
    (ValueError('capture format cannot serve playback'), FetchDecodeFailureReason.CAPTURE_DECODE_INVALID.value, False),
    (ValueError('capture decoder produced no PCM'), FetchDecodeFailureReason.CAPTURE_DECODE_INVALID.value, False),
    (ValueError('invalid Opus packet header'), FetchDecodeFailureReason.OPUS_PACKET_INVALID.value, False),
    (
        ValueError('Opus data too short: 2 bytes (need at least 8 for header)'),
        FetchDecodeFailureReason.OPUS_STREAM_TRUNCATED.value,
        False,
    ),
    (
        ValueError('Truncated Opus data: packet 0 needs 10 bytes at offset 10, only 2 available'),
        FetchDecodeFailureReason.OPUS_STREAM_TRUNCATED.value,
        False,
    ),
    (
        ValueError('stored batch artifact exceeds bounded payload size'),
        FetchDecodeFailureReason.STAGED_ARTIFACT_SIZE_INVALID.value,
        False,
    ),
    (
        ValueError('invalid batch artifact envelope'),
        FetchDecodeFailureReason.STAGED_ARTIFACT_ENVELOPE_INVALID.value,
        False,
    ),
    (
        ValueError('artifact must be an owner/segment-bound generation-pinned staging reference'),
        FetchDecodeFailureReason.STAGED_ARTIFACT_REFERENCE_INVALID.value,
        False,
    ),
    (
        ValueError('retained audio requires a registered conversation'),
        FetchDecodeFailureReason.RETAINED_CONVERSATION_MISSING.value,
        False,
    ),
    (
        ValueError('decoded duration differs from admitted capture'),
        FetchDecodeFailureReason.DECODED_DURATION_MISMATCH.value,
        False,
    ),
]


@pytest.mark.parametrize('exc,expected_reason,is_validation_failure', _WORKER_FETCH_DECODE_FAILURE_CASES)
def test_batch_worker_failed_logs_specific_reason_for_every_fetch_decode_value_error(
    caplog, exc, expected_reason, is_validation_failure
):
    before = {
        s: _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, s)
        for s in worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES
    }
    worker, _, saved, _, _, failures = setup_worker(decode=Mock(side_effect=exc))

    with caplog.at_level(logging.WARNING):
        result = worker.process_batch([_work_item()])

    assert not saved
    assert failures == [('seg-opus-1', type(exc).__name__)]
    assert (
        f'event=batch_worker_failed error_class={type(exc).__name__} stage=fetch_decode segment_id=seg-opus-1 reason={expected_reason}'
        in caplog.text
    )
    if is_validation_failure:
        assert result == [ValidationFailureWork('seg-opus-1', 'fetch_decode', 'staged_audio_invalid')]
    else:
        assert result == [FailedWork('seg-opus-1')]
    for s in worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES:
        assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, s) == before[s]


def test_every_source_audio_value_error_literal_is_classified():
    source_path = Path(source_audio.__file__).resolve()
    tree = ast.parse(source_path.read_text(encoding='utf-8'))
    raised = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            if isinstance(node.exc.func, ast.Name) and node.exc.func.id in {
                'ValueError',
                'InvalidRetainedManifest',
                'RetainedPcmDigestChanged',
            }:
                msg = node.exc.args[0].value if node.exc.args and isinstance(node.exc.args[0], ast.Constant) else ''
                cls = {
                    'ValueError': ValueError,
                    'InvalidRetainedManifest': InvalidRetainedManifest,
                    'RetainedPcmDigestChanged': RetainedPcmDigestChanged,
                }[node.exc.func.id]
                raised.append((cls, msg))

    assert len(raised) >= 12
    for cls, msg in raised:
        assert fetch_decode_failure_reason(cls(msg)) != FetchDecodeFailureReason.UNCLASSIFIED.value


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_pipeline_worker_accepts_benign_wal_opus_digest_mismatch_end_to_end(caplog):
    pcm_orig = (np.sin(np.arange(16000) * 0.1) * 4000).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm_orig, sample_rate=16000, channels=1)
    raw = _wal_pack(packets)
    meta = {
        'format': WAL_FORMAT,
        'sample_rate': '16000',
        'channels': '1',
        'sequence_count': str(len(packets)),
        'sha256': hashlib.sha256(raw).hexdigest(),
    }
    body = _build_manifest(pcm_sha256='9' * 64, frames=16000, extra_ref={'metadata': meta})
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal')

    saved = {}
    failures = []
    worker = PipelineWorker(
        language_of=lambda _item: 'en',
        decode=lambda work: np.frombuffer(
            materialize(body, work, lambda loaded: decode_source(raw, loaded, b'\x00' * 32))[44:], dtype='<i2'
        ),
        vad=lambda samples: [(0.0, len(samples) / 16000)],
        words_providers={'parakeet': Words()},
        diarizers={'pyannote': lambda _samples: {'turns': []}},
        persist=lambda work, payload: saved.__setitem__(work.segment_id, payload) or 'uri://' + work.segment_id,
        on_failure=lambda item, err: failures.append((item.segment_id, err)),
    )

    with caplog.at_level(logging.WARNING):
        worker.process_batch([_work_item(duration_seconds=1.0)])

    assert set(saved) == {'seg-opus-1'}
    assert failures == []
    assert 'event=batch_worker_failed' not in caplog.text
    assert 'event=batch_retained_opus_pcm_digest_accepted source_kind=raw_live_wal' in caplog.text
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal') == before + 1


def test_worker_health_server_exports_retained_opus_and_fallback_metrics():
    state = batch_pipeline_runtime.RuntimeState()
    server = batch_pipeline_runtime.health_server(state, CollectorRegistry(), 0)
    try:
        worker_metrics.record_retained_opus_digest_accepted('raw_live_wal')
        body = urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}/metrics').read().decode()
        assert 'omi_batch_pipeline_retained_opus_pcm_digest_accepted_total' in body
        assert 'source_kind="raw_live_wal"' in body
        assert 'omi_fallback_total' in body
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_read_reference_source_metadata_does_not_leak_internal_verified_marker():
    pcm = (np.sin(np.arange(16000) * 0.1) * 4000).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm, sample_rate=16000, channels=1)
    raw = _wal_pack(packets)
    meta = {
        'format': WAL_FORMAT,
        'sample_rate': '16000',
        'channels': '1',
        'sequence_count': str(len(packets)),
        'sha256': hashlib.sha256(raw).hexdigest(),
    }
    blob = Mock(size=len(raw), metageneration=1, metadata=meta)
    blob.download_as_bytes.return_value = raw
    bucket = Mock()
    bucket.blob.return_value = blob
    client = Mock()
    client.bucket.return_value = bucket

    ref = {'bucket': 'omi-sync', 'path': 'raw-live/uid-1/conv-1/pack-1.bin', 'generation': 1}
    out = source_audio.read_reference(
        client,
        ref,
        'uid-1',
        'conv-1',
        {'omi-sync'},
        b'\x00' * 32,
        source_metadata=True,
    )
    assert len(out) == len(pcm)
    assert '_retained_opus_verified' not in ref


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_materialize_memo_key_separates_distinct_source_frames():
    pcm = (np.sin(np.arange(16000) * 0.1) * 4000).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm, sample_rate=16000, channels=1)
    raw = _wal_pack(packets)
    meta = {
        'format': WAL_FORMAT,
        'sample_rate': '16000',
        'channels': '1',
        'sequence_count': str(len(packets)),
        'sha256': hashlib.sha256(raw).hexdigest(),
    }
    item = _work_item(duration_seconds=2.0)
    manifest = {
        'owner_id': item.owner_id,
        'conversation_id': item.conversation_id,
        'capture_at': item.capture_at,
        'context': {},
        'sample_rate': 16000,
        'total_frames': 32000,
        'references': [
            {
                'bucket': 'omi-sync',
                'path': 'raw-live/uid-1/conv-1/pack-1.bin',
                'generation': 1,
                'source_metageneration': 1,
                'pcm_sha256': '9' * 64,
                'source_frames': 16000,
                'start_frame': 0,
                'offset_frame': 0,
                'frames': 16000,
                'metadata': meta,
            },
            {
                'bucket': 'omi-sync',
                'path': 'raw-live/uid-1/conv-1/pack-1.bin',
                'generation': 1,
                'source_metageneration': 1,
                'pcm_sha256': '9' * 64,
                'source_frames': 15999,
                'start_frame': 16000,
                'offset_frame': 0,
                'frames': 16000,
                'metadata': meta,
            },
        ],
    }
    body = MAGIC + json.dumps(manifest).encode('utf-8')
    with pytest.raises(ValueError, match='retained PCM digest changed'):
        materialize(
            body,
            item,
            lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
        )


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
@pytest.mark.parametrize('bad_value', ['-1', 'abc', '²'])
def test_invalid_non_unknown_sequence_count_or_v2_samples_rejected(bad_value):
    pcm = (np.sin(np.arange(16000) * 0.1) * 4000).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm, sample_rate=16000, channels=1)
    raw_wal = _wal_pack(packets)
    wal_ref = {
        'path': 'raw-live/uid-1/conv-1/pack-1.bin',
        'metadata': {
            'format': WAL_FORMAT,
            'sample_rate': '16000',
            'channels': '1',
            'sequence_count': bad_value,
            'sha256': hashlib.sha256(raw_wal).hexdigest(),
        },
    }
    with pytest.raises(ValueError, match='retained decoded PCM length mismatch'):
        decode_source(raw_wal, wal_ref, b'\x00' * 32)

    raw_opus = encode_pcm_to_opus(pcm)
    opus_ref = {
        'path': 'chunks/uid-1/conv-1/chunk-1.opus',
        'metadata': {
            'v2_samples': bad_value,
            'sha256': hashlib.sha256(raw_opus).hexdigest(),
        },
    }
    with pytest.raises(ValueError, match='retained decoded PCM length mismatch'):
        decode_source(raw_opus, opus_ref, b'\x00' * 32)


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_artifact_store_fetch_audio_accepts_verified_opus_digest_mismatch():
    from utils.batch_pipeline.artifacts import ArtifactStore, ProtectionContext

    pcm = (np.sin(np.arange(16000) * 0.1) * 4000).astype('<i2').tobytes()
    packets = _opus_packets_from_pcm(pcm, sample_rate=16000, channels=1)
    raw = _wal_pack(packets)
    meta = {
        'format': WAL_FORMAT,
        'sample_rate': '16000',
        'channels': '1',
        'sequence_count': str(len(packets)),
        'sha256': hashlib.sha256(raw).hexdigest(),
    }
    item = _work_item(duration_seconds=1.0)
    manifest = {
        'owner_id': item.owner_id,
        'conversation_id': item.conversation_id,
        'capture_at': item.capture_at,
        'context': {},
        'sample_rate': 16000,
        'total_frames': 16000,
        'references': [
            {
                'bucket': 'omi-private-cloud-sync',
                'path': f'raw-live/{item.owner_id}/{item.conversation_id}/pack-1.bin',
                'generation': 1,
                'source_size': len(raw),
                'source_metageneration': 1,
                'pcm_sha256': '9' * 64,
                'start_frame': 0,
                'offset_frame': 0,
                'frames': 16000,
                'metadata': meta,
            }
        ],
    }
    body = MAGIC + json.dumps(manifest).encode('utf-8')
    storage = Mock()
    blob = storage.bucket.return_value.blob.return_value
    blob.size = len(raw)
    blob.metageneration = 1
    blob.metadata = meta
    blob.download_as_bytes.return_value = raw

    store = ArtifactStore(
        storage,
        bucket='synthetic',
        namespace='batch_pipeline_prod',
        authorize=lambda _: ProtectionContext('standard', 0),
        key_for_owner=lambda _: b'\x00' * 32,
        register_artifact=lambda *args: None,
    )
    store._read = Mock(return_value=body)

    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal')
    wav = store.fetch_audio(item)
    assert wav[:4] == b'RIFF' and wav[8:12] == b'WAVE'
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'raw_live_wal') == before + 1


def _encrypt_chunk(plaintext: bytes, key: bytes) -> bytes:
    nonce = b'n' * 12
    frame = nonce + AESGCM(key).encrypt(nonce, plaintext, None)
    return struct.pack('>I', len(frame)) + frame


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
@pytest.mark.parametrize('encrypted', [False, True])
def test_retained_record_units_stamps_raw_sha256_on_opus_chunks_without_metadata_sha256(monkeypatch, encrypted):
    from utils.batch_pipeline.artifacts import ArtifactStore, ProtectionContext

    owner_key = b'\x12' * 32
    pcm = (np.sin(np.arange(16000) * 0.1) * 4000).astype('<i2').tobytes()
    plaintext_opus = encode_pcm_to_opus(pcm, sample_rate=16000, channels=1)
    stored_bytes = _encrypt_chunk(plaintext_opus, owner_key) if encrypted else plaintext_opus
    expected_raw_sha256 = hashlib.sha256(plaintext_opus).hexdigest()

    suffix = '.opus.enc' if encrypted else '.opus'
    chunk_path = f'chunks/uid-1/conv-1/100.000{suffix}'
    # Legacy GCS metadata without 'sha256'.
    legacy_meta = {'v2_samples': '16000', **({'encrypted': 'true'} if encrypted else {})}

    blob = Mock(size=len(stored_bytes), metageneration=1, metadata=legacy_meta)
    blob.download_as_bytes.return_value = stored_bytes
    bucket = Mock()
    bucket.blob.return_value = blob
    client = Mock()
    client.bucket.return_value = bucket

    monkeypatch.setattr(live, 'private_cloud_sync_bucket', 'omi-private-cloud-sync')
    chunks = [
        {
            'path': chunk_path,
            'bucket': 'omi-private-cloud-sync',
            'generation': 7,
            'metageneration': 1,
            'size': len(stored_bytes),
            'timestamp': 100.0,
            'metadata': legacy_meta,
        }
    ]
    units = list(live.retained_record_units('uid-1', 'conv-1', chunks, client, owner_key, record_source_proof=True))
    assert len(units) == 1
    start, duration, refs = units[0]
    assert len(refs) == 1
    ref = refs[0]
    assert ref['raw_sha256'] == expected_raw_sha256
    assert 'sha256' not in ref['metadata']
    assert not any(k.startswith('_') for k in ref)

    # Simulate Bookworm worker materializing an OMIRECORD1 manifest whose pcm_sha256
    # was computed on Forky (different libopus PCM digest) against this legacy object.
    manifest_ref = {**ref, 'pcm_sha256': '9' * 64}
    manifest = {
        'owner_id': 'uid-1',
        'conversation_id': 'conv-1',
        'capture_at': start,
        'context': {},
        'references': [manifest_ref],
    }
    body = MAGIC + json.dumps(manifest).encode('utf-8')
    item = WorkItem(
        segment_id='seg-legacy-opus-1',
        owner_id='uid-1',
        capture_at=start,
        audio_uri='gs://bucket/staged.wav',
        duration_seconds=duration,
        priority=Priority.FRESH,
        conversation_id='conv-1',
    )
    store = ArtifactStore(
        client,
        bucket='synthetic',
        namespace='batch_pipeline_prod',
        authorize=lambda _: ProtectionContext('enhanced' if encrypted else 'standard', 0),
        key_for_owner=lambda _: owner_key,
        register_artifact=lambda *args: None,
    )
    store._read = Mock(return_value=body)

    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk')
    wav = store.fetch_audio(item, confirm_retained_digest=True)
    assert wav[:4] == b'RIFF' and wav[8:12] == b'WAVE'
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk') == before + 1


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_retained_record_units_does_not_stamp_raw_sha256_on_non_opus_or_raw_live(monkeypatch):
    pcm = b'\x01\x00' * 16000
    packets = _opus_packets_from_pcm(pcm, sample_rate=16000, channels=1)
    wal_raw = _wal_pack(packets)
    wal_meta = {
        'format': WAL_FORMAT,
        'sample_rate': '16000',
        'channels': '1',
        'sequence_count': str(len(packets)),
        'sha256': hashlib.sha256(wal_raw).hexdigest(),
    }

    blobs = {
        'chunks/uid-1/conv-1/100.000.batch.bin': Mock(size=len(pcm), metageneration=1, metadata={}),
        'raw-live/uid-1/conv-1/102.wal': Mock(size=len(wal_raw), metageneration=1, metadata=wal_meta),
    }
    blobs['chunks/uid-1/conv-1/100.000.batch.bin'].download_as_bytes.return_value = pcm
    blobs['raw-live/uid-1/conv-1/102.wal'].download_as_bytes.return_value = wal_raw

    bucket = Mock()
    bucket.blob.side_effect = lambda path, **kw: blobs[path]
    client = Mock()
    client.bucket.return_value = bucket
    monkeypatch.setattr(live, 'private_cloud_sync_bucket', 'omi-private-cloud-sync')

    chunks = [
        {
            'path': 'chunks/uid-1/conv-1/100.000.batch.bin',
            'bucket': 'omi-private-cloud-sync',
            'generation': 1,
            'metageneration': 1,
            'size': len(pcm),
            'timestamp': 100.0,
            'metadata': {},
        },
        {
            'path': 'raw-live/uid-1/conv-1/102.wal',
            'bucket': 'omi-private-cloud-sync',
            'generation': 2,
            'metageneration': 1,
            'size': len(wal_raw),
            'timestamp': 102.0,
            'metadata': wal_meta,
        },
    ]
    units = list(live.retained_record_units('uid-1', 'conv-1', chunks, client, b'\x00' * 32))
    refs = [ref for _, _, unit_refs in units for ref in unit_refs]
    assert len(refs) == 2
    assert all('raw_sha256' not in ref for ref in refs)
    assert all(not any(k.startswith('_') for k in ref) for ref in refs)


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
@pytest.mark.parametrize('encrypted', [False, True])
def test_opus_chunk_with_ref_raw_sha256_and_absent_metadata_sha256_tolerates_pcm_digest_mismatch(encrypted):
    owner_key = b'\x22' * 32
    pcm_orig = (np.sin(np.arange(500) * 0.1) * 5000).astype('<i2').tobytes()
    raw_plain = encode_pcm_to_opus(pcm_orig, sample_rate=16000, channels=1)
    wire = _encrypt_chunk(raw_plain, owner_key) if encrypted else raw_plain
    raw_sha = hashlib.sha256(raw_plain).hexdigest()
    meta = {'v2_samples': '500'}
    suffix = '.opus.enc' if encrypted else '.opus'
    body = _build_manifest(
        path=f'chunks/uid-1/conv-1/001{suffix}',
        pcm_sha256='d' * 64,
        frames=500,
        extra_ref={'metadata': meta, 'raw_sha256': raw_sha, 'source_frames': 500},
    )
    confirm = Mock(side_effect=AssertionError('confirm_mismatch should not be called'))
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk')

    wav = materialize(
        body,
        _work_item(duration_seconds=500 / 16000),
        lambda loaded: decode_source(wire, loaded, owner_key),
        confirm_mismatch=confirm,
    )

    assert len(wav) > 44
    assert confirm.call_count == 0
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk') == before + 1


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_opus_chunk_with_both_metadata_sha256_and_ref_raw_sha256_matching_accepted():
    pcm_orig = (np.sin(np.arange(500) * 0.1) * 5000).astype('<i2').tobytes()
    raw = encode_pcm_to_opus(pcm_orig, sample_rate=16000, channels=1)
    raw_sha = hashlib.sha256(raw).hexdigest()
    body = _build_manifest(
        path='chunks/uid-1/conv-1/001.opus',
        pcm_sha256='e' * 64,
        frames=500,
        extra_ref={'metadata': {'sha256': raw_sha, 'v2_samples': '500'}, 'raw_sha256': raw_sha},
    )
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk')
    wav = materialize(
        body,
        _work_item(duration_seconds=500 / 16000),
        lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
    )
    assert len(wav) > 44
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk') == before + 1


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
@pytest.mark.parametrize(
    'bad_digest',
    ['0' * 64, '', None, 'a' * 63, 'a' * 65, 'A' * 64, 'g' * 64, 12345],
)
def test_opus_chunk_invalid_or_mismatched_sha256_or_raw_sha256_fails_closed(bad_digest):
    pcm_orig = b'\x10\x00' * 320
    raw = encode_pcm_to_opus(pcm_orig, sample_rate=16000, channels=1)
    good_sha = hashlib.sha256(raw).hexdigest()
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk')

    bad_refs = [
        {'path': 'chunks/u/c/1.opus', 'raw_sha256': bad_digest},
        {'path': 'chunks/u/c/1.opus', 'metadata': {'sha256': bad_digest}},
        {'path': 'chunks/u/c/1.opus', 'metadata': {'sha256': good_sha}, 'raw_sha256': bad_digest},
        {'path': 'chunks/u/c/1.opus', 'metadata': {'sha256': bad_digest}, 'raw_sha256': good_sha},
    ]
    for ref in bad_refs:
        with pytest.raises(ValueError, match='retained capture checksum mismatch') as exc_info:
            decode_source(raw, ref, b'\x00' * 32)
        assert (
            fetch_decode_failure_reason(exc_info.value)
            == FetchDecodeFailureReason.RETAINED_CAPTURE_CHECKSUM_MISMATCH.value
        )
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk') == before


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_opus_chunk_without_sha256_or_raw_sha256_fails_closed_on_confirm_mismatch():
    pcm_orig = b'\x20\x00' * 320
    raw = encode_pcm_to_opus(pcm_orig, sample_rate=16000, channels=1)
    body = _build_manifest(path='chunks/uid-1/conv-1/001.opus', pcm_sha256='e' * 64, frames=320)
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk')

    with pytest.raises(RetainedPcmDigestChanged, match='retained PCM digest changed'):
        materialize(
            body,
            _work_item(duration_seconds=320 / 16000),
            lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
            confirm_mismatch=lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
        )
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk') == before


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_opus_chunk_with_valid_raw_sha256_fails_closed_when_pcm_length_disagrees():
    pcm_orig = b'\x10\x00' * 320
    raw_trailing = encode_pcm_to_opus(pcm_orig, sample_rate=16000, channels=1) + b'\xff\xff'
    before = _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk')

    with pytest.raises(ValueError, match='retained decoded PCM length mismatch'):
        decode_source(
            raw_trailing,
            {'path': 'chunks/u/c/1.opus', 'raw_sha256': hashlib.sha256(raw_trailing).hexdigest()},
            b'\x00' * 32,
        )

    raw_ok = encode_pcm_to_opus(pcm_orig, sample_rate=16000, channels=1)
    with pytest.raises(ValueError, match='retained decoded PCM length mismatch'):
        decode_source(
            raw_ok,
            {
                'path': 'chunks/u/c/1.opus',
                'raw_sha256': hashlib.sha256(raw_ok).hexdigest(),
                'metadata': {'v2_samples': '999'},
            },
            b'\x00' * 32,
        )
    assert _counter_value(worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED, 'opus_chunk') == before


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
@pytest.mark.parametrize('memo_enabled', ['true', 'false'])
def test_materialize_memo_key_does_not_conflate_differing_raw_sha256(monkeypatch, memo_enabled):
    monkeypatch.setenv('PRIVATE_SYNC_REQUEST_READ_MEMO_ENABLED', memo_enabled)
    pcm = (np.sin(np.arange(320) * 0.1) * 4000).astype('<i2').tobytes()
    raw = encode_pcm_to_opus(pcm, sample_rate=16000, channels=1)
    good_sha = hashlib.sha256(raw).hexdigest()
    item = _work_item(duration_seconds=640 / 16000)

    def build_manifest(second_ref_override: dict) -> bytes:
        base_ref = {
            'bucket': 'omi-sync',
            'path': 'chunks/uid-1/conv-1/chunk-1.opus',
            'generation': 1,
            'source_metageneration': 1,
            'pcm_sha256': '9' * 64,
            'raw_sha256': good_sha,
            'start_frame': 0,
            'offset_frame': 0,
            'frames': 320,
            'metadata': {'v2_samples': '320'},
        }
        second_ref = {**base_ref, 'start_frame': 320}
        second_ref.update(second_ref_override)
        return MAGIC + json.dumps(
            {
                'owner_id': item.owner_id,
                'conversation_id': item.conversation_id,
                'capture_at': item.capture_at,
                'context': {},
                'references': [base_ref, second_ref],
            }
        ).encode('utf-8')

    # Adjacent/memo entry with a mismatched raw_sha256 must fail checksum validation.
    with pytest.raises(ValueError, match='retained capture checksum mismatch'):
        materialize(
            build_manifest({'raw_sha256': '0' * 64}),
            item,
            lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
        )

    # Adjacent/memo entry that omits raw_sha256 (with no metadata['sha256']) must fail closed.
    second_no_sha = {
        'bucket': 'omi-sync',
        'path': 'chunks/uid-1/conv-1/chunk-1.opus',
        'generation': 1,
        'source_metageneration': 1,
        'pcm_sha256': '9' * 64,
        'start_frame': 320,
        'offset_frame': 0,
        'frames': 320,
        'metadata': {'v2_samples': '320'},
    }
    manifest_missing = MAGIC + json.dumps(
        {
            'owner_id': item.owner_id,
            'conversation_id': item.conversation_id,
            'capture_at': item.capture_at,
            'context': {},
            'references': [
                {**second_no_sha, 'start_frame': 0, 'raw_sha256': good_sha},
                second_no_sha,
            ],
        }
    ).encode('utf-8')
    with pytest.raises(ValueError, match='retained PCM digest changed'):
        materialize(
            manifest_missing,
            item,
            lambda loaded: decode_source(raw, loaded, b'\x00' * 32),
        )


@pytest.mark.skipif(not _HAS_LIBOPUS, reason='libopus not available')
def test_read_reference_raw_sha256_opt_in_and_no_forged_markers():
    pcm = (np.sin(np.arange(320) * 0.1) * 4000).astype('<i2').tobytes()
    raw = encode_pcm_to_opus(pcm, sample_rate=16000, channels=1)
    expected_sha = hashlib.sha256(raw).hexdigest()
    blob = Mock(size=len(raw), metageneration=1, metadata={})
    blob.download_as_bytes.return_value = raw
    bucket = Mock()
    bucket.blob.return_value = blob
    client = Mock()
    client.bucket.return_value = bucket

    ref_default = {'bucket': 'omi-sync', 'path': 'chunks/uid-1/conv-1/chunk-1.opus', 'generation': 1}
    source_audio.read_reference(
        client, ref_default, 'uid-1', 'conv-1', {'omi-sync'}, b'\x00' * 32, source_metadata=True
    )
    assert 'raw_sha256' not in ref_default
    assert not any(k.startswith('_') for k in ref_default)

    ref_opt_in = {'bucket': 'omi-sync', 'path': 'chunks/uid-1/conv-1/chunk-1.opus', 'generation': 1}
    source_audio.read_reference(
        client,
        ref_opt_in,
        'uid-1',
        'conv-1',
        {'omi-sync'},
        b'\x00' * 32,
        source_metadata=True,
        record_raw_sha256=True,
    )
    assert ref_opt_in['raw_sha256'] == expected_sha
    assert not any(k.startswith('_') for k in ref_opt_in)

    # Forged internal markers in a manifest JSON without sha256 or raw_sha256 still fail closed.
    forged_body = _build_manifest(
        path='chunks/uid-1/conv-1/chunk-1.opus',
        pcm_sha256='f' * 64,
        frames=320,
        extra_ref={'bucket': 'omi-sync', '_want_raw_sha256': True, '_raw_sha256': expected_sha},
    )
    with pytest.raises(ValueError, match='retained PCM digest changed'):
        materialize(
            forged_body,
            _work_item(duration_seconds=320 / 16000),
            lambda loaded: source_audio.read_reference(
                client, loaded, 'uid-1', 'conv-1', {'omi-sync'}, b'\x00' * 32, source_metadata=True
            ),
        )

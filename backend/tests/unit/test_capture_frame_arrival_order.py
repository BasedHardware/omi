"""Arrival-estimated capture frames stay ordered for routed and framed custody.

#29061 moved empty zero-sample rows onto the capture timeline, but sessions
without a timeline (multi-channel, custom STT) and legacy Pusher windows still
stamp rows from arrival estimates. A packet burst can place a frame before the
previous frame's end, so ``validate_frames`` rejects the whole pack.
"""

import json
import struct
from types import SimpleNamespace

import pytest

from tests.unit.test_audio_durable_outbox import (
    Bucket,
    Socket,
    _sent_receipts,
    _window_harness,
    host,
    pusher,
    remote,  # noqa: F401
)
from utils.other import audio_outbox, storage
from utils.other.audio_frame_table import monotonic_frame_start, validate_frames
from utils.other.audio_outbox import AudioReceipt, read_pcm
from utils.other.live_audio_archive import LiveAudioArchive


def test_monotonic_frame_start_clamps_only_invalid_overlap():
    assert monotonic_frame_start(1000.0, None) == 1000.0
    assert monotonic_frame_start(1000.009, 1000.01) == 1000.009  # 1 ms is tolerated
    assert monotonic_frame_start(1000.005, 1000.01) == 1000.01
    assert monotonic_frame_start(1003.01, 1000.01) == 1003.01
    # 99.999 - 100.0 rounds just past the tolerance; validation uses the subtraction.
    assert monotonic_frame_start(99.999, 100.0) == 100.0


def test_monotonic_frame_start_boundary_passes_validation():
    frames = [
        {'sequence': 0, 'start': 99.5, 'samples': 8000, 'gap_before': False},
        {'sequence': 1, 'start': 99.999, 'samples': 16, 'gap_before': True},
    ]
    assert frames[0]['start'] + frames[0]['samples'] / 16000 == 100.0
    frames[1]['start'] = monotonic_frame_start(frames[1]['start'], 100.0)
    frames[1]['gap_before'] = abs(frames[1]['start'] - 100.0) > 0.002
    assert validate_frames(frames, 16000) == 8016


def _enable_regional_route(remote, monkeypatch):
    regional = Bucket()
    regional.name = 'canonical-regional'
    buckets = {remote.name: remote, regional.name: regional}
    client = SimpleNamespace(bucket=buckets.__getitem__)
    remote.client = regional.client = client
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', regional.name)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100')
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    monkeypatch.setattr(
        audio_outbox.raw_live_route_writes,
        'reserve',
        lambda uid, cid, path, choose: {'bucket': regional.name},
    )
    monkeypatch.setattr(audio_outbox.raw_live_route_writes, 'publish', lambda *args: None)
    return regional


@pytest.mark.asyncio
async def test_archive_clamps_arrival_overlap_for_framed_custody(remote, monkeypatch):
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '100')
    monkeypatch.setenv('OMI_ROLLOUT_COHORTS', 'audio-custody')
    h = host()
    archive = LiveAudioArchive(h)
    first = b'\x01\x00' * 160
    second = b'\x02\x00' * 160
    await archive.append(first, 'conversation', 1000.0, 160)
    await archive.append(second, 'conversation', 1000.005, 160)
    await archive.close()

    assert len(h.events) == 1
    receipt = AudioReceipt(**h.events[0].receipt)
    assert read_pcm('owner', receipt) == first + second
    manifest = json.loads(remote.blob(receipt.manifest_path).data)
    assert [row['start'] for row in manifest['frames']] == [1000.0, 1000.01]
    assert [row['gap_before'] for row in manifest['frames']] == [False, False]
    assert validate_frames(manifest['frames'], 16000) == 320


@pytest.mark.asyncio
async def test_pusher_legacy_arrival_overlap_and_gap_pass_routed_validation(remote, monkeypatch):
    _window_harness(remote, monkeypatch)
    regional = _enable_regional_route(remote, monkeypatch)
    first = b'\x01\x00' * 160
    second = b'\x02\x00' * 160
    third = b'\x03\x00' * 160
    frames = [
        struct.pack('<I', 103) + b'conversation',
        struct.pack('<Id', 101, 1000.0) + first,
        struct.pack('<Id', 101, 1000.005) + second,
        struct.pack('<Id', 101, 1003.01) + third,
    ]
    sock = Socket(frames)
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)

    receipts = _sent_receipts(sock)
    assert len(receipts) == 1
    receipt = receipts[0]
    assert receipt.bucket == regional.name
    manifest = json.loads(regional.blob(receipt.manifest_path).data)
    assert [row['start'] for row in manifest['frames']] == [1000.0, 1000.01, 1003.01]
    assert [row['gap_before'] for row in manifest['frames']] == [False, False, True]
    assert validate_frames(manifest['frames'], 16000, allow_empty=True) == 480

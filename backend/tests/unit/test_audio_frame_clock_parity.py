"""Replay legacy frame producers against the Go playback frame-table vectors."""

import json
import struct
from pathlib import Path

import pytest

from tests.unit.test_audio_durable_outbox import Socket, _sent_receipts, _window_harness, pusher, remote  # noqa: F401
from tests.unit.test_capture_frame_arrival_order import _enable_regional_route
from tests.unit.test_listen_capture_frame_clock import _frame_table
from utils.other.audio_frame_table import entries, validate_frames

VECTORS = json.loads(
    (
        Path(__file__).resolve().parents[3]
        / 'backend-go/internal/adapters/playbackworker/testdata/frame_clock_parity.json'
    ).read_text()
)


@pytest.mark.asyncio
@pytest.mark.parametrize('vector', VECTORS, ids=[vector['name'] for vector in VECTORS])
async def test_archive_frame_clock_parity(vector, remote, monkeypatch):
    rate = vector['sample_rate']
    if vector['producer'] == 'listen':
        # This harness uses the real CaptureTimeline and Listen empty-frame clock.
        frames = _frame_table(vector['events'])
    else:
        assert vector['producer'] == 'pusher'
        _window_harness(remote, monkeypatch)
        regional = _enable_regional_route(remote, monkeypatch)
        packets = [struct.pack('<I', 103) + b'conversation']
        for value, (_, arrival) in enumerate(vector['events'], 1):
            packets.append(struct.pack('<Id', 101, arrival) + bytes((value, 0)) * 160)
        sock = Socket(packets)
        await pusher._websocket_util_trigger(sock, 'owner', rate, audio_custody=1)
        [receipt] = _sent_receipts(sock)
        assert receipt.bucket == regional.name
        frames = json.loads(regional.blob(receipt.manifest_path).data)['frames']

    assert len(frames) == len(vector['frames'])
    for actual, expected in zip(frames, vector['frames'], strict=True):
        assert {key: actual[key] for key in ('sequence', 'samples', 'gap_before')} == {
            key: expected[key] for key in ('sequence', 'samples', 'gap_before')
        }
        assert actual['start'] == pytest.approx(expected['start'], rel=0, abs=1e-9)
    assert validate_frames(frames, rate, allow_empty=True) == vector['samples']
    assert sum(row['gap_before'] + (row['samples'] == 0) for row in frames) == vector['gaps']

    spans = entries(frames, rate, {}, allow_empty=True)
    assert len(spans) == len(vector['spans'])
    for actual, expected in zip(spans, vector['spans'], strict=True):
        assert actual['timestamp'] == pytest.approx(expected['start'], rel=0, abs=1e-9)
        assert actual['raw_offset_samples'] == expected['offset']
        assert actual['span']['samples'] == expected['samples']

    if unrepaired := vector.get('unrepaired_frame'):
        invalid = [dict(row) for row in frames]
        invalid[unrepaired['index']].update(start=unrepaired['start'], gap_before=True)
        with pytest.raises(ValueError, match='capture frames overlap'):
            validate_frames(invalid, rate, allow_empty=True)

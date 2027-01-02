"""Opus frames longer than the negotiated duration must still decode.

`Decoder.decode(data, frame_size)` treats `frame_size` as the capacity of the output
buffer, not as a declaration of the packet's frame length; libopus answers
OPUS_BUFFER_TOO_SMALL when a packet holds more samples than fit. Passing the negotiated
duration therefore dropped every frame of any session whose client sent longer frames
than its `codec` query parameter implied — prod logged a sustained
`Listen audio frame decode failed codec=opus type=OpusError` storm with no audio ever
reaching STT, the ring buffer, or the audio-bytes consumers.
"""

import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from routers.listen import receiver as receiver_module
from routers.listen.conversations import LiveConversationController, _PendingSeal
from routers.listen.edge import GAP, VAD_PRESENT, VAD_ROTATIONS
from routers.listen.receiver import ListenReceiver, opus_decode_capacity


@pytest.fixture
def anyio_backend():
    return 'asyncio'


class _BufferTooSmall(Exception):
    """Stands in for opuslib.OpusError(b'buffer too small')."""


class _ContractOpusDecoder:
    """Mirrors libopus' decode contract for a fixed frame length.

    Real `opuslib.Decoder.decode` writes at most `samples_per_frame` samples and raises
    when the caller's buffer cannot hold them, so the buffer size only ever needs to be
    large enough — a 10 ms packet under a 120 ms buffer still yields 10 ms of PCM.
    """

    def __init__(self, samples_per_frame: int):
        self.samples_per_frame = samples_per_frame
        self.rejected = 0

    def decode(self, data: bytes, frame_size: int) -> bytes:
        if frame_size < self.samples_per_frame:
            self.rejected += 1
            raise _BufferTooSmall('buffer too small')
        return b'\x01\x02' * self.samples_per_frame


class _FramesWebSocket:
    def __init__(self, frames):
        self.frames = iter(frames)

    async def receive(self):
        return next(self.frames)


class _RingBuffer:
    def __init__(self):
        self.written = bytearray()

    def write(self, pcm: bytes, _timestamp: float) -> None:
        self.written.extend(pcm)


def _host(websocket, sample_rate: int, ring_buffer, audio_bytes):
    return SimpleNamespace(
        request=SimpleNamespace(websocket=websocket, uid='test-uid', codec='opus', sample_rate=sample_rate),
        state=SimpleNamespace(
            current_conversation_id=None,
            active=True,
            close_code=1001,
            last_audio_received_time=None,
            last_activity_time=None,
            first_audio_byte_timestamp=None,
            last_usage_record_timestamp=None,
            audio_ring_buffer=ring_buffer,
        ),
        limits=SimpleNamespace(ws_receive_timeout=1.0),
        is_multi_channel=False,
        use_custom_stt=True,
        audio_bytes_send=lambda pcm, _now: audio_bytes.extend(pcm),
        transcripts=SimpleNamespace(enqueue=lambda _segments: None),
        start_live_transcription=lambda: None,
    )


def test_opus_decode_capacity_covers_the_longest_opus_frame():
    # 120 ms is the longest frame Opus can carry, so no legal packet can overflow it.
    assert opus_decode_capacity(16000) == 1920
    assert opus_decode_capacity(48000) == 5760
    assert opus_decode_capacity(8000) == 960


@pytest.mark.anyio
@pytest.mark.parametrize('frame_ms', [20, 40, 60])
async def test_receiver_decodes_frames_longer_than_the_negotiated_duration(frame_ms):
    sample_rate = 16000
    samples_per_frame = sample_rate // 1000 * frame_ms
    ring_buffer = _RingBuffer()
    audio_bytes = bytearray()
    websocket = _FramesWebSocket(
        [
            {'bytes': b'opus-frame-1'},
            {'bytes': b'opus-frame-2'},
            {'type': 'websocket.disconnect', 'code': 1000},
        ]
    )
    decoder = _ContractOpusDecoder(samples_per_frame)
    receiver = ListenReceiver(_host(websocket, sample_rate, ring_buffer, audio_bytes), [], {})
    receiver.opus_decoder = decoder

    await receiver.receive_data()

    assert decoder.rejected == 0
    assert len(ring_buffer.written) == 2 * samples_per_frame * 2
    assert len(audio_bytes) == 2 * samples_per_frame * 2


@pytest.mark.anyio
async def test_receiver_still_decodes_the_negotiated_ten_millisecond_frame():
    sample_rate = 16000
    ring_buffer = _RingBuffer()
    audio_bytes = bytearray()
    websocket = _FramesWebSocket(
        [
            {'bytes': b'opus-frame-1'},
            {'type': 'websocket.disconnect', 'code': 1000},
        ]
    )
    receiver = ListenReceiver(_host(websocket, sample_rate, ring_buffer, audio_bytes), [], {})
    receiver.opus_decoder = _ContractOpusDecoder(160)

    await receiver.receive_data()

    # A larger buffer never inflates the output: the packet's own frame length decides it.
    assert len(ring_buffer.written) == 160 * 2
    assert len(audio_bytes) == 160 * 2


@pytest.mark.anyio
async def test_multi_channel_receiver_decodes_frames_longer_than_twenty_milliseconds():
    sample_rate = 16000
    samples_per_frame = sample_rate // 1000 * 60
    host = SimpleNamespace(
        request=SimpleNamespace(uid='test-uid', codec='opus', sample_rate=sample_rate),
        state=SimpleNamespace(
            current_conversation_id=None, fair_use_dg_budget_exhausted=False, fair_use_track_dg_usage=False
        ),
        is_multi_channel=True,
        use_custom_stt=True,
        audio_bytes_send=None,
    )
    receiver = ListenReceiver(host, [SimpleNamespace()], {1: 0})
    decoder = _ContractOpusDecoder(samples_per_frame)
    receiver.multi_opus_decoders[0] = decoder

    await receiver._handle_multi_channel_audio(b'\x01opus-frame-1')

    assert decoder.rejected == 0


@pytest.mark.anyio
async def test_lep1_preserves_frame_bytes_timestamps_and_archive_rows(monkeypatch):
    raw = [b'opus-packet-a', b'opus-packet-b']
    pcm = b'\x01\x02' * 160
    receipts = [1765324800, 1765324801]
    disconnect = {'type': 'websocket.disconnect', 'code': 1000}

    async def run(messages, *, edge, stop_after_first=False):
        class Socket(_FramesWebSocket):
            send_json = AsyncMock()

        ring = _RingBuffer()
        sends = []
        socket = Socket([*messages, disconnect])
        host = _host(socket, 16000, ring, bytearray())
        host.request.listen_edge = edge
        host.audio_bytes_send = lambda data, at: sends.append((bytes(data), at))
        instance = ListenReceiver(host, [], {})
        instance.opus_decoder = None if edge else _ContractOpusDecoder(160)

        def stop_ingress(*_args, **_kwargs):
            host.state.active = False

        instance.raw_archive.append = AsyncMock(side_effect=stop_ingress if stop_after_first else None)
        instance._teardown_body = AsyncMock()
        timestamps = iter(receipts)

        async def receive():
            if not edge:
                # The frame timestamp and activity timestamp read the same
                # clock throughout processing of this message.
                monkeypatch.setattr(
                    receiver_module, 'time', SimpleNamespace(time=lambda: current[0], monotonic=lambda: 0)
                )
                current[0] = next(timestamps, receipts[-1])
            return await _FramesWebSocket.receive(socket)

        current = [receipts[0]]
        socket.receive = receive
        await instance.receive_data()
        return sends, bytes(ring.written), instance.raw_archive.append.await_args_list, host.state.close_code

    frames = b''.join(struct.pack('<qHIH', at * 10**9, len(data), len(pcm), 0) for at, data in zip(receipts, raw))
    binary = struct.pack('<4sBBIHI', b'LEP1', 1, 0, 0, 2, 16000) + frames + b''.join(raw) + pcm * 2
    expected = await run([{'bytes': data} for data in raw], edge=False)
    assert expected[0] == list(zip([pcm, pcm], receipts))
    assert await run([{'bytes': binary}], edge=True) == expected

    invalid = bytearray(binary)
    invalid[6] = 1
    sends, ring, archive, close = await run([{'bytes': bytes(invalid)}], edge=True)
    assert (sends, ring, archive, close) == ([], b'', [], 1011)

    sends, ring, archive, _ = await run([{'bytes': binary}], edge=True, stop_after_first=True)
    assert (sends, ring, archive) == (expected[0][:1], pcm, expected[2][:1])


@pytest.mark.anyio
async def test_lep1_preserves_audio_with_partial_or_missing_vad(monkeypatch):
    def packet(seq, flags, pcm, vad=b''):
        raw = b'opus-packet'
        header = struct.pack('<4sBBIHI', b'LEP1', 1, flags, seq, 1, 16000)
        frame = struct.pack('<qHIH', (seq + 1) * 10**9, len(raw), len(pcm), 0)
        return {'bytes': header + frame + raw + pcm + vad}

    short_pcm = b'\x01\x02' * 2
    partial_pcm = b'\x01\x02' * 1022
    gap_pcm = b'\x01\x02' * 512
    socket = _FramesWebSocket(
        [
            packet(0, VAD_PRESENT, short_pcm, struct.pack('<QHff', 1024, 2, 0.75, 0.9)),
            packet(1, VAD_PRESENT, partial_pcm, struct.pack('<QHf', 512, 1, 0.75)),
            packet(2, GAP, gap_pcm),
            {'type': 'websocket.disconnect', 'code': 1000},
        ]
    )
    socket.send_json = AsyncMock()
    ring = _RingBuffer()
    host = _host(socket, 16000, ring, bytearray())
    host.request.listen_edge = True
    host.server_batch_only = True
    clock = Mock()
    monkeypatch.setattr(receiver_module, 'SpeechClock', Mock(return_value=clock))
    monkeypatch.delenv('LISTEN_EDGE_SHADOW_VAD', raising=False)
    receiver = ListenReceiver(host, [], {})
    receiver.raw_archive.append = AsyncMock()
    receiver._teardown_body = AsyncMock()

    await receiver.receive_data()

    assert host.state.close_code == 1000
    assert bytes(ring.written) == short_pcm + partial_pcm + gap_pcm
    clock.accept.assert_called_once_with(short_pcm, 1.0)
    assert clock.accept_windows.call_args_list == [call((0.0, 0.75), 2.0), call((0.0,), 3.0)]


@pytest.mark.anyio
async def test_direct_batch_quiet_rollover_counts_once_only_after_seal(monkeypatch):
    monkeypatch.setenv('LISTEN_EDGE_SHADOW_VAD', '1')
    socket = _FramesWebSocket([{'type': 'websocket.disconnect', 'code': 1000}])
    host = _host(socket, 16000, _RingBuffer(), bytearray())
    host.server_batch_only = True
    host.use_custom_stt = False
    host.receiver = ListenReceiver(host, [], {})
    host.receiver._teardown_body = AsyncMock()
    host.receiver.raw_archive = AsyncMock()
    await host.receiver.receive_data()
    assert host.receiver.edge_vad_cohort == 'direct'

    controller = LiveConversationController(host)
    controller._unsealed_rotations['old'] = _PendingSeal(controller.clock(), timeout_rollover=True)
    controller.process_conversation = AsyncMock(side_effect=[False, True])
    counter = VAD_ROTATIONS.labels('direct')
    before = counter._value.get()
    await controller._seal_rotated()
    assert counter._value.get() == before
    await controller._seal_rotated(final=True)
    await controller._seal_rotated(final=True)
    assert counter._value.get() == before + 1

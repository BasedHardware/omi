"""The local Parakeet service's endpointing and wire, with a fake model and a fake voice detector.

The wire assertions mirror what the backend's Parakeet clients rely on
(utils/stt/streaming.py ParakeetWebSocketSocket, utils/stt/pre_recorded.py):
a ``{"type": "ready"}`` frame before audio, JSON segment objects with ``text``,
``1013 service_not_ready`` while loading, a ``1000`` close after ``finalize``,
and a ``{"text", "segments"}`` body from the transcribe routes.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import threading
import time
import wave
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
aiohttp = pytest.importorskip("aiohttp")
from aiohttp import WSMsgType  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import listen_probe  # noqa: E402
from dev_harness import local_stt_service as service  # noqa: E402

SR = service.SAMPLE_RATE
LOUD = 0.3


def energy_vad():
    """Speech when a window is loud; stands in for Silero."""
    return lambda window: 1.0 if float(np.abs(window).mean()) > 0.05 else 0.0


def audio(*parts: tuple[str, float]) -> np.ndarray:
    chunks = [
        np.full(int(seconds * SR), LOUD if kind == "speech" else 0.0, dtype=np.float32) for kind, seconds in parts
    ]
    return np.concatenate(chunks)


def pcm16(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


class FakeWords:
    """Returns one word per second of loud audio, with clocks in the padded input's timeline."""

    def __init__(self) -> None:
        self.inputs: list[np.ndarray] = []

    def transcribe_batch(self, samples):
        self.inputs.extend(samples)
        out = []
        for padded in samples:
            loud = np.flatnonzero(np.abs(padded) > 0.05)
            if loud.size == 0:
                out.append([])
                continue
            start, end = loud[0] / SR, (loud[-1] + 1) / SR
            count = max(1, int(round(end - start)))
            step = (end - start) / count
            out.append(
                [{"word": f"w{i}", "timestamp": [start + i * step, start + (i + 1) * step]} for i in range(count)]
            )
        return out


# --- endpointing ---------------------------------------------------------------------------


def test_one_utterance_between_pauses_starts_at_the_pre_roll() -> None:
    endpointer = service.Endpointer(energy_vad())
    utterances = endpointer.feed(audio(("silence", 1.0), ("speech", 2.0), ("silence", 1.0)))
    assert len(utterances) == 1
    utterance = utterances[0]
    window = service.WINDOW_SAMPLES / SR
    assert utterance.start_s == pytest.approx(1.0 - service.PRE_ROLL_S, abs=2 * window)
    assert utterance.samples.size / SR == pytest.approx(2.0 + service.PRE_ROLL_S + service.HANGOVER_S, abs=3 * window)
    assert endpointer.flush() == []


def test_short_pause_does_not_split_but_a_long_one_does() -> None:
    endpointer = service.Endpointer(energy_vad())
    utterances = endpointer.feed(
        audio(("speech", 1.0), ("silence", 0.3), ("speech", 1.0), ("silence", 1.0), ("speech", 1.0), ("silence", 1.0))
    )
    assert len(utterances) == 2


def test_continuous_speech_is_cut_at_the_maximum_length() -> None:
    endpointer = service.Endpointer(energy_vad(), max_utterance_s=4.0)
    utterances = endpointer.feed(audio(("speech", 10.0))) + endpointer.flush()
    assert len(utterances) == 3
    assert all(u.samples.size / SR <= 4.0 + service.WINDOW_SAMPLES / SR for u in utterances)
    assert utterances[1].start_s == pytest.approx(utterances[0].start_s + utterances[0].samples.size / SR, abs=0.05)


def test_flush_returns_speech_that_had_no_closing_pause() -> None:
    endpointer = service.Endpointer(energy_vad())
    assert endpointer.feed(audio(("speech", 1.0))) == []
    assert len(endpointer.flush()) == 1


def test_a_click_is_not_an_utterance() -> None:
    endpointer = service.Endpointer(energy_vad())
    click = np.zeros(SR, dtype=np.float32)
    click[SR // 2 : SR // 2 + service.WINDOW_SAMPLES] = LOUD
    assert endpointer.feed(np.concatenate([click, np.zeros(SR, dtype=np.float32)])) == []


def test_feeding_in_odd_sized_frames_matches_one_block() -> None:
    signal = audio(("silence", 0.5), ("speech", 1.5), ("silence", 1.0))
    whole = service.Endpointer(energy_vad()).feed(signal)
    pieces = service.Endpointer(energy_vad())
    split = []
    for offset in range(0, signal.size, 1234):
        split.extend(pieces.feed(signal[offset : offset + 1234]))
    assert [(u.start_s, u.samples.size) for u in split] == [(u.start_s, u.samples.size) for u in whole]


def test_resample_and_pcm_conversion() -> None:
    assert service.resample(np.ones(8000, dtype=np.float32), 8000).size == 16000
    assert service.resample(np.ones(10, dtype=np.float32), SR).size == 10
    assert service.pcm16_to_float(b"\x00\x40\x01").tolist() == [0.5]  # odd trailing byte dropped


# --- transcription -------------------------------------------------------------------------


def test_segment_removes_the_edge_padding_from_word_clocks() -> None:
    words = FakeWords()
    transcriber = service.Transcriber(words)
    segment = transcriber.segment(service.Utterance(start_s=10.0, samples=audio(("silence", 0.5), ("speech", 2.0))))
    assert words.inputs[0].size >= service.MIN_MODEL_INPUT_S * SR
    assert segment is not None
    assert segment["text"] == "w0 w1"
    assert segment["start"] == pytest.approx(10.5, abs=0.01)
    assert segment["end"] == pytest.approx(12.5, abs=0.01)
    assert segment["speaker"] == "SPEAKER_0"
    assert segment["is_user"] is False and segment["person_id"] is None


def test_silent_utterance_has_no_segment() -> None:
    assert service.Transcriber(FakeWords()).segment(service.Utterance(0.0, np.zeros(SR, dtype=np.float32))) is None


def test_short_input_is_padded_to_the_model_minimum() -> None:
    words = FakeWords()
    service.Transcriber(words).words(np.full(1600, LOUD, dtype=np.float32))
    assert words.inputs[0].size == int(service.MIN_MODEL_INPUT_S * SR)


# --- wire ----------------------------------------------------------------------------------


def _wav(samples: np.ndarray, rate: int = SR) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm16(samples))
    return buffer.getvalue()


def _run(app, scenario) -> None:
    async def main() -> None:
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            await scenario(client)
        finally:
            await client.close()

    asyncio.run(main())


def _app(loaded: bool = True, **kwargs):
    transcriber = service.Transcriber(FakeWords())
    return service.build_app(lambda: transcriber if loaded else None, energy_vad, **kwargs)


def test_stream_sends_ready_then_segments_then_closes_normally_after_finalize() -> None:
    async def scenario(client) -> None:
        ws = await client.ws_connect("/v3/stream?sample_rate=16000")
        assert json.loads((await ws.receive()).data) == {"type": "ready"}
        speech = pcm16(audio(("speech", 2.0), ("silence", 1.0)))
        for offset in range(0, len(speech), 3200):
            await ws.send_bytes(speech[offset : offset + 3200])
        segment = json.loads((await ws.receive(timeout=5)).data)
        assert segment["text"] == "w0 w1" and segment["speaker"] == "SPEAKER_0"
        # Speech still open at finalize is flushed before the close.
        await ws.send_bytes(pcm16(audio(("speech", 1.0))))
        await ws.send_str("finalize")
        tail = await ws.receive(timeout=5)
        assert tail.type == WSMsgType.TEXT and json.loads(tail.data)["text"] == "w0"
        closing = await ws.receive(timeout=5)
        assert closing.type == WSMsgType.CLOSE and closing.data == 1000

    _run(_app(), scenario)


def test_midstream_flush_commits_only_audio_before_each_barrier() -> None:
    async def scenario(client) -> None:
        ws = await client.ws_connect("/v3/stream?sample_rate=16000")
        assert (await ws.receive_json())["type"] == "ready"
        for index in range(2):
            await ws.send_bytes(pcm16(audio(("speech", 1.0))))
            await ws.send_str("flush")
            segment = await ws.receive_json(timeout=5)
            assert segment["text"] == "w0"
            assert index <= segment["start"] < index + 1
            assert await ws.receive_json(timeout=5) == {"type": "flushed"}
        await ws.send_str("finalize")
        assert (await ws.receive(timeout=5)).type == WSMsgType.CLOSE

    _run(_app(), scenario)


def test_flush_keeps_servicing_websocket_control_frames(monkeypatch) -> None:
    async def scenario(client) -> None:
        decoding = asyncio.Event()
        release = asyncio.Event()
        original = service._live_segment

        async def delayed_segment(*args):
            decoding.set()
            await release.wait()
            return await original(*args)

        monkeypatch.setattr(service, "_live_segment", delayed_segment)
        ws = await client.ws_connect("/v3/stream?sample_rate=16000", autoping=False)
        assert await ws.receive_json(timeout=5) == {"type": "ready"}
        await ws.send_bytes(pcm16(audio(("speech", 1.0))))
        await ws.send_str("flush")
        try:
            await asyncio.wait_for(decoding.wait(), timeout=5)
            await ws.ping(b"checkpoint")
            pong = await ws.receive(timeout=5)
            assert pong.type == WSMsgType.PONG and pong.data == b"checkpoint"
        finally:
            release.set()
        assert (await ws.receive_json(timeout=5))["text"] == "w0"
        assert await ws.receive_json(timeout=5) == {"type": "flushed"}

    _run(_app(), scenario)


def test_stream_resamples_8khz_input() -> None:
    async def scenario(client) -> None:
        ws = await client.ws_connect("/v3/stream?sample_rate=8000")
        await ws.receive()
        eight_k = audio(("speech", 2.0), ("silence", 1.0))[::2]
        await ws.send_bytes(pcm16(eight_k))
        segment = json.loads((await ws.receive(timeout=5)).data)
        assert segment["end"] == pytest.approx(2.0, abs=0.1)
        await ws.close()

    _run(_app(), scenario)


def test_stream_while_loading_closes_service_not_ready() -> None:
    async def scenario(client) -> None:
        ws = await client.ws_connect("/v3/stream")
        message = await ws.receive(timeout=5)
        assert message.type == WSMsgType.CLOSE
        assert message.data == 1013 and message.extra == "service_not_ready"
        health = await client.get("/health")
        assert health.status == 503 and (await health.json())["ready"] is False

    _run(_app(loaded=False), scenario)


def test_stream_over_capacity_closes_capacity_full() -> None:
    async def scenario(client) -> None:
        ws = await client.ws_connect("/v3/stream")
        message = await ws.receive(timeout=5)
        assert message.data == 1013 and message.extra == "capacity_full"

    _run(_app(max_streams=0), scenario)


def test_transcribe_routes_answer_with_the_parakeet_envelope() -> None:
    body = _wav(audio(("silence", 0.5), ("speech", 2.0), ("silence", 1.0), ("speech", 1.0)))

    async def scenario(client) -> None:
        health = await client.get("/health")
        assert health.status == 200 and (await health.json()) == {"status": "healthy", "ready": True}

        form = aiohttp.FormData()
        form.add_field("file", body, filename="audio.wav", content_type="audio/wav")
        form.add_field("diarize", "true")
        v2 = await (await client.post("/v2/transcribe", data=form)).json()
        assert v2["text"] == "w0 w1 w0"
        assert [s["speaker"] for s in v2["segments"]] == ["SPEAKER_00", "SPEAKER_00"]
        assert v2["segments"][0]["start"] == pytest.approx(0.5, abs=0.05)

        form = aiohttp.FormData()
        form.add_field("file", body, filename="audio.wav", content_type="audio/wav")
        v1 = await (await client.post("/v1/transcribe", data=form)).json()
        assert v1["text"] == "w0 w1 w0" and set(v1["segments"][0]) == {"text", "start", "end"}

        silent = aiohttp.FormData()
        silent.add_field("file", _wav(np.zeros(SR, dtype=np.float32)), filename="a.wav")
        assert await (await client.post("/v2/transcribe", data=silent)).json() == {"text": "", "segments": []}

        missing = await client.post("/v2/transcribe", data=aiohttp.FormData({"other": "x"}))
        assert missing.status == 422
        language = await client.post("/v2/language", data=aiohttp.FormData({"file": "x"}))
        assert language.status == 503  # callers keep their vendor path

    _run(_app(), scenario)


def test_transcribe_while_loading_is_503() -> None:
    async def scenario(client) -> None:
        form = aiohttp.FormData()
        form.add_field("file", _wav(audio(("speech", 1.0))), filename="audio.wav")
        assert (await client.post("/v1/transcribe", data=form)).status == 503

    _run(_app(loaded=False), scenario)


class HeldWords(FakeWords):
    """FakeWords whose decode does not return until the test releases it: a model busy with a backlog."""

    def __init__(self) -> None:
        super().__init__()
        self.release = threading.Event()
        self.entered = threading.Event()

    def transcribe_batch(self, samples):
        self.entered.set()
        assert self.release.wait(10)
        return super().transcribe_batch(samples)


def test_stream_answers_keepalive_pings_while_the_model_is_busy() -> None:
    # The backend's websockets client pings every 20 s and drops the socket after 20 s without a
    # pong (1006): the reader must keep answering while an utterance waits for the model.
    words = HeldWords()
    transcriber = service.Transcriber(words)

    async def scenario(client) -> None:
        ws = await client.ws_connect("/v3/stream", autoping=False)
        assert json.loads((await ws.receive()).data) == {"type": "ready"}
        await ws.send_bytes(pcm16(audio(("speech", 2.0), ("silence", 1.0))))
        assert await asyncio.to_thread(words.entered.wait, 5)
        await ws.ping(b"alive")
        pong = await ws.receive(timeout=2)
        assert pong.type == WSMsgType.PONG and pong.data == b"alive"
        words.release.set()
        segment = await ws.receive(timeout=5)
        assert json.loads(segment.data)["text"] == "w0 w1"
        await ws.close()

    try:
        _run(service.build_app(lambda: transcriber, energy_vad), scenario)
    finally:
        words.release.set()


def test_a_waiting_live_utterance_takes_the_model_before_a_waiting_file_utterance() -> None:
    lock = service.ModelLock()
    order: list[str] = []
    held, release = threading.Event(), threading.Event()

    def backlog_file() -> None:
        with lock.hold(live=False):
            held.set()
            assert release.wait(5)

    def waiter(name: str, live: bool) -> None:
        with lock.hold(live=live):
            order.append(name)

    first = threading.Thread(target=backlog_file)
    first.start()
    assert held.wait(5)
    queued_file = threading.Thread(target=waiter, args=("file", False))
    queued_file.start()
    live = threading.Thread(target=waiter, args=("live", True))
    live.start()
    deadline = time.monotonic() + 5
    while lock._live_waiting != 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    release.set()
    for thread in (first, queued_file, live):
        thread.join(5)
    assert order == ["live", "file"]


def test_decode_upload_downmixes_and_resamples_wav() -> None:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(pcm16(np.full(16000, 0.5, dtype=np.float32)))  # 8000 stereo frames = 1 s
    samples = service.decode_upload(buffer.getvalue())
    assert samples.size == SR
    assert float(samples.mean()) == pytest.approx(0.5, abs=0.01)


# --- probe helpers -------------------------------------------------------------------------


def test_probe_recall_is_order_free_and_punctuation_blind() -> None:
    expected = "He began a confused complaint against the wizard."
    assert listen_probe.recall(expected, "he began a confused complaint against the wizard,") == 1.0
    assert listen_probe.recall(expected, "he began") == pytest.approx(2 / 8)
    assert listen_probe.recall("", "anything") == 1.0


def test_probe_reads_segments_only_from_segment_lists() -> None:
    assert listen_probe.transcript_segments([{"text": "hi"}, {"text": " "}, "x"]) == [{"text": "hi"}]
    assert listen_probe.transcript_segments({"type": "ready", "status": "ready"}) == []


def test_probe_frames_and_url() -> None:
    frames = listen_probe.pcm_frames(b"\0" * 6500)
    assert [len(frame) for frame in frames] == [3200, 3200, 100]
    url = listen_probe.listen_url("http://127.0.0.1:11000", "opus", "en")
    assert url.startswith("ws://127.0.0.1:11000/v4/listen?")
    assert "codec=opus" in url and "sample_rate=16000" in url and "source=omi" in url


def test_probe_waits_for_the_listen_ready_event_only() -> None:
    assert listen_probe.is_ready({"type": "service_status", "status": "ready"})
    assert not listen_probe.is_ready({"type": "service_status", "status": "stt_initiating"})
    assert not listen_probe.is_ready([{"text": "ready"}])


def test_the_live_executor_is_shut_down_with_the_app() -> None:
    app = _app()
    _run(app, lambda client: asyncio.sleep(0))
    executor = next(
        cell.cell_contents
        for hook in app.on_cleanup
        for cell in (hook.__closure__ or ())
        if type(cell.cell_contents).__name__ == "ThreadPoolExecutor"
    )
    assert executor._shutdown


def test_a_live_backlog_past_the_limit_drops_the_oldest() -> None:
    async def scenario() -> None:
        pending: asyncio.Queue = asyncio.Queue()
        dropped = [service.enqueue_live(pending, n, limit=3) for n in range(5)]
        assert dropped == [0, 0, 0, 1, 1]
        assert [pending.get_nowait() for _ in range(pending.qsize())] == [2, 3, 4]

    asyncio.run(scenario())

"""Keyless live speech-to-text for the local stack: the Parakeet service's wire, on this machine's CPU.

The backend's live ``parakeet`` model talks to a self-hosted Parakeet service
(``HOSTED_PARAKEET_API_URL``): a ``/v3/stream`` WebSocket for live audio and
``/v1/transcribe`` / ``/v2/transcribe`` for recorded files. Production's
service (``backend/parakeet``) needs a CUDA GPU. This process serves the same
routes and frames on CPU, so ``OMI_LOCAL_STT=parakeet make dev-up`` gives real
transcripts with no vendor key.

What is the same as production:

* the checkpoint: ``nvidia/parakeet-tdt-0.6b-v3`` at the revision the batch
  worker pins (``diarizer.batch_pipeline_startup.ASR_REVISION``), loaded and
  decoded through the batch worker's own adapter
  (``diarizer.batch_pipeline_models.ParakeetWords``) in CPU FP32, exactly as the
  prod-parity batch worker runs it;
* the voice detector: the backend's shared Silero model
  (``utils.stt.local_vad``);
* the wire: the readiness frame, PCM16 binary frames, the ``finalize`` text
  frame, one JSON object per segment, and ``1013 service_not_ready`` while
  the model loads.

What differs, and why it is fine for local testing:

* production streams with ``parakeet-rnnt-1.1b`` and a chunked decoder. This
  process cuts the stream at pauses and transcribes each utterance with the
  batch model, so a segment arrives after the speaker pauses (or after
  ``MAX_UTTERANCE_S`` of continuous speech), not word by word;
* every segment is ``SPEAKER_0``: there is no live speaker separation here;
* ``/v2/language`` answers 503, which callers already treat as "no verdict".

It runs in the batch worker's model runtime (``backend/.venv-eval``), not the
backend's environment. The checkpoint (2.5 GB) is downloaded from Hugging Face
on first start; it is not access-gated, so no token is needed.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import io
import json
import logging
import os
import sys
import threading
import time
import wave
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Protocol, Sequence

import numpy as np

SAMPLE_RATE = 16000
WINDOW_SAMPLES = 512  # Silero's window at 16 kHz (utils.stt.local_vad.VAD_WINDOW_SAMPLES)
VAD_THRESHOLD = 0.5
HANGOVER_S = 0.6  # pause that ends an utterance
PRE_ROLL_S = 0.3  # audio kept before the first speech window, so the first word is not clipped
MAX_UTTERANCE_S = 15.0  # continuous speech is cut here so a monologue still produces text
MIN_SPEECH_S = 0.1  # fewer speech windows than this is a click, not speech
EDGE_PAD_S = 0.25  # silence around each utterance; TDT can drop a word that starts at sample 0
MIN_MODEL_INPUT_S = 1.0
MAX_UPLOAD_BYTES = 256 * 1024 * 1024
MAX_STREAMS = 8
# Utterances a live stream may have waiting for the model. Past this the oldest is dropped and logged:
# the stream stays near real time instead of falling further behind for the rest of the session, and
# the drain after finalize stays inside the backend's 5 s wait.
MAX_LIVE_BACKLOG = 4
THREADS_ENV = "OMI_HARNESS_LOCAL_STT_THREADS"
ASR_REPO = "nvidia/parakeet-tdt-0.6b-v3"
ASR_FILE = "parakeet-tdt-0.6b-v3.nemo"
SPEAKER = "SPEAKER_0"

logger = logging.getLogger("harness_local_stt")


class SpeechProbability(Protocol):
    def __call__(self, window: np.ndarray) -> float: ...


class WordSource(Protocol):
    """``ParakeetWords.transcribe_batch``: one list of ``{'word', 'timestamp': [start, end]}`` per input."""

    def transcribe_batch(self, samples: Sequence[np.ndarray]) -> list[list[dict[str, Any]]]: ...


@dataclass
class Utterance:
    start_s: float
    samples: np.ndarray


def pcm16_to_float(pcm: bytes) -> np.ndarray:
    usable = len(pcm) - (len(pcm) % 2)
    return np.frombuffer(pcm[:usable], dtype="<i2").astype(np.float32) / 32768.0


def resample(samples: np.ndarray, rate: int) -> np.ndarray:
    """Linear resampling to 16 kHz. Enough for speech recognition; the phone and pendant already send 16 kHz."""
    if rate == SAMPLE_RATE or samples.size == 0:
        return samples
    count = int(round(samples.size * SAMPLE_RATE / rate))
    if count <= 0:
        return np.zeros(0, dtype=np.float32)
    positions = np.linspace(0, samples.size - 1, count, dtype=np.float64)
    return np.interp(positions, np.arange(samples.size), samples).astype(np.float32)


@dataclass
class Endpointer:
    """Cuts 16 kHz audio into utterances at pauses. Pure and deterministic given ``speech_probability``."""

    speech_probability: SpeechProbability
    threshold: float = VAD_THRESHOLD
    hangover_s: float = HANGOVER_S
    pre_roll_s: float = PRE_ROLL_S
    max_utterance_s: float = MAX_UTTERANCE_S
    min_speech_s: float = MIN_SPEECH_S
    _pending: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    _position: int = 0  # samples consumed into windows
    _pre_roll: list[np.ndarray] = field(default_factory=list)
    _utterance: list[np.ndarray] = field(default_factory=list)
    _utterance_start: int = 0
    _speech_windows: int = 0
    _silence_samples: int = 0
    _in_speech: bool = False

    def feed(self, samples: np.ndarray) -> list[Utterance]:
        self._pending = np.concatenate([self._pending, samples.astype(np.float32, copy=False)])
        done: list[Utterance] = []
        while self._pending.size >= WINDOW_SAMPLES:
            window = self._pending[:WINDOW_SAMPLES]
            self._pending = self._pending[WINDOW_SAMPLES:]
            done.extend(self._window(window))
        return done

    def flush(self) -> list[Utterance]:
        if self._in_speech and self._pending.size:
            self._utterance.append(self._pending)
        self._position += self._pending.size
        self._pre_roll.clear()
        self._pending = np.zeros(0, dtype=np.float32)
        return self._close()

    def _window(self, window: np.ndarray) -> list[Utterance]:
        speech = self.speech_probability(window) > self.threshold
        start = self._position
        self._position += WINDOW_SAMPLES
        if not self._in_speech:
            if not speech:
                self._pre_roll.append(window)
                keep = max(1, int(self.pre_roll_s * SAMPLE_RATE) // WINDOW_SAMPLES)
                del self._pre_roll[:-keep]
                return []
            self._in_speech = True
            self._utterance = [*self._pre_roll, window]
            self._utterance_start = start - WINDOW_SAMPLES * len(self._pre_roll)
            self._pre_roll = []
            self._speech_windows = 1
            self._silence_samples = 0
            return []
        self._utterance.append(window)
        if speech:
            self._speech_windows += 1
            self._silence_samples = 0
        else:
            self._silence_samples += WINDOW_SAMPLES
        if self._silence_samples >= self.hangover_s * SAMPLE_RATE:
            return self._close()
        if (self._position - self._utterance_start) >= self.max_utterance_s * SAMPLE_RATE:
            done = self._close()
            # Speech continues: the next window opens a new utterance with no pre-roll.
            return done
        return []

    def _close(self) -> list[Utterance]:
        if not self._in_speech:
            return []
        samples = np.concatenate(self._utterance) if self._utterance else np.zeros(0, dtype=np.float32)
        enough = self._speech_windows * WINDOW_SAMPLES >= self.min_speech_s * SAMPLE_RATE
        start_s = self._utterance_start / SAMPLE_RATE
        self._in_speech = False
        self._utterance = []
        self._speech_windows = 0
        self._silence_samples = 0
        return [Utterance(start_s=start_s, samples=samples)] if enough and samples.size else []


class ModelLock:
    """The model decodes one utterance at a time, and a waiting live utterance goes first.

    Recorded files (a pendant's sync backlog) are decoded utterance by utterance under the same
    lock as live speech. A plain lock let a backlog of files hold the model while a live stream's
    utterances queued behind them: on CPU each live utterance then took longer than its own audio,
    the stream fell further behind every utterance, and the backend's keepalive gave up on the
    socket. With this lock a live utterance waits for at most the one file utterance in progress.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._held = False
        self._live_waiting = 0

    @contextmanager
    def hold(self, *, live: bool) -> Iterator[None]:
        with self._condition:
            if live:
                self._live_waiting += 1
                try:
                    while self._held:
                        self._condition.wait()
                finally:
                    self._live_waiting -= 1
            else:
                while self._held or self._live_waiting:
                    self._condition.wait()
            self._held = True
        try:
            yield
        finally:
            with self._condition:
                self._held = False
                self._condition.notify_all()


class Transcriber:
    """One model, one utterance at a time; callers wait on a thread, never on the event loop."""

    def __init__(self, words: WordSource):
        self._words = words
        self._lock = ModelLock()

    def words(self, samples: np.ndarray, *, live: bool = False) -> list[dict[str, Any]]:
        pad = int(EDGE_PAD_S * SAMPLE_RATE)
        right = max(pad, int(MIN_MODEL_INPUT_S * SAMPLE_RATE) - samples.size - pad)
        padded = np.pad(samples.astype(np.float32, copy=False), (pad, right))
        with self._lock.hold(live=live):
            hypotheses = self._words.transcribe_batch([padded])
        duration = samples.size / SAMPLE_RATE
        result: list[dict[str, Any]] = []
        for word in hypotheses[0] if hypotheses else []:
            text = str(word.get("word") or "").strip()
            if not text:
                continue
            start, end = (float(value) - EDGE_PAD_S for value in word["timestamp"])
            result.append({"word": text, "start": min(max(start, 0.0), duration), "end": min(max(end, 0.0), duration)})
        return result

    def segment(self, utterance: Utterance, *, live: bool = False) -> dict[str, Any] | None:
        words = self.words(utterance.samples, live=live)
        if not words:
            return None
        return {
            "text": " ".join(word["word"] for word in words),
            "start": round(utterance.start_s + words[0]["start"], 2),
            "end": round(utterance.start_s + max(words[-1]["end"], words[0]["start"]), 2),
            "speaker": SPEAKER,
            "is_user": False,
            "person_id": None,
        }


def enqueue_live(pending: "asyncio.Queue[Any]", utterance: Any, limit: int = MAX_LIVE_BACKLOG) -> int:
    """Queue a live utterance, dropping the oldest waiting ones past ``limit``. Returns how many were dropped."""
    dropped = 0
    while pending.qsize() >= limit:
        pending.get_nowait()
        dropped += 1
    pending.put_nowait(utterance)
    if dropped:
        logger.warning("harness_local_stt event=live_backlog_dropped dropped=%d depth=%d", dropped, limit)
    return dropped


async def _live_segment(transcriber: Transcriber, executor: Executor, utterance: Utterance) -> dict[str, Any] | None:
    """One live utterance on the live executor, ahead of any file utterance waiting for the model."""
    began = time.monotonic()
    segment = await asyncio.get_running_loop().run_in_executor(
        executor, functools.partial(transcriber.segment, utterance, live=True)
    )
    logger.info(
        "harness_local_stt event=utterance audio_s=%.2f decode_ms=%d words=%d",
        utterance.samples.size / SAMPLE_RATE,
        (time.monotonic() - began) * 1000,
        len(segment["text"].split()) if segment else 0,
    )
    return segment


def decode_upload(data: bytes) -> np.ndarray:
    """16 kHz float samples from an uploaded file: PCM WAV, or anything soundfile reads."""
    try:
        with wave.open(io.BytesIO(data), "rb") as handle:
            channels, width, rate = handle.getnchannels(), handle.getsampwidth(), handle.getframerate()
            raw = handle.readframes(handle.getnframes())
        if width != 2:
            raise ValueError("only 16-bit PCM WAV is decoded without soundfile")
        samples = pcm16_to_float(raw)
        if channels > 1:
            samples = samples[: samples.size - samples.size % channels].reshape(-1, channels).mean(axis=1)
        return resample(samples, rate)
    except (wave.Error, EOFError, ValueError):
        pass
    import soundfile  # in the model runtime; imported here so the module loads without it

    samples, rate = soundfile.read(io.BytesIO(data), dtype="float32", always_2d=True)
    return resample(samples.mean(axis=1).astype(np.float32), int(rate))


def transcribe_file(transcriber: Transcriber, vad_factory: Callable[[], SpeechProbability], samples: np.ndarray):
    endpointer = Endpointer(vad_factory())
    utterances = endpointer.feed(samples) + endpointer.flush()
    segments = [segment for segment in (transcriber.segment(u) for u in utterances) if segment]
    return {"text": " ".join(segment["text"] for segment in segments), "segments": segments}


def silero_factory() -> Callable[[], SpeechProbability]:
    """Production's shared local Silero model; one recurrent state per stream."""
    from utils.stt import local_vad

    def make() -> SpeechProbability:
        state, context = local_vad.make_fresh_state()

        def probability(window: np.ndarray) -> float:
            nonlocal state, context
            value, state, context = local_vad.run_vad_window(window, state, context)
            return value

        return probability

    return make


def build_app(
    get_transcriber: Callable[[], Transcriber | None],
    vad_factory: Callable[[], SpeechProbability],
    *,
    max_streams: int = MAX_STREAMS,
):
    """The aiohttp application. ``get_transcriber`` returns None while the model loads."""
    from aiohttp import WSMsgType, web

    active = {"streams": 0}
    # Live utterances never wait for a thread behind whole files on the default executor.
    live_executor = ThreadPoolExecutor(max_workers=max(1, max_streams), thread_name_prefix="live-decode")

    async def health(_request):
        if get_transcriber() is None:
            return web.json_response({"status": "loading", "ready": False}, status=503)
        return web.json_response({"status": "healthy", "ready": True})

    async def language(_request):
        return web.json_response({"detail": "lid_unavailable"}, status=503)

    async def transcribe(request):
        transcriber = get_transcriber()
        if transcriber is None:
            return web.json_response({"detail": "service_not_ready"}, status=503)
        if request.content_length and request.content_length > MAX_UPLOAD_BYTES:
            return web.json_response({"detail": "upload too large"}, status=413)
        form = await request.post()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "file"):
            return web.json_response({"detail": "multipart field 'file' is required"}, status=422)
        data = upload.file.read()
        try:
            samples = decode_upload(data)
        except Exception as error:  # noqa: BLE001 - any decoder failure is the caller's bad input
            return web.json_response({"detail": f"unreadable audio ({type(error).__name__})"}, status=415)
        began = time.monotonic()
        result = await asyncio.get_running_loop().run_in_executor(
            None, transcribe_file, transcriber, vad_factory, samples
        )
        logger.info(
            "harness_local_stt event=file route=%s audio_s=%.2f decode_ms=%d segments=%d",
            request.path,
            samples.size / SAMPLE_RATE,
            (time.monotonic() - began) * 1000,
            len(result["segments"]),
        )
        if request.path == "/v2/transcribe":
            for segment in result["segments"]:
                segment["speaker"] = "SPEAKER_00"
        else:
            for segment in result["segments"]:
                for key in ("speaker", "is_user", "person_id"):
                    segment.pop(key, None)
        return web.json_response(result)

    async def stream(request):
        try:
            sample_rate = int(request.query.get("sample_rate", SAMPLE_RATE))
        except ValueError:
            sample_rate = SAMPLE_RATE
        websocket = web.WebSocketResponse(max_msg_size=10 * 1024 * 1024)
        await websocket.prepare(request)
        transcriber = get_transcriber()
        if transcriber is None:
            await websocket.close(code=1013, message=b"service_not_ready")
            return websocket
        if active["streams"] >= max_streams:
            await websocket.close(code=1013, message=b"capacity_full")
            return websocket
        active["streams"] += 1
        endpointer = Endpointer(vad_factory())
        finalize = False
        dropped_before_flush = 0
        pending: asyncio.Queue[Utterance | None] = asyncio.Queue()

        async def decode(
            queue: asyncio.Queue[Utterance | None],
            previous: "asyncio.Task[None] | None" = None,
            dropped: int = 0,
        ) -> None:
            # Beside the reader, never inside it: aiohttp answers the client's keepalive ping only
            # from receive(), so a reader that waited on the model stopped answering, and the
            # backend closed the socket (1006, keepalive ping timeout) while a sync backlog decoded.
            if previous is not None:
                await previous
                if websocket.closed:
                    return
                await websocket.send_json({"type": "flush_failed" if dropped else "flushed"})
            while (utterance := await queue.get()) is not None:
                segment = await _live_segment(transcriber, live_executor, utterance)
                if websocket.closed:
                    return  # nobody can receive the rest; stop holding live priority on the model
                if segment is None:
                    continue
                try:
                    await websocket.send_str(json.dumps(segment))
                except ConnectionResetError:
                    return

        decoder = asyncio.create_task(decode(pending))

        def decoder_ended(task: "asyncio.Task[None]") -> None:
            if not task.cancelled() and task.exception() is not None:
                logger.error("harness_local_stt event=decode_failed exception_type=%s", type(task.exception()).__name__)

        decoder.add_done_callback(decoder_ended)
        logger.info("harness_local_stt event=stream_open sample_rate=%d", sample_rate)
        try:
            await websocket.send_json({"type": "ready"})
            async for message in websocket:
                if message.type == WSMsgType.BINARY:
                    if decoder.done():
                        break  # the decoder died (logged): stop buffering audio nobody will decode
                    for utterance in endpointer.feed(resample(pcm16_to_float(message.data), sample_rate)):
                        dropped_before_flush += enqueue_live(pending, utterance)
                elif message.type == WSMsgType.TEXT and message.data == "flush":
                    # Drain the existing FIFO, including the current partial utterance. Keep
                    # the endpointer's sample clock across the cut on this connection.
                    for utterance in endpointer.flush():
                        pending.put_nowait(utterance)
                    pending.put_nowait(None)
                    pending = asyncio.Queue()
                    decoder = asyncio.create_task(decode(pending, decoder, dropped_before_flush))
                    dropped_before_flush = 0
                    decoder.add_done_callback(decoder_ended)
                elif message.type == WSMsgType.TEXT and message.data == "finalize":
                    finalize = True
                    break
                elif message.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED, WSMsgType.ERROR):
                    break
            if not websocket.closed:
                for utterance in endpointer.flush():
                    enqueue_live(pending, utterance)
                pending.put_nowait(None)
                if not decoder.done():
                    await decoder
                if finalize and not websocket.closed:
                    await websocket.close(code=1000)
        finally:
            if not decoder.done():
                decoder.cancel()  # the client left: nobody reads what is still queued
                await asyncio.gather(decoder, return_exceptions=True)
            active["streams"] -= 1
            logger.info("harness_local_stt event=stream_closed finalize=%s", finalize)
        return websocket

    app = web.Application(client_max_size=MAX_UPLOAD_BYTES)

    async def stop_live_executor(_app) -> None:
        # Streams are already cancelled; queued decodes are dropped, a running one finishes on its thread.
        live_executor.shutdown(wait=False, cancel_futures=True)

    app.on_cleanup.append(stop_live_executor)
    app.router.add_get("/health", health)
    app.router.add_post("/v1/transcribe", transcribe)
    app.router.add_post("/v2/transcribe", transcribe)
    app.router.add_post("/v2/language", language)
    app.router.add_get("/v3/stream", stream)
    return app


def load_parakeet_words() -> WordSource:
    """Production's pinned checkpoint through the batch worker's own adapter, CPU FP32."""
    import torch
    import nemo.collections.asr as nemo_asr
    from huggingface_hub import hf_hub_download

    from diarizer.batch_pipeline_models import ParakeetWords, pin_parakeet_decoding
    from diarizer.batch_pipeline_startup import ASR_REVISION
    from nemo.utils import logging as nemo_logging

    nemo_logging.setLevel(logging.WARNING)  # NeMo logs an INFO line on every decode
    threads = int(os.environ.get(THREADS_ENV, "0") or 0)
    if threads > 0:
        torch.set_num_threads(threads)
    checkpoint = hf_hub_download(ASR_REPO, ASR_FILE, revision=ASR_REVISION)
    model = nemo_asr.models.ASRModel.restore_from(checkpoint, map_location="cpu").to(torch.float32).eval()
    pin_parakeet_decoding(model, cuda_graphs=False)
    return ParakeetWords(model, cuda_graphs=False)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    for noisy in ("nemo_logger", "nemo", "aiohttp.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    from aiohttp import web

    loaded: dict[str, Transcriber] = {}

    def load() -> None:
        began = time.monotonic()
        try:
            transcriber = Transcriber(load_parakeet_words())
            transcriber.words(np.zeros(SAMPLE_RATE, dtype=np.float32))  # first decode builds NeMo's decoding state
        except Exception as error:  # noqa: BLE001 - the process must say why and exit, not hang at "loading"
            logger.error("harness_local_stt event=load_failed error=%s: %s", type(error).__name__, error)
            os._exit(1)
        loaded["transcriber"] = transcriber
        logger.info("harness_local_stt event=ready model=%s device=cpu load_s=%.1f", ASR_REPO, time.monotonic() - began)

    app = build_app(lambda: loaded.get("transcriber"), silero_factory())

    async def start_loading(_app) -> None:
        threading.Thread(target=load, name="local-stt-load", daemon=True).start()

    app.on_startup.append(start_loading)
    logger.info("harness_local_stt event=starting port=%d", args.port)
    # Listen first: during the first-run download callers get 503 / 1013 service_not_ready,
    # the answers production's service gives while it loads.
    web.run_app(app, host="127.0.0.1", port=args.port, print=None, access_log=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Parakeet live streaming STT socket adapters (batch-windowed and WebSocket).

Owns ``ParakeetStreamingSocket`` (batch HTTP windowing with online speaker
embedding clustering), ``ParakeetWebSocketSocket`` (``/v3/stream`` WebSocket
client), and ``process_audio_parakeet``. Re-exported by ``utils.stt.streaming``
for backward compatibility.
"""

import asyncio
import io
import json
import logging
import os
import threading
import wave as _wave
from typing import Any, Callable, Dict, List, Optional, cast

import numpy as np
import websockets

from config.live_stt_replay import ReplayLimits
from utils.async_tasks import create_named_task
from utils.http_client import get_stt_client, get_stt_semaphore
from utils.log_sanitizer import sanitize_provider_error
from utils.observability.fallback import record_fallback
from utils.stt.provider_resilience import EXPECTED_REJECTIONS
from utils.stt.socket import STTSocket
from utils.stt.speaker_clustering import select_speaker_cluster
from utils.stt.speaker_embedding import (
    async_extract_embedding_from_bytes,
    compare_embeddings,
)
from utils.stt.streaming_types import ParakeetConnectionError, facade_attr, provider_speaker_tag
from utils.stt_cap_dispatch import live_provider

# Preserve the established logger namespace used by production alerts and tests.
logger = logging.getLogger('utils.stt.streaming')

PARAKEET_WINDOW_SECONDS = float(os.getenv('PARAKEET_WINDOW_SECONDS', '6.0'))
PARAKEET_WS_CONNECT_TIMEOUT = float(os.getenv('PARAKEET_WS_CONNECT_TIMEOUT', '10.0'))
PARAKEET_WS_DRAIN_TIMEOUT = 10.0  # Queued audio + "finalize"; the 5s flush + 10s receiver grace get 20s more.


def pcm16_to_wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with _wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)  # int16
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


_pcm16_to_wav_bytes = pcm16_to_wav_bytes


class ParakeetStreamingSocket(STTSocket):
    """Streaming-shaped wrapper over the batch Parakeet /v1/transcribe service.

    Implements the STTSocket interface the listen pipeline (and the VAD gate) expect: sync
    send/finish/finalize plus the is_connection_dead/death_reason properties. The real tail
    drain is async drain_and_close(), which the listen teardown awaits.
    """

    replay_limits = ReplayLimits()

    def __init__(
        self,
        stream_transcript: Callable[[List[Dict[str, Any]]], None],
        api_url: str,
        sample_rate: int,
        window_seconds: float = PARAKEET_WINDOW_SECONDS,
    ) -> None:
        self._stream_transcript: Callable[[List[Dict[str, Any]]], None] = stream_transcript
        self._url = api_url.rstrip('/') + '/v1/transcribe'
        self._sample_rate = sample_rate
        self._window_bytes = int(sample_rate * 2 * window_seconds)  # int16 mono
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._emitted_seconds = 0.0
        self._closed = False
        self._pump_task: Optional[asyncio.Task[None]] = None
        # Surfaced to the listen loop via is_connection_dead so a crashed pump is detected
        # and drained like a dead Deepgram socket (the receive loop polls is_connection_dead).
        self._dead = False
        self._dead_reason: Optional[str] = None

        # Basic online diarization: Parakeet returns no speaker info, so we embed each segment's
        # voice (via the same hosted embedding service the listen pipeline uses downstream) and
        # cluster into session-stable SPEAKER_N labels. Opt-in: only when that service is wired up.
        self._diarize = bool(os.getenv('HOSTED_SPEAKER_EMBEDDING_API_URL')) and (
            os.getenv('PARAKEET_DIARIZATION', '1') == '1'
        )
        self._spk_centroids: List[np.ndarray[Any, Any]] = []  # running-mean embedding per discovered speaker
        self._spk_counts: List[int] = []
        self._last_speaker = 0  # reused for clips too short to embed / on transient embed failures

    def start(self) -> None:
        # Named + tracked so it's supervised/drained like the other WS-scoped tasks.
        self._pump_task = create_named_task(self._pump(), name="parakeet_stt_pump")

    # --- STTSocket interface the listen pipeline / VAD gate call (all sync) ---
    def send(self, data: bytes) -> bool:
        if self._closed or self._dead or getattr(self, '_finalized', False):
            return False
        if not data:
            return True
        with self._lock:
            self._buf.extend(data)
        return True

    def finish(self) -> None:
        # Sync close signal (ABC requirement; the VAD gate calls this). The pump observes
        # _closed, force-flushes, and exits; the awaited tail drain happens in drain_and_close().
        self._closed = True

    def finalize(self) -> None:
        # No persistent connection to finalize; the tail is drained by drain_and_close().
        pass

    @property
    def is_connection_dead(self) -> bool:
        # Transient POST errors are retried on the next window (stay alive). Only a crashed
        # pump (no consumer for buffered audio) reports dead so the listen loop tears down.
        return self._dead

    @property
    def death_reason(self) -> Optional[str]:
        return self._dead_reason

    # --- async tail drain awaited by the listen teardown ---
    async def drain_and_close(self) -> None:
        """Drain the final (sub-window) chunk INLINE before returning.

        The listen teardown awaits this and then closes the client socket / cancels the
        transcript-processing task, so the tail must be transcribed and delivered to
        stream_transcript() *here*, not on the next pump tick (which would be dropped).
        """
        self._closed = True
        pump, self._pump_task = self._pump_task, None
        if pump is not None:
            try:
                # The pump observes _closed, force-flushes whatever remains, then exits.
                await pump
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error('Parakeet pump await error during drain: %s', sanitize_provider_error(e))
        # Backstop: if the pump died early (and left audio buffered), drain it here so the
        # tail is never silently lost. No-op when the pump already emptied the buffer.
        await self._flush(force=True)

    # --- internals ---
    async def _pump(self) -> None:
        try:
            while True:
                await asyncio.sleep(0.5)
                closing = self._closed
                await self._flush(force=closing)
                if closing:
                    break
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error('Parakeet pump loop error: %s', sanitize_provider_error(e))
            self._dead = True
            self._dead_reason = f'parakeet pump crashed: {e}'

    async def _flush(self, force: bool) -> None:
        with self._lock:
            avail = len(self._buf)
            if not (avail >= self._window_bytes or (force and avail > 0)):
                return
            take = avail if force else self._window_bytes
            chunk = bytes(self._buf[:take])
            del self._buf[:take]
            start = self._emitted_seconds
            dur = (take // 2) / self._sample_rate
            self._emitted_seconds += dur

        segments = await self._transcribe_chunk(chunk, start, dur)
        if segments:
            self._stream_transcript(segments)

    async def _assign_speaker(self, seg_pcm: bytes) -> int:
        """Cluster a segment's voice embedding into a session-stable speaker index.

        Online greedy clustering uses the short-clip threshold and cluster cap from
        speaker_clustering. Once the cap is full, the nearest centroid absorbs misses.
        Falls back to the previous speaker when diarization is off, the clip is too short
        to embed, or the embedding service errs, so a transient failure never drops text.
        """
        if not self._diarize:
            return 0
        # async_extract_embedding_from_bytes needs >= MIN_EMBEDDING_AUDIO_DURATION (0.5s); give a
        # little margin. Shorter clips (back-channels, one-word turns) inherit the running speaker.
        if len(seg_pcm) < int(self._sample_rate * 2 * 0.6):
            return self._last_speaker
        try:
            wav = pcm16_to_wav_bytes(seg_pcm, self._sample_rate)
            extract_fn = facade_attr('async_extract_embedding_from_bytes', async_extract_embedding_from_bytes)
            emb = await extract_fn(wav)
        except Exception as e:
            logger.warning(
                'Parakeet diarization embed failed; reusing speaker %s: %s',
                self._last_speaker,
                sanitize_provider_error(e),
            )
            return self._last_speaker

        compare_fn = facade_attr('compare_embeddings', compare_embeddings)
        cluster_fn = facade_attr('select_speaker_cluster', select_speaker_cluster)
        best_i, create_new, _, capped = cluster_fn(emb, self._spk_centroids, compare_fn)
        if not create_new:
            if capped:
                # The cap forced this merge; the embedding missed every centroid,
                # so folding it into a running mean would drag that centroid
                # toward a different speaker. Report the degraded outcome.
                facade_attr('record_fallback', record_fallback)(
                    component='other',
                    from_mode='new_speaker_centroid',
                    to_mode='nearest_centroid',
                    reason='capacity_full',
                    outcome='degraded',
                    log=logger,
                )
                self._last_speaker = best_i
                return best_i
            # Running-mean keeps the centroid stable as the speaker keeps talking.
            n = self._spk_counts[best_i]
            self._spk_centroids[best_i] = (self._spk_centroids[best_i] * n + emb) / (n + 1)
            self._spk_counts[best_i] = n + 1
            self._last_speaker = best_i
            return best_i

        self._spk_centroids.append(emb)
        self._spk_counts.append(1)
        self._last_speaker = best_i
        return self._last_speaker

    def _slice_pcm(self, pcm: bytes, rel_start: float, rel_end: float) -> bytes:
        """Window-relative [rel_start, rel_end] seconds → PCM16 byte slice (clamped)."""
        b0 = max(0, int(rel_start * self._sample_rate) * 2)
        b1 = min(len(pcm), int(rel_end * self._sample_rate) * 2)
        return pcm[b0:b1] if b1 > b0 else b''

    async def _transcribe_chunk(self, pcm: bytes, start: float, dur: float) -> List[Dict[str, Any]]:
        wav = pcm16_to_wav_bytes(pcm, self._sample_rate)
        try:
            client = facade_attr('get_stt_client', get_stt_client)()
            async with facade_attr('get_stt_semaphore', get_stt_semaphore)():
                resp = await client.post(
                    self._url,
                    files={'file': ('audio.wav', wav, 'audio/wav')},
                    headers={'X-Omi-STT-Surface': 'live-stream'},
                )
            resp.raise_for_status()
            loaded: object = resp.json()
        except Exception as e:
            logger.error('Parakeet transcribe failed: %s', sanitize_provider_error(e))
            return []

        return await self._normalize_chunk(loaded, pcm, start, dur)

    async def _normalize_chunk(self, loaded: object, pcm: bytes, start: float, dur: float) -> List[Dict[str, Any]]:
        if not isinstance(loaded, dict):
            return []
        data: Dict[str, Any] = cast(Dict[str, Any], loaded)

        out: List[Dict[str, Any]] = []
        segments_raw: object = data.get('segments', [])
        segments: List[object] = cast(List[object], segments_raw) if isinstance(segments_raw, list) else []
        for s in segments:
            if not isinstance(s, dict):
                continue
            seg: Dict[str, Any] = cast(Dict[str, Any], s)
            text = (seg.get('text') or '').strip()
            if not text:
                continue
            rel_start = float(seg.get('start', 0.0))
            rel_end = float(seg.get('end', rel_start))
            speaker = await self._assign_speaker(self._slice_pcm(pcm, rel_start, rel_end))
            out.append(
                {
                    'speaker': provider_speaker_tag(speaker),
                    'start': start + rel_start,
                    'end': start + rel_end,
                    'text': text,
                    'is_user': False,
                    'person_id': None,
                }
            )
        if not out and (data.get('text') or '').strip():
            speaker = await self._assign_speaker(pcm)
            out.append(
                {
                    'speaker': provider_speaker_tag(speaker),
                    'start': start,
                    'end': start + dur,
                    'text': str(data.get('text', '')).strip(),
                    'is_user': False,
                    'person_id': None,
                }
            )
        return out


class ParakeetWebSocketSocket(STTSocket):
    """True streaming via Parakeet /v3/stream WebSocket with server-side VAD + diarization."""

    replay_limits = ReplayLimits()

    def __init__(
        self,
        stream_transcript: Callable[[List[Dict[str, Any]]], None],
        ws_url: str,
        sample_rate: int,
    ) -> None:
        self._stream_transcript: Callable[[List[Dict[str, Any]]], None] = stream_transcript
        self._ws_url = ws_url
        self._sample_rate = sample_rate
        self._send_queue: asyncio.Queue[bytes | str | None] = asyncio.Queue(maxsize=1000)
        self._flush_ack: tuple[int, asyncio.Future[None]] | None = None
        self._flushes_sent = 0
        self._flushes_acked = 0
        self._closed = False
        self._dead = False
        self._dead_reason: Optional[str] = None
        self._ws: Any = None
        self._sender_task: Optional[asyncio.Task[None]] = None
        self._receiver_task: Optional[asyncio.Task[None]] = None
        self._connected_event = asyncio.Event()
        self._startup_event = asyncio.Event()
        self._finalize_sent = asyncio.Event()
        self._startup_failure_reason = 'provider_5xx'

    async def start(self) -> None:
        connect_timeout = facade_attr('PARAKEET_WS_CONNECT_TIMEOUT', PARAKEET_WS_CONNECT_TIMEOUT)
        self._sender_task = create_named_task(self._run(), name="parakeet_ws_stream")
        try:
            await asyncio.wait_for(self._startup_event.wait(), timeout=connect_timeout)
        except asyncio.TimeoutError:
            logger.error(f'Parakeet WS connect timeout after {connect_timeout}s')
            self._mark_dead(f'parakeet ws connect timeout after {connect_timeout}s')
            self._startup_failure_reason = 'timeout'
            self._closed = True
            self._cancel_task(self._sender_task)
            raise ParakeetConnectionError('timeout', self._dead_reason or 'Parakeet connect timeout')
        if not self._connected_event.is_set():
            logger.error('Parakeet WS failed before connection: %s', sanitize_provider_error(self._dead_reason))
            raise ParakeetConnectionError(
                self._startup_failure_reason,
                self._dead_reason or 'parakeet ws failed before connection',
            )
        logger.info('Parakeet WS connected successfully')

    def send(self, data: bytes) -> bool:
        if self._closed or self._dead:
            return False
        if not data:
            return True
        try:
            self._send_queue.put_nowait(data)
        except asyncio.QueueFull:
            self._mark_dead('parakeet ws send queue full')
            return False
        return True

    async def checkpoint_flush(self) -> None:
        if self._flush_ack is not None and not self._flush_ack[1].done():
            raise RuntimeError('Previous Parakeet flush is unresolved')
        ack = asyncio.get_running_loop().create_future()
        self._send_queue.put_nowait('flush')
        self._flushes_sent += 1
        pending = (self._flushes_sent, ack)
        self._flush_ack = pending
        try:
            await ack
        finally:
            if self._flush_ack is pending:
                self._flush_ack = None

    def finish(self) -> None:
        self._finalized = True
        self._queue_finalize_nowait()

    def finalize(self) -> None:
        self._finalized = True
        self._queue_finalize_nowait()

    @property
    def is_connection_dead(self) -> bool:
        return self._dead

    @property
    def death_reason(self) -> Optional[str]:
        return self._dead_reason

    async def drain_and_close(self) -> None:
        drain_timeout = facade_attr('PARAKEET_WS_DRAIN_TIMEOUT', PARAKEET_WS_DRAIN_TIMEOUT)
        sender = self._sender_task
        if self._connected_event.is_set() and not self._dead and sender and not sender.done():
            try:
                self._send_queue.put_nowait(None)
            except asyncio.QueueFull:
                self._mark_dead('parakeet ws send queue full while draining')
        self._closed = True
        try:
            if sender and not sender.done():
                sent = asyncio.ensure_future(self._finalize_sent.wait())
                try:  # A slow receiver must not eat the audio drain window.
                    await asyncio.wait({sender, sent}, timeout=drain_timeout, return_when='FIRST_COMPLETED')
                finally:
                    sent.cancel()
                if self._finalize_sent.is_set():
                    await asyncio.wait({sender}, timeout=20)
                self._cancel_task(sender)  # Closes the provider socket, which ends the receiver.
            if self._receiver_task and not self._receiver_task.done():
                await asyncio.wait({self._receiver_task}, timeout=10)
        finally:
            for task in (sender, self._receiver_task):
                self._cancel_task(task)

    def _mark_dead(self, reason: str) -> None:
        self._dead = True
        self._dead_reason = reason

    def _cancel_task(self, task: Optional[asyncio.Task[None]]) -> None:
        if task and not task.done():
            self._latch_unflushed_tail()
            task.cancel()

    def _latch_unflushed_tail(self) -> None:
        # Flushed only once the receiver ended on its own after finalize; otherwise the caller must replay.
        receiver = self._receiver_task
        flushed = self._finalize_sent.is_set() and receiver is not None and receiver.done() and not receiver.cancelled()
        if not flushed and not self._dead:
            self._mark_dead('parakeet ws drain ended before the provider flushed the tail')

    def _queue_finalize_nowait(self) -> None:
        if self._closed:
            return
        try:
            self._send_queue.put_nowait(None)
        except asyncio.QueueFull:
            self._mark_dead('parakeet ws send queue full while finalizing')

    async def _run(self) -> None:
        url = f"{self._ws_url}?sample_rate={self._sample_rate}"
        connect_timeout = facade_attr('PARAKEET_WS_CONNECT_TIMEOUT', PARAKEET_WS_CONNECT_TIMEOUT)
        ws_mod = facade_attr('websockets', websockets)

        try:
            async with ws_mod.connect(url, max_size=10 * 1024 * 1024) as ws:
                self._ws = ws
                ready_raw = await asyncio.wait_for(ws.recv(), timeout=connect_timeout)
                try:
                    ready = json.loads(ready_raw) if isinstance(ready_raw, str) else None
                except json.JSONDecodeError as error:
                    raise RuntimeError('Parakeet returned an invalid readiness frame') from error
                if not isinstance(ready, dict) or ready.get('type') != 'ready':
                    raise RuntimeError('Parakeet did not confirm stream admission')
                self._receiver_task = create_named_task(self._receive_loop(ws), name="parakeet_ws_recv")
                self._connected_event.set()
                self._startup_event.set()

                while True:
                    try:
                        data = await asyncio.wait_for(self._send_queue.get(), timeout=0.1)
                        if data is None:
                            await ws.send("finalize")
                            self._finalize_sent.set()
                            await asyncio.sleep(5)
                            break
                        await ws.send(data)
                    except asyncio.TimeoutError:
                        if self._closed:
                            break
                        continue
                    except Exception as e:
                        logger.error('Parakeet WS send error: %s', sanitize_provider_error(e))
                        self._mark_dead(f"parakeet ws send: {e}")
                        break
                if self._closed and self._receiver_task and not self._receiver_task.done():
                    try:
                        await asyncio.wait_for(self._receiver_task, timeout=10)
                    except (asyncio.TimeoutError, asyncio.CancelledError):
                        self._latch_unflushed_tail()  # wait_for already cancelled the receiver.
                        self._cancel_task(self._receiver_task)

        except Exception as e:
            logger.error('Parakeet WS connection error: %s', sanitize_provider_error(e))
            close_reason = str(getattr(e, 'reason', '') or '')
            if close_reason in EXPECTED_REJECTIONS:
                self._startup_failure_reason = close_reason
            elif isinstance(e, (asyncio.TimeoutError, TimeoutError)):
                self._startup_failure_reason = 'timeout'
            self._mark_dead(f"parakeet ws failed: {e}")
        finally:
            self._startup_event.set()
            self._closed = True
            if self._ws:
                try:
                    await self._ws.close()
                except Exception:
                    pass

    async def _receive_loop(self, ws: Any) -> None:
        try:
            async for msg in ws:
                if isinstance(msg, str):
                    try:
                        loaded: object = json.loads(msg)
                        if isinstance(loaded, dict):
                            seg: Dict[str, Any] = cast(Dict[str, Any], loaded)
                            if seg.get("type") in ("flushed", "flush_failed"):
                                # Replies follow provider receive order, including replies
                                # to waits the caller abandoned. Never lend one to a later End.
                                self._flushes_acked += 1
                                if self._flush_ack is not None and self._flush_ack[0] == self._flushes_acked:
                                    ack = self._flush_ack[1]
                                    if not ack.done():
                                        if seg.get("type") == "flushed":
                                            ack.set_result(None)
                                        else:
                                            ack.set_exception(RuntimeError('Provider dropped queued audio'))
                            if seg.get("text"):
                                self._stream_transcript([seg])
                    except json.JSONDecodeError:
                        pass
            # A clean async-for exhaustion means the provider closed the upstream
            # WebSocket without raising. Unless this is a local drain/finalization
            # (self._closed, set by drain_and_close and the _run finally), it is an
            # unexpected clean provider close and must latch terminal so the listen
            # loop propagates it without waiting for another client audio frame (#10028).
            if not self._closed:
                self._mark_dead('parakeet ws closed cleanly by provider')
        except Exception as e:
            if not self._closed:
                logger.error('Parakeet WS recv error: %s', sanitize_provider_error(e))
                self._mark_dead(f"parakeet ws recv: {e}")


@live_provider('parakeet', 2)
async def process_audio_parakeet(
    stream_transcript: Callable[[List[Dict[str, Any]]], None],
    language: str,
    sample_rate: int,
    channels: int,
    model: str = 'parakeet',
    keywords: Optional[List[str]] = None,
    is_active: Optional[Callable[[], bool]] = None,
) -> Optional[ParakeetWebSocketSocket]:
    """STT path backed by the self-hosted Parakeet /v3/stream WebSocket.

    Server-side VAD + diarization — the backend just relays PCM chunks
    and receives speaker-labeled segments.
    """
    api_url = os.getenv('HOSTED_PARAKEET_API_URL')
    if not api_url:
        logger.error('process_audio_parakeet: HOSTED_PARAKEET_API_URL not set')
        return None

    ws_url = api_url.replace('http://', 'ws://').replace('https://', 'wss://').rstrip('/') + '/v3/stream'
    logger.info(f'process_audio_parakeet {language} {sample_rate} -> {ws_url}')
    socket_cls = facade_attr('ParakeetWebSocketSocket', ParakeetWebSocketSocket)
    socket = socket_cls(stream_transcript, ws_url, sample_rate)
    await socket.start()
    return socket

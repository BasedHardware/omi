"""Modulate (Velma-2) live streaming STT socket adapter and error classifiers.

Owns WebSocket framing, PCM odd-byte carry alignment, recovery writer pacing,
typed upgrade/in-stream rejection classification, and ``process_audio_modulate``.
Re-exported by ``utils.stt.streaming`` for backward compatibility.
"""

import asyncio
import io
import json
import logging
import os
import threading
import time
import urllib.parse
import wave as _wave
from typing import Any, Callable, Dict, Final, List, Optional, cast

import websockets

from config.live_stt_recovery import recovery_enabled
from config.live_stt_replay import ReplayLimits
from utils.log_sanitizer import sanitize_provider_error
from utils.metrics import OMI_LIVE_STT_MISALIGNED_FRAMES_TOTAL
from utils.observability.demand_cohort import create_wire_meter, telemetry_call
from utils.stt.failure_diagnostics import connection_loss_cause
from utils.stt.live_reason import (
    LOCAL_DELIVERY_EXPIRED,
    LOCAL_DELIVERY_REPLAY_SEND_STALLED,
    LOCAL_DELIVERY_SEND_QUEUE_FULL,
)
from utils.stt.modulate_terms import send_modulate_config
from utils.stt.provider_stream_end import (
    DETACHED_STREAM_END,
    US_TIMEOUT,
    VENDOR,
    ProviderStreamEnd,
    log_connect_rejection,
    observe_connect_seconds,
)
from utils.stt.replay_delivery import (
    AudioDeliveryExpired,
    RecoveryWriteStalled,
    RecoveryWriterPace,
    paced_send,
)
from utils.stt.send_queue import AudioSendQueue
from utils.stt.socket import STTSocket
from utils.stt.stream_close import (
    MODULATE_BUDGET_MARKERS,
    PROVIDER_BUDGET_EXHAUSTED,
    PROVIDER_RATE_LIMITED,
    record_stt_stream_close,
)
from utils.stt.streaming_types import STTService, facade_attr, provider_speaker_tag
from utils.stt_cap_dispatch import live_provider

# Preserve the established logger namespace used by production alerts and tests.
logger = logging.getLogger('utils.stt.streaming')


def build_wav_header(sample_rate: int, bits_per_sample: int = 16, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with _wave.open(buf, 'wb') as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(bits_per_sample // 8)
        wf.setframerate(sample_rate)
        wf.writeframes(b'')
    return buf.getvalue()


_build_wav_header = build_wav_header


MODULATE_DEATH_SERVE_ERROR: Final = 'modulate_serve_error'

# Velma's in-stream error frames are free text, so the fault boundary is
# matched on normalized text. Budget/quota is never transient and is the
# same class as Soniox monthly-budget / Deepgram HTTP 402. 5xx wording is a
# provider serve fault. Everything else — invalid audio we sent, rate limits
# — is either our fault or this session's, and must not bench the provider.
# The marker tuple itself lives in stream_close.py (MODULATE_BUDGET_MARKERS)
# so the batch path matches the same budget wordings.
_MODULATE_BUDGET_MARKERS: Final = MODULATE_BUDGET_MARKERS
_MODULATE_SERVER_FAULT_MARKERS: Final = (
    'internal server error',
    'internal error',
    'unable to complete the request',
    'server error',
)


def modulate_death_reason(err: Any) -> Optional[str]:
    """Bound a Velma in-stream error frame to a typed death reason.

    Returns ``PROVIDER_BUDGET_EXHAUSTED`` for quota/monthly-cap text,
    ``MODULATE_DEATH_SERVE_ERROR`` when the text says the provider failed to
    serve the stream it accepted, else ``None`` (untyped — the raw text stays
    on the death latch for logs). New provider wordings degrade to untyped
    rather than growing a new bounded token per message.
    """
    normalized = str(err or '').strip().lower().rstrip('.')
    if not normalized:
        return None
    if any(marker in normalized for marker in _MODULATE_BUDGET_MARKERS):
        return PROVIDER_BUDGET_EXHAUSTED
    if any(marker in normalized for marker in _MODULATE_SERVER_FAULT_MARKERS):
        return MODULATE_DEATH_SERVE_ERROR
    if any(marker in normalized for marker in ('invalid audio', 'unsupported audio', 'invalid wav', 'invalid input')):
        return 'other'  # Our audio/request shape, never provider availability.
    return None


class ModulateConnectionRejection(RuntimeError):
    """Modulate refused the WebSocket upgrade with a typed answer.

    ``reason`` carries the bounded failure token (PROVIDER_BUDGET_EXHAUSTED or
    PROVIDER_RATE_LIMITED) so the connect walks can bench the provider without
    parsing free text. The detail stays bounded tokens — never the vendor body.
    """

    def __init__(self, detail: str, *, reason: str) -> None:
        self.reason = reason
        super().__init__(detail)


def _modulate_rejection_status(error: BaseException) -> Optional[int]:
    response = getattr(error, 'response', None)
    status = getattr(response, 'status_code', None) if response is not None else None
    if not isinstance(status, int):
        status = getattr(error, 'status_code', None)
    return status if isinstance(status, int) else None


# websockets 12.0's legacy client stops reading after the status line and
# headers, so on a refused upgrade the only text still attached to the
# exception is header values; the reason phrase and body survive only on the
# new asyncio client's InvalidStatus.response. Bound whatever is there.
_MODULATE_REJECTION_TEXT_CAP: Final = 2000
_MODULATE_REJECTION_HEADER_CAP: Final = 50


def _modulate_rejection_text(error: BaseException) -> str:
    """Lowercased refusal text for marker matching only. Never logged or labeled."""
    response = getattr(error, 'response', None)
    parts: List[str] = []
    for attribute in ('reason_phrase', 'body'):
        value = getattr(response, attribute, None) if response is not None else None
        if isinstance(value, bytes):
            value = value[:_MODULATE_REJECTION_TEXT_CAP].decode('utf-8', 'replace')
        if value:
            parts.append(str(value)[:_MODULATE_REJECTION_TEXT_CAP])
    headers = getattr(error, 'headers', None)
    if headers is None and response is not None:
        headers = getattr(response, 'headers', None)
    if headers is not None:
        try:
            for index, item in enumerate(headers):
                if index >= _MODULATE_REJECTION_HEADER_CAP:
                    break
                parts.append(str(item[-1])[:_MODULATE_REJECTION_TEXT_CAP])
        except Exception:
            pass
    return ' '.join(parts).lower()


def modulate_connect_rejection_reason(error: BaseException) -> Optional[str]:
    """Bound a refused Velma WebSocket upgrade to a typed connect reason.

    HTTP 402 is credits/payment regardless of wording. A 429 is budget only
    when the refusal text still visible to us (reason phrase, body, or header
    values) carries a budget marker such as "insufficient credits" — the
    answer Velma-2 gives when the account is out of credits (2026-10-22
    outage: it reached selection as an untyped provider error and the
    purpose-built budget page never fired). A plain 429 stays
    PROVIDER_RATE_LIMITED; every other refusal returns None so the generic
    connect-failure classification keeps owning it.
    """

    status = _modulate_rejection_status(error)
    if status == 402:
        return PROVIDER_BUDGET_EXHAUSTED
    if status == 429:
        if any(marker in _modulate_rejection_text(error) for marker in _MODULATE_BUDGET_MARKERS):
            return PROVIDER_BUDGET_EXHAUSTED
        return PROVIDER_RATE_LIMITED
    return None


def typed_modulate_connect_failure(error: BaseException) -> Optional[ModulateConnectionRejection]:
    """Typed rejection for a refused Velma upgrade, or None to keep the raw error.

    Both Modulate dials (the default endpoint here and routed registry
    endpoints in live_target_connect) refuse through this seam so a
    402/"insufficient credits" answer records the budget stream close and
    raises the bounded token on every lane, not just the default one.
    """

    typed = modulate_connect_rejection_reason(error)
    if typed is None:
        return None
    facade_attr('record_stt_stream_close', record_stt_stream_close)(provider=STTService.modulate.value, reason=typed)
    return ModulateConnectionRejection(
        f'Modulate refused the WebSocket upgrade: HTTP {_modulate_rejection_status(error)} reason={typed}',
        reason=typed,
    )


class SafeModulateSocket(STTSocket):
    max_replay_rate = 1.0  # Real-time ceiling; see replay_delivery and the replay runbook.
    stream_end: ProviderStreamEnd = DETACHED_STREAM_END  # Replaced in __init__.
    replay_limits = ReplayLimits()

    def __init__(
        self,
        ws: Any,
        stream_transcript: Callable[[List[Dict[str, Any]]], None],
        loop: asyncio.AbstractEventLoop,
        preseconds: int = 0,
        *,
        sample_rate: int = 16000,
    ) -> None:
        self._demand_wire = create_wire_meter('modulate', sample_rate)
        self._ws: Any = ws
        self.stream_end = ProviderStreamEnd('modulate', ws)
        self._stream_transcript: Callable[[List[Dict[str, Any]]], None] = stream_transcript
        self._loop: asyncio.AbstractEventLoop = loop
        self._preseconds: int = preseconds
        self._dead = False
        self._closed = False
        self._death_reason: Optional[str] = None
        # Typed, bounded death reason (MODULATE_DEATH_SERVE_ERROR) for the
        # terminal-failure vocabulary; None until the socket dies.
        self._typed_death_reason: Optional[str] = None
        self._lock = threading.Lock()
        self._header_sent = False
        self._wav_header: Optional[bytes] = None
        self.recovery_enabled = recovery_enabled()
        if self.recovery_enabled:
            self._send_queue: Any = AudioSendQueue(maxsize=2000)
        else:
            self._send_queue = asyncio.Queue(maxsize=2000)
        self._writer_pace: RecoveryWriterPace | None = None
        self._done_event = asyncio.Event()
        self._prev_partial_text: str = ''
        self._prev_partial_start_ms: int = 0
        self._connection_cause: Optional[str] = None
        self._prev_partial_word_count: int = 0
        # Velma rejects any s16le frame that is not a whole number of samples with
        # {"type":"error","error":"Invalid input audio"} and then closes the socket, so a
        # single odd-length frame ends the session even after valid audio. Nothing upstream
        # guarantees even-length buffers, so carry a trailing odd byte to the next frame.
        self._pending_odd_byte: bytes = b''
        # Set by the selection layer for a probe admitted under a serve-error
        # bench: fired once this socket has real serving evidence (a transcript
        # segment or the provider's done frame) so the breaker may close.
        self._health_success: Callable[[], None] = lambda: None
        self._serving_observed = False
        self._recv_task: asyncio.Task[None] = asyncio.ensure_future(self._recv_loop(), loop=loop)
        self._send_task: asyncio.Task[None] = asyncio.ensure_future(self._send_loop(), loop=loop)

    def set_wav_header(self, header: bytes) -> None:
        self._wav_header = header

    def set_health_callbacks(self, on_success: Callable[[], None], on_close: Callable[[], None]) -> None:
        """Attach the selection circuit's health callbacks (probe evidence seam).

        Only ``on_success`` is used today: the breaker closes on real serving
        evidence, not on socket teardown, so ``on_close`` is accepted and
        ignored to keep the shared signature. The callback fires at most once,
        at the first transcript segment or the provider's done frame.
        """

        self._health_success = on_success

    def _observe_served(self) -> None:
        if self._serving_observed:
            return
        self._serving_observed = True
        try:
            self._health_success()
        except Exception:
            pass

    @property
    def is_connection_dead(self) -> bool:
        return self._dead

    @property
    def death_reason(self) -> Optional[str]:
        return self._death_reason

    @property
    def typed_death_reason(self) -> Optional[str]:
        """Bounded reason for the terminal-failure vocabulary (None = untyped)."""
        return self._typed_death_reason

    @property
    def connection_cause(self) -> Optional[str]:
        """Content-free transport cause behind an untyped death, if one was seen."""
        return self._connection_cause

    def has_pending_provider_output(self) -> bool:
        # A buffered partial is still owed: only a text utterance or a drain
        # flush emits it, and an abrupt close drops it.
        return bool(self._prev_partial_text)

    def _mark_dead(self, reason: str, typed_reason: Optional[str] = None, *, cause: Optional[str] = None) -> None:
        with self._lock:
            if not self._dead:
                self._death_reason = reason
                self._typed_death_reason = typed_reason
                self._connection_cause = cause
                self._dead = True  # Metadata must precede the latch read by death observers.

    def send(self, data: bytes) -> bool:
        """Synchronously accept audio only when it reaches the provider queue.

        The listen handler runs on ``self._loop``.  A producer on a different
        event loop cannot safely wait for a queue callback without blocking that
        loop, so it is treated as a terminal ownership error rather than
        optimistically dropping audio.
        """
        with self._lock:
            if self._dead or self._closed:
                return False
            if not data:
                # b'' is this socket's shutdown sentinel: _send_loop breaks on it and finish()
                # uses it to stop the loop. Enqueuing an empty audio frame would therefore end
                # the send loop mid-session while the socket still reports itself alive, so every
                # later frame would be queued and never sent. The Parakeet sockets guard the same
                # way. The header stays pending because _header_sent is only set once it is queued.
                return True
            aligned = self._pending_odd_byte + data
            self._pending_odd_byte = aligned[-1:] if len(aligned) % 2 else b''
            if self._pending_odd_byte:
                aligned = aligned[:-1]
                misaligned = True
            else:
                misaligned = False
            if misaligned:
                OMI_LIVE_STT_MISALIGNED_FRAMES_TOTAL.labels(
                    provider=STTService.modulate.value, stage='provider_send'
                ).inc()
            if not aligned:
                # One carried byte and nothing else yet: it is buffered, not dropped.
                return True
            prepend_header = not self._header_sent and self._wav_header is not None
            queued_data = (self._wav_header or b'') + aligned if prepend_header else aligned

        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        if current_loop is not self._loop:
            # This only occurs in synchronous tests / shutdown code where the
            # provider loop is stopped, so no concurrent queue consumer exists.
            # It remains a truthful immediate enqueue rather than a deferred
            # cross-loop callback. A live foreign loop is a terminal misuse.
            if current_loop is not None or self._loop.is_running():
                self._mark_dead('send called outside provider event loop', typed_reason='other')
                return False

        try:
            self._send_queue.put_nowait(queued_data)
        except asyncio.QueueFull:
            self._mark_dead('send queue full', typed_reason=LOCAL_DELIVERY_SEND_QUEUE_FULL)
            return False

        if prepend_header:
            with self._lock:
                self._header_sent = True
        return True

    def enable_writer_pacing(self, sample_rate: int, rate: float, budget: Any = None) -> None:
        """Recovery legs only: pace wire writes at <=1x plus bounded jitter."""
        if not self.recovery_enabled:
            return
        self._writer_pace = RecoveryWriterPace(sample_rate, rate, budget or (lambda: None))

    async def wait_send_capacity(self, limit: int | None = None, timeout: float | None = None) -> bool:
        if not self.recovery_enabled:
            return not (self._dead or self._closed)
        try:
            await self._send_queue.wait_for_capacity(
                limit=limit if limit is not None else self.replay_limits.queue_packets,
                timeout=timeout if timeout is not None else self.replay_limits.queue_wait_seconds,
            )
        except TimeoutError:
            self._mark_dead('replay send queue stalled', typed_reason=LOCAL_DELIVERY_REPLAY_SEND_STALLED)
        return not (self._dead or self._closed)

    def finalize(self) -> None:
        pass

    def finish(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.stream_end.record(unless_closing=True)  # Only when no owner will close this transport.
        try:
            self._loop.call_soon_threadsafe(lambda: self._send_queue.put_nowait(b''))
        except (RuntimeError, Exception):
            pass

    async def drain_and_close(self) -> None:
        self.stream_end.begin_close()
        self._done_timed_out = False
        cancelled = False
        try:
            await self._drain_and_close()
        except asyncio.CancelledError:
            cancelled = True  # The abort that follows closes the transport and records first.
            raise
        finally:
            self.stream_end.record_after_drain(cancelled=cancelled, closer=US_TIMEOUT if self._done_timed_out else None)

    async def _drain_and_close(self) -> None:
        try:
            await asyncio.sleep(0)
            try:  # An unsent tail latches dead so the caller replays it.
                self._send_queue.put_nowait(b'__EOS__')
            except asyncio.QueueFull:
                self._mark_dead('send queue full while draining', typed_reason=LOCAL_DELIVERY_SEND_QUEUE_FULL)
                self._send_task.cancel()
            try:
                await asyncio.wait_for(self._send_task, timeout=10)
            except asyncio.TimeoutError:  # wait_for cancelled the send loop with audio unsent.
                self._mark_dead('send queue drain timed out', typed_reason=LOCAL_DELIVERY_REPLAY_SEND_STALLED)
            except asyncio.CancelledError:
                pass
            try:
                if not self._dead:  # No EOS reached Modulate, so no done frame is coming.
                    await asyncio.wait_for(self._done_event.wait(), timeout=60)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                logger.warning('Modulate drain timed out waiting for done message')
                self._done_timed_out = True
            if self._prev_partial_text:
                self._flush_partial()
        finally:
            self._recv_task.cancel()
            try:
                await self._ws.close()
            except Exception:
                pass
            finally:
                self._record_spend_close()

    def _record_spend_close(self) -> None:
        # A terminal provider duration has no verified billing semantics here.
        telemetry_call(self, '_demand_wire', 'close_spend', text_seen=self.stream_end.text_seen)

    def _note_wire_audio(self, data: bytes) -> None:
        try:
            header = self._wav_header
            if header is not None and not getattr(self, '_wire_header_written', False) and data.startswith(header):
                self._wire_header_written = True
                data = data[len(header) :]
            telemetry_call(self, '_demand_wire', 'written', data)
            self.stream_end.note_audio_sent()
        except Exception:
            pass

    async def _send_loop(self) -> None:
        _EOS_SENTINEL = b'__EOS__'
        try:
            while not self._closed and not self._dead:
                data = await self._send_queue.get()
                if not self.recovery_enabled:
                    if data == b'':
                        break
                    if data == _EOS_SENTINEL:
                        # Docs: send empty text frame ("") to signal end of audio stream
                        await self._ws.send('')
                        break
                    await self._ws.send(data)
                    self._note_wire_audio(data)
                    continue
                if data == b'':
                    self._send_queue.discard(data)
                    break
                if data == _EOS_SENTINEL:
                    self._send_queue.discard(data)
                    # Docs: send empty text frame ("") to signal end of audio stream
                    pace = self._writer_pace
                    if pace is not None:
                        await paced_send(lambda: self._ws.send(''), pace)
                    else:
                        await self._ws.send('')
                    break
                pace = self._writer_pace
                deadline = getattr(self._send_queue, 'inflight_deadline', None) if type(data) is bytes else None
                written = False
                try:
                    if pace is not None and type(data) is bytes:
                        await pace.throttle(len(data), deadline=deadline)
                        pace.note_write(len(data))
                    if pace is not None:
                        await paced_send(lambda: self._ws.send(data), pace, deadline)
                    else:
                        await self._ws.send(data)
                    self._note_wire_audio(data)
                    self._send_queue.note_written(data)
                    written = True
                    if pace is not None and type(data) is bytes:
                        pace.complete_write()
                finally:
                    if not written:
                        self._send_queue.discard(data)
        except AudioDeliveryExpired:
            self._mark_dead('live audio delivery expired', typed_reason=LOCAL_DELIVERY_EXPIRED)
        except RecoveryWriteStalled:
            self._mark_dead('recovery write stalled', typed_reason=LOCAL_DELIVERY_REPLAY_SEND_STALLED)
        except websockets.exceptions.ConnectionClosed as e:
            self._mark_dead(f'ws send closed: {e}', cause=connection_loss_cause(e))
            self.stream_end.record(self._ws, error=e)
        except Exception as e:
            self._mark_dead(f'ws send error: {e}', cause=connection_loss_cause(e))

    async def _recv_loop(self) -> None:
        try:
            async for raw_msg in self._ws:
                if self._closed:
                    break
                try:
                    loaded: object = json.loads(raw_msg)
                except (json.JSONDecodeError, TypeError):
                    continue
                if not isinstance(loaded, dict):
                    continue
                msg: Dict[str, Any] = cast(Dict[str, Any], loaded)

                msg_type = msg.get('type', '')
                if msg_type == 'error':
                    err = msg.get('error', msg.get('message', 'unknown error'))
                    typed = modulate_death_reason(err)
                    facade_attr('record_stt_stream_close', record_stt_stream_close)(
                        provider=STTService.modulate.value, reason=typed
                    )
                    self.stream_end.note_frame(msg)
                    self.stream_end.note_vendor_error(typed)
                    if typed in {MODULATE_DEATH_SERVE_ERROR, PROVIDER_BUDGET_EXHAUSTED}:
                        # The provider accepted the stream and then failed to
                        # serve it: a provider fault, and the outage signal an
                        # on-call needs (backend-listen #3 signature,
                        # 2026-08-31: ×11/30m "Internal server error", ×5/30m
                        # "Unable to complete the request").
                        logger.error(
                            'Modulate streaming error: reason=%s %s request_id=%s',
                            typed,
                            sanitize_provider_error(err, code=msg.get('error_code') or msg.get('code')),
                            self.stream_end.request_id or 'none',
                        )
                    else:
                        # Client/session-caused frames (e.g. invalid audio we
                        # sent) are the protocol answering, not an outage.
                        logger.warning(
                            'Modulate stream closed: reason=%s %s request_id=%s',
                            typed,
                            sanitize_provider_error(err, code=msg.get('error_code') or msg.get('code')),
                            self.stream_end.request_id or 'none',
                        )
                    if self._prev_partial_text:
                        self._flush_partial()
                    self._done_event.set()
                    self._mark_dead(f'modulate error: {err}', typed_reason=typed)
                    break
                elif msg_type == 'done':
                    self._observe_served()
                    logger.info('Modulate streaming done: duration_ms=%s', msg.get('duration_ms'))
                    if self._prev_partial_text:
                        self._flush_partial()
                    self._done_event.set()
                    break
                elif msg_type == 'partial_utterance':
                    pu = msg.get('partial_utterance', msg)
                    self._handle_partial_utterance(pu)
                elif msg_type == 'utterance':
                    utt = msg.get('utterance', msg)
                    self._handle_utterance(utt)
            # A clean async-for exhaustion means the provider closed the upstream
            # WebSocket without raising. A local drain (self._closed) or an
            # explicit provider 'done' (self._done_event) is expected
            # finalization; any other clean close is unexpected provider death and
            # must latch terminal so the listen loop propagates it without waiting
            # for another client audio frame (#10028).
            if not self._closed and not self._done_event.is_set():
                self._mark_dead('modulate ws closed cleanly without terminal frame', cause='clean_eof')
                self.stream_end.record(self._ws, closer=VENDOR, reason='clean_eof')
        except websockets.exceptions.ConnectionClosed as e:
            self._mark_dead(f'ws recv closed: {e}', cause=connection_loss_cause(e))
            self.stream_end.record(self._ws, error=e)
        except Exception as e:
            self._mark_dead(f'ws recv error: {e}', cause=connection_loss_cause(e))
        finally:
            self._record_spend_close()

    def _handle_partial_utterance(self, msg: Dict[str, Any]) -> None:
        # Modulate sends cumulative partial_utterance messages during streaming
        # (e.g., "He", "He could", "He could hardly"...) but these are preview-only.
        # We buffer them here and only forward the final `utterance` via _handle_utterance.
        #
        # Limitation: the user sees no live text until the utterance finalizes
        # (after the speech segment completes). For continuous speech, this can be
        # the entire clip duration. Modulate has no endpointing config to control this.
        # Deepgram uses endpointing=300ms to deliver finalized chunks mid-stream.
        #
        # To add live preview from partials, implement delta extraction (Option C-lite):
        # track committed words, emit only new stable words as incremental segments.
        # This would require careful handling of Modulate's occasional mid-partial
        # text revisions and start_ms shifts.
        text = msg.get('text', '').strip()
        if not text:
            return
        self.stream_end.note_text()
        start_ms = msg.get('start_ms', 0)
        self._prev_partial_text = text
        self._prev_partial_start_ms = start_ms
        self._prev_partial_word_count = len(text.split())

    def _flush_partial(self) -> None:
        text = self._prev_partial_text
        start_ms = self._prev_partial_start_ms
        self._prev_partial_text = ''
        self._prev_partial_word_count = 0
        if not text:
            return
        start = start_ms / 1000.0
        if self._preseconds and start < self._preseconds:
            return
        # This dict is the only copy of the unfinalized tail (done/error with
        # no utterance): the provider gives it no duration, but a zero-length
        # interval is dropped by v2 translation. Give it the provider clock's
        # smallest positive duration — 1 ms, a minimal capture window at any
        # rate — so the text survives both persistence modes.
        end = (start_ms + 1) / 1000.0
        segments = [
            {
                'speaker': 'SPEAKER_00',
                'start': start,
                'end': end,
                'text': text,
                'is_user': False,
                'person_id': None,
            }
        ]
        self._stream_transcript(segments)

    def _handle_utterance(self, msg: Dict[str, Any]) -> None:
        text = msg.get('text', '').strip()
        if not text:
            return

        self._observe_served()
        self.stream_end.note_text()
        self._prev_partial_text = ''
        self._prev_partial_word_count = 0

        start_ms = msg.get('start_ms', 0)
        duration_ms = msg.get('duration_ms', 0)
        start = start_ms / 1000.0
        end = (start_ms + duration_ms) / 1000.0

        if self._preseconds and start < self._preseconds:
            return

        raw_speaker = msg.get('speaker')
        if isinstance(raw_speaker, int) and raw_speaker >= 1:
            speaker_idx = raw_speaker - 1
        else:
            speaker_idx = 0
        speaker = provider_speaker_tag(speaker_idx, zero_pad=True)

        segments = [
            {
                'speaker': speaker,
                'start': start,
                'end': end,
                'text': text,
                'is_user': False,
                'person_id': None,
            }
        ]
        if msg.get('language'):
            segments[0]['_provider_language'] = msg['language']
        self._stream_transcript(segments)


@live_provider('modulate', 1)
async def process_audio_modulate(
    stream_transcript: Callable[[List[Dict[str, Any]]], None],
    sample_rate: int,
    language: str,
    preseconds: int = 0,
    custom_terms: Optional[List[str]] = None,
) -> SafeModulateSocket:
    api_key = os.getenv('MODULATE_API_KEY')
    if not api_key:
        raise ValueError('MODULATE_API_KEY environment variable is not set')

    params = {
        'api_key': api_key,
        'speaker_diarization': 'true',
        'partial_results': 'true',
        'sample_rate': str(sample_rate),
        'audio_format': 's16le',
        'num_channels': '1',
    }
    if language and language != 'multi':
        params['language'] = language
    uri = f'wss://modulate-developer-apis.com/api/velma-2-stt-streaming?{urllib.parse.urlencode(params)}'

    logger.info(f'Connecting to Modulate Velma-2 streaming sample_rate={sample_rate} language={language}')
    started = time.monotonic()
    ws_mod = facade_attr('websockets', websockets)
    try:
        ws = await ws_mod.connect(uri, ping_timeout=10, ping_interval=10)
    except Exception as error:
        log_connect_rejection('modulate', error)
        typed_failure = typed_modulate_connect_failure(error)
        if typed_failure is not None:
            # The upgrade itself answered with account state (402 payment, or
            # 429 "insufficient credits") or a rate limit. Budget must reach
            # omi_stt_stream_close_total{reason="provider_budget_exhausted"}
            # so the budget page fires at connect time too, not only through
            # in-stream error frames (2026-10-22: it never fired).
            raise typed_failure from error
        raise
    observe_connect_seconds('modulate', time.monotonic() - started)
    await send_modulate_config(ws, custom_terms)
    loop = asyncio.get_running_loop()
    socket_cls = facade_attr('SafeModulateSocket', SafeModulateSocket)
    sock = socket_cls(ws, stream_transcript, loop, preseconds=preseconds, sample_rate=sample_rate)
    logger.info('Modulate Velma-2 streaming connection established')
    return sock

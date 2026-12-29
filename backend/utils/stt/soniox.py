"""Soniox real-time streaming client.

Kept out of ``streaming.py`` so the shared module does not grow past the product
line-count ratchet, and so this provider's token-delta protocol stays readable on
its own. Imports flow one way: this module never imports from ``streaming.py``.
"""

from utils.stt_cap_dispatch import live_provider
import asyncio
import json
import logging
import os
import random
import threading
import time
from typing import Any, Callable, Dict, Final, List, Optional

import websockets

from config.stt_provider_policy import normalized_stt_language, soniox_accepts_language_hint
from utils.metrics import OMI_LIVE_STT_MISALIGNED_FRAMES_TOTAL
from utils.log_sanitizer import sanitize_provider_error
from utils.observability.fallback import record_fallback
from utils.stt.committed_words import remember_provider_word
from utils.stt.failure_diagnostics import connection_loss_cause, transport_failure_fields
from utils.stt.provider_stream_end import (
    US_TIMEOUT,
    VENDOR,
    DETACHED_STREAM_END,
    ProviderStreamEnd,
    log_connect_rejection,
    observe_connect_seconds,
)
from config.live_stt_replay import ReplayLimits
from config.live_stt_recovery import recovery_enabled
from utils.stt.socket import STTSocket, close_supplier
from config.soniox_idle import idle_close_seconds
from config.audio_timeline import soniox_wire_ledger_enabled
from utils.stt.soniox_wire_ledger import SonioxProviderClock, OrderedSonioxProviderClock, capture_spans, observed_audio
from utils.stt.soniox_capture_axis import (
    CaptureAxisDiagnostics,
    diagnostic_error,
    enabled as capture_axis_diagnostics_enabled,
)
from utils.stt.soniox_idle import IdleSonioxSocket, SonioxIdleBudget
from utils.stt.live_reason import (
    LOCAL_DELIVERY_DEATH_REASONS,
    LOCAL_DELIVERY_EXPIRED,
    LOCAL_DELIVERY_REPLAY_SEND_STALLED,
    LOCAL_DELIVERY_SEND_QUEUE_FULL,
)
from utils.stt.replay_delivery import AudioDeliveryExpired, RecoveryWriteStalled, RecoveryWriterPace, paced_send
from utils.stt.send_queue import AudioSendQueue
from utils.observability.demand_cohort import create_connected_meter, create_wire_meter, telemetry_call
from utils.stt.language_policy import LiveLanguageProfile, soniox_hints
from utils.stt.stream_close import (
    PROVIDER_AUTH_REJECTED,
    PROVIDER_BUDGET_EXHAUSTED,
    PROVIDER_RATE_LIMITED,
    record_stt_stream_close,
)

logger = logging.getLogger(__name__)
# websockets logs every handshake header at DEBUG. Pinned above DEBUG so the key stays out of logs.
_transport_logger = logging.getLogger(f'{__name__}.transport')
_transport_logger.setLevel(logging.INFO)

SONIOX_SERVICE_NAME: Final = 'soniox'
SONIOX_WS_URL: Final = os.getenv('SONIOX_WS_URL', 'wss://stt-rt.soniox.com/transcribe-websocket')
SONIOX_MODEL: Final = os.getenv('SONIOX_MODEL', 'stt-rt-v6')
# With no text left non-final, a retained word is whole once this much audio after it is processed.
WORD_SETTLED_SECONDS: Final = 1.0
# Soniox closes any socket that receives neither audio nor keepalive for 20s.
# VAD gating routinely holds audio back for longer than that, so idle sockets die
# as 408 request_timeout unless we fill the gap ourselves.
SONIOX_KEEPALIVE_SECONDS: Final = 10.0
SONIOX_CONNECT_RETRY_DEADLINE_SECONDS: Final = 5.0
SONIOX_CONNECT_RETRY_DELAYS: Final = (0.35, 0.8, 1.6)
SONIOX_RATE_LIMIT_ERROR_LOG_SECONDS: Final = 300.0
# Compared against time.monotonic(), which counts from boot: a 0.0 start would mute the
# first escalation on any host up for less than one window.
_last_rate_limit_error_log = float('-inf')
_rate_limit_events: list[float] = []
_rate_limit_log_lock = threading.Lock()

# Typed in-stream rejection reasons, mapped off the provider's own error frame
# (``error_code`` + ``error_type``). Prod 2026-08-30/31 (backend-listen):
# 400 invalid_request "No audio received" (~42/30m), 402
# organization_balance_exhausted (~7/30m), 413 max_duration_reached (~3/30m)
# all surfaced as one free-text ERROR signature, indistinguishable in metrics
# and in the terminal-failure reason vocabulary.
SONIOX_DEATH_IDLE_TIMEOUT: Final = 'soniox_idle_timeout'
SONIOX_DEATH_REQUEST_TIMEOUT: Final = 'soniox_request_timeout'
SONIOX_DEATH_ROTATION: Final = 'soniox_rotation'
SONIOX_DEATH_INVALID_HINT: Final = 'soniox_invalid_hint'
_SONIOX_BUDGET_ERROR_TYPES: Final = frozenset(
    {
        'organization_balance_exhausted',
        'organization_monthly_budget_exhausted',
        'project_monthly_budget_exhausted',
    }
)


def soniox_death_reason(error_code: Any, error_type: Any, error_message: Any = None) -> str:
    """Bound a Soniox in-stream error frame to a typed death reason.

    The raw provider text stays on the death latch for logs; this mapping is
    what the bounded terminal-failure vocabulary consumes, so a new provider
    error shape degrades to ``connection_lost`` rather than growing a new
    metric cardinality per message.
    """
    from utils.stt.live_rollout import configured_chain_enabled

    error = str(error_type or '').strip().lower()
    try:
        code = int(error_code)
    except (TypeError, ValueError):
        code = None
    if code == 429 or error in {'limit_exceeded', 'rate_limit_exceeded'}:
        return PROVIDER_RATE_LIMITED
    if error in _SONIOX_BUDGET_ERROR_TYPES:
        return PROVIDER_BUDGET_EXHAUSTED
    if code == 402:
        # HTTP 402 is payment/quota regardless of error_type wording. Monthly
        # budget used to fall through here as connection_lost (WARNING), so a
        # 27.5h organization_monthly_budget_exhausted outage never paged.
        return PROVIDER_BUDGET_EXHAUSTED
    if configured_chain_enabled():
        if error == 'organization_quota_exhausted':
            return PROVIDER_BUDGET_EXHAUSTED
        if error == 'invalid_api_key' or code in {401, 403}:
            return PROVIDER_AUTH_REJECTED
    if code == 400:
        message = str(error_message or '').strip().lower()
        if 'invalid language hint' in message:
            # The provider rejected a ``language_hints`` entry outside its
            # documented vocabulary. Config-shaped, not usage-shaped: this is
            # not the idle watchdog, and reporting it as one hid a recurring
            # connect-time death behind a WARNING (prod 2026-09-02/03).
            return SONIOX_DEATH_INVALID_HINT
        # "No audio received": the idle watchdog fired. The socket's keepalive
        # covers the no-client-audio case; this shape arrives when VAD gating
        # withheld real audio for the whole window.
        return SONIOX_DEATH_IDLE_TIMEOUT
    if code == 408 or error == 'request_timeout':
        # Soniox documents 408 as a request deadline, commonly because audio
        # arrived too slowly or not at all. That is client/stream timing
        # evidence, not a provider outage, and differs from its 400 idle error.
        return SONIOX_DEATH_REQUEST_TIMEOUT
    if code == 413:
        # Documented rotation: open a new WebSocket. The failover path does.
        return SONIOX_DEATH_ROTATION
    return 'connection_lost'


class SonioxRateLimitError(RuntimeError):
    """Connect-time 429 after the bounded retry window has been spent."""

    reason = PROVIDER_RATE_LIMITED


def _rate_limit_persistent_error(message: str, *, force: bool = False) -> None:
    """Escalate a continuing organization-wide limit once per pod per window."""
    global _last_rate_limit_error_log
    now = time.monotonic()
    with _rate_limit_log_lock:
        _rate_limit_events[:] = [
            event for event in _rate_limit_events if now - event <= SONIOX_RATE_LIMIT_ERROR_LOG_SECONDS
        ]
        _rate_limit_events.append(now)
        if len(_rate_limit_events) > 3:
            del _rate_limit_events[:-3]
        if not force and len(_rate_limit_events) < 3:
            return
        if now - _last_rate_limit_error_log < SONIOX_RATE_LIMIT_ERROR_LOG_SECONDS:
            return
        _last_rate_limit_error_log = now
    logger.error('Soniox real-time rate limiting persists: %s', sanitize_provider_error(message, code=429))


def _websocket_status(error: BaseException) -> Optional[int]:
    status = getattr(error, 'status_code', None)
    response = getattr(error, 'response', None)
    status = status or getattr(response, 'status_code', None) or getattr(response, 'status', None)
    if status is None:
        return None
    try:
        return int(status)
    except (TypeError, ValueError):
        return None


class SonioxSendRefused(Exception):
    """The stream's owner may not send to the provider any more."""


class SafeSonioxSocket(STTSocket):
    """Streaming socket for Soniox real-time.

    Soniox streams token deltas rather than utterances: every message carries a
    ``tokens`` list whose entries flip ``is_final`` once the model commits them.
    Non-final tokens are revised in place, so only final ones are forwarded, and
    consecutive finals from the same speaker are coalesced into one segment to match
    what the listen pipeline expects from the other providers.
    """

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
        self._demand_wire = create_wire_meter('soniox', sample_rate)
        # The websocket is already open and billed from here until _recv_loop ends.
        self._connected_meter = create_connected_meter()
        self._wire_ledger_enabled = soniox_wire_ledger_enabled()
        self._wire_epoch: Any = None
        self._wire_samples = 0
        self._provider_clock: SonioxProviderClock | None = None
        self._wire_provider_origin = 0
        if self._wire_ledger_enabled:
            self._provider_clock = SonioxProviderClock(sample_rate)
        self._capture_axis: CaptureAxisDiagnostics | None = None
        self._capture_axis_failed = False
        try:
            if capture_axis_diagnostics_enabled():
                self._capture_axis = CaptureAxisDiagnostics(sample_rate)
        except Exception:
            self.disable_capture_axis_diagnostics()
        self._ws: Any = ws
        # Asked right before every write, however long the data waited in the queue. None: always allowed.
        self.may_send: Callable[[], bool] | None = None
        self.stream_end = ProviderStreamEnd(SONIOX_SERVICE_NAME, ws)
        self._opened_at = time.monotonic()
        self._stream_transcript = stream_transcript
        self._finalizes_queued = 0
        self._finalizes_started = 0
        self._finalizes_acked = 0
        self._checkpoint_ack: tuple[int, asyncio.Future] | None = None
        self._loop = loop
        self._preseconds = preseconds
        self._dead = False
        self._closed = False
        self._finishing = False
        self._planned_close = False
        self._audio_sent = False
        self._death_reason: Optional[str] = None
        # Typed, bounded death reason (e.g. PROVIDER_BUDGET_EXHAUSTED) for the
        # terminal-failure vocabulary; None until the socket dies.
        self._typed_death_reason: Optional[str] = None
        self._lock = threading.Lock()
        self.recovery_enabled = recovery_enabled()
        if self.recovery_enabled:
            self._send_queue: Any = AudioSendQueue(maxsize=2000)
        else:
            self._send_queue = asyncio.Queue(maxsize=2000)
        self._writer_pace: RecoveryWriterPace | None = None
        # Death diagnostics only (local delivery deaths): when the last wire
        # write completed. Queue age comes from the queue itself.
        self._last_write_at: float | None = None
        # A response can end in the middle of a word. Downstream joins distinct
        # segments with spaces, so retain the last word until its boundary is known.
        self._pending_segment: Optional[Dict[str, Any]] = None
        # Each response carries every current non-final token; any text there
        # is output the provider still owes for audio it already received.
        self._nonfinal_pending = False
        self._text_delivered = False
        self._connection_cause: Optional[str] = None
        self._done_event = asyncio.Event()
        # Odd-length s16le frames would split a sample across messages; carry the
        # trailing byte rather than emit a half sample.
        self._pending_odd_byte: bytes = b''
        self._recv_task: asyncio.Task[None] = asyncio.ensure_future(self._recv_loop(), loop=loop)
        self._send_task: asyncio.Task[None] = asyncio.ensure_future(self._send_loop(), loop=loop)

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

    @property
    def refused_unheard(self) -> bool:
        """Soniox counts a connection about a second after it opens, so its 429 can follow accepted audio.

        True only when none of that audio became text, so sending it elsewhere cannot repeat words.
        """
        return self._typed_death_reason == PROVIDER_RATE_LIMITED and not self._text_delivered

    def has_pending_provider_output(self) -> bool:
        """Whether received audio still has non-final or unflushed final text."""
        return self._nonfinal_pending or self._pending_segment is not None

    def _mark_dead(
        self,
        reason: str,
        typed_reason: Optional[str] = None,
        *,
        transport_error: BaseException | None = None,
        operation: str = 'unknown',
    ) -> None:
        with self._lock:
            if self._planned_close and reason.startswith(('ws send closed:', 'ws recv closed:')):
                return
            if not self._dead:
                self._death_reason = reason
                self._typed_death_reason = typed_reason
                if transport_error is not None:
                    self._connection_cause = connection_loss_cause(transport_error)
                self._dead = True  # Publish cause before any observer sees death.
            else:
                return
        if transport_error is not None:
            self.stream_end.record(self._ws, error=transport_error)
            fields = transport_failure_fields(transport_error, time.monotonic() - self._opened_at)
            logger.warning(
                'STT provider transport failure provider=soniox operation=%s exception_class=%s '
                'received_close_code=%s sent_close_code=%s close_cause=%s session_age_bucket=%s',
                operation if operation in {'send', 'recv'} else 'unknown',
                *fields,
            )
        if typed_reason in LOCAL_DELIVERY_DEATH_REASONS:
            self._log_local_delivery_death(typed_reason)

    def _log_local_delivery_death(self, subtype: str) -> None:
        """One bounded WARNING per local delivery death: the subtype and numbers only.

        These deaths carry no transport error, so until now they never logged
        and the three local causes were indistinguishable in prod (P32).
        """
        now = time.monotonic()
        queue = self._send_queue
        try:
            queue_packets = queue.qsize() + getattr(queue, 'inflight', 0)
        except Exception:
            queue_packets = -1
        age = getattr(queue, 'oldest_queued_age', None)
        try:
            queue_age = age(now) if callable(age) else -1.0
        except Exception:
            queue_age = -1.0
        last_write_at = self._last_write_at
        logger.warning(
            'Soniox local delivery death subtype=%s queue_packets=%d queue_age_seconds=%.3f '
            'since_last_send_seconds=%.3f session_age_seconds=%.3f',
            subtype,
            queue_packets,
            queue_age,
            now - last_write_at if last_write_at is not None else -1.0,
            now - self._opened_at,
        )

    def send(self, data: bytes) -> bool:
        with self._lock:
            if self._dead or self._closed or self._finishing:
                return False
            if not data:
                return True
            had_odd_byte = bool(self._pending_odd_byte)
            aligned = self._pending_odd_byte + data
            self._pending_odd_byte = aligned[-1:] if len(aligned) % 2 else b''
            if self._pending_odd_byte:
                aligned = aligned[:-1]
                OMI_LIVE_STT_MISALIGNED_FRAMES_TOTAL.labels(provider=SONIOX_SERVICE_NAME, stage='provider_send').inc()
            if not aligned:
                return True

        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if current_loop is not self._loop and (current_loop is not None or self._loop.is_running()):
            self._mark_dead('send called outside provider event loop', typed_reason='other')
            return False

        try:
            if self._wire_ledger_enabled and self._wire_epoch is not None:
                spans = () if had_odd_byte or len(data) % 2 else capture_spans.get()
                aligned = observed_audio(aligned, self._wire_epoch, spans)
            self._send_queue.put_nowait(aligned)
            self._diagnostic(lambda diagnostic: setattr(diagnostic, 'queued', diagnostic.queued + len(aligned) // 2))
        except asyncio.QueueFull:
            self._mark_dead('send queue full', typed_reason=LOCAL_DELIVERY_SEND_QUEUE_FULL)
            return False
        return True

    def enable_writer_pacing(self, sample_rate: int, rate: float, budget: Any = None) -> None:
        """Recovery legs only: pace wire writes at <=1x plus bounded jitter."""
        if not self.recovery_enabled:
            return
        self._writer_pace = RecoveryWriterPace(sample_rate, rate, budget or (lambda: None))

    async def wait_send_capacity(self, limit: int | None = None, timeout: float | None = None) -> bool:
        if not self.recovery_enabled:
            return not (self._dead or self._closed or self._finishing)
        try:
            await self._send_queue.wait_for_capacity(
                limit=limit if limit is not None else self.replay_limits.queue_packets,
                timeout=timeout if timeout is not None else self.replay_limits.queue_wait_seconds,
            )
        except TimeoutError:
            self._mark_dead('replay send queue stalled', typed_reason=LOCAL_DELIVERY_REPLAY_SEND_STALLED)
        return not (self._dead or self._closed or self._finishing)

    async def checkpoint_flush(self) -> None:
        if self._checkpoint_ack is not None and not self._checkpoint_ack[1].cancelled():
            raise RuntimeError('Previous Soniox finalize is unresolved')
        ack = asyncio.get_running_loop().create_future()
        self._send_queue.put_nowait(json.dumps({'type': 'finalize'}))
        self._finalizes_queued += 1
        self._checkpoint_ack = (self._finalizes_queued, ack)
        await ack

    def finalize(self) -> None:
        def enqueue() -> None:
            if self._dead or self._closed:
                return
            try:
                self._send_queue.put_nowait(json.dumps({'type': 'finalize'}))
                self._finalizes_queued += 1
            except asyncio.QueueFull:
                self._mark_dead('send queue full', typed_reason=LOCAL_DELIVERY_SEND_QUEUE_FULL)

        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if current_loop is self._loop:
            enqueue()
        else:
            try:
                self._loop.call_soon_threadsafe(enqueue)
            except RuntimeError:
                self._mark_dead('finalize called after provider event loop closed', typed_reason='normal_close')

    def finish(self) -> None:
        with self._lock:
            if self._closed or self._finishing:
                return
            self._finishing = True
        self.stream_end.record(unless_closing=True)  # Only when no owner will close this transport.

        def finish_on_loop() -> None:
            try:
                self._flush_pending()
            finally:
                try:
                    self._send_queue.put_nowait(b'')
                except asyncio.QueueFull:
                    self._mark_dead('send queue full', typed_reason=LOCAL_DELIVERY_SEND_QUEUE_FULL)

        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if current_loop is self._loop:
            finish_on_loop()
        else:
            try:
                self._loop.call_soon_threadsafe(finish_on_loop)
            except RuntimeError:
                self._mark_dead('finish called after provider event loop closed', typed_reason='normal_close')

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
            self.finish()
            await asyncio.gather(self._send_task, return_exceptions=True)
            if self._audio_sent:
                try:
                    await asyncio.wait_for(self._done_event.wait(), timeout=60)
                except asyncio.TimeoutError:
                    logger.warning('Soniox drain timed out waiting for finished message')
                    self._done_timed_out = True
        except Exception:
            pass
        finally:  # Also when the owner is cancelled: nothing may keep running after it.
            self._closed = True
            self._recv_task.cancel()
            self._send_task.cancel()
            try:
                # Receive cleanup flushes the last committed word. Complete that callback
                # before the owner tears down its transcript consumer, including timeout.
                await asyncio.gather(self._recv_task, self._send_task, return_exceptions=True)
            finally:
                try:
                    await close_supplier(self._ws)
                finally:
                    # Idempotent: covers a receive task cancelled before it ever started.
                    self._record_spend_close()

    def _record_spend_close(self) -> None:
        telemetry_call(self, '_connected_meter', 'flush', close=True)
        telemetry_call(
            self,
            '_demand_wire',
            'close_spend',
            text_seen=self.stream_end.text_seen,
            connected_seconds=getattr(getattr(self, '_connected_meter', None), 'closed_seconds', None),
        )

    def disable_capture_axis_diagnostics(self) -> None:
        self._capture_axis = None
        if not self._capture_axis_failed:
            self._capture_axis_failed = True
            diagnostic_error()

    def _diagnostic(self, hook: Callable[[CaptureAxisDiagnostics], None]) -> None:
        diagnostic = self._capture_axis
        if diagnostic is not None:
            try:
                hook(diagnostic)
            except Exception:
                self.disable_capture_axis_diagnostics()

    def set_capture_axis_ledger(
        self, ledger: Callable[[], int | None], origin: int = 0, phase: str = 'initial'
    ) -> None:
        self._diagnostic(lambda diagnostic: diagnostic.bind(ledger, origin, phase))

    def set_wire_ledger(self, epoch: Any) -> None:
        if not self._wire_ledger_enabled:
            return
        if self._wire_epoch is not None:
            if self._wire_epoch is not epoch:
                raise RuntimeError('Soniox transport already owns a different ledger')
            return
        self._wire_epoch = epoch
        if epoch.wire_audio_samples is None:
            epoch.wire_audio_samples = epoch.send_map.last_provider_sample or 0
        if epoch.wire_provider_samples is None:
            epoch.wire_provider_samples = epoch.wire_audio_samples
        self._wire_provider_origin = epoch.wire_provider_samples
        if self._wire_samples:
            epoch.note_wire_audio(self._wire_samples, ())
        if self._provider_clock is not None:
            epoch.note_provider_hole(self._provider_clock.samples - self._wire_samples)
        self._sync_ordered_clock()

    def _sync_ordered_clock(self) -> None:
        clock = self._provider_clock
        if isinstance(clock, OrderedSonioxProviderClock) and self._wire_epoch is not None:
            origin = self._wire_provider_origin
            if clock.invalid_from is not None:
                self._wire_epoch.invalidate_wire_from(origin + clock.invalid_from)
                clock.invalid_from = None
            if clock.reanchor is not None:
                self._wire_epoch.wire_provider_samples = origin + clock.reanchor
                clock.reanchor = None
            pending = clock.pending_from
            self._wire_epoch.wire_pending_from = None if pending is None else origin + pending

    async def _write(self, data: bytes | str) -> None:
        self._diagnostic(lambda diagnostic: setattr(diagnostic, 'inflight', True))
        provider_clock = self._provider_clock
        placeable = True
        finalize = False
        # Fence before the websocket await: receive can run inside send(), and
        # acknowledgment before audio completion is already an ordering race.
        if provider_clock is not None:
            if isinstance(data, bytes):
                placeable = provider_clock.begin_audio()
            elif data:
                try:
                    control = json.loads(data)
                except (ValueError, TypeError):
                    control = None
                if isinstance(control, dict) and control.get('type') == 'finalize':
                    finalize = True
                    hole = provider_clock.begin_finalize()
                    if self._wire_epoch is not None:
                        self._wire_epoch.note_provider_hole(hole)
                    self._sync_ordered_clock()
        if isinstance(data, str) and data == json.dumps({'type': 'finalize'}):
            self._finalizes_started += 1
        written = False
        try:
            if self.may_send is not None and not self.may_send():
                raise SonioxSendRefused()
            await self._ws.send(data)
            written = True
            self._last_write_at = time.monotonic()
            telemetry_call(self, '_demand_wire', 'written', data)
            if isinstance(data, bytes):
                self.stream_end.note_audio_sent()
            if provider_clock is not None and finalize:
                provider_clock.finalize_written()
            if provider_clock is not None and isinstance(data, bytes):
                length = len(data) // 2
                self._wire_samples += length
                provider_clock.end_audio(length)
                if self._wire_epoch is not None:
                    # An ambiguous ack may arrive inside this audio send await.
                    placeable = placeable and provider_clock.placeable
                    self._wire_epoch.note_wire_audio(
                        length, getattr(data, 'spans', ()) if placeable else (), unplaceable_by_race=not placeable
                    )
            self._diagnostic(lambda diagnostic: diagnostic.sent(data))
        finally:
            if not written and provider_clock is not None and isinstance(data, bytes):
                provider_clock.end_audio(0)
            if not written and provider_clock is not None:
                provider_clock.write_failed()
                self._sync_ordered_clock()
            self._diagnostic(lambda diagnostic: setattr(diagnostic, 'inflight', False))

    async def _send_loop(self) -> None:
        try:
            while not self._closed and not self._dead:
                telemetry_call(self, '_connected_meter', 'flush')
                try:
                    data = await asyncio.wait_for(self._send_queue.get(), timeout=SONIOX_KEEPALIVE_SECONDS)
                except asyncio.TimeoutError:
                    await self._write(json.dumps({'type': 'keepalive'}))
                    continue
                if not self.recovery_enabled:
                    if data == b'':
                        # Documented end-of-audio signal: an empty text frame.
                        if self._audio_sent:
                            await self._write('')
                        break
                    await self._write(data)
                    if isinstance(data, bytes):
                        self._audio_sent = True
                    continue
                if data == b'':
                    self._send_queue.discard(data)
                    # Documented end-of-audio signal: an empty text frame.
                    if self._audio_sent:
                        pace = self._writer_pace
                        if pace is not None:
                            await paced_send(lambda: self._write(''), pace)
                        else:
                            await self._write('')
                    break
                pace = self._writer_pace
                deadline = getattr(self._send_queue, 'inflight_deadline', None) if isinstance(data, bytes) else None
                written = False
                try:
                    if pace is not None and isinstance(data, bytes):
                        await pace.throttle(len(data), deadline=deadline)
                        pace.note_write(len(data))
                    if pace is not None:
                        await paced_send(lambda: self._write(data), pace, deadline)
                    else:
                        await self._write(data)
                    self._send_queue.note_written(data)
                    written = True
                    if pace is not None and isinstance(data, bytes):
                        pace.complete_write()
                finally:
                    if not written:
                        self._send_queue.discard(data)
                if isinstance(data, bytes):
                    self._audio_sent = True
        except SonioxSendRefused:
            self._closed = True  # Not a provider failure: its owner closes the transport.
        except AudioDeliveryExpired:
            self._mark_dead('live audio delivery expired', typed_reason=LOCAL_DELIVERY_EXPIRED)
        except RecoveryWriteStalled:
            self._mark_dead('recovery write stalled', typed_reason=LOCAL_DELIVERY_REPLAY_SEND_STALLED)
        except websockets.exceptions.ConnectionClosed as e:
            self._mark_dead(
                f'ws send closed: {e}',
                transport_error=e,
                operation='send',
            )
        except Exception as e:
            self._mark_dead(
                f'ws send error: {e}',
                transport_error=e,
                operation='send',
            )

    async def _recv_loop(self) -> None:
        try:
            async for raw_msg in self._ws:
                if self._closed:
                    break
                try:
                    msg = json.loads(raw_msg)
                except (json.JSONDecodeError, TypeError):
                    continue
                if msg.get('error_code'):
                    err = f"{msg.get('error_code')} {msg.get('error_type', '')} {msg.get('error_message', '')}".strip()
                    typed = soniox_death_reason(msg.get('error_code'), msg.get('error_type'), msg.get('error_message'))
                    if (
                        self._finishing
                        and str(msg.get('error_code')) == '400'
                        and 'no audio received' in str(msg.get('error_message') or '').lower()
                    ):
                        if not self._planned_close:
                            record_stt_stream_close(provider=SONIOX_SERVICE_NAME, reason='soniox_no_audio_teardown')
                        self._done_event.set()
                        break
                    record_stt_stream_close(provider=SONIOX_SERVICE_NAME, reason=typed)
                    self.stream_end.note_frame(msg)
                    self.stream_end.note_vendor_error(typed)
                    if typed in (PROVIDER_BUDGET_EXHAUSTED, PROVIDER_AUTH_REJECTED, SONIOX_DEATH_INVALID_HINT):
                        # The provider evaluated the account (402 / monthly budget)
                        # or the session config (400 invalid language hint) and
                        # refused to serve: our side of the fence owns the fix,
                        # so these stay at ERROR for the on-call instead of
                        # hiding behind the idle/rotation WARNING that hid this
                        # signature. Monthly budget used to miss the typed set
                        # and log at WARNING for 27.5h.
                        logger.error(
                            'Soniox streaming error: reason=%s %s request_id=%s',
                            typed,
                            sanitize_provider_error(err, code=msg.get('error_code')),
                            self.stream_end.request_id or 'none',
                        )
                    else:
                        # Idle-timeout and documented rotation are the
                        # protocol answering how the session was used, not a
                        # provider fault; failing to discriminate kept this the
                        # top backend-listen error signature with no signal.
                        logger.warning(
                            'Soniox stream closed: reason=%s %s request_id=%s',
                            typed,
                            sanitize_provider_error(err, code=msg.get('error_code')),
                            self.stream_end.request_id or 'none',
                        )
                        if typed == PROVIDER_RATE_LIMITED:
                            _rate_limit_persistent_error(err)
                    self._done_event.set()
                    self._mark_dead(f'soniox error: {err}', typed_reason=typed)
                    break

                if self._provider_clock is not None:
                    hole = self._provider_clock.response(msg)
                    if self._wire_epoch is not None:
                        self._wire_epoch.note_provider_hole(hole)
                    self._sync_ordered_clock()
                self._diagnostic(lambda diagnostic: diagnostic.response(msg))
                tokens: List[Any] = msg.get('tokens') or []
                self._nonfinal_pending = any(
                    isinstance(token, dict) and not token.get('is_final') and str(token.get('text') or '').strip()
                    for token in tokens
                )
                if self._nonfinal_pending:
                    self.stream_end.note_text()
                if tokens:
                    self._handle_tokens(tokens)
                self._release_finished_word(msg, tokens)
                for token in tokens:
                    if (
                        self._finalizes_acked < self._finalizes_started
                        and isinstance(token, dict)
                        and token.get('is_final')
                        and token.get('text') == '<fin>'
                    ):
                        self._finalizes_acked += 1
                        if self._checkpoint_ack and self._finalizes_acked == self._checkpoint_ack[0]:
                            ack = self._checkpoint_ack[1]
                            if not ack.done():
                                ack.set_result(None)
                            self._checkpoint_ack = None

                if msg.get('finished'):
                    self._done_event.set()
                    break
            if not (self._closed or self._finishing or self._done_event.is_set()):
                self.stream_end.record(self._ws, closer=VENDOR, reason='clean_eof')
        except websockets.exceptions.ConnectionClosed as e:
            self._mark_dead(
                f'ws recv closed: {e}',
                transport_error=e,
                operation='recv',
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._mark_dead(
                f'ws recv error: {e}',
                transport_error=e,
                operation='recv',
            )
        finally:
            telemetry_call(self, '_connected_meter', 'flush', close=True)
            if self._provider_clock is not None:
                self._provider_clock.close()
                self._sync_ordered_clock()
            try:
                self._flush_pending()
            finally:
                self._record_spend_close()
                self._done_event.set()

    def _flush_pending(self, ready: Optional[List[Dict[str, Any]]] = None) -> None:
        segment = self._pending_segment
        self._pending_segment = None
        if segment is not None and segment['text'].strip():
            self._text_delivered = True
            segment['text'] = segment['text'].strip()
            segment.pop('_language_mixed', None)
            if ready is not None:
                ready.append(segment)
            else:
                self._stream_transcript([segment])

    def _release_finished_word(self, msg: Dict[str, Any], tokens: List[Any]) -> None:
        """Deliver the retained word as soon as this response shows it is whole.

        Final tokens arrive in batches that can end mid-word, so the last word waits for its
        boundary. The next final token is one proof of it, but before a pause that token is the
        speaker's next sentence. The same response already carries the proof: its non-final
        tokens are what follows the finals, so a leading space there ends the word; and with
        no text left non-final, audio processed well past the word ends it too.
        """
        pending = self._pending_segment
        if pending is None:
            return
        for token in tokens:
            if not isinstance(token, dict) or token.get('is_final'):
                continue
            if token.get('translation_status') == 'translation':
                continue
            text = str(token.get('text') or '')
            if not text.strip():
                continue
            if text[0].isspace():
                self._flush_pending()
            return
        processed_ms = msg.get('total_audio_proc_ms')
        if isinstance(processed_ms, bool) or not isinstance(processed_ms, (int, float)):
            return
        if processed_ms / 1000.0 - (pending['end'] + self._preseconds) >= WORD_SETTLED_SECONDS:
            self._flush_pending()

    def _handle_tokens(self, tokens: List[Any]) -> None:
        ready: List[Dict[str, Any]] = []
        for token in tokens:
            if not isinstance(token, dict) or not token.get('is_final'):
                continue
            text = str(token.get('text') or '')
            if text in {'<end>', '<fin>'}:
                self._flush_pending(ready)
                continue
            # Translation is a separate stream, not spoken transcript content.
            if token.get('translation_status') == 'translation':
                continue
            if text and text[0].isspace():
                self._flush_pending(ready)
            if not text.strip():
                continue
            if token.get('start_ms') is None or token.get('end_ms') is None:
                continue
            self.stream_end.note_text()
            start_ms = int(token['start_ms'])
            start = start_ms / 1000.0
            if self._preseconds and start < self._preseconds:
                continue
            raw_speaker = token.get('speaker')
            try:
                speaker_idx = max(int(raw_speaker) - 1, 0) if raw_speaker is not None else 0
            except (TypeError, ValueError):
                speaker_idx = 0
            speaker = f'SPEAKER_{speaker_idx:02d}'
            end = max(start, int(token['end_ms']) / 1000.0)
            pending = self._pending_segment
            if pending is not None and (
                pending['speaker'] != speaker
                or start - self._preseconds - pending['end'] >= 3.0
                or len(pending['text']) + len(text) > 4096
            ):
                self._flush_pending(ready)
            if self._pending_segment is None:
                self._pending_segment = {
                    'speaker': speaker,
                    'start': start - self._preseconds,
                    'end': end - self._preseconds,
                    'text': text,
                    'is_user': False,
                    'person_id': None,
                }
                if token.get('language'):
                    self._pending_segment['_provider_language'] = token['language']
            else:
                self._pending_segment['text'] += text
                self._pending_segment['end'] = max(self._pending_segment['end'], end - self._preseconds)
                token_language = token.get('language')
                if not self._pending_segment.get('_language_mixed') and token_language != self._pending_segment.get(
                    '_provider_language'
                ):
                    self._pending_segment.pop('_provider_language', None)
                    self._pending_segment['_language_mixed'] = True
            remember_provider_word(self._pending_segment, start - self._preseconds, end - self._preseconds, text)
            if text[-1].isspace():
                self._flush_pending(ready)
        if ready:
            self._stream_transcript(ready)


# https://docs.soniox.com/guides/authentication/migrate-websocket-authentication
def connect_soniox(url: str, api_key: str, **options: Any) -> Any:
    """Open a Soniox WebSocket. Every real-time connection is built here.

    The key goes in the Authorization header, never in the start message: Soniox
    refuses connections without the header from 2027-01-15.
    """
    headers = {'Authorization': f'Bearer {api_key}'}
    return websockets.connect(url, extra_headers=headers, logger=_transport_logger, **options)


@live_provider('soniox', 1)
async def process_audio_soniox(
    stream_transcript: Callable[[List[Dict[str, Any]]], None],
    sample_rate: int,
    language: str,
    preseconds: int = 0,
    *,
    profile: LiveLanguageProfile | None = None,
    idle_budget: SonioxIdleBudget | None = None,
    may_send: Callable[[], bool] | None = None,
) -> STTSocket:
    api_key = os.getenv('SONIOX_API_KEY', '').strip()  # A stray newline would corrupt the header.
    if not api_key:
        raise ValueError('SONIOX_API_KEY environment variable is not set')

    config: Dict[str, Any] = {
        'api_key': api_key,  # _open_soniox moves this to the connection header.
        'model': SONIOX_MODEL,
        'audio_format': 'pcm_s16le',
        'sample_rate': sample_rate,
        'num_channels': 1,
        'enable_speaker_diarization': True,
        'enable_language_identification': True,
    }
    # Hints bias recognition; identification still detects every supported
    # language without one. The provider validates ``language_hints`` against
    # its documented vocabulary and answers ``400 invalid_request Invalid
    # language hint`` — after the WebSocket upgrade already succeeded — for any
    # entry outside it, killing the session at the config frame (prod
    # backend-listen 2026-09-02/03). 'multi' is our auto-detect sentinel, not an
    # ISO code, so it must send no hint; compare on the normalized base code so
    # a capitalized sentinel or a region-tagged locale ('Multi', 'ja-JP') cannot
    # smuggle a rejected entry past the raw-string guard.
    hints = soniox_hints(language, profile)
    if hints:
        config['language_hints'] = hints
    # Omi never sends custom vocabulary to Soniox: no ``context`` (terms, text or general)
    # here or in batch (David 2026-12-14). Soniox bills context as input tokens on every
    # request and every config frame, idle reopens included (https://soniox.com/pricing).
    # The per-user vocabulary goes to Modulate ``custom_terms`` (no fee) and the notes
    # "Known spellings" block instead; see utils/dream_vocabulary.py.
    rejected = (
        profile.primary
        if profile and profile.in_scope and profile.multi and profile.primary_group == 'non_en'
        else normalized_stt_language(language)
    )
    if rejected and rejected != 'multi' and not soniox_accepts_language_hint(rejected):
        # Invalid hints are dropped while identification remains enabled.
        record_fallback(
            component='stt_selection',
            from_mode='soniox_language_hint',
            to_mode='soniox_language_identification',
            reason='capability_mismatch',
            outcome='degraded',
        )
        logger.warning(
            'Soniox language hint dropped: language=%s is outside the documented hint vocabulary; '
            'falling back to language identification',
            rejected,
        )

    url = SONIOX_WS_URL

    async def connect(callback: Any) -> SafeSonioxSocket:
        return await _open_soniox(config, url, callback, preseconds, may_send)

    sock = await connect(stream_transcript)
    # The receiver-owned budget already resolved the uid-hash cohort against the
    # global knobs; a bare call (no budget) keeps the global read. The global
    # kill switch is re-read per leg so SONIOX_IDLE_CLOSE_SECONDS=0 stays hot.
    seconds = idle_close_seconds()
    if seconds and idle_budget is not None:
        seconds = idle_budget.close_seconds
    if seconds:
        return IdleSonioxSocket(sock, connect, stream_transcript, sample_rate, seconds, idle_budget=idle_budget)
    return sock


async def _open_soniox(
    config: Dict[str, Any],
    url: str,
    stream_transcript: Any,
    preseconds: int,
    may_send: Callable[[], bool] | None = None,
) -> SafeSonioxSocket:
    if may_send is not None and not may_send():
        raise SonioxSendRefused()
    sample_rate = config['sample_rate']
    start_message = {name: value for name, value in config.items() if name != 'api_key'}
    logger.info('Connecting to Soniox streaming sample_rate=%s', sample_rate)
    started = time.monotonic()
    deadline = started + SONIOX_CONNECT_RETRY_DEADLINE_SECONDS
    ws = None
    last_rate_limit: BaseException | None = None
    for attempt in range(len(SONIOX_CONNECT_RETRY_DELAYS) + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            ws = await asyncio.wait_for(
                connect_soniox(url, config['api_key'], ping_timeout=15, ping_interval=15, open_timeout=remaining),
                timeout=remaining,
            )
            break
        except Exception as error:
            if _websocket_status(error) != 429:
                log_connect_rejection(SONIOX_SERVICE_NAME, error)
                raise
            last_rate_limit = error
            record_stt_stream_close(provider=SONIOX_SERVICE_NAME, reason=PROVIDER_RATE_LIMITED)
            logger.warning(
                'Soniox real-time connect rate limited (attempt %d/%d)',
                attempt + 1,
                len(SONIOX_CONNECT_RETRY_DELAYS) + 1,
            )
            if attempt >= len(SONIOX_CONNECT_RETRY_DELAYS):
                break
            delay = SONIOX_CONNECT_RETRY_DELAYS[attempt] * random.uniform(0.75, 1.25)
            await asyncio.sleep(min(delay, max(0.0, deadline - time.monotonic())))
    if ws is None:
        _rate_limit_persistent_error('429 responses continued through the bounded connect retry window', force=True)
        raise SonioxRateLimitError('Soniox real-time connect rate limited after bounded retries') from last_rate_limit
    try:
        if may_send is not None and not may_send():
            raise SonioxSendRefused()
        await ws.send(json.dumps(start_message))
    except BaseException:
        try:
            await ws.close()
        except Exception:
            logger.warning('Failed to close Soniox socket after config send failure')
        raise
    loop = asyncio.get_running_loop()
    sock = SafeSonioxSocket(ws, stream_transcript, loop, preseconds=preseconds, sample_rate=sample_rate)
    sock.may_send = may_send
    observe_connect_seconds(SONIOX_SERVICE_NAME, time.monotonic() - started)
    logger.info('Soniox streaming connection established')
    return sock

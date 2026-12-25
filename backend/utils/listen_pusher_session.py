import asyncio
import json
import logging
import random
import struct
import time
from collections import OrderedDict, deque
from contextlib import nullcontext
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, cast, Deque, Dict, List, Optional, Tuple, TYPE_CHECKING

from websockets.exceptions import ConnectionClosed

if TYPE_CHECKING:
    from websockets.legacy.client import WebSocketClientProtocol
else:
    WebSocketClientProtocol = Any

from config.conversation_processing_retry import PROCESSING_BURST_ATTEMPTS, TRANSIENT_PROCESSING_FAILURE
from utils.executors import run_blocking, storage_executor
from utils.metrics import (
    OMI_LISTEN_PUSHER_AUDIO_DISCARDED_BYTES_TOTAL,
    PUSHER_CIRCUIT_BREAKER_REJECTIONS,
    PUSHER_SESSION_DEGRADED,
)
from utils.other.storage import reconcile_audio_chunk_prefix
from utils.observability.fallback import record_fallback
from utils.peer_socket import close_within, peer_confirmed_close, send_within, will_write
from utils.pusher import PusherCircuitBreakerOpen, connect_to_trigger_pusher
from utils.pusher_protocol import (
    AudioBackpressure,
    AUDIO_TIMELINE_PROTOCOL,
    PUSHER_AUDIO_TIMELINE_ACK_OPCODE,
)
from config.audio_outbox import enabled as audio_outbox_enabled
from config.pusher_record import close_notify_enabled
from utils.pusher_protocol import PUSHER_RECORD_CLOSE_ACK_OPCODE
from utils.pusher_record_close import VERSION as RECORD_CLOSE_VERSION, RESULT_OPCODE, PendingClose
from utils.listen_record_boundary import ListenRecordBoundary
from utils.other.relay_recovery_metrics import SAMPLES

# Typed wrapper because utils.pusher.connect_to_trigger_pusher uses the untyped
# `callable` builtin as a parameter annotation; cast to the proper signature.
_connect_to_trigger_pusher: Callable[..., Awaitable[Optional[WebSocketClientProtocol]]] = cast(
    "Callable[..., Awaitable[Optional[WebSocketClientProtocol]]]", connect_to_trigger_pusher
)


logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000

# Two buffered runs belong to one opcode-101 frame only when their projected
# positions are contiguous within 1 ms. A wider positive gap (a client stall
# that minted a new capture anchor, or a withheld-then-resumed window) must
# flush a separate frame: concatenating the bytes would delete the gap from
# the stored audio while the header still claims the first run's start.
AUDIO_RUN_GAP_TOLERANCE_SECONDS = 0.001


class PusherReconnectState(str, Enum):
    CONNECTED = 'connected'
    RECONNECT_BACKOFF = 'reconnect_backoff'
    DEGRADED = 'degraded'
    HALF_OPEN_PROBE = 'half_open_probe'


# Close code 1012 (service restart) is the pusher pod's own rolling-update
# signal: the GKE deployment restarts pusher replicas behind the same service
# and every live session receives it at once. The session itself treats it as
# routine — audio runs and pending requests stay buffered and the reconnect
# loop installs a fresh socket — so it is expected, self-healing transport
# churn, not a production fault. Anything else (1006 abnormal, 1011 internal,
# 1015 TLS failure, no close frame at all) keeps the fault meaning of the
# existing ERROR line.
PUSHER_EXPECTED_RESTART_CLOSE_CODES = frozenset({1012})


def log_pusher_connection_closed(
    logger: Any,
    e: ConnectionClosed,
    message: str,
    *,
    uid: str,
    session_id: str,
) -> None:
    """Log one pusher WebSocket close at the severity its close code carries.

    1012 (service restart) logs at INFO: it is the pusher deployment's own
    rolling-update close, every buffered item replays on the replacement
    socket, and the reconnect loop recovers without operator action. At ERROR
    it fired once per live session per restart wave (~x342/30m for the
    audio-bytes line alone during the 2026-10-09 wave) and buried the genuine
    abnormal closes that share the message shape.
    """
    if e.rcvd is not None and e.rcvd.code in PUSHER_EXPECTED_RESTART_CLOSE_CODES:
        logger.info(f'{message}: {e} {uid} {session_id}')
        return
    logger.error(f'{message}: {e} {uid} {session_id}')


PUSHER_MAX_RECONNECT_ATTEMPTS = 6
PUSHER_DEGRADED_COOLDOWN = 60.0
PUSHER_RECONNECT_BASE_DELAY = 1.0
PUSHER_RECONNECT_MAX_DELAY = 60.0
PENDING_REQUEST_TIMEOUT = 120
MAX_RETRIES_PER_REQUEST = PROCESSING_BURST_ATTEMPTS - 1
PENDING_REQUEST_RECOVERY_COOLDOWN = 300
MAX_PROCESSING_REQUEST_ATTEMPTS = 1 + 2 * MAX_RETRIES_PER_REQUEST
# Wire contract with utils.pusher_finalization: a claim rejected because a live
# lease is already finalizing this job reports the non-terminal `job_leased`
# error. That is healthy in-flight work, not a failed attempt.
FINALIZATION_IN_FLIGHT_ERROR = 'job_leased'
# Advertise the generation-aware opcode-201 result handling capability. A
# pusher only sends generation-aware stale responses after seeing this value.
FINALIZATION_RESULT_PROTOCOL = 2
FINALIZATION_STALE_GENERATION_ERROR = 'job_stale_generation'
# How long a v2-opted-in listen waits for the pusher's audio-timeline
# acknowledgment after connect. A pusher that stays silent is an old pusher:
# the session falls back to v1 audio (before any v2 capture is committed) or
# suspends v2 audio (mid-recording capability loss) — never blind v2.
AUDIO_TIMELINE_ACK_TIMEOUT_SECONDS = 4.0
RECORD_CLOSE_DEADLINE_SECONDS = 30.0
RECORD_CLOSE_ATTEMPT_SECONDS = 5.0
# A send only waits once the kernel and socket buffers are full, which is already more than a minute of
# unread audio. After this the socket is dropped; unsent audio and words stay queued for the next one.
PUSHER_SEND_SECONDS = 10.0
# A drop discards what the pusher has not read yet, so a slow one gets time to read the final flush.
PUSHER_CLOSE_SECONDS = 10.0


@dataclass
class ListenPusherSessionConfig:
    uid: str
    session_id: str
    sample_rate: int
    is_multi_channel: bool
    language: str
    audio_bytes_enabled: bool
    max_segment_buffer_size: int
    max_audio_buffer_size: int
    max_pending_requests: int
    max_pending_speaker_sample_requests: int
    client_kind: str = 'unknown'
    # Opt this session into audio-timeline v2 (AUDIO_TIMELINE_V2 at the call
    # boundary). The pusher must acknowledge capability before v2 audio is sent.
    audio_timeline_v2: bool = False
    audio_timeline_spans: bool = False
    pushd_url: str | None = None
    mirror_url: str | None = None


@dataclass
class AudioRun:
    """One retained contiguous buffered audio run.

    The conversation binding and the projected start of the run's first sample
    are captured at acceptance time and travel with the bytes through replays
    and reconnects; they are never recomputed from a later arrival. A run that
    has been framed for a first send attempt freezes into an immutable
    envelope: ``header_timestamp`` pins the exact opcode-101 wire timestamp,
    the conversation binding is resolved, and ``uncertain`` marks a send that
    raised after the frame may have been delivered. Only a negotiated
    timeline socket can prove such an envelope: it is reconciled against
    committed storage before any resend instead of being recombined with
    newer audio or retimed. On a legacy socket a failed send keeps main's
    semantics: the raw runs return to the buffer and are regrouped and retried
    while the same socket stays installed (``failed_socket``); once a
    replacement socket is installed they are discarded once and counted, never
    replayed, because legacy storage cannot prove whether they were committed.
    """

    conversation_id: Optional[str]
    start_wall: Optional[float]
    data: bytes
    header_timestamp: Optional[float] = None
    uncertain: bool = False
    failed_socket: Any = field(default=None, repr=False, compare=False)
    source_runs: Optional[List['AudioRun']] = field(default=None, repr=False, compare=False)
    binding_pinned: bool = False


@dataclass
class ListenPusherSessionDeps:
    get_current_conversation_id: Callable[[], Optional[str]]
    is_active: Callable[[], bool]
    shutdown_event: asyncio.Event
    get_byok_keys: Callable[[], Dict[str, Any]]
    on_conversation_processed: Callable[[str], None]
    wait_for_event: Callable[[asyncio.Event, float], Awaitable[bool]]
    connect_to_pusher: Callable[..., Awaitable[Optional[WebSocketClientProtocol]]] = _connect_to_trigger_pusher
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    random: Callable[[], float] = random.random
    now: Callable[[], float] = time.time
    monotonic: Callable[[], float] = time.monotonic
    finish_recording_audio: Callable[[str], Awaitable[bool]] | None = None


class ListenPusherSession:
    def __init__(self, config: ListenPusherSessionConfig, deps: ListenPusherSessionDeps):
        self.config = config
        self.deps = deps
        self.pusher_ws: Optional[WebSocketClientProtocol] = None
        self._ever_connected = False
        self.pusher_connect_lock = asyncio.Lock()
        self.transcript_flush_lock = asyncio.Lock()
        self.audio_flush_lock = asyncio.Lock()
        self.pusher_connected = False
        self.reconnect_state = PusherReconnectState.CONNECTED
        self.reconnect_attempts = 0
        self.reconnect_task: Optional[asyncio.Task[None]] = None
        self.degraded_since: float = 0.0
        self.segment_buffers: Deque[Dict[str, Any]] = deque(maxlen=config.max_segment_buffer_size)
        self.relay_evicted_segments = 0
        self.relay_evicted_audio_bytes = 0
        self.last_synced_conversation_id: Optional[str] = None
        self.pending_conversation_requests: Dict[str, Dict[str, Any]] = {}
        self.pending_request_event = asyncio.Event()
        # Terminal generations cannot re-enter via reconnect or a duplicate
        # caller. A new durable generation is an explicit new obligation.
        self.terminal_conversation_requests: Dict[str, Tuple[Optional[str], int]] = {}
        self.pending_speaker_sample_requests: Deque[Tuple[str, str, List[str]]] = deque(
            maxlen=config.max_pending_speaker_sample_requests
        )
        self.audio_runs: Deque[AudioRun] = deque()
        self.audio_total_size = 0
        self.audio_inflight_size = 0
        self.audio_buffer_last_received: Optional[float] = None
        # Audio-timeline v2 handshake state. ``audio_timeline_active`` means a
        # pusher acknowledged v2 on this or a previous connection of this
        # session; ``audio_timeline_suspended`` means an active v2 recording
        # lost the capable pusher: audio is withheld (a coverage gap), never
        # silently downgraded and never used to terminate the recording.
        self.audio_timeline_active = False
        self.audio_timeline_suspended = False
        self.record_close_supported = False
        self.record_close_abort_supported = False
        self.record_close_unsupported_socket: object = None
        self.pending_record_closes: dict[str, PendingClose] | None = {} if close_notify_enabled(self.uid) else None
        self.record_close_boundaries: OrderedDict[str, bool] | None = (
            OrderedDict() if close_notify_enabled(self.uid) else None
        )
        self.deferred_record_closes: OrderedDict[str, None] | None = (
            OrderedDict() if close_notify_enabled(self.uid) else None
        )
        self.record_boundary = (
            ListenRecordBoundary(config.max_pending_requests) if close_notify_enabled(self.uid) else None
        )

    def audio_frame(self, conversation_id: str | None):
        if (
            close_notify_enabled(self.uid)
            and audio_outbox_enabled()
            and self.deps.finish_recording_audio is not None
            and not self.config.is_multi_channel
            and self.record_boundary is not None
        ):
            return self.record_boundary.frame(conversation_id)
        return nullcontext(None)

    @property
    def uid(self):
        return self.config.uid

    @property
    def session_id(self):
        return self.config.session_id

    def transcript_send(self, segments: List[Dict[str, Any]]) -> None:
        self._queue_segments((*self.segment_buffers, *segments))

    def _queue_segments(self, segments: Tuple[Dict[str, Any], ...]) -> None:
        self.segment_buffers = deque(segments, maxlen=self.config.max_segment_buffer_size)
        self._note_evicted(segments=len(segments) - len(self.segment_buffers))

    def _note_evicted(self, *, segments: int = 0, audio_bytes: int = 0) -> None:
        # Reported when it starts and in total at the end: a long outage evicts on every call.
        first = not (self.relay_evicted_segments or self.relay_evicted_audio_bytes)
        self.relay_evicted_segments += segments
        self.relay_evicted_audio_bytes += audio_bytes
        if first and (segments or audio_bytes):
            self._report_relay_loss('queue_full', 'capacity_full', segments=segments, audio_bytes=audio_bytes)

    def _report_relay_loss(self, event: str, reason: str, *, segments: int = 0, audio_bytes: int = 0) -> None:
        """The relay feeds live integrations and pusher's audio copy; the saved transcript is not affected."""
        logger.warning(
            f"Pusher relay incomplete ({event}): segments={segments} audio_bytes={audio_bytes} "
            f"{self.uid} {self.session_id}"
        )
        record_fallback(component='pusher', from_mode='relay', to_mode='none', reason=reason, outcome='degraded')

    def _buffer_pending_conversation_request(
        self,
        conversation_id: str,
        *,
        finalization_job_id: Optional[str] = None,
        dispatch_generation: Optional[int] = None,
    ):
        existing = self.pending_conversation_requests.get(conversation_id)
        if existing is not None and (
            (finalization_job_id is not None and finalization_job_id != existing.get('finalization_job_id'))
            or (dispatch_generation is not None and dispatch_generation != existing.get('dispatch_generation'))
        ):
            existing = None
        if (
            conversation_id not in self.pending_conversation_requests
            and len(self.pending_conversation_requests) >= self.config.max_pending_requests
        ):
            oldest_id = min(
                self.pending_conversation_requests,
                key=lambda k: self.pending_conversation_requests[k]['sent_at'],
            )
            logger.info(
                f"Too many pending requests, dropping {oldest_id} to add {conversation_id} {self.uid} {self.session_id}"
            )
            del self.pending_conversation_requests[oldest_id]
            existing = None
        self.pending_conversation_requests[conversation_id] = {
            **(existing or {}),
            'sent_at': self.deps.now(),
            'retries': (existing or {}).get('retries', 0),
            'attempts': (existing or {}).get('attempts', 0),
            'finalization_job_id': finalization_job_id or (existing or {}).get('finalization_job_id'),
            'dispatch_generation': dispatch_generation or (existing or {}).get('dispatch_generation'),
        }
        self.pending_request_event.set()

    async def send_external_finalization_notice(
        self, conversation_id: str, job_id: str | None = None, dispatch_generation: int | None = None
    ) -> bool:
        """Send the ordered recording-close notice without registering a pending result."""
        socket = self.pusher_ws
        if not self.pusher_connected or socket is None:
            return False
        payload: Dict[str, Any] = {'conversation_id': conversation_id, 'finalization_route': 'external'}
        if job_id and dispatch_generation is not None:
            # An old Python pusher sees a platform-key request and must use the same durable claim.
            payload.update(finalization_job_id=job_id, dispatch_generation=dispatch_generation)
        try:
            async with asyncio.timeout(RECORD_CLOSE_ATTEMPT_SECONDS), self.audio_flush_lock:
                await self._audio_bytes_flush(lock_held=True)
                if socket is not self.pusher_ws or not self.pusher_connected or self.audio_total_size:
                    return False  # Let the existing rollover/socket-end path close the retained tail.
                await send_within(
                    socket, struct.pack('<I', 104) + json.dumps(payload).encode('utf-8'), PUSHER_SEND_SECONDS
                )
        except (TimeoutError, ConnectionClosed):
            return False
        return True

    async def request_conversation_processing(
        self,
        conversation_id: str,
        finalization_job_id: Optional[str] = None,
        dispatch_generation: Optional[int] = None,
        *,
        background_rollover: bool = False,
    ):
        """Request pusher to process a conversation through its durable lease."""
        terminal = self.terminal_conversation_requests.get(conversation_id)
        if terminal == (finalization_job_id, dispatch_generation or 1):
            return False
        if not self.pusher_connected or not self.pusher_ws:
            logger.info(
                f"Pusher not connected for {conversation_id}, will retry on reconnect {self.uid} {self.session_id}"
            )
            self._buffer_pending_conversation_request(
                conversation_id,
                finalization_job_id=finalization_job_id,
                dispatch_generation=dispatch_generation,
            )
            return False
        try:
            self._buffer_pending_conversation_request(
                conversation_id,
                finalization_job_id=finalization_job_id,
                dispatch_generation=dispatch_generation,
            )
            pending = self.pending_conversation_requests[conversation_id]
            if pending['attempts'] >= MAX_PROCESSING_REQUEST_ATTEMPTS:
                self._processing_request_terminal(conversation_id)
                return False
            pending['attempts'] += 1
            data = bytearray()
            data.extend(struct.pack("I", 104))
            payload: Dict[str, Any] = {
                "conversation_id": conversation_id,
                "language": self.config.language,
                "byok_keys": self.deps.get_byok_keys(),
            }
            if pending.get('finalization_job_id'):
                payload['finalization_job_id'] = pending['finalization_job_id']
                payload['dispatch_generation'] = pending.get('dispatch_generation') or 1
                payload['finalization_result_protocol'] = FINALIZATION_RESULT_PROTOCOL
                # Reconnect and retry frames default to realtime.
                if background_rollover and not payload['byok_keys']:
                    payload['background_rollover'] = True
            data.extend(bytes(json.dumps(payload), "utf-8"))
            await send_within(self.pusher_ws, cast(bytes, data), PUSHER_SEND_SECONDS)
            logger.info(f"Sent process_conversation request to pusher: {conversation_id} {self.uid} {self.session_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to send process_conversation request: {e} {self.uid} {self.session_id}")
            return False

    def _processing_request_terminal(self, conversation_id: str) -> None:
        pending = self.pending_conversation_requests.pop(conversation_id, None)
        if pending is None:
            return
        self.terminal_conversation_requests[conversation_id] = (
            pending.get('finalization_job_id'),
            pending.get('dispatch_generation') or 1,
        )
        logger.error(f"Conversation processing failed terminally: {conversation_id} {self.uid} {self.session_id}")

    async def _transcript_flush(self):
        async with self.transcript_flush_lock:
            pusher_ws = self.pusher_ws
            if self.pusher_connected and pusher_ws and len(self.segment_buffers) > 0:
                pending_segments = self.segment_buffers
                self.segment_buffers = deque(maxlen=self.config.max_segment_buffer_size)
                written = will_write(pusher_ws)
                try:
                    data = bytearray()
                    data.extend(struct.pack("I", 102))
                    data.extend(
                        bytes(
                            json.dumps(
                                {
                                    "segments": list(pending_segments),
                                    "memory_id": self.deps.get_current_conversation_id(),
                                }
                            ),
                            "utf-8",
                        )
                    )
                    await send_within(pusher_ws, cast(bytes, data), PUSHER_SEND_SECONDS)
                except (asyncio.CancelledError, Exception) as e:
                    if not written:
                        self._queue_segments((*pending_segments, *self.segment_buffers))
                    elif not isinstance(e, asyncio.CancelledError):
                        # The pusher may have this batch and cannot recognise a repeat: it would run the user's
                        # integrations twice. A cancelled send stays in the open connection's own buffer.
                        self._report_relay_loss('uncertain_send', 'connection_lost', segments=len(pending_segments))
                    if isinstance(e, asyncio.CancelledError):
                        raise
                    elif isinstance(e, ConnectionClosed):
                        # Same identity rule as pusher_receive: a close raised by
                        # a socket a reconnect already replaced must not tear
                        # down the healthy new connection.
                        if self.pusher_ws is not pusher_ws:
                            logger.info(
                                f"Pusher transcripts closed on a replaced socket: {e} {self.uid} {self.session_id}"
                            )
                        else:
                            log_pusher_connection_closed(
                                logger,
                                e,
                                'Pusher transcripts Connection closed',
                                uid=self.uid,
                                session_id=self.session_id,
                            )
                            self._mark_disconnected()
                    else:
                        logger.error(f"Pusher transcripts failed: {e} {self.uid} {self.session_id}")

    async def transcript_consume(self):
        while self.deps.is_active():
            await self.deps.sleep(1)
            if len(self.segment_buffers) > 0:
                await self._transcript_flush()

    def audio_bytes_send(
        self,
        audio_bytes: bytes,
        received_at: float,
        *,
        conversation_id: Optional[str] = None,
        start_wall: Optional[float] = None,
        binding_pinned: bool = False,
    ):
        """Buffer one accepted audio run with its binding and projected start.

        The conversation id and the capture-projected wall time of the run's
        first sample are stored at acceptance time, so audio is never bound to
        whatever conversation happens to be current a second later, and a
        replayed or reconnected run keeps its original position. A clipped
        dropped prefix shifts the retained start by exactly the samples kept.
        """
        chunk = audio_bytes
        chunk_start_wall = start_wall
        # Notify off preserves main's implicit binding resolution at flush.
        notify = close_notify_enabled(self.uid)
        current_conversation = self.deps.get_current_conversation_id() if notify else None
        bound_conversation = (
            conversation_id
            if binding_pinned
            else (conversation_id or current_conversation) if notify else conversation_id
        )
        if notify and self.pending_record_closes is not None and self.record_close_boundaries is not None:
            if (
                self.record_close_supported
                and bound_conversation
                and bound_conversation != current_conversation
                and bound_conversation not in self.pending_record_closes
                and not (
                    binding_pinned
                    and self.record_boundary is not None
                    and self.record_boundary.inflight.get(bound_conversation)
                )
            ):
                # Terminal history is bounded. An old explicit offer cannot reopen a
                # forgotten boundary: reject before acceptance; accepted/replay runs
                # already carry their owner and bypass this entry point.
                raise AudioBackpressure('listen_record_closed', chunk)
            closing = self.pending_record_closes.get(bound_conversation) if bound_conversation else None
            if bound_conversation in self.record_close_boundaries or closing is not None and closing.frozen:
                # This call has not accepted/buffered the input. The caller retains
                # custody, including its existing archive/WAL path, under backpressure.
                raise AudioBackpressure('listen_record_closed', chunk)
        if (
            audio_outbox_enabled()
            and self.audio_total_size + self.audio_inflight_size + len(chunk) > self.config.max_audio_buffer_size
        ):
            # The receive loop pauses/ends with the input explicitly unacked;
            # it must not clip the new frame or evict the accepted prefix.
            raise AudioBackpressure('listen_budget', chunk)
        if len(chunk) > self.config.max_audio_buffer_size:
            dropped = len(chunk) - self.config.max_audio_buffer_size
            chunk = chunk[-self.config.max_audio_buffer_size :]
            if chunk_start_wall is not None:
                rate = TARGET_SAMPLE_RATE if self.config.is_multi_channel else self.config.sample_rate
                chunk_start_wall += dropped / (rate * 2)
        while self.audio_total_size + len(chunk) > self.config.max_audio_buffer_size and self.audio_runs:
            old = self.audio_runs.popleft()
            self.audio_total_size -= len(old.data)
        self.audio_runs.append(
            AudioRun(
                conversation_id=bound_conversation,
                start_wall=chunk_start_wall,
                data=chunk,
                binding_pinned=binding_pinned,
            )
        )
        self.audio_total_size += len(chunk)
        self.audio_buffer_last_received = received_at

    def _remember_record_boundary(self, cid: str, *, accepted: bool) -> None:
        assert self.record_close_boundaries is not None
        self.record_close_boundaries[cid] = accepted
        self.record_close_boundaries.move_to_end(cid)
        while len(self.record_close_boundaries) > self.config.max_pending_requests:
            self.record_close_boundaries.popitem(last=False)

    async def request_recording_close(self, conversation_id: str) -> bool:
        """Order accepted audio before a close-only request; never run a finalizer."""
        if not self.deps.is_active():
            # Teardown has drained the receiver/tick. A new prepare cannot be
            # completed there; leave the unprepared owner to socket-end drainage.
            return False
        if (
            not close_notify_enabled(self.uid)
            or not audio_outbox_enabled()
            or self.pending_record_closes is None
            or self.record_close_boundaries is None
        ):
            return False
        if self.pusher_ws is not None and self.pusher_ws is self.record_close_unsupported_socket:
            return False  # Negative capability is terminal until a new connection.
        if conversation_id in self.record_close_boundaries:
            return self.record_close_boundaries[conversation_id]
        if self.deferred_record_closes is not None and conversation_id in self.deferred_record_closes:
            return False
        if conversation_id not in self.pending_record_closes:
            if len(self.pending_record_closes) >= self.config.max_pending_requests:
                logger.warning('event=record_close_notify outcome=local_capacity')
                self._record_close_fallback('capacity_full')
                return False  # Never send an unretained fast close; use slow socket closure.
            self.pending_record_closes[conversation_id] = PendingClose(
                deadline=self.deps.monotonic() + RECORD_CLOSE_DEADLINE_SECONDS
            )
        self.pending_request_event.set()
        close = self.pending_record_closes[conversation_id]
        if self.deps.monotonic() >= close.deadline:
            if (
                not close.abort_deadline
                and self.record_close_abort_supported
                and close.socket is self.pusher_ws
                and self.pusher_connected
            ):
                close.abort_deadline = self.deps.monotonic() + RECORD_CLOSE_DEADLINE_SECONDS
            if not close.abort_deadline or self.deps.monotonic() >= close.abort_deadline:
                self.pending_record_closes.pop(conversation_id)
                if self.deferred_record_closes is not None:
                    self.deferred_record_closes[conversation_id] = None
                    while len(self.deferred_record_closes) > self.config.max_pending_requests:
                        self.deferred_record_closes.popitem(last=False)
                self._record_close_fallback('timeout', close)
                # No durable-tail proof/ACK within the separate abort deadline:
                # retain the producer fence until actual EOF and repair.
                return False
        if not self.record_close_supported or not self.pusher_connected:
            return False  # An old pusher must never interpret this as finalization.
        if self.deps.finish_recording_audio is not None and self.record_boundary is not None:
            self.record_boundary.retire(conversation_id, current=self.deps.get_current_conversation_id())
            # No await before the ingress cutoff, including when a successor
            # has not been persisted. Reservations also cover capability wait.
        try:
            async with asyncio.timeout(
                min(RECORD_CLOSE_ATTEMPT_SECONDS, (close.abort_deadline or close.deadline) - self.deps.monotonic())
            ):
                return await self._send_recording_close(conversation_id)
        except TimeoutError:
            self._record_close_fallback('timeout', close)
            return False

    async def _send_recording_close(self, conversation_id: str) -> bool:
        assert self.pending_record_closes is not None
        assert self.record_close_boundaries is not None
        socket = self.pusher_ws
        async with self.audio_flush_lock:
            if not self.deps.is_active():
                return False  # Shutdown may have begun while waiting for this lock.
            close = self.pending_record_closes.get(conversation_id)
            if close is None:
                return conversation_id in self.record_close_boundaries
            if close.abort_deadline and (
                close.socket is not socket
                or not self.record_close_abort_supported
                or self.deps.finish_recording_audio is None
            ):
                return False  # A replacement socket cannot prove the old request.
            if close.socket is not socket:
                close.socket, close.prepared, close.base, close.sent = socket, False, 0, 0
            phase = 'prepare'
            if close.prepared:
                if self.deps.finish_recording_audio is not None:
                    if not await self.deps.finish_recording_audio(conversation_id):
                        return False
                elif self.deps.get_current_conversation_id() == conversation_id:
                    # Lifecycle finalization precedes successor persistence. The
                    # receiver still owns this binding until that await finishes;
                    # keep accepting its tail and retain the prepared fence.
                    return False
                await self._audio_bytes_flush(lock_held=True)
                if (
                    self.deps.finish_recording_audio is None
                    and self.deps.get_current_conversation_id() == conversation_id
                ):
                    return False
                if any(
                    (
                        run.conversation_id
                        if run.binding_pinned
                        else run.conversation_id or self.deps.get_current_conversation_id()
                    )
                    == conversation_id
                    for run in self.audio_runs
                ):
                    return False
                # No await between checking accepted runs and freezing acceptance.
                # The earlier prepare control can yield while new runs are accepted;
                # the final commit cannot. Late input is refused before acceptance.
                close.frozen = True
                phase = 'abort' if close.abort_deadline else 'commit'
            if (
                not self.pusher_connected
                or not self.record_close_supported
                or socket is None
                or self.pusher_ws is not socket
            ):
                return False  # Failed/withheld audio keeps its producer fence.
            try:
                await send_within(
                    socket,
                    struct.pack('<I', 104)
                    + json.dumps(
                        {
                            'conversation_id': conversation_id,
                            'record_close_only': True,
                            'request_id': close.request_id,
                            'phase': phase,
                            'watermark': close.base + close.sent,
                            **({'source_tail_durable': True} if phase == 'abort' else {}),
                        }
                    ).encode(),
                    PUSHER_SEND_SECONDS,
                )
            except Exception:
                logger.warning('event=record_close_notify outcome=send_failed')
                self._record_close_fallback('send_failed', close)
                return False
            return False  # Transport completion is never an acceptance ACK.

    def _record_close_fallback(self, reason: str, close: PendingClose | None = None) -> None:
        # Reasons below are fixed call-site constants; at most a few flags per
        # bounded pending close, so a one-second retry cannot flood diagnostics.
        if close is not None:
            if reason in close.reported_fallbacks:
                return
            close.reported_fallbacks.add(reason)
        record_fallback(
            component='pusher',
            from_mode='record_close_v2',
            to_mode='deferred_record_close',
            reason=reason,
            outcome='degraded',
            log=logger,
        )

    async def _audio_bytes_flush(self, *, lock_held: bool = False):
        async with nullcontext() if lock_held else self.audio_flush_lock:
            # Relay delivery never waits for storage. The raw archive retains
            # the original bytes; only its window checkpoint releases WAL.
            current_conversation_id = self.deps.get_current_conversation_id()
            pusher_ws = self.pusher_ws
            if not (self.pusher_connected and pusher_ws):
                return
            if self.audio_timeline_suspended and self.audio_total_size > 0:
                # Capability loss mid-v2-recording: keep the recording alive
                # and keep buffering, but withhold audio (a coverage gap)
                # rather than emitting falsely positioned legacy frames.
                return
            pending_runs = self.audio_runs
            pending_total_size = self.audio_total_size
            self.audio_inflight_size = pending_total_size
            self.audio_runs = deque()
            self.audio_total_size = 0
            timeline_active = self.audio_timeline_active
            # A legacy send that failed on a socket that has since been
            # replaced cannot be proven committed or uncommitted; main never
            # replays it (the replacement was unannounced), so it is discarded
            # once and counted. Same-socket retries keep main's
            # regroup-and-resend semantics.
            kept: Deque[AudioRun] = deque()
            for run in pending_runs:
                if run.failed_socket is not None and run.failed_socket is not pusher_ws:
                    OMI_LISTEN_PUSHER_AUDIO_DISCARDED_BYTES_TOTAL.labels(reason='legacy_uncertain_send').inc(
                        len(run.data)
                    )
                    pending_total_size -= len(run.data)
                    continue
                kept.append(run)
            pending_runs = kept
            sent_envelopes = 0
            envelopes: List[AudioRun] = []
            try:
                effective_rate = TARGET_SAMPLE_RATE if self.config.is_multi_channel else self.config.sample_rate
                # Send one 101 frame per contiguous same-conversation run.
                # Pending runs are attributed to the conversation bound at
                # their acceptance time (falling back to the current one for
                # legacy runs), so a rollover's buffered tail can never be
                # re-bound to the newer conversation; opcode 103 is emitted
                # ahead of each conversation boundary so the pusher flushes
                # its buffers instead of concatenating across rollovers. The
                # header timestamp is the run's retained projected start when
                # the capture timeline supplied one, and the legacy
                # last-arrival-minus-duration estimate otherwise.
                honor_projection = self.config.audio_timeline_v2 or self.audio_timeline_active
                duration = pending_total_size / (effective_rate * 2)
                legacy_header = (self.audio_buffer_last_received or self.deps.now()) - duration

                def runs_are_contiguous(prev: AudioRun, nxt: AudioRun) -> bool:
                    # Legacy runs carry no projection; keep the legacy
                    # grouping for them.
                    if not honor_projection or prev.start_wall is None or nxt.start_wall is None:
                        return True
                    projected_prev_end = prev.start_wall + len(prev.data) / (effective_rate * 2)
                    return abs(nxt.start_wall - projected_prev_end) <= AUDIO_RUN_GAP_TOLERANCE_SECONDS

                group: List[AudioRun] = []
                group_conversation: Optional[str] = None

                def close_group() -> None:
                    if not group:
                        return
                    envelope = AudioRun(
                        conversation_id=group_conversation,
                        start_wall=group[0].start_wall,
                        data=b''.join(run.data for run in group),
                        # Only legacy envelopes unwrap to raw runs on failure; a span
                        # envelope retries its pinned payload, so keeping its source
                        # runs would retain reconciled-away PCM outside the byte cap.
                        source_runs=None if timeline_active else list(group),
                        binding_pinned=True,
                    )
                    envelope.header_timestamp = (
                        envelope.start_wall if honor_projection and envelope.start_wall is not None else legacy_header
                    )
                    envelopes.append(envelope)
                    group.clear()

                for run in pending_runs:
                    if run.header_timestamp is not None:
                        close_group()
                        envelopes.append(run)
                        continue
                    run_conversation = (
                        run.conversation_id if run.binding_pinned else run.conversation_id or current_conversation_id
                    )
                    if group and (run_conversation != group_conversation or not runs_are_contiguous(group[-1], run)):
                        close_group()
                    group.append(run)
                    group_conversation = run_conversation
                close_group()

                for envelope in envelopes:
                    if envelope.uncertain:
                        if not timeline_active:
                            OMI_LISTEN_PUSHER_AUDIO_DISCARDED_BYTES_TOTAL.labels(reason='legacy_uncertain_send').inc(
                                len(envelope.data)
                            )
                            sent_envelopes += 1
                            continue
                        if envelope.conversation_id and envelope.header_timestamp is not None:
                            try:
                                verified, _committed = await run_blocking(
                                    storage_executor,
                                    reconcile_audio_chunk_prefix,
                                    self.uid,
                                    envelope.conversation_id,
                                    envelope.header_timestamp,
                                    envelope.data,
                                    effective_rate,
                                    require_spans=True,
                                )
                            except Exception as error:
                                logger.info(
                                    f"Uncertain audio envelope reconcile failed, resending whole: {error} {self.uid} {self.session_id}"
                                )
                                verified = 0
                            if verified >= len(envelope.data):
                                sent_envelopes += 1
                                continue
                            if verified > 0:
                                envelope.data = envelope.data[verified:]
                                shift = verified / (effective_rate * 2)
                                envelope.header_timestamp = envelope.header_timestamp + shift
                                if envelope.start_wall is not None:
                                    envelope.start_wall += shift
                    conversation = envelope.conversation_id
                    if conversation != self.last_synced_conversation_id and (
                        conversation or self.record_close_supported
                    ):
                        header = bytearray()
                        header.extend(struct.pack("I", 103))
                        # Close-v2 may keep a socket alive between recordings.
                        # Empty 103 restores pusher's existing unlinked custody
                        # route instead of attributing new input to a closed id.
                        header.extend(bytes(conversation or '', "utf-8"))
                        await send_within(pusher_ws, cast(bytes, header), PUSHER_SEND_SECONDS)
                        self.last_synced_conversation_id = conversation
                    data = bytearray()
                    data.extend(struct.pack("I", 101))
                    data.extend(struct.pack("d", cast(float, envelope.header_timestamp)))
                    data.extend(envelope.data)
                    written = will_write(pusher_ws)
                    try:
                        await send_within(pusher_ws, cast(bytes, data), PUSHER_SEND_SECONDS)
                    except (asyncio.CancelledError, Exception) as e:
                        if timeline_active:
                            envelope.uncertain = True
                        elif written and isinstance(e, asyncio.CancelledError):
                            # Still in the open connection's buffer. A legacy pusher would store a repeat twice.
                            self._note_audio_sent(envelope, pusher_ws, conversation)
                            sent_envelopes += 1
                        else:
                            for run in envelope.source_runs or [envelope]:
                                run.failed_socket = pusher_ws
                        raise
                    sent_envelopes += 1
                    self._note_audio_sent(envelope, pusher_ws, conversation)
                if (
                    current_conversation_id
                    and current_conversation_id != self.last_synced_conversation_id
                    and not (
                        close_notify_enabled(self.uid)
                        and self.record_boundary is not None
                        and (
                            current_conversation_id in self.record_boundary.retired
                            or current_conversation_id == self.record_boundary.retired_current
                        )
                    )
                ):
                    # Standalone announcement when no run carried the current
                    # conversation yet (legacy sessions with no buffered audio,
                    # or after every buffered rollover tail was flushed).
                    data = bytearray()
                    data.extend(struct.pack("I", 103))
                    data.extend(bytes(current_conversation_id, "utf-8"))
                    await send_within(pusher_ws, cast(bytes, data), PUSHER_SEND_SECONDS)
                    self.last_synced_conversation_id = current_conversation_id
            except (asyncio.CancelledError, Exception) as e:
                unsent: List[AudioRun] = []
                for envelope in envelopes[sent_envelopes:]:
                    if not timeline_active and envelope.source_runs is not None:
                        # Legacy envelopes return as their raw runs so the next
                        # flush regroups and re-stamps them exactly as main does.
                        unsent.extend(envelope.source_runs)
                    else:
                        unsent.append(envelope)
                self.audio_runs.extendleft(reversed(unsent))
                self.audio_total_size += sum(len(run.data) for run in unsent)
                if not audio_outbox_enabled():
                    held = self.audio_total_size
                    while self.audio_total_size > self.config.max_audio_buffer_size and self.audio_runs:
                        self.audio_total_size -= len(self.audio_runs.popleft().data)
                    self._note_evicted(audio_bytes=held - self.audio_total_size)
                if isinstance(e, asyncio.CancelledError):
                    raise
                elif isinstance(e, ConnectionClosed):
                    # ``pusher_ws`` is the socket this flush snapshotted at entry;
                    # if a reconnect already installed a replacement, the failed
                    # socket is stale — its close must not tear down the healthy
                    # new connection (same identity rule as pusher_receive).
                    if self.pusher_ws is not pusher_ws:
                        logger.info(f"Pusher audio_bytes closed on a replaced socket: {e} {self.uid} {self.session_id}")
                    else:
                        log_pusher_connection_closed(
                            logger, e, 'Pusher audio_bytes Connection closed', uid=self.uid, session_id=self.session_id
                        )
                        self._mark_disconnected()
                else:
                    logger.error(f"Pusher audio_bytes failed: {e} {self.uid} {self.session_id}")
            finally:
                self.audio_inflight_size = 0

    async def audio_bytes_consume(self):
        while self.deps.is_active():
            await self.deps.sleep(1)
            if self.audio_total_size > 0:
                await self._audio_bytes_flush()
            if close_notify_enabled(self.uid) and self.pending_record_closes is not None:
                for cid in list(self.pending_record_closes):
                    await self.request_recording_close(cid)

    async def pusher_receive(self):
        """Receive and handle messages from pusher, with timeout-based retry for pending requests."""
        while self.deps.is_active():
            if (
                not self.pending_conversation_requests
                and not self.pending_record_closes
                and not self.audio_timeline_suspended
            ):
                self.pending_request_event.clear()
                try:
                    await asyncio.wait_for(self.pending_request_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    continue

            if not self.pusher_connected or not self.pusher_ws:
                await self.deps.sleep(0.5)
                continue

            sock = self.pusher_ws
            try:
                msg = cast(bytes, await asyncio.wait_for(sock.recv(), timeout=5.0))
                if not msg or len(msg) < 4:
                    continue
                header_type = struct.unpack('<I', msg[:4])[0]

                if header_type == PUSHER_RECORD_CLOSE_ACK_OPCODE:
                    if self.pusher_ws is not sock:
                        continue  # An old socket cannot qualify its replacement.
                    ack = json.loads(msg[4:].decode('utf-8'))
                    self.record_close_supported = (
                        close_notify_enabled(self.uid)
                        and audio_outbox_enabled()
                        and self.deps.finish_recording_audio is not None
                        and not self.config.is_multi_channel
                        and self.record_close_unsupported_socket is not sock
                        and isinstance(ack, dict)
                        and ack.get('type') == 'record_close_ack'
                        and type(ack.get('version')) is int
                        and ack['version'] == RECORD_CLOSE_VERSION
                    )
                    self.record_close_abort_supported = (
                        self.record_close_supported and ack.get('abort_to_legacy') is True
                    )
                    if self.record_close_supported and self.pending_record_closes is not None:
                        for cid in list(self.pending_record_closes):
                            await self.request_recording_close(cid)
                elif header_type == RESULT_OPCODE:
                    if (
                        not close_notify_enabled(self.uid)
                        or self.pending_record_closes is None
                        or self.pusher_ws is not sock
                    ):
                        continue
                    ack = json.loads(msg[4:].decode('utf-8'))
                    if (
                        not isinstance(ack, dict)
                        or type(ack.get('version')) is not int
                        or ack['version'] != RECORD_CLOSE_VERSION
                    ):
                        continue
                    cid = ack.get('conversation_id')
                    if not isinstance(cid, str):
                        continue
                    close = self.pending_record_closes.get(cid)
                    if close is None or close.socket is not sock or close.request_id != ack.get('request_id'):
                        continue
                    if ack.get('phase') == 'prepare' and ack.get('status') == 'prepared':
                        base = ack.get('watermark')
                        if type(base) is int and 0 <= base < 2**63:
                            close.base, close.prepared = base, True
                    elif ack.get('phase') == 'commit' and ack.get('status') == 'accepted' and close.frozen:
                        if type(ack.get('watermark')) is int and ack['watermark'] == close.base + close.sent:
                            self._remember_record_boundary(cid, accepted=True)
                            self.pending_record_closes.pop(cid, None)
                    elif ack.get('phase') == 'abort' and ack.get('status') in {'aborted', 'committed'} and close.frozen:
                        if type(ack.get('watermark')) is int and ack['watermark'] == close.base + close.sent:
                            self._remember_record_boundary(cid, accepted=ack['status'] == 'committed')
                            self.pending_record_closes.pop(cid, None)
                    elif ack.get('status') == 'unsupported':
                        self._record_close_fallback('capability_mismatch', close)
                        self.pending_record_closes.pop(cid, None)
                        if close.frozen:
                            self._remember_record_boundary(cid, accepted=False)
                        self.record_close_supported = False
                        self.record_close_unsupported_socket = sock
                        logger.info('event=record_close_notify outcome=unsupported')
                    elif ack.get('status') == 'unknown':
                        # Retired reply history may no longer know this request.
                        # Re-prepare a fresh byte baseline, preserving the freeze.
                        close.socket, close.prepared = None, False
                        self._record_close_fallback('local_heal', close)
                    elif ack.get('status') == 'capacity':
                        self._record_close_fallback('capacity_full', close)
                    elif ack.get('status') in {'invalid_watermark', 'producer_unavailable', 'conflict'}:
                        self._record_close_fallback('usage_fence_blocked', close)
                    # Capacity and watermark refusals retain the exact request.
                elif header_type == PUSHER_AUDIO_TIMELINE_ACK_OPCODE:
                    if self._audio_timeline_ack_check(msg):
                        await self._resume_audio_timeline(sock)
                elif header_type == 201:
                    result = json.loads(msg[4:].decode("utf-8"))
                    conversation_id = result.get("conversation_id")

                    if "error" in result:
                        if result.get("error") == FINALIZATION_STALE_GENERATION_ERROR:
                            # A delayed stale response must not delete a newer
                            # request for this conversation. Only drop when the
                            # response identifies the generation still pending.
                            pending = self.pending_conversation_requests.get(conversation_id)
                            rejected_generation = result.get("dispatch_generation")
                            pending_generation = (
                                (pending.get('dispatch_generation') or 1) if pending is not None else None
                            )
                            if (
                                pending is not None
                                and isinstance(rejected_generation, int)
                                and not isinstance(rejected_generation, bool)
                                and pending_generation == rejected_generation
                            ):
                                self.pending_conversation_requests.pop(conversation_id, None)
                                logger.info(
                                    'Conversation finalization superseded by durable replay '
                                    'conversation=%s dispatch_generation=%s uid=%s session=%s',
                                    conversation_id,
                                    rejected_generation,
                                    self.uid,
                                    self.session_id,
                                )
                            else:
                                logger.info(
                                    'Ignoring delayed stale finalization response '
                                    'conversation=%s rejected_generation=%s pending_generation=%s uid=%s session=%s',
                                    conversation_id,
                                    rejected_generation,
                                    pending_generation,
                                    self.uid,
                                    self.session_id,
                                )
                        elif result.get("terminal"):
                            # The job reached its attempt budget and is now
                            # dead-lettered. Retrying it would never converge.
                            self._processing_request_terminal(conversation_id)
                        elif result.get("error") == FINALIZATION_IN_FLIGHT_ERROR:
                            # Another dispatch of this same job holds a live lease
                            # and is finalizing right now. Re-requesting it can only
                            # be rejected again, so leave the pending entry on its
                            # normal timeout instead of spending the session's whole
                            # retry burst against healthy work.
                            logger.info(
                                f"Conversation finalization already in flight: {conversation_id} {self.uid} {self.session_id}"
                            )
                        else:
                            pending = self.pending_conversation_requests.get(conversation_id)
                            if pending is not None:
                                # The pusher has released its durable lease back to
                                # queued. Keep the request so this live session can
                                # reclaim it instead of stranding `processing`.
                                pending['failure_code'] = result['error']
                                if result['error'] == 'job_queued':
                                    # A deferred/parked durable owner must get its
                                    # recovery window, not immediate opcode-104 spam.
                                    pending['sent_at'] = (
                                        self.deps.now() + PENDING_REQUEST_RECOVERY_COOLDOWN - PENDING_REQUEST_TIMEOUT
                                    )
                                else:
                                    pending['sent_at'] = self.deps.now() - PENDING_REQUEST_TIMEOUT - 1
                            # The pusher released its durable lease back to queued
                            # and the pending entry stays armed for bounded retry —
                            # this is in-flight work with a live recovery path, not
                            # a server fault. The terminal dead-lettering above is
                            # the fault signal and stays at ERROR.
                            logger.warning(f"Conversation processing failed: {self.uid} {self.session_id}")
                    elif result.get('fenced'):
                        self.pending_conversation_requests.pop(conversation_id, None)
                        logger.info(
                            'Conversation finalization fenced by durable lifecycle conversation=%s uid=%s session=%s',
                            conversation_id,
                            self.uid,
                            self.session_id,
                        )
                    elif result.get("success"):
                        self.pending_conversation_requests.pop(conversation_id, None)
                        logger.info(f"Conversation processed by pusher: {conversation_id} {self.uid} {self.session_id}")
                        self.deps.on_conversation_processed(conversation_id)
                    else:
                        pending = self.pending_conversation_requests.get(conversation_id)
                        if pending is not None:
                            pending['sent_at'] = self.deps.now() - PENDING_REQUEST_TIMEOUT - 1
                        logger.warning(
                            f"Conversation processing returned no terminal result: {conversation_id} {self.uid} {self.session_id}"
                        )

            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                break
            except ConnectionClosed as e:
                if self.pusher_ws is sock:
                    log_pusher_connection_closed(
                        logger, e, 'Pusher receive connection closed', uid=self.uid, session_id=self.session_id
                    )
                    self._mark_disconnected()
                else:
                    logger.info(f"Pusher receive closed on a replaced socket: {e} {self.uid} {self.session_id}")
            except Exception as e:
                logger.error(f"Pusher receive error: {e} {self.uid} {self.session_id}")
                await self.deps.sleep(0.5)

            now = self.deps.now()
            timed_out = [
                cid
                for cid, info in list(self.pending_conversation_requests.items())
                if now - info['sent_at'] > PENDING_REQUEST_TIMEOUT
            ]
            for cid in timed_out:
                info = self.pending_conversation_requests.get(cid)
                if not info:
                    continue
                if info['retries'] >= MAX_RETRIES_PER_REQUEST:
                    if (
                        info.get('failure_code') not in (None, TRANSIENT_PROCESSING_FAILURE, 'job_queued')
                        or info.get('attempts', 0) >= MAX_PROCESSING_REQUEST_ATTEMPTS
                    ):
                        self._processing_request_terminal(cid)
                        continue
                    logger.warning(
                        f"Conversation {cid} retry burst exhausted; scheduling recovery cooldown {self.uid} {self.session_id}"
                    )
                    record_fallback(
                        component='pusher', from_mode='none', to_mode='none', reason='timeout', outcome='degraded'
                    )
                    # One recovery burst, with a send budget that survives
                    # buffering and reconnect replay. No unbounded resets.
                    info['retries'] = 0
                    info['sent_at'] = now + PENDING_REQUEST_RECOVERY_COOLDOWN - PENDING_REQUEST_TIMEOUT
                    continue
                info['retries'] += 1
                logger.warning(
                    f"Retrying process_conversation for {cid} (attempt {info['retries']}/{MAX_RETRIES_PER_REQUEST}) {self.uid} {self.session_id}"
                )
                await self.request_conversation_processing(
                    cid,
                    info.get('finalization_job_id'),
                    info.get('dispatch_generation'),
                )

    async def _flush(self):
        await self._audio_bytes_flush()
        await self._transcript_flush()

    def _note_audio_sent(self, envelope: AudioRun, pusher_ws: Any, conversation: Optional[str]) -> None:
        SAMPLES.labels(stage='sent').inc(len(envelope.data) // 2)
        closes = self.pending_record_closes if conversation else None
        close = closes.get(cast(str, conversation)) if closes is not None else None
        if close is not None and close.socket is pusher_ws:
            close.sent += len(envelope.data)

    def _mark_disconnected(self):
        """Signal pusher disconnection and ensure one reconnect loop is running."""
        if not self.pusher_connected:
            return
        self.pusher_connected = False
        if self.reconnect_state == PusherReconnectState.CONNECTED:
            self.reconnect_state = PusherReconnectState.RECONNECT_BACKOFF
            logger.info(f"Pusher disconnected, entering RECONNECT_BACKOFF {self.uid} {self.session_id}")
        if self.reconnect_task is None or self.reconnect_task.done():
            self.reconnect_task = asyncio.create_task(self._pusher_reconnect_loop())

    async def _pusher_reconnect_loop(self):
        """Single reconnect loop per session."""
        logger.info(f"Pusher reconnect loop started {self.uid} {self.session_id}")
        PUSHER_SESSION_DEGRADED.inc()
        try:
            while self.deps.is_active() and not self.pusher_connected:
                if self.reconnect_state == PusherReconnectState.RECONNECT_BACKOFF:
                    if self.reconnect_attempts >= PUSHER_MAX_RECONNECT_ATTEMPTS:
                        self.reconnect_state = PusherReconnectState.DEGRADED
                        self.degraded_since = self.deps.monotonic()
                        self.reconnect_attempts = 0
                        logger.warning(
                            f"Pusher reconnect exhausted ({PUSHER_MAX_RECONNECT_ATTEMPTS} attempts), "
                            f"entering DEGRADED mode {self.uid} {self.session_id}"
                        )
                        if self.pending_conversation_requests:
                            logger.info(
                                f"Keeping {len(self.pending_conversation_requests)} conversations buffered for pusher recovery {self.uid} {self.session_id}"
                            )
                        continue

                    delay = min(
                        PUSHER_RECONNECT_BASE_DELAY * (2**self.reconnect_attempts),
                        PUSHER_RECONNECT_MAX_DELAY,
                    )
                    delay *= 0.75 + self.deps.random() * 0.5
                    logger.info(
                        f"Pusher reconnect attempt {self.reconnect_attempts + 1}/{PUSHER_MAX_RECONNECT_ATTEMPTS}, "
                        f"waiting {delay:.1f}s {self.uid} {self.session_id}"
                    )
                    if await self.deps.wait_for_event(self.deps.shutdown_event, delay):
                        break

                    try:
                        await self.connect()
                        if self.pusher_connected:
                            self.reconnect_state = PusherReconnectState.CONNECTED
                            self.reconnect_attempts = 0
                            logger.info(f"Pusher reconnected successfully {self.uid} {self.session_id}")
                            break
                    except PusherCircuitBreakerOpen:
                        PUSHER_CIRCUIT_BREAKER_REJECTIONS.inc()
                        self.reconnect_state = PusherReconnectState.DEGRADED
                        self.degraded_since = self.deps.monotonic()
                        self.reconnect_attempts = 0
                        logger.warning(f"Circuit breaker open, skipping to DEGRADED {self.uid} {self.session_id}")
                        continue
                    except Exception:
                        pass

                    self.reconnect_attempts += 1

                elif self.reconnect_state == PusherReconnectState.DEGRADED:
                    elapsed = self.deps.monotonic() - self.degraded_since
                    remaining = PUSHER_DEGRADED_COOLDOWN - elapsed
                    if remaining > 0:
                        if await self.deps.wait_for_event(self.deps.shutdown_event, min(remaining, 5.0)):
                            break
                        continue
                    self.reconnect_state = PusherReconnectState.HALF_OPEN_PROBE
                    logger.info(f"Pusher DEGRADED cooldown elapsed, probing {self.uid} {self.session_id}")

                elif self.reconnect_state == PusherReconnectState.HALF_OPEN_PROBE:
                    try:
                        await self.connect()
                        if self.pusher_connected:
                            self.reconnect_state = PusherReconnectState.CONNECTED
                            self.reconnect_attempts = 0
                            logger.info(f"Pusher probe succeeded, back to CONNECTED {self.uid} {self.session_id}")
                            break
                    except PusherCircuitBreakerOpen:
                        PUSHER_CIRCUIT_BREAKER_REJECTIONS.inc()
                    except Exception:
                        pass
                    self.reconnect_state = PusherReconnectState.DEGRADED
                    self.degraded_since = self.deps.monotonic()
                    logger.warning(f"Pusher probe failed, back to DEGRADED {self.uid} {self.session_id}")

                else:
                    break
        finally:
            PUSHER_SESSION_DEGRADED.dec()
            logger.info(
                f"Pusher reconnect loop ended (state={self.reconnect_state.value}) {self.uid} {self.session_id}"
            )

    async def connect(self):
        async with self.pusher_connect_lock:
            if self.pusher_connected:
                return
            if self.pusher_ws:
                if await close_within(self.pusher_ws, PUSHER_CLOSE_SECONDS):
                    self.pusher_ws = None
                else:
                    logger.error(f"Pusher draining failed {self.uid} {self.session_id}")
            await self._connect()

    def _audio_timeline_ack_check(self, message: Any) -> Optional[bool]:
        """Validate one received frame as the audio-timeline acknowledgment.

        Shared by the connect-time wait and the ordinary receive loop: a late
        ACK arriving on a suspended socket is held to exactly the same wire
        contract. Returns ``None`` when the frame is not an ACK at all (short,
        non-bytes, or a different opcode), otherwise whether the payload is a
        supported ``audio_timeline_ack``.
        """
        if not isinstance(message, bytes) or len(message) < 4:
            return None
        if struct.unpack('<I', message[:4])[0] != PUSHER_AUDIO_TIMELINE_ACK_OPCODE:
            return None
        try:
            payload = json.loads(message[4:].decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
        if not isinstance(payload, dict):
            return False
        if payload.get('type') != 'audio_timeline_ack':
            return False
        version = payload.get('version')
        if isinstance(version, bool) or not isinstance(version, int) or version < AUDIO_TIMELINE_PROTOCOL:
            logger.warning(f"Pusher audio timeline ack version unsupported: {version} {self.uid} {self.session_id}")
            return False
        return True

    async def _await_audio_timeline_ack(self) -> bool:
        """Wait for the pusher's v2 acknowledgment on a fresh connection.

        Must run before ``pusher_connected`` flips and before the ordinary
        ``pusher_receive`` task starts, so this coroutine is the only reader.
        An old pusher ignores the unknown ``audio_timeline`` query parameter
        and stays silent: the bounded timeout below then means v1.
        """
        pusher_ws = self.pusher_ws
        if pusher_ws is None:
            return False
        deadline = self.deps.monotonic() + AUDIO_TIMELINE_ACK_TIMEOUT_SECONDS
        while True:
            remaining = deadline - self.deps.monotonic()
            if remaining <= 0:
                return False
            try:
                message = await asyncio.wait_for(pusher_ws.recv(), timeout=remaining)
            except (asyncio.TimeoutError, ConnectionClosed):
                return False
            except Exception as e:
                logger.warning(f"Audio timeline ack read failed: {e} {self.uid} {self.session_id}")
                return False
            check = self._audio_timeline_ack_check(message)
            if check is None:
                continue
            return check

    async def _resume_audio_timeline(self, sock: Any) -> None:
        """Accept a late audio-timeline ACK that arrived on the live socket.

        Only a suspended session that negotiated a timeline on this very
        socket may resume: an unsolicited ACK on the legacy fallback socket —
        which never requested the capability — or on a replaced socket is
        ignored, so it can never promote a connection the pusher did not
        acknowledge. Resuming runs the ordinary flush, which replays the
        retained runs verbatim with their pinned identity fields.
        """
        if not (
            sock is self.pusher_ws
            and self.pusher_connected
            and (self.config.audio_timeline_v2 or self.config.audio_timeline_spans)
            and self.audio_timeline_active
            and self.audio_timeline_suspended
        ):
            return
        self.audio_timeline_suspended = False
        logger.info(f"Pusher audio timeline ack recovered on live socket; resuming audio {self.uid} {self.session_id}")
        await self._audio_bytes_flush()

    async def _connect(self):
        try:
            pusher_sample_rate = TARGET_SAMPLE_RATE if self.config.is_multi_channel else self.config.sample_rate
            connect_kwargs: Dict[str, Any] = {
                'retries': 5,
                'is_active': self.deps.is_active,
                'client_kind': self.config.client_kind,
            }
            if self.config.pushd_url is not None:
                connect_kwargs['pushd_url'] = self.config.pushd_url
            elif self.config.mirror_url:
                connect_kwargs.update(mirror_url=self.config.mirror_url, reconnect=self._ever_connected)
            wants_timeline = self.config.audio_timeline_v2 or self.config.audio_timeline_spans
            self.record_close_supported = False
            self.record_close_abort_supported = False
            self.record_close_unsupported_socket = None
            if (
                close_notify_enabled(self.uid)
                and audio_outbox_enabled()
                and not self.config.is_multi_channel
                and self.deps.finish_recording_audio is not None
            ):
                connect_kwargs['record_close_protocol'] = RECORD_CLOSE_VERSION
            if wants_timeline:
                connect_kwargs['audio_timeline'] = AUDIO_TIMELINE_PROTOCOL
            self.pusher_ws = await self.deps.connect_to_pusher(self.uid, pusher_sample_rate, **connect_kwargs)
            if self.pusher_ws is None:
                return
            self.last_synced_conversation_id = None
            if wants_timeline:
                # Capability gated per socket: an explicit acknowledgment is
                # required before any v2 audio is committed, and again on
                # every reconnect of a v2 session.
                if await self._await_audio_timeline_ack():
                    self.audio_timeline_active = True
                    if self.audio_timeline_suspended:
                        logger.info(f"Capable pusher recovered; v2 audio resumed {self.uid} {self.session_id}")
                    self.audio_timeline_suspended = False
                elif self.audio_timeline_active:
                    # A live v2 recording lost its capable pusher. Keep the
                    # recording and this connection (transcripts and
                    # finalization still flow); withhold the audio, which
                    # records as a coverage gap, and never terminate the
                    # recording or silently downgrade to v1 positions.
                    self.audio_timeline_suspended = True
                    self.pending_request_event.set()
                    logger.warning(
                        f"Pusher lost audio-timeline capability mid-v2-recording; "
                        f"audio withheld as coverage gap {self.uid} {self.session_id}"
                    )
                else:
                    if not await close_within(self.pusher_ws, PUSHER_CLOSE_SECONDS):
                        logger.error(
                            f"Uncertain pusher socket close failed; staying disconnected {self.uid} {self.session_id}"
                        )
                        return
                    self.pusher_ws = None
                    connect_kwargs.pop('audio_timeline', None)
                    self.pusher_ws = await self.deps.connect_to_pusher(self.uid, pusher_sample_rate, **connect_kwargs)
                    if self.pusher_ws is None:
                        logger.warning(
                            f"Pusher did not acknowledge audio timeline v2 and replacement connect failed; "
                            f"audio stays buffered {self.uid} {self.session_id}"
                        )
                        return
                    self.last_synced_conversation_id = None
                    record_fallback(
                        component='pusher',
                        from_mode='audio_timeline',
                        to_mode='legacy_audio',
                        reason='other',
                        outcome='degraded',
                        log=logger,
                    )
                    logger.info(
                        f"Pusher did not acknowledge audio timeline v2; replaced socket with v1 audio {self.uid} {self.session_id}"
                    )
            self._ever_connected = True
            self.pusher_connected = True
            self.reconnect_state = PusherReconnectState.CONNECTED
            self.reconnect_attempts = 0
            if self.pending_conversation_requests:
                logger.info(
                    f"Reconnected to pusher, re-sending {len(self.pending_conversation_requests)} pending requests {self.uid} {self.session_id}"
                )
                for cid in list(self.pending_conversation_requests.keys()):
                    pending = self.pending_conversation_requests[cid]
                    pending['sent_at'] = self.deps.now()
                    await self.request_conversation_processing(
                        cid,
                        pending.get('finalization_job_id'),
                        pending.get('dispatch_generation'),
                    )
            if self.pending_speaker_sample_requests:
                buffered = list(self.pending_speaker_sample_requests)
                self.pending_speaker_sample_requests.clear()
                logger.info(
                    f"Reconnected to pusher, re-sending {len(buffered)} pending speaker sample requests {self.uid} {self.session_id}"
                )
                for person_id, conv_id, segment_ids in buffered:
                    await self.send_speaker_sample_request(person_id, conv_id, segment_ids)
        except PusherCircuitBreakerOpen:
            raise
        except Exception as e:
            logger.error(f"Exception in connect: {e} {self.uid} {self.session_id}")

    async def close(self, code: int = 1000):
        if self.reconnect_task and not self.reconnect_task.done():
            self.reconnect_task.cancel()
            try:
                await self.reconnect_task
            except asyncio.CancelledError:
                pass
            self.reconnect_task = None
        await self._flush()
        lost_segments = len(self.segment_buffers) + self.relay_evicted_segments
        lost_audio = self.audio_total_size + self.relay_evicted_audio_bytes
        if lost_segments or lost_audio:
            self._report_relay_loss('not_relayed', 'connection_lost', segments=lost_segments, audio_bytes=lost_audio)
        if self.pusher_ws:
            closed = await close_within(self.pusher_ws, PUSHER_CLOSE_SECONDS, code)
            if not (closed and peer_confirmed_close(self.pusher_ws)):
                # Frames that left the queues may only have reached local buffers: how much is unknown.
                self._report_relay_loss('unconfirmed_end', 'timeout' if not closed else 'connection_lost')

    def is_degraded(self):
        return self.reconnect_state in (PusherReconnectState.DEGRADED, PusherReconnectState.HALF_OPEN_PROBE)

    async def send_speaker_sample_request(
        self,
        person_id: str,
        conv_id: str,
        segment_ids: List[str],
    ):
        """Send speaker sample extraction request to pusher with segment IDs."""
        request = (person_id, conv_id, segment_ids)
        if not self.pusher_connected or not self.pusher_ws:
            self.pending_speaker_sample_requests.append(request)
            logger.warning(
                f"Pusher not connected, buffered speaker sample request: person={person_id}, "
                f"{len(segment_ids)} segments ({len(self.pending_speaker_sample_requests)} pending) {self.uid} {self.session_id}"
            )
            return False
        written = will_write(self.pusher_ws)
        try:
            data = bytearray()
            data.extend(struct.pack("I", 105))
            data.extend(
                bytes(
                    json.dumps(
                        {
                            "person_id": person_id,
                            "conversation_id": conv_id,
                            "segment_ids": segment_ids,
                        }
                    ),
                    "utf-8",
                )
            )
            await send_within(self.pusher_ws, cast(bytes, data), PUSHER_SEND_SECONDS)
            logger.info(
                f"Sent speaker sample request to pusher: person={person_id}, {len(segment_ids)} segments {self.uid} {self.session_id}"
            )
            return True
        except Exception as e:
            if written:  # A repeat would take a second of the person's few sample slots.
                self._report_relay_loss('uncertain_speaker_sample', 'connection_lost', segments=len(segment_ids))
            else:
                self.pending_speaker_sample_requests.append(request)
            if isinstance(e, ConnectionClosed):
                self._mark_disconnected()
            logger.error(f"Failed to send speaker sample request: {e} {self.uid} {self.session_id}")
            return False

    def is_connected(self):
        return self.pusher_connected

    async def pusher_heartbeat(self):
        """Send periodic data-frame heartbeats to reset the GKE ILB idle timer."""
        while self.deps.is_active():
            if await self.deps.wait_for_event(self.deps.shutdown_event, 20):
                break
            if self.pusher_connected and self.pusher_ws:
                try:
                    await send_within(self.pusher_ws, struct.pack("I", 100), PUSHER_SEND_SECONDS)
                except ConnectionClosed:
                    self._mark_disconnected()
                except Exception as e:
                    logger.error(f"Pusher heartbeat send failed: {e} {self.uid} {self.session_id}")

    def start_degraded(self):
        """Enter degraded mode and start reconnect loop after initial connect failure."""
        self.reconnect_state = PusherReconnectState.DEGRADED
        self.degraded_since = self.deps.monotonic()
        if self.reconnect_task is None or self.reconnect_task.done():
            self.reconnect_task = asyncio.create_task(self._pusher_reconnect_loop())

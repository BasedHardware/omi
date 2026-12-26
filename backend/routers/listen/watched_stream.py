"""Reliability experiment ``instant_live_text``: a batch-only phone session streams while it is watched.

A batch-only session archives its socket audio and opens no provider stream, so the phone shows nothing
until batch lands. With the experiment on, the moment this socket reports its transcript on screen
(``client_state`` with ``foreground`` and ``transcript_visible`` both true) the same audio is also sent
to Soniox, and the lines go to the phone. The stream closes on the first report that is not visible, on
a stale report, or at session end. There is no dwell.

The lines are display-only. They are sent on the socket in the ordinary live-segment format and are
never stored: they do not pass through the transcript processor, the conversation, its summary or the
v3 builder, and the session's provider selection is left alone. The record stays what batch makes of
the archived audio. Storing them was tried first and is wrong for a stream that covers only part of a
recording: the conversation was finalized and summarized from the fragment, and the batch projection
then kept those annotated lines and dropped the rest of its own text (local stack, 2026-11-25).

Custody is untouched and no failure here can end capture. Phone-file sessions (an admitted local
preview) never qualify: their audio is not on the socket.

Off, nothing is attached and every hook in the receiver is a no-op.
"""

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from typing import Any

from fastapi.websockets import WebSocketDisconnect
from prometheus_client import Counter

from config import reliability_experiments
from config.server_batch import owned
from models.transcript_segment import TranscriptSegment, transcript_segment_for_client
from routers.listen.demand_routing import DemandPolicy
from routers.listen.local_preview import batch_only_live_path
from utils.executors import start_background_task
from utils.stt.live_failure import live_stt_socket_is_dead
from utils.stt.provider_stream_end import begin_stream_close
from utils.stt.replay_delivery import abort_replay_socket
from utils.stt.socket import release_live_stt_socket, track_live_stt_socket
from utils.stt.soniox import process_audio_soniox
from utils.stt.streaming import STTService
from utils.ws_drain import send_text_if

logger = logging.getLogger(__name__)

EXPERIMENT = 'instant_live_text'
SUPERSEDED_BY = 'vendor_recognizer_on_opened_app'
PROVIDER = STTService.soniox.value
# The app repeats its report every 60 s. A visible report older than this is not trusted to still be true.
STALE_REPORT_SECONDS = 150.0
DIAL_TIMEOUT_SECONDS = 10.0
# Audio that arrives while the provider is being dialled is kept and sent first, so the words spoken in
# that second are not lost. Bounded; older audio falls out (batch still has all of it).
DIAL_BUFFER_SECONDS = 5.0
# The last seconds before the page opened are kept too and sent first. A stream that starts in the middle
# of a sentence otherwise loses its first words (measured on the local stack: about 2 s), and the person
# opening the page sees the sentence in progress from its start. Costs about 32 KB per second for every
# session the rule admits, watched or not.
PRE_ROLL_SECONDS = 3.0
RETRY_SECONDS = 1.0
# Consecutive opens that died before any line arrived. After this many the stream stays closed until
# the page is closed and opened again.
MAX_FAILURES = 3
# The provider reports words. They are joined into one line per speaker turn, as the stored transcript is.
LINE_GAP_SECONDS = 3.0
LINE_MAX_CHARS = 600

OMI_LISTEN_WATCHED_STREAM_TOTAL = Counter(
    'omi_listen_watched_stream_total',
    'Provider streams opened for a watched batch-only phone session, by bounded outcome',
    ['outcome'],
)
OMI_LISTEN_WATCHED_STREAM_SECONDS_TOTAL = Counter(
    'omi_listen_watched_stream_seconds_total',
    'Seconds a watched batch-only phone session held a provider stream open',
)


def _uid(receiver: Any) -> str | None:
    """The session's account. On the event loop the first check for an account in a process reads off
    until its rules are learned on a worker thread; the checks here repeat on every client message and
    every second of the stream, so a session picks its rule up within moments."""
    uid = getattr(getattr(receiver.host, 'request', None), 'uid', None)
    return uid if isinstance(uid, str) and uid else None


def _blocked_event(host: Any) -> asyncio.Event | None:
    return getattr(host.request, 'owner_persistence_blocked', None)


def _owner_blocked(host: Any) -> bool:
    """The account's deletion is being enforced, or its state cannot be read. Asked again at the write itself, for audio
    and for lines. A write that is already on its way is not called back."""
    blocked = _blocked_event(host)
    return blocked is not None and blocked.is_set()


def admitted(receiver: Any) -> bool:
    """Read per call: the experiment, the batch custody and the preview grant can all change mid-session."""
    host = receiver.host
    uid = _uid(receiver)
    return bool(
        reliability_experiments.enabled(EXPERIMENT, uid)
        # Under vendor_recognizer_on_opened_app the phone already has a display stream of its own
        # (routers/listen/live_words.py) on every screen; a second one here would bill the same audio twice.
        and not reliability_experiments.enabled(SUPERSEDED_BY, uid)
        and batch_only_live_path(host)
        and owned(getattr(host, 'batch_record_capture', None) or {})
        and getattr(getattr(host, 'client_device_context', None), 'platform', None) in {'ios', 'android'}
        # Granted, not merely asked for: a phone whose preview request was refused sends its audio here.
        and not getattr(host, 'local_preview_batch', False)
        and not getattr(host, 'use_custom_stt', False)
        and not getattr(host, 'is_multi_channel', False)
        and host.request.uid
        and not _owner_blocked(host)
    )


class WatchedStream:
    def __init__(self, receiver: Any):
        self.receiver = receiver
        self.policy = DemandPolicy()
        self.reported_at: float | None = None
        self.failed = False
        self.failures = 0
        self.socket: Any = None
        self.opened_at: float | None = None
        self.metered_at: float | None = None
        self.generation = 0
        self.opening: asyncio.Task[Any] | None = None
        self.next_open_at = 0.0
        # Provider streams being closed. Each close is a task of its own that nothing in the session cancels.
        self.retiring: set[asyncio.Task[Any]] = set()
        self.pump: asyncio.Task[Any] | None = None
        self.block_watch: asyncio.Task[Any] | None = None
        # (pcm, wall-clock time its first sample was captured)
        self.pending: deque[tuple[bytes, float]] = deque()
        self.pending_bytes = 0
        # Wall-clock time of the first sample sent on the open stream: the provider's zero.
        self.stream_wall: float | None = None
        # The conversation the lines are timed against, and its start on the wall clock.
        self.conversation_id: str | None = None
        self.origin: float | None = None
        self.lines: list[dict[str, Any]] = []
        self.dirty: dict[str, dict[str, Any]] = {}
        self.sender: asyncio.Task[Any] | None = None

    # --- what the phone says -------------------------------------------------------------------

    def observe(self, payload: Any) -> None:
        self.policy.observe(payload)
        self.reported_at = time.monotonic()
        if self.policy.state != 'visible':
            self.close()
            self.failed = False
            self.failures = 0
            return
        self._dial()  # No dwell: the page is open, start now rather than on the next audio.

    def visible(self) -> bool:
        return bool(
            self.policy.state == 'visible'
            and self.reported_at is not None
            and time.monotonic() - self.reported_at <= STALE_REPORT_SECONDS
            and self.receiver.host.state.active
            and admitted(self.receiver)
        )

    # --- provider stream -----------------------------------------------------------------------

    def _dial(self) -> None:
        if self.failed or self.socket is not None or not self.visible():
            return
        if (self.opening is None or self.opening.done()) and time.monotonic() >= self.next_open_at:
            self.next_open_at = time.monotonic() + RETRY_SECONDS
            self.opening = self.receiver.host.spawn(self._open_background(), name='watched_stream_open')
            blocked = _blocked_event(self.receiver.host)
            if blocked is not None and self.block_watch is None:
                self.block_watch = self.receiver.host.spawn(self._stop_when(blocked), name='watched_stream_block')

    async def _stop_when(self, blocked: asyncio.Event) -> None:
        """Stop everything that is waiting the moment the account is blocked, not at the next check."""
        await blocked.wait()
        waiting = (self.opening, self.pump, self.sender)
        self.close()
        self.dirty.clear()
        for task in waiting:
            if task is not None:
                task.cancel()

    async def _open_background(self) -> None:
        generation = self.generation
        try:
            await self.open()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning('Watched stream open failed type=%s', type(error).__name__)
            if generation == self.generation:  # Closed on purpose meanwhile: not a failure of the stream.
                self._lost()  # An optional stream cannot end capture.

    async def _conversation_origin(self, conversation_id: str | None) -> float | None:
        """Start of the in-progress conversation: the clock the phone places live lines on."""
        host = self.receiver.host
        try:
            cache = getattr(getattr(host, 'transcripts', None), 'cache', None)
            row = await cache.get(conversation_id) if cache is not None and conversation_id else None
            started = (row or {}).get('started_at')
            if started is not None:
                return started.timestamp()
        except Exception as error:
            logger.warning('Watched stream conversation read failed type=%s', type(error).__name__)
        return getattr(host.state, 'first_audio_byte_timestamp', None) or None

    async def open(self) -> bool:
        if not self.visible() or self.failed:
            return False
        generation = self.generation
        await self.drain()
        if self.socket is not None:
            return not live_stt_socket_is_dead(self.socket)
        host = self.receiver.host
        admission = getattr(self.receiver, 'cap_admission', None)
        if admission is not None:
            # A plan with no cloud recognition left gets no stream. The seconds are not metered against
            # the allowance: batch transcribes the same audio and already accounts for it.
            await admission.refresh(force=False)
            if not admission.allowed(STTService.soniox):
                return False
        conversation_id = getattr(host.state, 'current_conversation_id', None)
        origin = await self._conversation_origin(conversation_id)
        if generation != self.generation or not self.visible():
            return False

        def words(segments: list[dict[str, Any]]) -> None:
            if generation != self.generation or self.failed or not self.visible():
                return  # A late callback from a closed stream never reaches the phone.
            self.failures = 0
            self._words(segments)

        raw = None
        adopted = False
        try:
            # Same-task timeout keeps ownership of the candidate explicit on cancellation.
            async with asyncio.timeout(DIAL_TIMEOUT_SECONDS):
                raw = await process_audio_soniox(
                    words,
                    host.request.sample_rate,
                    host.stt_language,
                    profile=getattr(host, 'language_profile', None),
                    may_send=lambda: not _owner_blocked(host),
                )
            if generation != self.generation or not self.visible():
                return False
            self.socket = track_live_stt_socket(raw, PROVIDER)
            self.stream_wall = None  # Pinned to the first frame actually forwarded.
            self.conversation_id, self.origin = conversation_id, origin
            self.lines = []
            adopted = True
            self.opened_at = self.metered_at = time.monotonic()
            OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='opened').inc()
            logger.info('event=watched_stream action=open')
            self._send_held()  # What was said during the dial, also when nothing more follows it.
            return True
        finally:
            if raw is not None and not adopted:
                self._retire(raw)

    def _meter(self) -> None:
        if self.metered_at is not None:
            now = time.monotonic()
            OMI_LISTEN_WATCHED_STREAM_SECONDS_TOTAL.inc(max(0.0, now - self.metered_at))
            self.metered_at = now

    def close(self) -> None:
        socket, self.socket = self.socket, None
        self.generation += 1
        self.pump = None  # It ends by itself on the new generation; the next stream must not wait for it.
        self.stream_wall = None
        self.pending.clear()
        self.pending_bytes = 0
        self._meter()
        self.metered_at = None
        if self.opened_at is not None:
            logger.info('event=watched_stream action=close seconds=%.1f', time.monotonic() - self.opened_at)
            self.opened_at = None
        if socket is not None:
            try:
                begin_stream_close(socket)
                socket.finish()
            except Exception:
                pass  # Closing an optional stream cannot interrupt original-audio custody.
            finally:
                release_live_stt_socket(socket)
            self._retire(socket)

    def _retire(self, socket: Any) -> None:
        task = start_background_task(_close_provider(socket), name='watched_stream_close')
        self.retiring.add(task)
        task.add_done_callback(self.retiring.discard)

    def _lost(self) -> None:
        """The provider died or could not be reached: retry a few times, then stay closed until re-opened."""
        self.failures += 1
        self.close()
        if self.failures >= MAX_FAILURES and not self.failed:
            self.failed = True
            OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='failed').inc()
        else:
            self.next_open_at = time.monotonic() + RETRY_SECONDS * self.failures

    async def drain(self) -> None:
        """Wait until every closed stream is really closed. Giving up the wait does not give up the close."""
        if self.retiring:
            await asyncio.wait(set(self.retiring))

    async def shutdown(self) -> None:
        waiting = (self.opening, self.pump, self.sender, self.block_watch)
        self.close()
        for task in waiting:
            if task is not None and task is not asyncio.current_task():
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.opening = self.pump = self.sender = self.block_watch = None
        await self.drain()

    # --- lines to the phone --------------------------------------------------------------------

    def _words(self, segments: list[dict[str, Any]]) -> None:
        """Join the provider's words into lines and queue the changed ones for the phone."""
        if self.stream_wall is None:
            return
        base = self.stream_wall - (self.origin if self.origin is not None else self.stream_wall)
        for segment in segments:
            text = str(segment.get('text') or '').strip()
            if not text:
                continue
            start = max(0.0, base + float(segment.get('start') or 0.0))
            end = max(start, base + float(segment.get('end') or 0.0))
            speaker = str(segment.get('speaker') or 'SPEAKER_00')
            line: dict[str, Any] | None = self.lines[-1] if self.lines else None
            if (
                line is None
                or line['speaker'] != speaker
                or start - line['end'] >= LINE_GAP_SECONDS
                or len(line['text']) + len(text) > LINE_MAX_CHARS
            ):
                line = {'id': uuid.uuid4().hex, 'speaker': speaker, 'start': start, 'end': end, 'text': text}
                self.lines.append(line)
            else:
                line['text'] = ' '.join((line['text'], text))
                line['end'] = max(line['end'], end)
            self.dirty[line['id']] = line
        if self.dirty and (self.sender is None or self.sender.done()):
            self.sender = self.receiver.host.spawn(self._send_lines(), name='watched_stream_lines')

    async def _send_lines(self) -> None:
        """One sender at a time, so a line's later text can never overtake its earlier text."""
        host = self.receiver.host
        while self.dirty and host.state.active and not _owner_blocked(host):
            changed, self.dirty = list(self.dirty.values()), {}
            payload = []
            for line in changed:
                try:
                    speaker_id = int(line['speaker'].rsplit('_', 1)[-1])
                except ValueError:
                    speaker_id = 0
                segment = TranscriptSegment(
                    id=line['id'],
                    text=line['text'],
                    speaker=line['speaker'],
                    speaker_id=speaker_id,
                    is_user=False,
                    start=line['start'],
                    end=line['end'],
                    stt_provider=PROVIDER,
                )
                payload.append(transcript_segment_for_client(segment.model_dump()))
            try:
                text = json.dumps(payload, separators=(',', ':'), ensure_ascii=False)
                await send_text_if(host.request.websocket, text, lambda: not _owner_blocked(host))
            except (WebSocketDisconnect, RuntimeError):
                return  # The phone has gone; the session's own teardown handles that.

    # --- audio ---------------------------------------------------------------------------------

    def _hold(self, pcm: bytes, captured_at: float, seconds: float) -> None:
        self.pending.append((pcm, captured_at))
        self.pending_bytes += len(pcm)
        limit = int(seconds * self.receiver.host.request.sample_rate) * 2
        while self.pending_bytes > limit and len(self.pending) > 1:
            self.pending_bytes -= len(self.pending.popleft()[0])

    async def _send(self, socket: Any, pcm: bytes, captured_at: float) -> bool:
        """Send one chunk. An idle-closed stream only holds it: wait for the reopen before calling it sent."""
        if self.stream_wall is None:
            self.stream_wall = captured_at
        if socket.send(pcm) is False:
            return False
        if getattr(socket, 'idle_close_enabled', False) is True:
            async with asyncio.timeout(DIAL_TIMEOUT_SECONDS):
                completed = await socket.complete_send()
            if not completed or live_stt_socket_is_dead(socket):
                return False
            socket.commit_send()
        return True

    def _send_held(self) -> None:
        if self.pending and (self.pump is None or self.pump.done()):
            self.pump = self.receiver.host.spawn(self._pump(), name='watched_stream_send')

    async def _pump(self) -> None:
        """Send what is held to the open stream, oldest first. The only place that waits for the provider."""
        generation = self.generation
        while self.pending and generation == self.generation and self.visible():
            if live_stt_socket_is_dead(self.socket):
                self._lose_keeping([])
                return
            pcm, captured_at = self.pending.popleft()
            self.pending_bytes -= len(pcm)
            try:
                sent = await self._send(self.socket, pcm, captured_at)
            except asyncio.CancelledError:
                # Closing the stream cancels the reopen awaited here; that is not a cancellation of this task.
                task = asyncio.current_task()
                if task is None or task.cancelling():
                    raise
                sent = False
            except Exception as error:
                logger.warning('Watched stream send failed type=%s', type(error).__name__)
                sent = False
            if generation != self.generation:
                return  # Closed on purpose during the send: not a failure of the stream.
            if not sent:
                # Each completed send leaves nothing held, so unsent audio is only the chunk that failed.
                take = getattr(self.socket, 'take_unsent_audio', None)
                self._lose_keeping([(pcm, captured_at)] if callable(take) and take() else [])
                return

    def _lose_keeping(self, unsent: list[tuple[bytes, float]]) -> None:
        """Lose the stream but keep audio it never delivered for the next one; close() clears the deque."""
        keep = unsent + list(self.pending)
        self._lost()
        if not self.failed:
            for held, at in keep:
                self._hold(held, at, PRE_ROLL_SECONDS + DIAL_BUFFER_SECONDS)

    async def flush(self, buffer: bytearray) -> None:
        """Called for every decoded buffer of a batch-only session, after the archive has it. Never waits for the
        provider: the audio goes into a bounded buffer, the oldest falls out when it is full, and ``_pump`` sends it."""
        receiver = self.receiver
        try:
            captured_at = time.time() - len(buffer) / (2 * receiver.host.request.sample_rate)
            if not self.visible():
                if self.socket is not None:
                    self.close()
                if buffer and not self.failed and admitted(receiver):
                    self._hold(bytes(buffer), captured_at, PRE_ROLL_SECONDS)
                elif self.pending:
                    self.pending.clear()
                    self.pending_bytes = 0
                return
            if not buffer or self.failed:
                return
            if self.socket is not None and self.conversation_id != getattr(
                receiver.host.state, 'current_conversation_id', None
            ):
                self.close()  # A new conversation has its own clock; reopen against it.
                self.next_open_at = 0.0
            self._hold(bytes(buffer), captured_at, PRE_ROLL_SECONDS + DIAL_BUFFER_SECONDS)
            if self.socket is None:
                self._dial()
            else:
                self._send_held()
        except Exception as error:
            logger.warning('Watched stream flush failed type=%s', type(error).__name__)
            self._lost()
        finally:
            buffer.clear()
            receiver._stt_buffer_start_sample = None

    async def run(self) -> None:
        """The stream's own check, once a second. A session ends when this task does, so no fault here may end it."""
        host = self.receiver.host
        try:
            while host.state.active:
                try:
                    if self.socket is not None:
                        if live_stt_socket_is_dead(self.socket):
                            self._lost()
                        elif not self.visible():
                            self.close()
                        else:
                            self._meter()
                except Exception as error:
                    logger.warning('Watched stream check failed type=%s', type(error).__name__)
                if await host.wait(1):
                    return
        finally:
            await self.shutdown()


async def _close_provider(socket: Any) -> None:
    """Close one provider stream for good. A second attempt aborts what the first one left behind."""
    for _ in range(2):
        try:
            await abort_replay_socket(socket, timeout=2)
            return
        except Exception as error:
            logger.warning('Watched stream close failed type=%s', type(error).__name__)


def attach_watched_stream(receiver: Any) -> None:
    """Idempotent. Attached only to a session that is batch-only now, with the experiment on."""
    if getattr(receiver, 'watched_stream', None) is not None:
        return
    if not reliability_experiments.enabled(EXPERIMENT, _uid(receiver)) or not batch_only_live_path(receiver.host):
        return
    watched = receiver.watched_stream = WatchedStream(receiver)
    receiver.host.task_supervisor.create_lifetime_task(watched.run(), name='watched_stream')
    # The app reports on connect, which can land before this session is known to be batch-only.
    last = getattr(receiver, '_watched_last_state', None)
    if last is not None:
        watched.observe(last)


def observe_client_state(receiver: Any, payload: Any) -> None:
    """Every ``client_state`` message. Off, it keeps nothing and does nothing."""
    if not reliability_experiments.enabled(EXPERIMENT, _uid(receiver)):
        return
    receiver._watched_last_state = payload
    watched = getattr(receiver, 'watched_stream', None)
    if watched is not None:
        watched.observe(payload)

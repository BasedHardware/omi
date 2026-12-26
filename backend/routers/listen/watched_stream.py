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
from utils.stt.live_failure import live_stt_socket_is_dead
from utils.stt.provider_stream_end import begin_stream_close
from utils.stt.replay_delivery import abort_replay_socket
from utils.stt.socket import release_live_stt_socket, track_live_stt_socket
from utils.stt.soniox import process_audio_soniox
from utils.stt.streaming import STTService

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
# Pauses between the lookups of a session whose switch still reads off. A burst of starts can fill the lookup pool,
# which then refuses; a refused lookup reads off.
LOOKUP_RETRY_SECONDS = (1.0, 3.0)
# A session's first opened page counts as wanting words once it has stayed open this long.
WANTED_AFTER_SECONDS = 5.0

OMI_LISTEN_WATCHED_STREAM_TOTAL = Counter(
    'omi_listen_watched_stream_total',
    'Watched batch-only phone sessions, by bounded outcome: opened, failed and first_line count provider streams; '
    'wanted counts sessions whose first opened page stayed open 5 s with no other source of words, not_attached '
    'those of them without a stream',
    ['outcome'],
)
# Exported from 0, so increase() sees the first count.
OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='opened')
OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='failed')
OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='first_line')
OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='wanted')
OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='not_attached')
OMI_LISTEN_WATCHED_STREAM_SECONDS_TOTAL = Counter(
    'omi_listen_watched_stream_seconds_total',
    'Seconds a watched batch-only phone session held a provider stream open',
)


def _uid(receiver: Any) -> str | None:
    """The session's account. On the event loop the first check for an account in a process reads off
    until its rules are learned on a worker thread, so attaching asks again after that lookup."""
    uid = getattr(getattr(receiver.host, 'request', None), 'uid', None)
    return uid if isinstance(uid, str) and uid else None


def _owner_blocked(host: Any) -> bool:
    """The account's deletion is being enforced, or its state cannot be read. No stream opens and no new sound or line is
    taken for one. Sound already queued for the provider and a line already being sent are not called back."""
    blocked = getattr(host.request, 'owner_persistence_blocked', None)
    return blocked is not None and blocked.is_set()


def admitted(receiver: Any) -> bool:
    """Read per call: the experiment, the batch custody and the preview grant can all change mid-session."""
    switches = _switches(receiver)
    # Under vendor_recognizer_on_opened_app the phone already has a display stream of its own
    # (routers/listen/live_words.py) on every screen; a second one here would bill the same audio twice.
    return switches == (True, False) and _only_source(receiver) and not _denied(receiver)


def _switches(receiver: Any) -> tuple[bool, ...] | None:
    """Both switches from one read of the store, or None while this process has not read them for the account."""
    return reliability_experiments.enabled_together((EXPERIMENT, SUPERSEDED_BY), _uid(receiver))


def _denied(receiver: Any) -> bool:
    """No transcription allowance left: no paid words. The recording itself is not touched by this.

    Asked per frame, so it only reads what the session already holds. The usage loop reads the plan again every
    minute; the stream itself reads it once, when nothing has yet (``_read_plan``)."""
    admission = getattr(receiver, 'cap_admission', None)
    reason = getattr(admission, 'reason', None)
    if admission is None or reason == 'dispatch_scope_disabled':  # The admission does not decide for this account.
        return getattr(receiver.host, 'user_has_credits', True) is False
    if reason == 'allowance_unavailable' and not getattr(receiver, '_watched_plan_read', False):
        return False  # Not read yet: open() reads it before it dials.
    return not admission.allowed(STTService.soniox)


async def _read_plan(receiver: Any) -> None:
    """Read the plan if this session has not. A read that brings no answer counts as a denial until the next minute's."""
    admission = getattr(receiver, 'cap_admission', None)
    if admission is None or getattr(admission, 'reason', None) != 'allowance_unavailable':
        return
    if getattr(receiver, '_watched_plan_read', False):
        return
    try:
        await admission.refresh(force=False)
    finally:
        receiver._watched_plan_read = True


def _only_source(receiver: Any) -> bool:
    """Every condition but the switches and the plan: no other stream or recogniser gives this phone words."""
    host = receiver.host
    return bool(
        batch_only_live_path(host)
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
        self.retired: list[Any] = []
        # (pcm, wall-clock time its first sample was captured)
        self.pending: deque[tuple[bytes, float]] = deque()
        self.pending_bytes = 0
        # Wall-clock time of the first sample sent on the open stream: the provider's zero.
        self.stream_wall: float | None = None
        # The conversation the lines are timed against, and its start on the wall clock.
        self.conversation_id: str | None = None
        self.origin: float | None = None
        self.lines: list[dict[str, Any]] = []
        self.first_line_sent = False
        self.ever_opened = False
        self.dirty: dict[str, dict[str, Any]] = {}
        self.sender: asyncio.Task[Any] | None = None
        self._drain_lock = asyncio.Lock()

    # --- what the phone says -------------------------------------------------------------------

    def observe(self, payload: Any, reported_at: float | None = None) -> None:
        self.policy.observe(payload)
        self.reported_at = time.monotonic() if reported_at is None else reported_at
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

    async def _open_background(self) -> None:
        try:
            await self.open()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning('Watched stream open failed type=%s', type(error).__name__)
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
        # A plan with no cloud recognition left gets no stream. The seconds are not metered against
        # the allowance: batch transcribes the same audio and already accounts for it.
        await _read_plan(self.receiver)  # visible() below asks for the plan's answer.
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
                )
            if generation != self.generation or not self.visible():
                return False
            self.socket = track_live_stt_socket(raw, PROVIDER)
            self.stream_wall = None  # Pinned to the first frame actually forwarded.
            self.conversation_id, self.origin = conversation_id, origin
            self.lines = []
            self.first_line_sent = False
            adopted = self.ever_opened = True
            self.opened_at = self.metered_at = time.monotonic()
            OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='opened').inc()
            logger.info('event=watched_stream action=open')
            return True
        finally:
            if raw is not None and not adopted:
                await abort_replay_socket(raw, timeout=2)

    def _meter(self) -> None:
        if self.metered_at is not None:
            now = time.monotonic()
            OMI_LISTEN_WATCHED_STREAM_SECONDS_TOTAL.inc(max(0.0, now - self.metered_at))
            self.metered_at = now

    def close(self) -> None:
        socket, self.socket = self.socket, None
        self.generation += 1
        self.stream_wall = None
        self.pending.clear()
        self.pending_bytes = 0
        self._meter()
        self.metered_at = None
        if self.opened_at is not None:
            logger.info('event=watched_stream action=close seconds=%.1f', time.monotonic() - self.opened_at)
            self.opened_at = None
        if socket is not None:
            self.retired.append(socket)
            try:
                begin_stream_close(socket)
                socket.finish()
            except Exception:
                pass  # Closing an optional stream cannot interrupt original-audio custody.
            finally:
                release_live_stt_socket(socket)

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
        async with self._drain_lock:
            while self.retired:
                socket = self.retired.pop()
                try:
                    await abort_replay_socket(socket, timeout=2)
                except asyncio.CancelledError:
                    self.retired.append(socket)  # Not closed yet. The session is ending: shutdown() closes it.
                    raise

    async def shutdown(self) -> None:
        self.close()
        for task in (self.opening, self.sender):
            if task is not None and task is not asyncio.current_task():
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.opening = self.sender = None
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
        websocket = self.receiver.host.request.websocket
        while self.dirty and self.receiver.host.state.active and not _owner_blocked(self.receiver.host):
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
                await websocket.send_json(payload)
            except (WebSocketDisconnect, RuntimeError):
                return  # The phone has gone; the session's own teardown handles that.
            if not self.first_line_sent:
                self.first_line_sent = True
                OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='first_line').inc()

    # --- audio ---------------------------------------------------------------------------------

    def _hold(self, pcm: bytes, captured_at: float, seconds: float) -> None:
        self.pending.append((pcm, captured_at))
        self.pending_bytes += len(pcm)
        limit = int(seconds * self.receiver.host.request.sample_rate) * 2
        while self.pending_bytes > limit and len(self.pending) > 1:
            self.pending_bytes -= len(self.pending.popleft()[0])

    async def _send(self, pcm: bytes, captured_at: float) -> bool:
        """Send one chunk. An idle-closed stream only holds it: wait for the reopen before calling it sent."""
        socket = self.socket
        if self.stream_wall is None:
            self.stream_wall = captured_at
        if socket.send(pcm) is False:
            return False
        if getattr(socket, 'idle_close_enabled', False) is True:
            try:
                completed = await socket.complete_send()
            except asyncio.CancelledError:
                # close() on another task cancels the reopen awaited here. That is a failed display send; only
                # a cancellation of the receive loop itself may end the recording.
                task = asyncio.current_task()
                if task is None or task.cancelling():
                    raise
                completed = False
            except Exception:
                completed = False
            if not completed or live_stt_socket_is_dead(socket):
                return False
            socket.commit_send()
        return True

    def _lose_keeping(self, unsent_at: float, rest: list[tuple[bytes, float]]) -> None:
        """Lose the stream but keep audio it never delivered for the next one; close() clears the deque."""
        take = getattr(self.socket, 'take_unsent_audio', None)
        unsent = take() if callable(take) else b''
        unsent_bytes = bytes(unsent) if isinstance(unsent, (bytes, bytearray)) and unsent else b''
        keep = ([(unsent_bytes, unsent_at)] if unsent_bytes else []) + list(self.pending) + rest
        self._lost()
        if not self.failed:
            for pcm, at in keep:
                self._hold(pcm, at, PRE_ROLL_SECONDS + DIAL_BUFFER_SECONDS)

    async def flush(self, buffer: bytearray) -> None:
        """Called for every decoded buffer of a batch-only session. Never awaits a first dial; an
        idle-closed stream's reopen is awaited like the main live send path, so no frame is dropped."""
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
            if self.socket is None:
                self._hold(bytes(buffer), captured_at, PRE_ROLL_SECONDS + DIAL_BUFFER_SECONDS)
                self._dial()
                return
            if live_stt_socket_is_dead(self.socket):
                self._lost()
                return
            # Each completed send leaves nothing held, so unsent audio is only the chunk that failed.
            while self.pending:
                held, held_at = self.pending.popleft()
                self.pending_bytes -= len(held)
                if not await self._send(held, held_at):
                    self._lose_keeping(held_at, [(bytes(buffer), captured_at)])
                    return
            if not await self._send(bytes(buffer), captured_at):
                self._lose_keeping(captured_at, [])
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning('Watched stream send failed type=%s', type(error).__name__)
            self._lost()
        finally:
            buffer.clear()
            receiver._stt_buffer_start_sample = None

    async def run(self) -> None:
        try:
            while self.receiver.host.state.active:
                if self.socket is not None:
                    if live_stt_socket_is_dead(self.socket):
                        self._lost()
                    elif not self.visible():
                        self.close()
                    else:
                        self._meter()
                await self.drain()
                if await self.receiver.host.wait(1):
                    return
        finally:
            await self.shutdown()


def attach_watched_stream(receiver: Any) -> None:
    """Idempotent. Attached only to a session that is batch-only now, with the experiment on.

    An "off" can mean only that this process has not learned the account's rules yet. It is asked again after
    the lookup, beside the session start and never in its way. A failed lookup reads off and attaches nothing."""
    if getattr(receiver, 'watched_stream', None) is not None or not batch_only_live_path(receiver.host):
        return
    uid = _uid(receiver)
    if (_switches(receiver) or (False,))[0]:
        _attach(receiver)
        return
    lookup = getattr(receiver, '_watched_lookup', None)
    if uid is not None and (lookup is None or lookup.done()):
        receiver._watched_lookup = receiver.host.spawn(
            _attach_after_lookup(receiver, uid), name='watched_stream_lookup'
        )


async def _attach_after_lookup(receiver: Any, uid: str) -> None:
    for pause in (0.0, *LOOKUP_RETRY_SECONDS):
        if pause and await receiver.host.wait(pause):
            return
        await reliability_experiments.warm(uid)  # Costs nothing while the last answer is fresh.
        if not receiver.host.state.active or getattr(receiver, 'watched_stream', None) is not None:
            return
        if (_switches(receiver) or (False,))[0]:
            if batch_only_live_path(receiver.host):
                _attach(receiver)
            return


def _attach(receiver: Any) -> None:
    watched = receiver.watched_stream = WatchedStream(receiver)
    receiver.host.task_supervisor.create_lifetime_task(watched.run(), name='watched_stream')
    # The app reports on connect, which can land before this session is known to be batch-only.
    last = getattr(receiver, '_watched_last_state', None)
    if last is not None:
        watched.observe(last, receiver._watched_last_state_at)


def observe_client_state(receiver: Any, payload: Any) -> None:
    """Every ``client_state`` message. The last one is kept for a stream that is attached after it."""
    receiver._watched_last_state = payload
    receiver._watched_last_state_at = time.monotonic()
    if not _page_open(receiver):
        receiver._watched_open_since = None
    elif getattr(receiver, '_watched_open_since', None) is None:
        receiver._watched_open_since = receiver._watched_last_state_at
    watched = getattr(receiver, 'watched_stream', None)
    if watched is not None:
        # Passed on whatever the switch reads now: a dropped one would be lost for up to a minute, and
        # visible() asks the switch before anything opens.
        watched.observe(payload)
    elif _page_open(receiver):
        attach_watched_stream(receiver)  # A lookup that failed at session start is tried again.
    if (
        getattr(receiver, '_watched_counting', None) is None
        and _page_open(receiver)
        and _uid(receiver) is not None
        and batch_only_live_path(receiver.host)
    ):
        receiver._watched_counting = receiver.host.spawn(_count_wanted(receiver), name='watched_stream_wanted')


def _page_open(receiver: Any) -> bool:
    last = getattr(receiver, '_watched_last_state', None) or {}
    return last.get('foreground') is True and last.get('transcript_visible') is True


async def _count_wanted(receiver: Any) -> None:
    """Counts what the reader needed, not what was attached: a session that never got a stream shows up here.

    Once per session, for the first time its page stays open for the whole interval. A page closed sooner is not
    counted, and opening it again starts the interval again."""
    while True:
        since = getattr(receiver, '_watched_open_since', None)
        if since is None:
            receiver._watched_counting = None  # Closed too soon: the next opening is measured instead.
            return
        left = since + WANTED_AFTER_SECONDS - time.monotonic()
        if left <= 0:
            break
        if await receiver.host.wait(left):
            return
    # Taken now: the reads below can take long enough for a late stream to arrive.
    watched = getattr(receiver, 'watched_stream', None)
    attached = watched is not None and watched.socket is not None
    if not _only_source(receiver):
        return
    on, superseded = _switches(receiver) or (False, False)
    if superseded:
        return
    if not on:
        # The account's own lookup can be what failed, so the rule itself is asked, off the event loop.
        await reliability_experiments.warm_everyone(EXPERIMENT)
        if not reliability_experiments.enabled_for_everyone(EXPERIMENT):
            return
    await _read_plan(receiver)  # A session without a stream has not read its plan yet.
    if _denied(receiver):
        return  # No cloud recognition left on the plan: no stream by rule.
    OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='wanted').inc()
    if not attached:
        OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome='not_attached').inc()

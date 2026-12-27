"""Bounded per-owner/conversation/hour capture packs, before lossy processing."""

import asyncio
import hashlib
import logging
import random
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from contextlib import nullcontext, suppress

from config.refactor_modes import live_audio_hold_enabled, serving_for
from config.audio_archive import admitted
from config.audio_outbox import enabled as audio_outbox_enabled
from config.audio_custody import framed_pack
from config.batch_pipeline_projection_rebuild import enabled as projection_debt_enabled
from database import conversation_merge_jobs, listen_audio_writers, record_projection_rebuild
from utils.other.live_privacy_socket import SocketLease
from utils.other.audio_frame_table import FRAME_SCHEMA, monotonic_frame_start
from database.server_batch_audio import note_server_batch_audio, note_server_batch_audio_received
from models.capture_coverage import CaptureCommittedEvent
from models.message_event import AudioCustodyEvent
from utils import omi_flags
from utils.async_tasks import wait_for_event
from utils.executors import (
    ExecutorFutureTracker,
    create_task_with_read_origin,
    db_executor,
    get_rollout_executor,
    run_blocking,
    start_background_task,
    storage_executor,
)
from utils.other import live_audio_hold as hold
from utils.other.raw_audio import CapturePack
from utils.other.storage import archive_capture_bytes
from utils.other.audio_outbox import AudioReceipt, commit_capture, verify_held_receipt
from utils.other.audio_outbox_metrics import (
    BACKGROUND_STT_LAST_RISK,
    BACKPRESSURE,
    LiveAudioWindow,
    record_failure,
    record_would_drop,
)
from utils.observability.fallback import record_fallback
from utils.other.relay_recovery_metrics import SAMPLES
from utils.pusher_protocol import AudioBackpressure
from utils.sync.cap_hold_lifecycle import SHUTDOWN_DELIVERY_SECONDS

logger = logging.getLogger(__name__)

# The session's own shutdown limit. It also bounds a runtime that awaits teardown without a deadline.
LEAVE_SECONDS = SHUTDOWN_DELIVERY_SECONDS + 2.0
MAX_COMMITS = 4  # Storage writes one session may run at once, first attempts and retries together.


def pack_trace(session: str, channel: int, first: int) -> str:
    """Match either object key without exposing it. The server's random UUID salts each session."""
    material = f'listen-pack-v1/{session}/{channel}/{first}'
    return hashlib.sha256(material.encode()).hexdigest()[:32]


def _receipt_frame(row):
    source = row.get('source')
    if source and ('ring_mark' in source or 'mic_sample' in source):
        return {**row, 'source': {key: source[key] for key in ('capture_root', 'clock_epoch', 'source_frame')}}
    return row


class LiveAudioArchive:
    def __init__(self, host):
        self.host = host
        self.background_stt_exposed = False
        self.shared_receipts: bool | None = None
        self.packs: dict[int, CapturePack] = {}
        self.failed = False
        self.inflight: set[asyncio.Task] = set()
        self._attempts: dict[int, asyncio.Task] = {}  # The held packs among them, by pack.
        self._tried: set[int] = set()  # Held packs that have had at least one attempt.
        # Packs refused in a try that began after the session. A gate also refuses those that wait.
        self._refused: set[int] = set()
        self._faulted: set[int] = set()  # Packs refused once for a reason other than a deletion gate.
        self.capture_session_id = uuid.uuid4().hex
        self.durable = audio_outbox_enabled()
        self._writers: dict[str, tuple[str, ExecutorFutureTracker]] = {}
        # One opaque token per writer, advanced only by a new durable receipt.
        self._unmarked: dict[str, object] = {}
        self._retiring_writers: set[str] = set()
        # Keep refused packs and retry them, instead of ending the session (SCA-10543).
        self.hold = self.durable and live_audio_hold_enabled()
        self.audio = hold.SessionAudio()
        self._settler: asyncio.Task[None] | None = None
        self._retry_now = asyncio.Event()
        self._close_watch: asyncio.TimerHandle | None = None
        self._ends_at: float | None = None  # Set once the receiver has left.
        self._refusal: Exception | None = None  # A second fault on one pack, for a caller that needs proof.
        self._moving: Exception | None = None  # The same fault. It closes the socket even if storage recovers.
        self._moving_stage: str | None = None
        self._link_retries: dict[int, asyncio.TimerHandle] = {}
        self._marked: set[int] = set()  # A successful repair marker belongs to this exact held pack.
        self._lost = False
        self._deleted: set[str] = set()
        self._committed: dict[int, AudioReceipt] = {}  # Keep the proof until the pack settles.
        self._charged: dict[int, int] = {}  # Active and queued packs, by pack.
        self._encoded: dict[int, tuple[bytes, dict]] = {}
        self._note_received_after = 0.0
        self._note_faulted = False
        self._leave_by: float | None = None
        self._left = False
        self.lock = asyncio.Lock()
        self.uncommitted: dict[int, tuple[CapturePack, int]] = {}
        self._windows: dict[int, LiveAudioWindow] = {}
        self.running: set[int] = set()
        self.frames: dict[int, list[dict]] = {}
        self.sequence: dict[int, int] = {}
        # Coalesced transcript coverage, never audio bytes. Each snapshot is
        # cumulative for its conversation and waits for the accepted-frame
        # checkpoint, including earlier failed/out-of-order commits.
        self.pending_acks: dict[str, list[tuple[dict[int, int], Callable[[], Awaitable[None]]]]] = {}
        # Recent immutable pack receipts for optional transcript bindings.
        # The standalone ACK covers each pack as it commits.
        self._custody_windows: deque[AudioCustodyEvent] = deque(maxlen=4)
        # Session-stable admission: this per-packet path must not re-query the
        # TTL cache. An expiry window would schedule a refresh but miss until
        # it completes, silently dropping archive packets once per TTL. Listen
        # warms membership at connection start, so the first append snapshots
        # the resolved decision for the connection lifetime.
        self._admitted_snapshot: dict[str, bool] = {}
        self._server_audio_marked: set[str] = set()
        # Retired recording -> successor. A frame still addressed to a retired recording
        # (bound before the switch, appended after) joins the successor, never the sealed row.
        self.retargets: dict[str, str] = {}

    def seed_writer(self, payload: dict) -> None:
        """Include the first writer in the create itself. No separate registration RPC."""
        token = uuid.uuid4().hex
        self._writers[payload['id']] = (token, ExecutorFutureTracker(storage_executor))
        payload.update(listen_audio_writers.initial(token))

    async def resume_writer(self, cid: str) -> bool:
        """A reconnect must not reuse another socket's proof, even for the same recording."""
        existing = self._writers.get(cid)
        token = existing[0] if existing else uuid.uuid4().hex
        try:
            if not await run_blocking(db_executor, listen_audio_writers.register, self.host.request.uid, cid, token):
                return False
        except Exception as error:
            # A fresh generation can carry its token in the ordinary create.
            # An ambiguous commit on the old generation must keep blocking merge.
            logger.warning('event=listen_audio_writer outcome=registration_uncertain type=%s', type(error).__name__)
            record_fallback(
                component='other',
                from_mode='listen_resume',
                to_mode='fresh_recording',
                reason='other',
                outcome='degraded',
            )
            return False
        if existing is None:
            self._writers[cid] = (token, ExecutorFutureTracker(storage_executor))
        return True

    def _finish_writer(self, cid: str) -> None:
        writer = self._writers.pop(cid, None)
        if writer is None:
            return
        token, tracker = writer
        unmarked = self._unmarked.pop(cid, None) is not None
        uid = self.host.request.uid

        async def finish():
            # _expire cancels the coroutine, but a storage thread can still be writing.
            try:
                await tracker.wait()
                restored = await run_blocking(
                    db_executor,
                    listen_audio_writers.settle,
                    uid,
                    cid,
                    token,
                    retry_projection=unmarked and projection_debt_enabled(),
                )
                if restored:
                    record_fallback(
                        component='audio_custody',
                        from_mode='listen_projection',
                        to_mode='writer_settlement',
                        reason='owner_write_failed',
                        outcome='recovered',
                    )
            except Exception as error:
                logger.warning('event=listen_audio_writer outcome=settlement_uncertain type=%s', type(error).__name__)

        # The hold registry owns this task. Generic shutdown cancels background work
        # even when its storage thread is still running.
        hold.track_settlement(create_task_with_read_origin(finish(), origin='task:listen_audio_writer_settlement'))

    async def _negotiate_shared_receipts(self) -> bool:
        query = getattr(getattr(self.host.request, 'websocket', None), 'query_params', {})
        if (
            not self.durable
            or query.get('audio_custody') != '1'
            or query.get('capture_receipts') != '1'
            or getattr(self.host, 'is_multi_channel', False) is not False
        ):
            return False
        uid = self.host.request.uid
        if framed_pack(uid):
            return True
        try:
            return await asyncio.wait_for(
                run_blocking(get_rollout_executor(), omi_flags.admits_shared_capture_receipts, uid), timeout=1.25
            )
        except Exception as error:
            logging.getLogger(__name__).warning(
                'event=shared_capture_receipts outcome=admission_unavailable exception_type=%s', type(error).__name__
            )
            return False

    def _privacy_lease(self, uid: str) -> SocketLease:
        # One allow-only lease per socket and owner (SCA-3508 L1); never shared across sockets.
        lease = getattr(self, '_live_privacy_lease', None)
        if lease is None or lease.uid != uid:
            lease = self._live_privacy_lease = SocketLease(uid)
        return lease

    def _admitted(self, uid: str, phase: str) -> bool:
        if phase not in self._admitted_snapshot:
            self._admitted_snapshot[phase] = admitted(uid, phase)
        return self._admitted_snapshot[phase]

    def _producer_kwargs(self, conversation_id):
        controller = getattr(self.host, 'conversations', None)
        lookup = getattr(controller, 'batch_producer_token', None)
        token = lookup(conversation_id) if callable(lookup) else None
        return {'producer_token': token} if isinstance(token, str) else {}

    async def append(
        self,
        raw: bytes,
        conversation_id,
        timestamp: float,
        samples: int,
        channel: int = 0,
        decoded: bytes | None = None,
        source_frame: dict | None = None,
    ) -> None:
        if self._ends_at is not None:
            logger.warning('event=live_audio_hold outcome=closing stage=already_ended')
            raise RuntimeError('live audio archive already ended')
        self.audio.received += samples
        async with self.lock:
            await self._append(raw, conversation_id, timestamp, samples, channel, decoded, source_frame)

    async def retarget(self, retired: str, successor: str) -> None:
        """After this returns, no frame can join `retired`; its packs can be finished and sealed."""
        async with self.lock:
            self.retargets[retired] = successor
            for key in [key for key, value in self.retargets.items() if value == retired]:
                self.retargets[key] = successor
            while len(self.retargets) > 64:
                self.retargets.pop(next(iter(self.retargets)))

    async def retire_writer(self, previous: str, successor: str) -> None:
        """Fence a plain rollover without holding up the successor on a storage retry."""
        if previous not in self._writers:
            return
        await self.retarget(previous, successor)
        async with self.lock:
            for channel, pack in list(self.packs.items()):
                if pack.conversation_id == previous:
                    await self.flush(channel)
            self._retiring_writers.add(previous)
            self._finish_if_retired(previous)

    def _finish_if_retired(self, cid: str | None) -> None:
        if (
            cid is not None
            and cid in self._retiring_writers
            and not any(pack.conversation_id == cid for pack, _ in self.uncommitted.values())
        ):
            self._retiring_writers.remove(cid)
            self._finish_writer(cid)

    async def _append(self, raw, conversation_id, timestamp, samples, channel, decoded, source_frame):
        conversation_id = self.retargets.get(conversation_id, conversation_id)
        request = self.host.request
        # Consent is read before admission: with LIVE default-on, a host that
        # does not carry the consent attribute (older hosts, test doubles)
        # must never crash the receive loop on its way to a no-op archive.
        if (
            (self.failed and not self.durable)
            or not getattr(self.host, 'private_cloud_sync_enabled', False)
            or (not self.durable and not self._admitted(request.uid, 'LIVE'))
        ):
            if not getattr(self.host, 'private_cloud_sync_enabled', False):
                self.audio.discard(samples, 'consent_off')
            return
        if self.shared_receipts is None:
            self.shared_receipts = await self._negotiate_shared_receipts()
        if self.durable and not self.hold and (self.failed or any(key not in self.running for key in self.uncommitted)):
            await self._retry_pending()
        pack = self.packs.get(channel)
        if pack is not None and (
            pack.boundary(conversation_id, timestamp, len(raw))
            or (self.durable and len(self.frames.get(id(pack), [])) >= 4096)
        ):
            await self.flush(channel)
            pack = None
        if pack is None:
            pack = CapturePack(request.codec, request.sample_rate, 1)
            self.packs[channel] = pack
        previous_end = pack.end
        if self.durable:
            timestamp = monotonic_frame_start(timestamp, previous_end)
        offset = len(pack.data)
        pack.append(raw, conversation_id, timestamp, samples, decoded)
        if self.durable:
            sequence = self.sequence.get(channel, 0)
            self.sequence[channel] = sequence + 1
            self.frames.setdefault(id(pack), []).append(
                {
                    'sequence': sequence,
                    'byte_offset': offset,
                    'bytes': len(pack.data) - offset,
                    'start': timestamp,
                    'samples': samples,
                    'gap_before': previous_end is not None and abs(timestamp - previous_end) > 0.002,
                    'sha256': hashlib.sha256(raw).hexdigest(),
                    'source': source_frame,
                }
            )
        if self.hold:
            self._charge(id(pack), self._size(pack))
        if (
            getattr(self.host, 'server_batch_only', False) is True
            and conversation_id
            and conversation_id not in self._server_audio_marked
            and time.monotonic() >= self._note_received_after
        ):
            # The bytes are already retained in the active pack if this write fails;
            # teardown can still commit them. Only a proven never-received row may
            # be reclaimed by an expired recording lease.
            try:
                owned = await run_blocking(
                    db_executor,
                    note_server_batch_audio_received,
                    request.uid,
                    conversation_id,
                    **self._producer_kwargs(conversation_id),
                )
            except Exception as error:
                kind = hold.refusal_kind(error)
                if not self.hold or kind == 'other' or (kind == 'storage' and self._note_faulted):
                    raise
                self._note_faulted = self._note_faulted or kind == 'storage'
                self._note_received_after = time.monotonic() + hold.RETRY_MAX_SECONDS
            else:
                if not owned:
                    logger.warning('event=live_audio_hold outcome=closing stage=first_frame_refused')
                    raise RuntimeError('server batch capture owner unavailable before first audio')
                self._server_audio_marked.add(conversation_id)
                self._note_faulted = False
        # Queue bounded commits ahead of pusher's batched upload without
        # stalling capture/STT clocks.
        tracker = getattr(getattr(self.host, 'state', None), 'realtime_demand', None) if self.shared_receipts else None
        foreground = tracker is not None and tracker.reported and not tracker.in_background
        seconds = 15 if foreground and channel == 0 and source_frame else 60
        if (
            self.durable
            and pack.start is not None
            and pack.end is not None
            and pack.end - pack.start >= seconds - 0.0001
        ):
            await self.flush(channel)
        # A write that hangs raises nothing, so running commits count like refused and queued ones.
        if self.hold and (self.uncommitted or self._moving is not None):
            self._check_hold()

    def _check_hold(self) -> None:
        """Stop intake when waiting cannot help or memory is full.

        Every frame accepted so far, including the current one, is already in a pack.
        The receive loop closes the socket and `leave` keeps retrying those packs, while
        the client keeps the frames it has not sent and every frame without a receipt.
        """
        if self.failed or any(key not in self.running for key in self.uncommitted):
            self._ensure_settler()
        if self._moving is not None:
            logger.warning('event=live_audio_hold outcome=closing stage=%s', self._moving_stage)
            raise self._moving
        if sum(self._charged.values()) > hold.SESSION_HELD_BYTES or hold.process_full():
            hold.HOLD_EVENTS.labels('limit').inc()
            raise AudioBackpressure('raw_held')

    def _size(self, pack: CapturePack) -> int:
        return len(pack.data) + hold.FRAME_OVERHEAD_BYTES * len(self.frames.get(id(pack), ()))

    def _charge(self, key: int, size: int) -> None:
        hold.charge(size - self._charged.get(key, 0))
        self._charged[key] = size

    def note_background_stt_risk(self) -> None:
        # A pack can fail after foreground resume or during disconnect. Keep
        # exposure for the receiver lifetime, never across client reconnects.
        if self.background_stt_exposed:
            BACKGROUND_STT_LAST_RISK.set(time.time())

    def _disable(self, reason: str):
        if self.durable:
            self.failed = True
            record_would_drop('raw_pack')
            self.note_background_stt_risk()
            record_failure('raw_commit')
            return
        if not self.failed:
            self.failed = True
            self.packs.clear()
            record_fallback(
                component='pusher',
                from_mode='raw_audio',
                to_mode='private_cloud_sync',
                reason=reason,
                outcome='degraded',
            )

    async def flush(self, channel: int):
        pack = self.packs.get(channel)
        if pack is None or not pack.data:
            return
        if self.hold:
            self._queue(channel)
            return
        if len(self.inflight) >= MAX_COMMITS:
            if not self.durable:
                self.packs.pop(channel, None)
                self._disable('capacity_exhausted')
                return
            BACKPRESSURE.labels(stage='raw_capacity').inc()
            record_would_drop('raw_capacity')
            self.note_background_stt_risk()
            done, _ = await asyncio.wait(tuple(self.inflight), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # Refusal propagates before removing the active pack.
        self.packs.pop(channel, None)
        if self.durable:
            self.uncommitted[id(pack)] = (pack, channel)
            self._windows[id(pack)] = LiveAudioWindow()
        self._start(pack, channel)

    def _queue(self, channel: int) -> None:
        """Retire the active pack without waiting: commit it now, or behind the packs that wait."""
        pack = self.packs.pop(channel, None)
        if pack is None or not pack.data:
            return
        key = id(pack)
        self.uncommitted[key] = (pack, channel)
        self._windows[key] = LiveAudioWindow()
        # Count the encoded copy before it exists, so no check can miss it.
        self._charge(key, self._size(pack) + len(pack.data))
        if self.failed or len(self.inflight) >= MAX_COMMITS:
            if not self.failed:
                BACKPRESSURE.labels(stage='raw_capacity').inc()
            self._ensure_settler()
            return
        self._launch(pack, channel)

    def _launch(self, pack: CapturePack, channel: int, late: bool = False) -> asyncio.Task:
        # Not host.spawn: the session's own drain must not cancel a commit.
        key = id(pack)
        self.running.add(key)
        self._tried.add(key)
        task = start_background_task(self._attempt(pack, channel, late), name='raw_capture_commit')
        self.inflight.add(task)
        self._attempts[key] = task

        def finished(task):
            self.inflight.discard(task)
            if self._attempts.get(key) is task:
                del self._attempts[key]
                self.running.discard(key)
            if task.cancelled():
                self.failed = True

        task.add_done_callback(finished)
        return task

    async def _attempt(self, pack: CapturePack, channel: int, late: bool) -> str | None:
        """Try one pack through every storage fence. None means it is settled, not that it was stored."""
        key, uid, conversation_id = id(pack), self.host.request.uid, pack.conversation_id
        kind = None
        window = self._windows[key]
        timer = self._link_retries.get(key)
        if timer and timer.cancelled() and self._ends_at is None and self._moving is None:
            # An account gate suspended this final attempt. Bound the first resumed call too.
            self._arm_link_timeout(key, TimeoutError('recording link retry timed out'), 'retry_owner')
        window.stage = 'merge_check'
        try:
            # Storage refuses a deleted recording, but not one that was merged away after the session.
            # A lookup that fails is an ordinary refusal: the pack keeps waiting.
            if (
                late
                and conversation_id
                and await run_blocking(db_executor, conversation_merge_jobs.merged_away, uid, conversation_id)
            ):
                self._give_up({key}, 'merged_away')
                self._deleted.add(conversation_id)
                self.pending_acks.pop(conversation_id, None)
            else:
                window.stage = 'storage'
                await self._write(pack, channel)
                self._release(key)
        except Exception as error:
            window.failed(error)
            if await hold.deleted_by_user(self.host.request.uid, pack.conversation_id, error):
                self._drop(key, 'user_deleted')
                hold.HOLD_EVENTS.labels('deleted').inc()
                if pack.conversation_id:
                    self._deleted.add(pack.conversation_id)
                    # Coverage of a deleted recording must not be reported as saved.
                    self.pending_acks.pop(pack.conversation_id, None)
            else:
                kind = hold.refusal_kind(error)
                hold.HOLD_EVENTS.labels(f'refused_{kind}').inc()
                if late:  # A try from before the session ended does not count as its last one.
                    self._refused |= {key} | (self.uncommitted.keys() - self.running if kind == 'gate' else set())
                if not self.failed:
                    logger.warning(
                        'event=live_audio_hold outcome=waiting reason=%s type=%s stage=%s',
                        kind,
                        type(error).__name__,
                        window.stage,
                    )
                    self.note_background_stt_risk()
                self.failed = True
                if kind == 'gate':
                    # A gate stops the whole retry round. Keep deadlines on other in-flight calls.
                    for pending, timer in self._link_retries.items():
                        if pending == key or pending not in self.running:
                            timer.cancel()
                elif key in self._faulted:
                    self._second_fault(key, error, window.stage)
                else:
                    self._faulted.add(key)
        self.running.discard(key)
        if kind is not None:
            self._ensure_settler()
            return kind
        try:
            await self._publish_ready_acks()
        except Exception as error:
            # The client keeps its copy without this receipt. The other packs must still be retried.
            logger.warning('event=live_audio_hold outcome=ack_unsent type=%s', type(error).__name__)
        return None

    async def _check_retry_owner(self, pack: CapturePack, window: LiveAudioWindow) -> None:
        window.stage = 'retry_owner'
        cid = pack.conversation_id
        writer = self._writers.get(cid) if cid else None
        if not cid or pack.start is None or pack.end is None:
            raise RuntimeError('stored pack has no source window')
        if not await run_blocking(
            db_executor,
            listen_audio_writers.retry_link_allowed,
            self.host.request.uid,
            cid,
            writer[0] if writer else None,
            start=pack.start,
            end=pack.end,
            server_batch=getattr(self.host, 'server_batch_only', False) is True,
        ):
            raise RuntimeError('desktop batch capture owner unavailable')

    def _move(self, error: Exception, stage: str) -> None:
        # Intake may move while a fresh close or finish is still waiting for a successful write.
        self._moving = error
        self._moving_stage = stage

    def _arm_link_timeout(self, key: int, error: Exception, stage: str) -> None:
        self._link_retries[key] = asyncio.get_running_loop().call_later(
            hold.LINK_RETRY_SECONDS, self._move, error, stage
        )

    def _second_fault(self, key: int, error: Exception, stage: str) -> None:
        """Give already stored audio one bounded chance to link before moving the socket."""
        if (
            self._ends_at is None
            and self._moving is None
            and key in self._committed
            and key not in self._link_retries
            and stage in {'projection_due', 'batch_metadata', 'batch_refused'}
        ):
            # The existing settler reuses the exact pack through all storage and owner fences.
            # Nothing here certifies a receipt. Only _write can acknowledge the client.
            self._arm_link_timeout(key, error, stage)
            return
        if timer := self._link_retries.get(key):
            timer.cancel()
        self._refusal = error
        self._move(error, stage)

    def _forget_pending(self, key: int) -> None:
        pending = self.uncommitted.pop(key, None)
        if not self.uncommitted and self._close_watch is not None:
            hold.finish_close(self._close_watch)
            self._close_watch = None
        if pending:
            self._finish_if_retired(pending[0].conversation_id)

    def _release(self, key: int) -> None:
        if timer := self._link_retries.pop(key, None):
            timer.cancel()
        self._windows.pop(key, None)
        self._forget_pending(key)
        self.frames.pop(key, None)
        self._encoded.pop(key, None)
        self._marked.discard(key)
        self._committed.pop(key, None)
        self._tried.discard(key)
        self._faulted.discard(key)
        hold.charge(-self._charged.pop(key, 0))

    def _drop(self, key: int, reason: str) -> None:
        if key not in self._committed:
            self.audio.discard(sum(frame['samples'] for frame in self.frames.get(key, ())), reason)
        self._release(key)

    def _ensure_settler(self) -> None:
        if self._settler is None or self._settler.done():
            self._settler = start_background_task(self._settle(), name='live_audio_hold')
            # Disconnect can cancel both tasks before batch close retries the pack.
            # Only the process drain deadline makes cancellation terminal.
            hold.track(self._settler, on_timeout=lambda: self._expire(set(self.uncommitted)))

    def _time_left(self) -> float:
        return float('inf') if self._ends_at is None else self._ends_at - time.monotonic()

    async def _settle(self) -> None:
        """The one retry loop of this session. It outlives the socket until every pack is settled."""
        delay = hold.RETRY_FIRST_SECONDS
        try:
            while self.uncommitted:
                left = self._time_left()
                if left <= 0:
                    self._expire(set(self.uncommitted))  # Also ends the wait on a write that still runs.
                    break
                if len(self.inflight) >= MAX_COMMITS or all(key in self.running for key in self.uncommitted):
                    # Look again now and then: the session can end during this wait.
                    timeout = min(left, hold.RETRY_MAX_SECONDS)
                    if self.inflight:
                        await asyncio.wait(tuple(self.inflight), timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                    else:
                        await asyncio.sleep(0)
                    continue
                if self.failed and self.uncommitted.keys() <= self._tried | self.running:
                    # Keep the normal backoff but leave time to finish a connected link retry.
                    linking = any(not timer.cancelled() for timer in self._link_retries.values())
                    pause = (min(delay, 1.5) if linking else delay) * random.uniform(0.8, 1.2)
                    if await wait_for_event(self._retry_now, min(pause, left)):
                        self._retry_now.clear()
                    elif pause >= left:
                        continue  # The pause used up the time, so nothing more may start.
                    delay = min(delay * 2, hold.RETRY_MAX_SECONDS)
                if await self._retry_waiting() and self.failed:
                    delay = hold.RETRY_FIRST_SECONDS
                    self._recover()
            if self.failed and not self._lost:
                self._recover()  # A write that outlasted its round settled the last pack.
        finally:
            if self._ends_at is not None and not self.uncommitted:
                self._report()

    def _recover(self) -> None:
        self.failed, self._refusal = False, None
        hold.HOLD_EVENTS.labels('recovered').inc()
        logger.info('event=live_audio_hold outcome=recovered')

    async def _retry_waiting(self) -> bool:
        """Try the waiting packs one at a time, new ones first. True when each was tried and none refused."""
        refused = False
        for key, (pack, channel) in sorted(self.uncommitted.items(), key=lambda item: item[0] in self._tried):
            if key not in self.uncommitted or key in self.running:
                continue
            left = self._time_left()
            if left <= 0 or len(self.inflight) >= MAX_COMMITS:
                return False
            task = self._launch(pack, channel, late=self._ends_at is not None)
            done, _ = await asyncio.wait({task}, timeout=min(left, hold.RETRY_MAX_SECONDS))
            # A gate is account-wide, so the next pack would be refused too. A storage error can
            # belong to one object, so the others still get their try. A write that outlasts this
            # wait keeps its place among the running commits.
            if not done or task.cancelled() or task.result() == 'gate':
                return False
            refused = refused or task.result() is not None
        return not refused

    def _expire(self, keys: set[int]) -> None:
        """Give up on these packs. No receipt was sent for them, so none may be sent now.

        A storage thread cannot be stopped, but cancelling its attempt means that nothing
        after the write runs: no receipt, no count and no metadata.
        """
        for key in keys:
            if task := self._attempts.pop(key, None):
                task.cancel()
            self.running.discard(key)
        # A disconnect alone leaves the held packs retryable. Expiry ends custody.
        if not self._lost:
            self._report_unreceipted()
        self._lost = True
        self.pending_acks.clear()
        self._give_up(keys)

    def _log_expired_pack(self, key: int) -> None:
        window = self._windows[key]
        _, channel = self.uncommitted[key]
        frames = self.frames.get(key, ())
        observed = key in self._committed
        # The aggregate below drives a log-based alert. Keep one distinct
        # diagnostic per pack so a long queue cannot truncate a single event.
        logger.warning(
            'event=live_audio_hold outcome=pack_expired route_hash=%s receipt_observed=%d receipt_hash=%s '
            'channel=%d first_sequence=%s last_sequence=%s frame_count=%d',
            window.route_hash or 'unknown',
            int(observed),
            (window.receipt_hash if observed else None) or 'unknown',
            channel,
            frames[0]['sequence'] if frames else 'unknown',
            frames[-1]['sequence'] if frames else 'unknown',
            len(frames),
        )
        if observed:
            first = frames[0]['sequence'] if frames else 0
            logger.warning(
                'event=live_audio_hold outcome=stored_unsettled stage=%s pack_trace=%s',
                window.failed_stage or window.stage,
                pack_trace(self.capture_session_id, channel, first),
            )

    def _give_up(self, keys: set[int], reason: str | None = None) -> None:
        """Count these packs as lost and free them."""
        query = getattr(self.host.request.websocket, 'query_params', {})
        kept = query.get('audio_custody') == '1' or query.get('capture_receipts') == '1'
        reason = reason or ('hold_expired_client_copy' if kept else 'hold_expired')
        # A pack with a receipt is stored; only a later metadata step kept failing.
        lost = keys - self._committed.keys()
        samples = sum(frame['samples'] for key in lost for frame in self.frames.get(key, ()))
        with suppress(Exception):
            logger.error(
                'event=live_audio_hold outcome=expired reason=%s lost_packs=%d unlinked_packs=%d lost_seconds=%.1f',
                reason,
                len(lost),
                len(keys) - len(lost),
                samples / self.host.request.sample_rate,
            )
        hold.HOLD_EVENTS.labels('merged' if reason == 'merged_away' else 'expired').inc(len(lost))
        for key in keys:
            with suppress(Exception):
                self._log_expired_pack(key)
            record_failure('raw_commit')
            self._drop(key, reason)
        self.note_background_stt_risk()

    def finish_idle_writers(self) -> None:
        """Called only after intake has stopped or startup failed before receive."""
        if not self.packs and not self.uncommitted:
            for cid in list(self._writers):
                self._finish_writer(cid)

    def _report(self) -> None:
        self.finish_idle_writers()
        self.audio.settle(
            self.host.request.sample_rate,
            getattr(getattr(self.host, 'client_device_context', None), 'platform', None),
        )

    def hand_over(self) -> None:
        """No more frames: give what is not stored yet to the retry loop.

        It never awaits, so cancelling the session cannot lose a pack.
        """
        if not self.hold:
            return
        for channel in list(self.packs):
            self._queue(channel)
        if self._ends_at is None:
            # A full process keeps nothing beyond the short wait that teardown always had.
            full = bool(self.uncommitted) and hold.process_full()
            if full:
                hold.HOLD_EVENTS.labels('limit').inc()
            self._ends_at = time.monotonic() + (hold.SETTLE_WAIT_SECONDS if full else hold.HOLD_SECONDS)
            if self.uncommitted:
                self._close_watch = hold.watch_close()
        if not self.uncommitted:
            self._report()
            return
        # One pack that keeps failing must not use up the time of a pack that was never tried.
        for key, (pack, channel) in list(self.uncommitted.items()):
            if key not in self._tried and len(self.inflight) < MAX_COMMITS and self._time_left() > 0:
                self._launch(pack, channel)
        self._ensure_settler()

    async def leave(self, within: float | None = None) -> None:
        """The receiver is gone. Hand over, then give waiting audio one more try before returning.

        The conversation can complete once this returns, and a merge can then delete it, so a write
        that would succeed has to land first. The wait ends once each pack is stored or refused in a new try;
        the retry loop goes on.
        A write that hangs is bounded by the session's shutdown limit, which ends this wait but not
        the write. The runtime calls this again before it completes the conversation, because an error
        close cancels the receiver: that call resumes the same wait, for what is left of the session's limit. Callers that need proof of storage
        use `close`.
        """
        if not self.hold:
            try:
                await self.close()
            finally:
                if self.durable:
                    self._report_refused()
            return
        if self._left:
            return
        self.hand_over()
        if self._leave_by is None:
            self._leave_by = time.monotonic() + LEAVE_SECONDS
        if within is not None:
            self._leave_by = min(self._leave_by, time.monotonic() + within)
        # Audio that was never refused keeps its shorter wait.
        ends, hurried = min(self._leave_by, time.monotonic() + hold.SETTLE_WAIT_SECONDS), set[int]()
        while outstanding := self.uncommitted.keys() - self._refused:
            waiting = outstanding - self.running
            if waiting - hurried:  # Skip each pack's pause once; its later retries back off as usual.
                self._retry_now.set()
                hurried |= waiting
            if waiting or self.failed:
                ends = self._leave_by
            if time.monotonic() >= ends:
                break
            # A first write can also be refused during this wait, so look again after it.
            if self.inflight:
                await asyncio.wait(tuple(self.inflight), timeout=0.05)
            else:
                await asyncio.sleep(0.05)
        self._left = True

    def _report_unreceipted(self) -> None:
        for window in self._windows.values():
            if window.missing:
                window.record_unreceipted()
                return
        if not self.hold and any(pack.data for pack in self.packs.values()):
            # A failed flush can leave the active pack waiting for a commit slot.
            LiveAudioWindow().record_unreceipted()

    def _report_refused(self) -> None:
        if not self.audio.settled:
            self._report_unreceipted()
        packs = [*self.packs.values(), *(pack for pack, _ in self.uncommitted.values())]
        for pack in packs:
            if id(pack) not in self._committed:
                self.audio.discard(sum(frame['samples'] for frame in self.frames.get(id(pack), ())), 'storage_refused')
        self._report()

    async def _wait_settled(self, conversation_id: str | None = None) -> None:
        """Return only once the audio is stored (or deleted by its owner); otherwise raise."""
        ends = time.monotonic() + hold.SETTLE_WAIT_SECONDS
        # Judge a fresh attempt, never an old refusal.
        self._refusal = None
        self._retry_now.set()

        def pending() -> bool:
            return any(
                conversation_id is None or pack.conversation_id == conversation_id
                for pack, _ in self.uncommitted.values()
            )

        while pending() and time.monotonic() < ends:
            if not self.inflight:
                self._ensure_settler()
            # The retry loop may settle this recording long before it settles the last one.
            await asyncio.sleep(0.05)
            if self._refusal is not None:
                raise self._refusal
        if self._lost or pending():
            self.note_background_stt_risk()
            raise TimeoutError('audio custody not committed; producer remains unacknowledged')

    def _start(self, pack, channel):
        self.running.add(id(pack))
        commit = self._commit(pack, channel)
        try:
            task = self.host.spawn(commit, name='raw_capture_commit')
        except BaseException:
            commit.close()
            self.running.discard(id(pack))
            self._disable('enqueue_failed')
            raise
        self.inflight.add(task)

        def finished(task):
            self.inflight.discard(task)
            self.running.discard(id(pack))
            if task.cancelled():
                self.failed = True
            else:
                task.exception()  # Kept in uncommitted and retried at the next barrier.

        task.add_done_callback(finished)

    async def _retry_pending(self):
        for key, (pack, channel) in list(self.uncommitted.items()):
            # Another pack can commit while an earlier retry awaits storage.
            if key in self.uncommitted and key not in self.running:
                # Retry one at a time, retaining the original bytes/identity.
                await self._commit(pack, channel)
        if self.inflight:
            done, _ = await asyncio.wait(tuple(self.inflight))
            for task in done:
                task.result()
        self.failed = False

    async def _commit(self, pack: CapturePack, channel: int):
        try:
            await self._write(pack, channel)
            self._windows.pop(id(pack), None)
            self._forget_pending(id(pack))
            self.frames.pop(id(pack), None)
            self._committed.pop(id(pack), None)  # A later pack can reuse this id.
        except Exception as error:
            if id(pack) in self._windows:
                self._windows[id(pack)].failed(error)
            self._disable('upload_failed')
            if self.durable:
                raise
        finally:
            self.running.discard(id(pack))
        await self._publish_ready_acks()

    def _checkpoint_pending(self, checkpoint: dict[int, int]) -> bool:
        for pack, channel in [*((pack, channel) for channel, pack in self.packs.items()), *self.uncommitted.values()]:
            frames = self.frames.get(id(pack), [])
            if frames and frames[0]['sequence'] < checkpoint.get(channel, 0):
                return True
        return False

    async def defer_ack(self, key: str, publish: Callable[[], Awaitable[None]]) -> None:
        """Release cumulative coverage only after its original audio commits.

        Keep at most two snapshots for each of 32 conversations. Refusal
        withholds the optional ACK (the client's WAL remains authoritative),
        never a captured frame.
        """
        if self._lost or key in self._deleted:
            raise RuntimeError('audio was not stored; producer remains unacknowledged')
        if not getattr(self.host, 'private_cloud_sync_enabled', False) or not self.sequence:
            # No archive obligation is created without storage consent. An
            # empty checkpoint is not a receipt and must not release WAL via
            # the coverage ledger (including later HTTP coverage queries).
            raise RuntimeError('audio custody unavailable; producer remains unacknowledged')
        if key not in self.pending_acks and len(self.pending_acks) >= 32:
            raise RuntimeError('audio custody coverage queue full; producer remains unacknowledged')
        pending = self.pending_acks.setdefault(key, [])
        entry = (dict(self.sequence), publish)
        if len(pending) == 2:
            # Freeze the oldest checkpoint so continuous incoming transcripts
            # cannot move its goalposts forever. Coalesce only the successor.
            pending[-1] = entry
        else:
            pending.append(entry)
        await self._publish_ready_acks()

    async def _publish_ready_acks(self) -> None:
        for key, pending in list(self.pending_acks.items()):
            while self.pending_acks.get(key) is pending and pending and not self._checkpoint_pending(pending[0][0]):
                _, publish = pending.pop(0)
                if not pending:
                    self.pending_acks.pop(key)
                await publish()

    def coverage_custody(self, event: CaptureCommittedEvent) -> Iterator[dict]:
        """Yield only pinned manifest frames that intersect the named transcript range."""
        if event.channel != 'mono':
            return
        for window in self._custody_windows:
            if (
                window.receipt['conversation_id'] != event.conversation_id
                or window.recording_session_id != event.recording_session_id
            ):
                continue
            frames = []
            for row in window.frames:
                source = row['source']
                if (
                    source is not None
                    and row['samples'] > 0
                    and source['capture_root'] == event.capture_root
                    and str(source['clock_epoch']) == event.clock_epoch
                    and event.source_start <= source['source_frame'] < event.source_end
                ):
                    frames.append(row)
            if frames:
                yield window.model_copy(update={'frames': frames}).to_json()

    async def _payload(self, pack: CapturePack, channel: int) -> tuple[bytes, dict]:
        # Encoding can choose another container under load. A held pack must keep its first
        # bytes and manifest, or a retry would store the same audio under a second name.
        cached = self._encoded.get(id(pack))
        if cached is None:
            cached = await self._encode(pack, channel)
            if self.hold and id(pack) in self.uncommitted:
                self._encoded[id(pack)] = cached
                self._charge(id(pack), self._size(pack) + len(cached[0]))
        return cached

    async def _encode(self, pack: CapturePack, channel: int) -> tuple[bytes, dict]:
        request = self.host.request
        context = request.client_device_context
        raw, metadata = await run_blocking(
            storage_executor, pack.encoded, preserve_pcm=self.durable, compact_custody_pcm=self.durable
        )
        if (
            self.durable
            and (self.shared_receipts or framed_pack(request.uid))
            and all(frame['samples'] > 0 for frame in self.frames.get(id(pack), []))
        ):
            metadata.update(
                frame_schema=FRAME_SCHEMA, gap_count=sum(frame['gap_before'] for frame in self.frames.get(id(pack), []))
            )
        if self.shared_receipts and channel == 0 and metadata.get('frame_schema') == FRAME_SCHEMA:
            from utils.capture.shared_receipts import pack_index

            metadata.update(pack_index(self.frames.get(id(pack), [])))
        headers = getattr(request.websocket, 'headers', {})
        metadata.update(
            firmware=headers.get('x-omi-firmware-version'),
            frame_size='variable' if request.codec == 'opus' else 'sample-aligned',
            capture_sha256=hashlib.sha256(bytes(pack.data)).hexdigest(),
            app_version=getattr(context, 'app_version', None),
            device_model=headers.get('x-omi-device-model') or request.source,
            consent_state='private_cloud_sync_enabled',
            consent_version=headers.get('x-omi-audio-consent-version', 'unknown'),
            consent_scope='cloud_audio_storage',
            training_consent_state='unknown',
            channel_index=channel,
            capture_session_id=self.capture_session_id,
            clock_source='server_projected',
            gap_domain='server_projected_sample_clock',
            source_layout='multi-channel' if getattr(self.host, 'is_multi_channel', False) else 'mono',
        )
        return raw, metadata

    async def _write(self, pack: CapturePack, channel: int):
        request = self.host.request
        raw, metadata = await self._payload(pack, channel)
        if self.hold and id(pack) not in self.uncommitted:
            return  # Given up while encoding: its frames are accounted as discarded.
        # Unknown linkage is explicit rather than inventing a conversation.
        # These packs remain training captures, but cannot qualify playback.
        owner = pack.conversation_id or 'unlinked'
        if pack.start is None:
            raise ValueError('capture has no start clock')
        hour = int(pack.start // 3600)
        if self.durable:
            window = self._windows[id(pack)]
            retrying_link = self.hold and id(pack) in self._committed and pack.conversation_id is not None
            if retrying_link:
                await self._check_retry_owner(pack, window)
                window.stage = 'storage'
            frames = self.frames.get(id(pack), [])
            first = frames[0]['sequence'] if frames else 0
            writer = self._writers.get(owner)
            tracking = writer[1].scope() if writer else nullcontext()
            with tracking, self._privacy_lease(request.uid).operation('listen_archive_pack'):
                if retrying_link:
                    receipt = self._committed[id(pack)]
                    await run_blocking(storage_executor, verify_held_receipt, request.uid, owner, receipt)
                else:
                    receipt = await run_blocking(
                        storage_executor,
                        commit_capture,
                        request.uid,
                        raw,
                        f'{owner}/{hour}/{channel}/{self.capture_session_id}/{first}',
                        metadata,
                        frames,
                        observation=window,
                    )
                    window.stored = True
            linked = pack.conversation_id
            cid = (
                linked
                if linked and not getattr(self.host, 'is_multi_channel', False) and projection_debt_enabled()
                else None
            )
            if id(pack) not in self._committed:
                samples = sum(frame['samples'] for frame in frames)
                if self.hold and (receipt.conversation_id != linked or receipt.samples != samples):
                    window.stage = 'receipt_mismatch'
                    raise RuntimeError('late audio receipt does not match recording')
                self._committed[id(pack)] = receipt
                with suppress(Exception):
                    window.observe_receipt(receipt.generation, receipt.manifest_generation)
                self.audio.committed += samples
                SAMPLES.labels(stage='committed').inc(samples)
                if cid and writer and receipt.conversation_id == cid and receipt.samples == samples > 0:
                    self._unmarked[cid] = object()
            if cid and id(pack) not in self._marked:
                # A successful relay send is not proof that pusher consumed it.
                # Persist socket-independent, coalesced recovery work before
                # releasing this pack or publishing any phone custody receipt.
                # Failure keeps the exact pack/identity in uncommitted for retry.
                # A successful mark covers every receipt known when this call started.
                # A later receipt may arrive while it is in flight.
                window.stage = 'projection_due'
                observed = self._unmarked.get(cid)
                await run_blocking(db_executor, record_projection_rebuild.mark_due, request.uid, cid)
                if self.hold:
                    self._marked.add(id(pack))
                if observed is not None and self._unmarked.get(cid) is observed:
                    del self._unmarked[cid]
            if getattr(self.host, 'server_batch_only', False) is True and pack.conversation_id:
                # Zero-sample originals are retained above, but their arrival
                # clocks cannot expand or shrink the decoded-audio obligation.
                spans = [
                    (frame['start'], frame['start'] + frame['samples'] / request.sample_rate)
                    for frame in frames
                    if frame['samples'] > 0
                ]
                if spans:
                    window.stage = 'batch_metadata'
                    outcome = await run_blocking(
                        db_executor,
                        note_server_batch_audio,
                        request.uid,
                        pack.conversation_id,
                        min(start for start, _ in spans),
                        max(end for _, end in spans),
                        **self._producer_kwargs(pack.conversation_id),
                    )
                    if outcome == 'finalized':
                        # commit_capture verified both immutable generations and published
                        # playback discovery. A late pack must still belong to this recording.
                        if receipt.conversation_id != pack.conversation_id or receipt.samples != sum(
                            frame['samples'] for frame in frames
                        ):
                            window.stage = 'receipt_mismatch'
                            raise RuntimeError('late audio receipt does not match recording')
                        logging.getLogger(__name__).info('event=listen_batch_audio outcome=late_commit_retained')
                    elif outcome is not True:
                        window.stage = 'batch_refused'
                        raise RuntimeError('desktop batch capture owner unavailable')
            if retrying_link:
                # The source can change while the metadata call is in flight.
                await self._check_retry_owner(pack, window)
            window.stage = 'client_receipt'
            # A failed/disconnected delivery leaves the producer unacknowledged;
            # receipt loss is safe because the immutable media remains indexed.
            query = getattr(request.websocket, 'query_params', {})
            if query.get('audio_custody') == '1' and hasattr(self.host, 'send_event'):
                event = AudioCustodyEvent(
                    event_type='audio_custody',
                    client_session_id=getattr(self.host, 'client_conversation_id', None),
                    recording_session_id=getattr(self.host, 'recording_session_ids_by_conversation', {}).get(
                        pack.conversation_id
                    ),
                    receipt=receipt.to_dict(),
                    capture_root=self.capture_session_id,
                    channel=str(channel),
                    # Released clients validate a closed schema for receipt source triples.
                    frames=[_receipt_frame(row) for row in frames],
                )
                if (
                    channel == 0
                    and getattr(self.host, 'is_multi_channel', None) is False
                    and serving_for('CAPTURE_COVERAGE_MODE', request.uid)
                ):
                    mapped = [row for row in event.frames if row['source'] is not None and row['samples'] > 0]
                    if mapped:
                        self._custody_windows.append(event.model_copy(update={'frames': mapped}))
                self.host.send_event(event)
            return
        with self._privacy_lease(request.uid).operation('listen_archive_pack'):
            await run_blocking(
                storage_executor,
                archive_capture_bytes,
                request.uid,
                raw,
                'raw-live',
                f'{owner}/{hour}/{channel}/{pack.start:.6f}',
                metadata,
            )

    async def ensure_durable(self):
        """Await already scheduled window commits without flushing active packs.

        Relay sends can retire their PCM copy because the original remains in
        the archive. Only a complete window receipt releases client custody.
        """
        if self.hold:
            await self._wait_settled()
            return
        async with self.lock:
            if self.durable and (self.failed or any(key not in self.running for key in self.uncommitted)):
                await self._retry_pending()
            if self.inflight:
                done, pending = await asyncio.wait(tuple(self.inflight), timeout=15)
                if self.durable:
                    for task in done:
                        task.result()
                    if pending:
                        record_would_drop('raw_timeout')
                        self.note_background_stt_risk()
                        raise TimeoutError('audio custody not committed; producer remains unacknowledged')
                elif pending:
                    self._disable('timeout')
                    for task in pending:
                        task.cancel()
            if self.durable and self.uncommitted:
                raise RuntimeError('audio custody still pending; producer remains unacknowledged')

    async def close(self):
        # A batch producer can also call close as a retryable flush barrier.
        async with self.lock:
            for channel in list(self.packs):
                await self.flush(channel)
        await self.ensure_durable()

    async def finish_recording(self, conversation_id: str) -> None:
        """Commit one retired binding without flushing a continuing successor.

        The receiver's frame fence must already forbid further appends for this
        binding. Timeout/cancellation retains every pack and its tracked commit;
        neither is evidence that custody finished.
        """
        if self.hold:
            async with self.lock:
                for channel, pack in list(self.packs.items()):
                    if pack.conversation_id == conversation_id:
                        self._queue(channel)
            await self._wait_settled(conversation_id)
            self._finish_writer(conversation_id)
            return
        async with self.lock:
            for channel, pack in list(self.packs.items()):
                if pack.conversation_id == conversation_id:
                    await self.flush(channel)
            for key, (pack, channel) in list(self.uncommitted.items()):
                if pack.conversation_id == conversation_id and key not in self.running:
                    self._start(pack, channel)
            commits = tuple(self.inflight)
        if commits:
            done, _ = await asyncio.wait(commits, timeout=15)
            for task in done:
                task.result()
        if any(pack.conversation_id == conversation_id for pack, _ in self.uncommitted.values()):
            self.note_background_stt_risk()
            raise TimeoutError('retired recording custody remains pending')
        self._finish_writer(conversation_id)

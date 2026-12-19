"""Planned vendor socket retirement, independent of the recording's audio producers."""

import asyncio
import logging
import time
from typing import Any

from prometheus_client import Counter, Histogram

from config import listen_background_stt
from database import record_pause_custody as custody
from config.audio_archive import admitted as archive_admitted
from routers.listen.realtime_demand import MAX_STATE_REPORTS
from utils.observability.demand_cohort import telemetry_call
from utils.observability.reasons import (
    BackgroundSttResumeOutcome,
    BackgroundSttResumeReason,
    ReasonFamily,
    reason_label,
)
from utils.stt.provider_stream_end import US_BACKGROUND, note_stream_close_intent
from utils.stt.recovery_state import LiveRecoveryController
from utils.stt.replay_delivery import ReplayTailSocket, abort_replay_socket, raw_transport
from utils.stt.socket import release_live_stt_socket

logger = logging.getLogger(__name__)
VENDORS = {'soniox', 'modulate', 'deepgram'}
RESUME_BUFFER_SECONDS = 2
RESUME_TIMEOUT_SECONDS = 5

ADMISSION = Counter(
    'omi_listen_background_stt_sessions_total',
    'Selected Listen sessions reaching each background STT prerequisite at least once',
    ['stage'],
)
for _stage in ('selected', 'background', 'batch_owner', 'covered', 'eligible'):
    ADMISSION.labels(stage=_stage)

SOCKET_CLOSES = Counter(
    'omi_listen_background_stt_socket_closes_total', 'Live vendor sockets retired for background capture'
)
REDIALS_SUPPRESSED = Counter(
    'omi_listen_background_stt_redials_suppressed_total', 'Live STT redials declined during a background pause'
)
RESUMES = Counter(
    'omi_listen_background_stt_resumes_total',
    'Attempts to resume a paused Listen provider stream',
    ['reason', 'outcome'],
)
RESUME_OPEN = Histogram(
    'omi_listen_background_stt_resume_open_seconds',
    'Seconds from foreground demand to an open live STT socket',
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 10),
)
for _reason in (BackgroundSttResumeReason.FOREGROUND, BackgroundSttResumeReason.FALLBACK):
    for _outcome in (BackgroundSttResumeOutcome.OPENED, BackgroundSttResumeOutcome.UNAVAILABLE):
        RESUMES.labels(
            reason=reason_label(ReasonFamily.LIVE_STT, _reason, BackgroundSttResumeReason),
            outcome=reason_label(ReasonFamily.LIVE_STT, _outcome, BackgroundSttResumeOutcome),
        )


class BackgroundSTT:
    @classmethod
    def for_receiver(cls, receiver: Any) -> 'BackgroundSTT | None':
        host = receiver.host
        if (
            not listen_background_stt.enabled()
            or getattr(host, 'use_custom_stt', False)
            or getattr(host, 'is_multi_channel', False)
        ):
            return None
        request = getattr(host, 'request', None)
        if not getattr(request, 'onboarding_mode', False) and listen_background_stt.selected(
            getattr(request, 'uid', '')
        ):
            return cls(receiver)
        return None

    def __init__(self, receiver: Any):
        self.receiver = receiver
        self._seen: set[str] = set()
        self._observe_once('selected')
        self.covered_id: str | None = None
        self.exposed_id: str | None = None
        self.paused = False
        self.stopping = False
        self.task: asyncio.Task[Any] | None = None
        self.next_retry_at = 0.0
        self.resume_at: float | None = None

    def _observe_once(self, stage: str) -> None:
        if stage not in self._seen:
            self._seen.add(stage)
            ADMISSION.labels(stage=stage).inc()

    def note_coverage(self, conversation_id: str, row: dict[str, Any] | None) -> None:
        """Reuse the lifecycle read. Require a native batch owner with materialized audio and content.

        A raw pack or an owner reservation alone does not fence the empty-row
        cleanup or establish that normal finalization will register batch work.
        """
        host = self.receiver.host
        if conversation_id != host.state.current_conversation_id:
            return
        if row and row.get('record_lane_owner') == 'batch_live_v1':
            self._observe_once('batch_owner')
        self.covered_id = (
            conversation_id
            if row
            and row.get('status') == 'in_progress'
            and row.get('record_lane_owner') == 'batch_live_v1'
            and row.get('private_cloud_sync_enabled') is True
            and row.get('has_content') is True
            and row.get('audio_files')
            and not any(row.get(key) for key in ('deleted', 'discarded', 'is_locked', 'deferred', 'uses_custom_stt'))
            else None
        )
        if row and custody.exposed(row):
            self.exposed_id = conversation_id
        if self.covered_id is not None:
            self._observe_once('covered')
        self.kick()

    def wants_pause(self) -> bool:
        receiver = self.receiver
        host = receiver.host
        demand = host.state.realtime_demand
        boundary = getattr(getattr(host, 'pusher_audio_session', None), 'record_boundary', None)
        return bool(
            demand.in_background
            # The tracker pins its last state at the limit. Fail live before
            # entering a background state that no later report could clear.
            and demand.reports < MAX_STATE_REPORTS
            and self.covered_id is not None
            and self.covered_id == host.state.current_conversation_id
            and self.covered_id != getattr(boundary, 'retired_current', None)
            and not getattr(boundary, 'failed', False)
            and host.private_cloud_sync_enabled
            and host.audio_bytes_send is not None
            and receiver.raw_archive.durable
            and not receiver.raw_archive.failed
            and archive_admitted(host.request.uid, 'READ')
        )

    def kick(self) -> None:
        receiver = self.receiver
        if self.stopping or receiver.client_closing or not receiver.host.state.active:
            return
        if receiver.host.state.stt_terminal_failure:
            return
        if receiver.host.state.realtime_demand.in_background:
            self._observe_once('background')
        wants_pause = self.wants_pause()
        if wants_pause:
            self._observe_once('eligible')
        if self.paused and not receiver.host.state.realtime_demand.in_background:
            if self.resume_at is None:
                self.resume_at = time.monotonic()
        else:
            self.resume_at = None
        if wants_pause == self.paused or (self.task is not None and not self.task.done()):
            return
        if wants_pause:
            if receiver.stt_socket is None or receiver._serving_provider() not in VENDORS:
                return
        elif time.monotonic() < self.next_retry_at:
            return
        self.task = receiver.host.spawn(self.reconcile(), name='background_stt')

    async def reconcile(self) -> None:
        receiver = self.receiver
        try:
            async with receiver._stt_failover_lock:
                if (
                    receiver.client_closing
                    or not receiver.host.state.active
                    or receiver.host.state.stt_terminal_failure
                ):
                    return
                if self.wants_pause():
                    if receiver.stt_socket is not None and receiver._serving_provider() in VENDORS:
                        await self.pause()
                elif self.paused:
                    await self.resume()
        finally:
            self.task = None
            self.kick()

    async def pause(self) -> None:
        receiver = self.receiver
        socket, receiver.stt_socket = receiver.stt_socket, None
        self.paused = True
        self.next_retry_at = 0.0
        receiver.raw_archive.background_stt_exposed = True
        SOCKET_CLOSES.inc()
        # Capture the binding before drain or rotation can change it. Never await telemetry.
        if self.covered_id and self.covered_id != self.exposed_id:
            self.exposed_id = self.covered_id
            # detached() reads the switch and queues its own Firestore write; hand it to the
            # db executor so the loop makes no custody call at all.
            try:
                from utils.executors import db_executor, submit_with_context

                submit_with_context(db_executor, custody.detached, receiver.host.request.uid, self.covered_id)
            except (Exception, asyncio.CancelledError):
                pass  # The exposure is telemetry; a refused submit must never block a pause.
        drain_task = None
        try:
            note_stream_close_intent(socket, US_BACKGROUND)
            mark_teardown = getattr(socket, 'mark_owner_teardown', None)
            if callable(mark_teardown):
                mark_teardown()
            if isinstance(socket, ReplayTailSocket):
                socket.take_tail()  # Freeze the live pump before it can wake an idle provider.
            receiver._settle_pending_live_failover_failure(socket, continuing=True)
            telemetry_call(receiver, 'lane_meter', 'close')
            # The provider replay queue and durable audio have separate owners.
            if (ring := receiver._window_ring()) is not None:
                ring.close()
            receiver._replay_live_tail.clear()
            receiver._replay_tail_bytes = 0
            receiver._replay_ingesting = False
            drain = getattr(socket, 'drain_and_close', None) or getattr(raw_transport(socket), 'drain_and_close', None)
            if callable(drain):
                drain_task = receiver.host.spawn(drain(), name='background_stt_drain')
                done, _ = await asyncio.wait({drain_task}, timeout=1)
                if done and not drain_task.cancelled():
                    drain_task.result()
                    return
        except Exception as error:
            logger.info('Background STT drain failed type=%s', type(error).__name__)
        finally:
            try:
                if drain_task is None or not drain_task.done() or drain_task.cancelled() or drain_task.exception():
                    if drain_task is not None:
                        drain_task.cancel()
                    await abort_replay_socket(socket)
                    if drain_task is not None and not drain_task.done():
                        drain_task.cancel()
                        await asyncio.wait({drain_task}, timeout=0.5)
            finally:
                release_live_stt_socket(socket)

    def handle_paused_flush(self, buffer: bytearray) -> bool:
        """Trim or drop the live provider scratch buffer when paused; never affect durable capture."""
        if not self.paused:
            return False
        receiver = self.receiver
        if receiver.client_closing or self.wants_pause():
            buffer.clear()
            receiver._stt_buffer_start_sample = None
        else:
            excess = len(buffer) - 2 * receiver.host.request.sample_rate * RESUME_BUFFER_SECONDS
            if excess > 0:
                del buffer[:excess]
                if receiver._stt_buffer_start_sample is not None:
                    receiver._stt_buffer_start_sample += excess // 2
        return True

    async def resume(self) -> None:
        receiver = self.receiver
        host = receiver.host
        resume_reason = (
            BackgroundSttResumeReason.FALLBACK
            if host.state.realtime_demand.in_background
            else BackgroundSttResumeReason.FOREGROUND
        )
        selection = host.stt_service, host.stt_language, host.stt_model
        recovery = receiver.recovery
        raw = None
        adopted = False
        self.next_retry_at = time.monotonic() + 1
        try:
            admission = receiver.cap_admission
            if admission is not None and not admission.allowed(host.stt_service):
                return
            if recovery is not None:
                # A planned open starts a fresh leg and leaves the session's
                # spent failure-episode budget intact.
                receiver.recovery = LiveRecoveryController(host)
                receiver.recovery.episode_count = recovery.episode_count
            receiver._initialize_stt_vad_gate()
            async with asyncio.timeout(RESUME_TIMEOUT_SECONDS):
                raw, epoch = await receiver._dial_single_stt()
            if raw is None:
                RESUMES.labels(
                    reason=reason_label(ReasonFamily.LIVE_STT, resume_reason, BackgroundSttResumeReason),
                    outcome=reason_label(
                        ReasonFamily.LIVE_STT, BackgroundSttResumeOutcome.UNAVAILABLE, BackgroundSttResumeOutcome
                    ),
                ).inc()
                return
            if (
                self.wants_pause()
                or self.stopping
                or receiver.client_closing
                or not host.state.active
                or host.state.stt_terminal_failure
            ):
                note_stream_close_intent(raw, US_BACKGROUND)
                return
            if epoch is not None and receiver.capture_timeline is not None:
                # Keep clock-only clients on their original capture time axis.
                # The translator uses the actual accepted send spans.
                epoch.replay_origin_sample = receiver.capture_timeline.next_sample
            receiver._adopt_single_stt(raw, epoch)
            adopted = True
            receiver._candidate_token = None
            self.paused = False
            RESUMES.labels(
                reason=reason_label(ReasonFamily.LIVE_STT, resume_reason, BackgroundSttResumeReason),
                outcome=reason_label(
                    ReasonFamily.LIVE_STT, BackgroundSttResumeOutcome.OPENED, BackgroundSttResumeOutcome
                ),
            ).inc()
            if self.resume_at is not None:
                RESUME_OPEN.observe(time.monotonic() - self.resume_at)
                self.resume_at = None
        except Exception as error:
            RESUMES.labels(
                reason=reason_label(ReasonFamily.LIVE_STT, resume_reason, BackgroundSttResumeReason),
                outcome=reason_label(
                    ReasonFamily.LIVE_STT, BackgroundSttResumeOutcome.UNAVAILABLE, BackgroundSttResumeOutcome
                ),
            ).inc()
            logger.info('Background STT resume unavailable type=%s', type(error).__name__)
        finally:
            if not adopted:
                self.next_retry_at = time.monotonic() + 1 if not self.wants_pause() else 0
                host.stt_service, host.stt_language, host.stt_model = selection
                receiver.recovery = recovery
                if raw is not None:
                    socket, receiver.stt_socket = receiver.stt_socket or raw, None
                    await abort_replay_socket(socket)

    def cancel(self) -> None:
        if not self.stopping:
            self.stopping = True
            if self.task is not None:
                self.task.cancel()

    async def stop(self) -> None:
        self.cancel()
        if self.task is not None:
            await asyncio.wait({self.task}, timeout=3)


def redial_suppressed(receiver: Any) -> bool:
    pause = getattr(receiver, 'background_stt', None)
    if pause is None or not pause.paused:
        return False
    REDIALS_SUPPRESSED.inc()
    return True

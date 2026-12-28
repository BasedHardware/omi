"""Durable conversation ownership and lifecycle for a live listen session."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional

from fastapi import WebSocketException

from config import listen_lifecycle_epoch as epoch_config
from config import listen_producer_wait, listen_reconnect
from config.listen_finalization import external_close_notice_enabled, local_byok_enabled
from database import conversation_epoch, listen_batch_reconnect
from config.pusher_record import close_notify_enabled
from config.batch_live_preview import capture_snapshot
from config.server_batch import owned as server_batch_owned
from config.server_batch import capture_compatible as server_batch_capture_compatible
from config.server_batch import has_audio as server_batch_has_audio
from routers.listen.edge import VAD_ROTATIONS
from routers.listen.batch_close import close_batch_archive
from config.server_batch import request_eligible as server_batch_request_eligible
from config.server_batch import generation_request as server_batch_generation_request
from config.server_batch import continuation_language as server_batch_continuation_language
from config.sync_lineage import sync_lineage_resolve_enabled
from database.firestore_read_metrics import FirestoreReadSite
from database.stale_conversation_recovery import get_stale_recovery_page
from utils.observability.demand_cohort import telemetry_call
from utils.observability.stale_recovery import record_stale_recovery_outcome
from models.conversation import Conversation
from models.conversation_enums import ConversationSource, ConversationStatus
from models.message_event import ConversationEvent, ConversationSessionEvent, LastConversationEvent
from models.structured import Structured  # type: ignore[reportAttributeAccessIssue]
from routers.listen.policy import persist_conversation_policy
from routers.listen.contracts import ConversationCaptureOrigin, persisted_started_seconds
from utils.byok import get_byok_keys
from utils.executors import start_background_task
from utils.cloud_tasks import is_listen_finalization_dispatch_enabled
from utils.listen_finalization_local import start_local_byok_finalization
from utils.observability.fallback import record_fallback
from utils.observability.transcription import record_listen_audio_outcome
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations import quiet_finalization
from utils.conversations.live_continuation import conversation_to_resume, resolve_live_continuation
from database.listen_continuations import calendar_continuity_row
from database.listen_continuations import read_live_continuation_pointer
from database.listen_continuations import supersede_live_continuation
from models.conversation_continuity import calendar_continuity_identity, continuation_timeout, resumable_continuation
from utils.conversations.factory import deserialize_conversation
from utils.conversations.finalization_failure import classify_finalization_failure
from utils.conversations.projection_payload import omit_null_processing_state
from utils.transcribe_decisions import (
    ConversationLifecycleAction,
    RecordingSessionReconnectAction,
    decide_existing_conversation_action,
    decide_lifecycle_action,
    normalize_listen_source,
    decide_recording_session_reconnect_action,
    recording_session_id_for_lifecycle_event,
    select_recording_session_id,
    should_attach_to_existing_in_progress,
)
from utils.transcribe_store import calendar_db, conversations_db, redis_db
from utils.conversations.lifecycle_clocks import speech_clock, utc
from utils.stt.speech_clock import quiet_since, rotation_due
from routers.listen.generation_cleanup import GenerationCleanup, discard, generation_cleanup
from utils.observability.recording_rotation import record_rotation
from utils.recording_speakers import recording_carry
from utils.conversations.v3 import policy as v3_policy
from config.conversations_v3 import recording_rotation_enabled, rotation_seconds
from utils.boundary_evidence.boundaries import ingest_context
from routers.listen.boundary_poll import poll_calendar, ingest_calendar
from routers.listen import lifecycle_epoch, producer_wait
from utils.observability.listen_producer_wait import record_answer, record_wait
from utils.observability.listen_epoch import record_reread as record_epoch_reread

logger = logging.getLogger(__name__)

# A server rollover can overlap teardown for another capture on the same session.
_background_rollover = ContextVar('listen_background_rollover', default=False)

# Orphan threshold for stale in_progress recovery (#9809). Any live session
# refreshes finished_at continuously and its lifecycle loop processes an idle
# conversation within the ~2-minute conversation timeout, so an hour of silence
# proves no session owns the row — including one on another device.
STALE_IN_PROGRESS_RECOVERY_AGE_SECONDS = 3600
# A failed rotation keeps the current recording and waits this long before trying again.
ROTATION_RETRY_SECONDS = 60
GENERATION_ATTEMPTS = 3
# A refused rotation seal retries after 15, 30, 60, 120 s, then listen stale recovery owns it.
ROTATION_SEAL_ATTEMPTS = 5
ROTATION_SEAL_BACKOFF_SECONDS = 15
RECORDING_SESSION_LEASE_RENEW_INTERVAL = timedelta(minutes=1)
_EPOCH_REREAD = FirestoreReadSite.LISTEN_LIFECYCLE_EPOCH_REREAD
_EPOCH_READ_SITES = {
    'degraded': FirestoreReadSite.LISTEN_LIFECYCLE_POLL,
    'fallback': FirestoreReadSite.LISTEN_LIFECYCLE_FALLBACK,
    'confirm': FirestoreReadSite.LISTEN_LIFECYCLE_CONFIRM,
}


@dataclass
class _PendingSeal:
    due: datetime
    timeout_rollover: bool = False
    attempts: int = 0


@dataclass(frozen=True)
class _LifecyclePlan:
    """``action``: None, 'close', 'rollover' (row missing), 'rotate' or a ConversationLifecycleAction."""

    action: Any
    row: dict[str, Any] | None
    renewed: bool | None = None
    notify_close: bool = False


def resolve_onboarding_provenance_marker(host: Any) -> Optional[str]:
    """The onboarding-provenance marker consumed by the daily memory sweep
    (the conversation processor) must reflect the runtime's own
    onboarding-admission decision (``host.onboarding_session_id``), not
    ``OnboardingHandler.session_id``: the handler mints its own fallback id
    whenever none is supplied (utils/onboarding.py), so a Settings speech-
    profile redo — which runs the same question handler but intentionally
    clears the runtime's admission id — must not be re-tagged as onboarding
    provenance just because the handler picked an id for itself.
    """
    session_id = getattr(host, 'onboarding_session_id', None)
    return session_id if isinstance(session_id, str) and len(session_id) >= 16 else None


class _RetryGeneration(Exception):
    """The candidate cannot take audio. Try a new server-generated binding."""


class LiveConversationController:
    """Own the recording-session to conversation mapping for one WebSocket."""

    def __init__(self, host: Any, *, clock: Callable[[], datetime] | None = None) -> None:
        self.host = host
        self.listen_local_byok = local_byok_enabled()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._last_recording_session_lease_renewal: datetime | None = None
        self._rotation_retry_at: datetime | None = None
        self._producer_skips: dict[str, None] = {}  # insertion-ordered, last 64 rows
        self._unsealed_rotations: dict[str, _PendingSeal] = {}
        self._rotation_pointer_confirmed = False
        self._rotation_pointer_uncertain = False
        self._rotation_pointer_attempted = False
        self._supersede_continues_v3 = True
        self._supersede_lock = asyncio.Lock()
        self._rotation_task: asyncio.Task[Any] | None = None
        self._rotation_successor: str | None = None
        self._rotation_bounded = False
        self._split_seconds: dict[str, float] = {}
        self._batch_producer_tokens: dict[str, str] = {}
        self._batch_renewed_at: datetime | None = None
        self._epoch: lifecycle_epoch.EpochState | None = None

    def batch_producer_token(self, conversation_id: str) -> str | None:
        return self._batch_producer_tokens.get(conversation_id)

    def _writer_archive(self):
        archive = getattr(getattr(self.host, 'receiver', None), 'raw_archive', None)
        if getattr(archive, 'durable', False) is True and self.host.private_cloud_sync_enabled:
            return archive
        return None

    async def _switch_recording(self, cid: str, *, rotating: bool = False) -> None:
        previous = self.host.state.current_conversation_id
        self.host.state.current_conversation_id = cid
        # Explicit rotations already fence and seal the old recording in _rotate_recording.
        if previous and previous != cid:
            telemetry_call(self.host, 'recording_stt', 'leave', previous)
        if previous and previous != cid and not rotating:
            archive = self._writer_archive()
            if archive is not None:
                await archive.retire_writer(previous, cid)

    async def _resume_writer(self, cid: str) -> bool:
        archive = self._writer_archive()
        return archive is None or await archive.resume_writer(cid)

    async def _claim_batch_producer(self, conversation_id: str, row: dict[str, Any]) -> bool:
        existing_protocol = bool(listen_reconnect.producer(row))
        if existing_protocol and not listen_reconnect.enabled():
            ended = await self.host.persistence.call(
                listen_batch_reconnect.end_disabled_hold,
                self.host.request.uid,
                conversation_id,
                now=self.clock(),
            )
            if ended:
                # No new token or archive binding: the drained owner remains
                # fenced. The old indexed wake survives a failed rearm.
                await self.host.persistence.call(
                    quiet_finalization.arm,
                    self.host.request.uid,
                    conversation_id,
                    self.host.conversation_creation_timeout,
                )
            return False
        mobile = getattr(self.host.client_device_context, 'platform', None) in {'ios', 'android'}
        if existing_protocol and not mobile:
            return False
        eligible = bool(
            server_batch_owned(row)
            and mobile
            and listen_reconnect.enabled()
            and quiet_finalization.enabled()
            and not self.host.is_multi_channel
            and self.host.client_conversation_id
            and self.host.client_device_context.client_device_id
            and normalize_listen_source(self.host.request.source) in {'omi', 'phone'}
        )
        if not existing_protocol and not eligible:
            return True
        if conversation_id not in self._batch_producer_tokens and len(self._batch_producer_tokens) >= 64:
            logger.warning('event=listen_batch_reconnect code=1013 reason=rotation_limit')
            raise WebSocketException(code=1013, reason='Recording session rotation limit; reconnect')
        token = self._batch_producer_tokens.get(conversation_id) or uuid.uuid4().hex
        may_wait = producer_wait.may_wait(self.host)
        waiter = listen_producer_wait.Waiter(
            datetime.fromtimestamp(getattr(self.host, 'opened_at', 0), timezone.utc),
            holding=getattr(self.host, 'early_packets', None) is not None,
        )

        async def claim() -> str:
            return await self.host.persistence.call(
                listen_batch_reconnect.claim,
                self.host.request.uid,
                conversation_id,
                self.host.recording_session_id,
                token=token,
                origin_id=self.host.client_conversation_id,
                source=normalize_listen_source(self.host.request.source),
                device_id=self.host.client_device_context.client_device_id,
                now=self.clock(),
                timeout=self.host.conversation_creation_timeout,
                **({'waiter': waiter} if may_wait or waiter.holding else {}),
            )

        result = await claim()
        if may_wait and result in {'busy', 'closing'}:
            waiter.holding = True
            result = await producer_wait.wait_for_recording(self.host, claim)
        elif result == 'in_use':
            record_wait('in_use', 0)
        # With packets in hand, only the claim or a proven release lets the phone go on.
        if result in {'busy', 'closing', 'in_use', 'overlap'} or (
            waiter.holding and result not in {'claimed', 'released'}
        ):
            # A competing socket gets no ingress binding and cannot finalize the winner.
            logger.warning('event=listen_batch_reconnect code=1013 reason=producer_busy')
            raise WebSocketException(code=1013, reason='Recording producer is still draining; retry')
        if result != 'claimed':
            return False
        self._batch_producer_tokens[conversation_id] = token
        self._batch_renewed_at = self.clock()
        return True

    async def disconnect_batch_producer(self, conversation_id: str, *, reason: str | None) -> str:
        token = self.batch_producer_token(conversation_id)
        if token is None:
            return 'legacy'
        disconnected_at = self.clock()
        # This flush seals only this producer's immutable packs. Do not publish
        # the global close barrier or a finalization obligation during the grace.
        await self.host.receiver.raw_archive.close()
        outcome = await self.host.persistence.call(
            listen_batch_reconnect.disconnect,
            self.host.request.uid,
            conversation_id,
            self.host.recording_session_ids_by_conversation[conversation_id],
            token,
            disconnected_at=disconnected_at,
            now=self.clock(),
            timeout=self.host.conversation_creation_timeout,
            terminal=(
                reason in listen_reconnect.TERMINAL_REASONS
                or not listen_reconnect.enabled()
                or not quiet_finalization.enabled()
            ),
            last_packet_at=self.host.receiver.last_packet_at(),
        )
        if outcome == 'held':
            try:
                armed = await self._persist_policy_and_arm_quiet_check(conversation_id)
            except Exception as error:
                logger.warning('Reconnect check persistence failed type=%s', type(error).__name__)
                armed = False
            if not armed:
                return await self.host.persistence.call(
                    listen_batch_reconnect.disconnect,
                    self.host.request.uid,
                    conversation_id,
                    self.host.recording_session_ids_by_conversation[conversation_id],
                    token,
                    disconnected_at=disconnected_at,
                    now=self.clock(),
                    timeout=self.host.conversation_creation_timeout,
                    terminal=True,
                )
            logger.info('event=listen_batch_reconnect outcome=held')
        return outcome

    async def _renew_batch_producer(self, conversation_id: str) -> bool:
        token = self.batch_producer_token(conversation_id)
        if token is None:
            return True
        if (
            self._batch_renewed_at
            and (self.clock() - self._batch_renewed_at).total_seconds() < listen_reconnect.RENEW_SECONDS
        ):
            return True
        renewed = await self.host.persistence.call(
            listen_batch_reconnect.renew,
            self.host.request.uid,
            conversation_id,
            self.host.recording_session_ids_by_conversation[conversation_id],
            token,
            now=self.clock(),
        )
        self._batch_renewed_at = self.clock()
        return renewed

    async def _let_go(self, conversation_id: str) -> bool:
        """Answer a new connection of this phone. True closes this one, which stores its sound and then releases."""

        async def answer(value: str) -> bool:
            return await self.host.persistence.call(
                listen_batch_reconnect.answer_handover,
                self.host.request.uid,
                conversation_id,
                self.batch_producer_token(conversation_id),
                value,
                now=self.clock(),
            )

        needed = listen_producer_wait.SILENT_SECONDS
        if not listen_producer_wait.sends_each_packet_once(self.host.request.websocket.headers.get('user-agent')):
            # It can't vouch for its last packet, so letting go would only cut both connections.
            if await answer('in_use'):
                record_answer('in_use')
            return False
        # The phone may have left this connection a moment ago: watch it for the rest of the time first.
        if (left := needed - self.host.receiver.silence()) > 0 and await self.host.wait(left):
            return False
        silent = self.host.receiver.silence() >= needed
        if not await answer('closing' if silent else 'in_use'):
            return False
        if not silent:
            record_answer('in_use')
            return False
        if self.host.receiver.silence() < needed:
            await answer('in_use')
            record_answer('taken_back')
            return False
        record_answer('closing')
        logger.info('event=listen_batch_reconnect outcome=let_go')
        self.host.state.close_code = 1013
        self.host.state.active = False
        return True

    async def _persist_policy_and_arm_quiet_check(self, conversation_id: str) -> bool:
        await persist_conversation_policy(self.host, conversation_id)
        if (
            not getattr(self.host, 'is_multi_channel', False)
            and normalize_listen_source(self.host.request.source) in {'omi', 'phone'}
            and quiet_finalization.enabled()
        ):
            # Do not expose a new recording generation to ingress until its
            # durable recovery obligation exists. Enqueue failure is safe: the
            # check remains indexed for the independent reconciler.
            return await self.host.persistence.call(
                quiet_finalization.arm,
                self.host.request.uid,
                conversation_id,
                self.host.conversation_creation_timeout,
                requires_byok=bool(get_byok_keys()),
                **({'mobile_preview': True} if getattr(self.host, 'local_preview_batch', False) else {}),
            )
        return False

    def note_audio_activity(self) -> None:
        """Renew the active recording fence at most once per minute."""
        conversation_id = self.host.state.current_conversation_id
        recording_session_id = self.host.recording_session_id
        if not conversation_id or not recording_session_id or self.batch_producer_token(conversation_id):
            return
        now = self.clock()
        last = self._last_recording_session_lease_renewal
        if last is not None and now - last < RECORDING_SESSION_LEASE_RENEW_INTERVAL:
            return
        self._last_recording_session_lease_renewal = now
        self.host.spawn(
            self.host.persistence.call(
                lifecycle_service.renew_live_recording_session_lease,
                self.host.request.uid,
                recording_session_id,
                conversation_id,
            ),
            name='recording_session_lease_renewal',
        )

    async def _continuity_row(self, row: dict[str, Any]) -> dict[str, Any]:
        if calendar_continuity_identity(row) is None:
            return row
        return dict(await self.host.persistence.call(calendar_continuity_row, self.host.request.uid, row))

    async def _continuation(self, proposed: dict[str, str] | None = None) -> dict[str, str] | None:
        if not self.host.client_conversation_id or self.host.is_multi_channel:
            return None
        return await self.host.persistence.call(
            resolve_live_continuation,
            self.host.request.uid,
            self.host.client_conversation_id,
            source=normalize_listen_source(self.host.request.source),
            device_id=self.host.client_device_context.client_device_id,
            now=self.clock(),
            timeout=self.host.conversation_creation_timeout,
            proposed=proposed,
            language=server_batch_continuation_language(self.host),
            allow_server_batch=server_batch_request_eligible(self.host, existing_capture=True),
        )

    async def _close_if_unowned_batch_capture(self) -> bool:
        if not getattr(self.host, 'server_batch_only', False) or server_batch_owned(
            self.host.batch_record_capture or {}
        ):
            return False
        # A batch-only socket needs durable custody. Reconnecting allows live STT admission.
        await self.reconnect_for_capture_policy()
        return True

    async def reconnect_for_capture_policy(self) -> None:
        logger.warning('event=listen_batch_reconnect code=1013 reason=capture_policy_changed')
        self.host.state.close_code = 1013
        self.host.state.active = False
        await self.host.request.websocket.close(code=1013, reason='Capture policy changed; reconnect')

    async def _resume_continuation(self, pointer: dict[str, str]) -> bool | None:
        """Return True on adoption, False to roll over, or None when the socket closes."""
        binding = await self.host.persistence.call(
            lifecycle_service.open_live_recording_session,
            self.host.request.uid,
            pointer['recording_session_id'],
            pointer['conversation_id'],
        )
        if binding['requires_rollover']:
            return False
        existing = binding.get('conversation_snapshot')
        if existing is None:
            existing = await self.host.persistence.call(
                conversations_db.get_conversation,
                self.host.request.uid,
                binding['conversation_id'],
                read_site=FirestoreReadSite.LISTEN_CLIENT_ID_PROBE,
            )
        if existing:
            existing = await self._continuity_row(existing)
        if existing and not server_batch_capture_compatible(self.host, existing):
            return False
        if not existing or not resumable_continuation(
            existing,
            source=normalize_listen_source(self.host.request.source),
            device_id=self.host.client_device_context.client_device_id,
            arrival_at=self.clock(),
            timeout=self.host.conversation_creation_timeout,
            language=server_batch_continuation_language(self.host, existing),
        ):
            return False
        self.host.batch_record_capture = capture_snapshot(existing)
        if await self._close_if_unowned_batch_capture():
            return None
        self.host.recording_session_id = pointer['recording_session_id']
        if not await self._resume_writer(binding['conversation_id']) or not await self._claim_batch_producer(
            binding['conversation_id'], existing
        ):
            return False
        await self._persist_policy_and_arm_quiet_check(binding['conversation_id'])
        await self._switch_recording(binding['conversation_id'])
        self.host.recording_session_ids_by_conversation[binding['conversation_id']] = self.host.recording_session_id
        self._adopt_capture_timeline(binding['conversation_id'], (existing or {}).get('started_at'))
        if self.host.use_custom_stt and not existing.get('uses_custom_stt', False):
            await self.host.persistence.call(
                conversations_db.update_conversation,
                self.host.request.uid,
                binding['conversation_id'],
                {'uses_custom_stt': True},
            )
        await self.host.persistence.call(
            redis_db.set_in_progress_conversation_id, self.host.request.uid, binding['conversation_id']
        )
        await self._refresh_speakers(binding['conversation_id'])
        self.send_conversation_session(binding, self.host.recording_session_id)
        return True

    async def _recording_session_event(self, recording_session_id: str, conversation_id: str, phase: str):
        try:
            return await self.host.persistence.call(
                lifecycle_service.record_recording_session_event,
                self.host.request.uid,
                recording_session_id,
                conversation_id,
                phase,
            )
        except Exception:
            logger.exception(
                'recording session event persistence failed session=%s conversation=%s uid=%s',
                recording_session_id,
                conversation_id,
                self.host.request.uid,
            )
            return None

    def send_conversation_session(
        self, binding: dict[str, Any], recording_session_id: str, *, status: str = 'in_progress'
    ):
        self.host.send_event(
            ConversationSessionEvent(
                conversation_id=binding['conversation_id'],
                status=status,
                recording_session_id=recording_session_id,
                lifecycle_version=binding['lifecycle_version'],
                lifecycle_phase=binding['lifecycle_phase'],
                lifecycle_sequence=binding['lifecycle_sequence'],
            )
        )

    async def emit_recording_lifecycle_event(self, conversation_id: str, phase: str) -> None:
        recording_session_id = recording_session_id_for_lifecycle_event(
            self.host.recording_session_ids_by_conversation, conversation_id
        )
        if not recording_session_id:
            logger.warning('Suppressing lifecycle event without durable binding conversation=%s', conversation_id)
            return
        data = await self.host.persistence.call(
            conversations_db.get_conversation,
            self.host.request.uid,
            conversation_id,
            read_site=FirestoreReadSite.LISTEN_RECORDING_LIFECYCLE_EVENT,
        )
        if not data:
            return
        envelope = await self._recording_session_event(recording_session_id, conversation_id, phase)
        if envelope is None:
            return
        self.host.send_event(
            ConversationEvent(
                event_type='memory_created' if phase == 'completed' else 'memory_processing_started',
                memory=deserialize_conversation(data),
                messages=[] if phase == 'completed' else None,
                recording_session_id=envelope['recording_session_id'],
                conversation_id=envelope['conversation_id'],
                lifecycle_version=envelope['lifecycle_version'],
                lifecycle_phase=envelope['lifecycle_phase'],
                lifecycle_sequence=envelope['lifecycle_sequence'],
            )
        )

    def on_conversation_processed(self, conversation_id: str) -> None:
        self.host.spawn(
            self.emit_recording_lifecycle_event(conversation_id, 'completed'), name='recording_session_completed'
        )

    def _adopt_capture_timeline(self, conversation_id: str, started_at: Any) -> None:
        """Track the audio-timeline v2 origin for a conversation this session owns.

        A resumed conversation reuses its persisted ``started_at`` as the
        projection origin; that row is never admitted as v2 — the adopted
        origin carries ``pinnable=False`` so no later batch pins the v2 marker
        or rewrites ``started_at`` on it. A conversation created fresh by this
        session waits for its first accepted audio frame, which the receiver
        pins as the (pinnable) origin. A ``started_at`` that cannot be parsed
        (datetime, number, or ISO string) locks the row to legacy projection:
        it never falls through to a fresh pin.
        """
        state = getattr(self.host, 'state', None)
        if state is None or getattr(state, 'capture_timeline', None) is None:
            return
        if started_at is None:
            state.conversations_awaiting_capture_origin.add(conversation_id)
            return
        timestamp = persisted_started_seconds(started_at)
        if timestamp is None:
            state.conversations_legacy_locked.add(conversation_id)
            return
        state.conversation_capture_origins[conversation_id] = ConversationCaptureOrigin(timestamp, pinnable=False)

    def on_conversation_processing_started(self, conversation_id: str) -> None:
        self.host.spawn(
            self.emit_recording_lifecycle_event(conversation_id, 'processing'), name='recording_session_processing'
        )

    async def _refresh_speakers(self, conversation_id: str, **kwargs: Any) -> None:
        observation = getattr(getattr(self.host, 'speakers', None), 'diagnostics', None)
        previous = observation.current if observation else None
        try:
            await self.host.speakers.refresh_for_conversation(conversation_id, **kwargs)
        finally:
            # refresh closes the old generation before loading the successor.
            # Persist its frozen counts, including work after the early checkpoint.
            if previous is not None and previous.closed:
                await self._persist_speaker_diagnostics(previous.data['conversation'])

    async def _persist_speaker_diagnostics(self, conversation_id: str) -> None:
        observation = getattr(getattr(self.host, 'speakers', None), 'diagnostics', None)
        if observation is None:
            return
        snapshot = observation.boundary_snapshot(conversation_id)
        if snapshot:
            try:
                await self.host.persistence.call(
                    conversations_db.update_owner_recognition_diagnostics,
                    self.host.request.uid,
                    conversation_id,
                    snapshot,
                )
            except Exception:
                observation.flush_failed(snapshot)

    async def _notify_recording_close(self, conversation_id: str) -> None:
        if close_notify_enabled(self.host.request.uid):
            close_recording = getattr(self.host, 'request_recording_close', None)
            if close_recording is not None:
                try:
                    await close_recording(conversation_id)
                except Exception:
                    logger.warning('event=record_close_notify outcome=deferred')
                    record_fallback(
                        component='pusher',
                        from_mode='record_close_v2',
                        to_mode='deferred_record_close',
                        reason='unavailable',
                        outcome='degraded',
                        log=logger,
                    )

    async def _notify_finalization_close(self, conversation_id: str, finalization: dict[str, Any]) -> None:
        route = finalization['route']
        # Keep the negotiated close protocol authoritative for its cohort.
        if route == 'pusher' or not external_close_notice_enabled() or close_notify_enabled(self.host.request.uid):
            await self._notify_recording_close(conversation_id)
            return
        send_notice = getattr(self.host, 'send_external_finalization_notice', None)
        # Supply durable coordinates only for platform keys, for a pre-P0 peer.
        job_id = finalization['job_id'] if route in {'cloud_tasks', 'queued'} else None
        generation = finalization['dispatch_generation'] if job_id else None
        try:
            if send_notice is not None and await send_notice(conversation_id, job_id, generation):
                return
        except Exception:
            logger.warning('event=external_finalization_notice outcome=deferred')
        record_fallback(
            component='pusher',
            from_mode='external_finalization_notice',
            to_mode='deferred_record_close',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )

    async def schedule_finalization(self, conversation_id: str) -> bool:
        observation = getattr(getattr(self.host, 'speakers', None), 'diagnostics', None)
        if observation:
            observation.checkpoint(conversation_id, self.host.speakers.queue, self.host.speakers.tasks)
            await self._persist_speaker_diagnostics(conversation_id)
        byok_keys = dict(get_byok_keys() or {})
        if (
            not self.host.request_conversation_processing
            and not is_listen_finalization_dispatch_enabled()
            and not (self.listen_local_byok and byok_keys)
        ):
            logger.warning('Pusher unavailable; finalization remains queued conversation=%s', conversation_id)
            return False
        finalization = await self.host.persistence.call(
            lifecycle_service.request_finalization,
            self.host.request.uid,
            conversation_id,
            has_byok_keys=bool(byok_keys),
            client_kind=self.host.client_kind,
            listen_local_byok=self.listen_local_byok,
        )
        route = finalization['route']
        external_routes = {'cloud_tasks', 'queued', 'blocked_byok', 'listen_local'}
        if route == 'pusher' or route in external_routes:
            await self._notify_finalization_close(conversation_id, finalization)
        if route == 'pusher':
            if not self.host.request_conversation_processing:
                return False
            await self.host.request_conversation_processing(
                conversation_id,
                finalization['job_id'],
                finalization['dispatch_generation'],
                **({'background_rollover': True} if _background_rollover.get() and not byok_keys else {}),
            )
            self.on_conversation_processing_started(conversation_id)
            return True
        if route == 'listen_local':
            start_local_byok_finalization(
                self.host.request.uid,
                conversation_id,
                self.host.language,
                byok_keys,
                finalization['job_id'],
                finalization['dispatch_generation'],
                self.host.client_kind,
                self.host.state.shutdown_event,
                self.on_conversation_processed,
            )
        if route in external_routes:
            self.on_conversation_processing_started(conversation_id)
            return True
        status = finalization.get('status')
        if status not in {
            'missing',
            'no_content',
            'deferred',
            'completed',
            'dead_letter',
            'terminal',
            'duplicate_finalization',
            'already_finalizing',
            'restart_replays_state',
            'reprocess_requires_new_generation',
            'invalid_transition',
        }:
            status = 'other'
        logger.info('Listen finalization not admitted conversation=%s outcome=%s', conversation_id, status)
        return False

    def _should_report_no_audio_teardown(self) -> bool:
        """Multi-channel session (phone calls today) that never sent a first audio byte."""

        return bool(
            getattr(self.host, 'is_multi_channel', False)
            and getattr(self.host.state, 'first_audio_byte_timestamp', None) is None
        )

    async def process_conversation(self, conversation_id: str) -> bool:
        data = await self.host.persistence.call(
            conversations_db.get_conversation,
            self.host.request.uid,
            conversation_id,
            read_site=FirestoreReadSite.LISTEN_PROCESS_CONVERSATION,
        )
        if not data:
            logger.info('Listen finalization skipped conversation=%s outcome=missing', conversation_id)
            return False
        # Discarded empty generations are intentionally protected by the delete
        # transaction. Detect that refusal before its write/reread round trip.
        for guard in ('deleted', 'discarded', 'is_locked', 'deferred'):
            if data.get(guard):
                logger.info('Listen finalization skipped conversation=%s outcome=%s', conversation_id, guard)
                return False
        if server_batch_owned(data):
            producer = listen_reconnect.producer(data)
            if producer and producer.get('token') != self.batch_producer_token(conversation_id):
                return False
            # Commit the silence/partial-window tail before creating a batch obligation.
            data = await close_batch_archive(self.host, conversation_id, data)
            if not data:
                return False
            if server_batch_has_audio(data):
                return await self.schedule_finalization(conversation_id)
        if data.get('transcript_segments') or data.get('photos'):
            return await self.schedule_finalization(conversation_id)
        if server_batch_owned(data) and getattr(self.host.state, 'active', False) is True:
            # Rollover runs concurrently with receive_data. It cannot certify
            # no input while another first frame can still enter this generation.
            return False
        recording_session_id = recording_session_id_for_lifecycle_event(
            self.host.recording_session_ids_by_conversation, conversation_id
        )
        # Snapshot before the fenced delete: the outcome is only truthful if the
        # delete actually wins the race to content, so emit after `deleted`.
        was_no_audio_session = self._should_report_no_audio_teardown()
        deleted = await self.host.persistence.call(
            lifecycle_service.delete_empty_recording_conversation,
            self.host.request.uid,
            conversation_id,
            recording_session_id,
            **({'allow_empty_server_batch': True} if server_batch_owned(data) else {}),
        )
        if deleted:
            if was_no_audio_session:
                # A phone_call that stayed silent for its whole duration must be
                # distinguishable from a call that was never transcribed at all;
                # the empty-conversation deletion itself is unchanged.
                logger.warning(
                    'Listen session tore down with no audio received source=%s platform=%s',
                    self.host.request.source,
                    self.host.client_device_context.platform,
                )
                record_listen_audio_outcome(
                    source=self.host.request.source,
                    outcome='no_audio_teardown',
                    platform=self.host.client_device_context.platform,
                )
            return True
        latest = await self.host.persistence.call(
            conversations_db.get_conversation,
            self.host.request.uid,
            conversation_id,
            read_site=FirestoreReadSite.LISTEN_POST_DELETE_REREAD,
        )
        if latest and (latest.get('transcript_segments') or latest.get('has_content') or latest.get('photos')):
            return await self.schedule_finalization(conversation_id)
        logger.info('Listen finalization skipped conversation=%s outcome=empty_delete_refused', conversation_id)
        return False

    def _active_speaker_scope(self) -> Optional[str]:
        epoch = getattr(getattr(self.host, 'receiver', None), 'speaker_provider_epoch', None)
        return getattr(epoch, 'current_scope', None)

    async def _active_calendar_meeting(self) -> dict[str, Any] | None:
        now = self.clock()
        try:
            meetings = await self.host.persistence.call(
                calendar_db.get_meetings_in_time_range,
                self.host.request.uid,
                now - timedelta(minutes=2),
                now + timedelta(minutes=2),
            )
            candidates = []
            for meeting in meetings or []:
                await ingest_calendar(self, meeting)
                if meeting.get('calendar_source') == 'screen_activity':
                    continue
                start = persisted_started_seconds(meeting.get('start_time'))
                end = persisted_started_seconds(meeting.get('end_time'))
                duration = meeting.get('duration_minutes')
                if (
                    end is None
                    and start is not None
                    and isinstance(duration, (int, float))
                    and not isinstance(duration, bool)
                ):
                    end = start + duration * 60
                if meeting.get('id') and start is not None and end is not None and start <= now.timestamp() < end:
                    candidates.append((start, meeting))
            return max(candidates, key=lambda item: item[0])[1] if candidates else None
        except Exception as error:
            logger.warning('Live calendar lookup unavailable exception_type=%s', type(error).__name__)
            record_fallback(
                component='other',
                from_mode='calendar_continuity',
                to_mode='silence_boundary',
                reason='other',
                outcome='degraded',
                log=logger,
            )
            return None

    async def create_new_in_progress_conversation(
        self, *, rollover: bool = False, supersede: str | None = None
    ) -> bool | None:
        if not rollover:  # prepare runs before the socket tasks start.
            return await self._create_generation(None, rollover=False, supersede=None)
        # End, lifecycle and transcript rollover share the session binding as well as the recording ID.
        previous_id = supersede or self.host.state.current_conversation_id
        # Explicit rotations hold the lock through retargeting and failed-create cleanup.
        if self._rotation_task is not None and self._rotation_task is asyncio.current_task():
            return await self._create_generation(previous_id, rollover=rollover, supersede=supersede)
        async with self._supersede_lock:
            if self.host.state.current_conversation_id != previous_id:
                return False
            return await self._create_generation(previous_id, rollover=rollover, supersede=supersede)

    async def _create_generation(
        self, previous_id: str | None, *, rollover: bool, supersede: str | None
    ) -> bool | None:
        session = self.host.recording_session_id
        capture = getattr(self.host, 'batch_record_capture', None)
        wrapped = bool(supersede and self._rotation_task is asyncio.current_task())
        async with generation_cleanup(self, previous_id, wrapped=wrapped) as cleanup:
            for _ in range(GENERATION_ATTEMPTS):
                try:
                    return await self._try_generation(previous_id, cleanup, rollover=rollover, supersede=supersede)
                except _RetryGeneration:
                    self.host.recording_session_id = session
                    self.host.batch_record_capture = capture
                    rollover = True
            record_rotation('attempt_limit')
            if previous_id is None:
                raise WebSocketException(code=1013, reason='Recording unavailable; reconnect')
            raise RuntimeError('Recording generation attempt limit reached')

    async def _timed(self, step: str, work: Awaitable[Any]) -> Any:
        started = time.monotonic()
        try:
            return await work
        finally:
            self._split_seconds[step] = round(time.monotonic() - started, 1)

    async def _speaker_carry(self, carry_from: tuple[str, str] | None) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if not carry_from:
            return {}, None
        uid = self.host.request.uid
        cid, scope = carry_from
        try:
            previous = await self.host.persistence.call(
                conversations_db.get_conversation, uid, cid, read_site=FirestoreReadSite.LISTEN_CLIENT_ID_PROBE
            )
        except Exception as error:
            logger.warning('Speaker carry lookup failed type=%s', type(error).__name__)
            return {}, None
        if (
            not previous
            or previous.get('deleted')
            or previous.get('discarded')
            or previous.get('is_locked')
            or self._active_speaker_scope() != scope
        ):
            return {}, None
        return await self.host.persistence.call(recording_carry, uid, previous, scope), previous

    async def _try_generation(
        self, previous_id: str | None, cleanup: GenerationCleanup, *, rollover: bool, supersede: str | None
    ) -> bool | None:
        """A superseding rollover moves the origin pointer instead of resuming its current row."""
        request = self.host.request
        previous_recording_session_id = self.host.recording_session_id
        previous_batch_record_capture = getattr(self.host, 'batch_record_capture', None)
        carry_from: Optional[tuple[str, str]] = None
        if rollover:
            active_scope = self._active_speaker_scope()
            if previous_id and active_scope:
                carry_from = (previous_id, active_scope)
            continuation = None if supersede else await self._continuation()
            if continuation and (await self._resume_continuation(continuation)) is not False:
                return
        self.host.recording_session_id = select_recording_session_id(
            client_conversation_id=self.host.client_conversation_id,
            current_recording_session_id=self.host.recording_session_id,
            rollover=rollover,
            generated_id=str(uuid.uuid4()),
        )
        try:
            source = ConversationSource(request.source) if request.source else ConversationSource.omi
        except ValueError:
            logger.error('Invalid conversation source %s; using omi', request.source)
            source = ConversationSource.omi
        use_client_conversation_id = bool(self.host.client_conversation_id) and not rollover
        proposed_id = self.host.client_conversation_id if use_client_conversation_id else str(uuid.uuid4())
        opening = self.host.persistence.call(
            lifecycle_service.open_live_recording_session, request.uid, self.host.recording_session_id, proposed_id
        )
        meeting_task = carry_task = None
        if cleanup.deadline.when() is not None:
            # These lookups use the previous recording and the socket, never the new binding.
            # Join them inside the same deadline, including cancellation and binding refusal.
            try:
                async with asyncio.TaskGroup() as group:
                    meeting_task = group.create_task(self._timed('calendar', self._active_calendar_meeting()))
                    carry_task = group.create_task(self._timed('speakers', self._speaker_carry(carry_from)))
                    binding = await self._timed('binding', opening)
            except ExceptionGroup as failed:
                raise failed.exceptions[0]  # Its own type decides whether the socket closes, and names the cause.
        else:
            binding = await opening
        if binding['requires_rollover']:
            raise _RetryGeneration
        conversation_id = binding['conversation_id']
        self.host.recording_session_ids_by_conversation[conversation_id] = self.host.recording_session_id
        fresh = conversation_id == proposed_id and conversation_id != self.host.client_conversation_id
        if binding.get('conversation_snapshot_known'):
            # Even a proposed ID cannot authorize cleanup of a row the binding already found.
            existing = binding['conversation_snapshot']
        elif fresh:
            existing = None
        else:
            existing = await self.host.persistence.call(
                conversations_db.get_conversation,
                request.uid,
                conversation_id,
                read_site=FirestoreReadSite.LISTEN_CLIENT_ID_PROBE,
            )
        if existing:
            existing = await self._continuity_row(existing)
            action = decide_recording_session_reconnect_action(
                status=existing.get('status'),
                discarded=bool(existing.get('discarded')),
                in_progress_status=ConversationStatus.in_progress,
            )
            if action == RecordingSessionReconnectAction.resume_current and not existing.get('deleted'):
                if not server_batch_capture_compatible(self.host, existing):
                    raise _RetryGeneration
                if not self.host.is_multi_channel and not resumable_continuation(
                    existing,
                    source=normalize_listen_source(request.source),
                    device_id=self.host.client_device_context.client_device_id,
                    arrival_at=self.clock(),
                    timeout=self.host.conversation_creation_timeout,
                ):
                    if (
                        existing.get('source') == normalize_listen_source(request.source)
                        and existing.get('client_device_id') == self.host.client_device_context.client_device_id
                        and not any(
                            existing.get(key) for key in ('transcript_segments', 'photos', 'has_content', 'is_locked')
                        )
                    ):
                        await self._finalize_isolated(
                            self.process_conversation, conversation_id, stage='reconnect_rollover'
                        )
                    raise _RetryGeneration
                self.host.batch_record_capture = capture_snapshot(existing)
                if await self._close_if_unowned_batch_capture():
                    return
                cleanup.accept(conversation_id)
                if not await self._resume_writer(conversation_id) or not await self._claim_batch_producer(
                    conversation_id, existing
                ):
                    raise _RetryGeneration
                await self._persist_policy_and_arm_quiet_check(conversation_id)
                previous = self.host.state.current_conversation_id
                self.host.state.current_conversation_id = conversation_id
                if previous and previous != conversation_id and not supersede:
                    telemetry_call(self.host, 'recording_stt', 'leave', previous)
                self._adopt_capture_timeline(conversation_id, existing.get('started_at'))
                # Persist the custom-STT marker on resume so a conversation that
                # started under normal STT but continues under custom STT keeps
                # accurate provenance: once any session was custom-STT, the
                # conversation is marked as such.
                if self.host.use_custom_stt and not existing.get('uses_custom_stt', False):
                    await self.host.persistence.call(
                        conversations_db.update_conversation,
                        request.uid,
                        conversation_id,
                        {'uses_custom_stt': True},
                    )
                await self.host.persistence.call(redis_db.set_in_progress_conversation_id, request.uid, conversation_id)
                await self._refresh_speakers(conversation_id)
                self.send_conversation_session(binding, self.host.recording_session_id)
                return
            if existing.get('deleted') or action == RecordingSessionReconnectAction.suppress_discarded_and_rollover:
                raise _RetryGeneration
            self.send_conversation_session(binding, self.host.recording_session_id, status=str(existing.get('status')))
            if existing.get('status') == ConversationStatus.completed.value:
                self.on_conversation_processed(conversation_id)
            raise _RetryGeneration

        language, batch_options = server_batch_generation_request(self.host, previous_id)
        context = self.host.client_device_context
        external_data: dict[str, Any] = {
            'conversation_role': request.conversation_role,
            'recording_session_id': self.host.recording_session_id,
        }
        if self.host.client_conversation_id and (
            sync_lineage_resolve_enabled() or (listen_reconnect.enabled() and batch_options)
        ):
            # Every rollover generation names the client's recording, which the
            # phone also stamps on its WALs, so sync can find them all.
            external_data['recording_origin_id'] = self.host.client_conversation_id
        if getattr(request, 'screen_evidence_pass', False):
            external_data['screen_evidence_pass'] = True
        onboarding_session_id = resolve_onboarding_provenance_marker(self.host)
        if onboarding_session_id:
            # This marker reflects the backend's own onboarding-admission
            # decision; request.source and request.onboarding_mode are client
            # input and are intentionally not used as provenance.
            external_data['onboarding_session_id'] = onboarding_session_id
        meeting = meeting_task.result() if meeting_task else await self._active_calendar_meeting()
        if meeting and meeting.get('calendar_event_id') and meeting['calendar_event_id'] != 'screen-activity':
            external_data['calendar_meeting_context'] = {
                key: meeting[key]
                for key in ('calendar_event_id', 'calendar_source', 'start_time', 'end_time', 'duration_minutes')
                if key in meeting
            }
            # Finalization parses the stamp as CalendarMeetingContext even when
            # its window means continuity hydration has nothing left to fetch.
            external_data['calendar_meeting_context']['title'] = meeting.get('title') or ''
        conversation = Conversation(
            id=conversation_id,
            created_at=self.clock(),
            started_at=self.clock(),
            finished_at=self.clock(),
            structured=Structured(),
            language=language,
            transcript_segments=[],
            photos=[],
            status=ConversationStatus.in_progress,
            source=source,
            private_cloud_sync_enabled=self.host.private_cloud_sync_enabled,
            uses_custom_stt=self.host.use_custom_stt,
            call_id=request.call_id if self.host.is_multi_channel else None,
            client_device_id=context.client_device_id,
            client_platform=context.platform,
            external_data=external_data,
            geolocation=request.geolocation,
        )
        carry, automatic_donor = carry_task.result() if carry_task else await self._speaker_carry(carry_from)
        if carry_from and self._active_speaker_scope() != carry_from[1]:
            carry, automatic_donor = {}, None
        # The modeled field's None default is omitted, never stamped:
        # persist is merge=True, so a dumped None would become an
        # explicit Firestore key on every fresh recording.
        payload = omit_null_processing_state(conversation.model_dump())
        if carry:
            payload['manual_speaker_assignments'] = carry
        idempotent_create = conversation_id == self.host.client_conversation_id
        archive = self._writer_archive()
        if archive is not None:
            archive.seed_writer(payload)
        write = self.host.persistence.call(
            lifecycle_service.create_in_progress_conversation,
            request.uid,
            payload,
            idempotent=idempotent_create,
            # The successor of a ``recording`` row continues that capture; any other row stays on its own intake.
            **({'v3_continuation': True} if supersede and self._supersede_continues_v3 else {}),
            **batch_options,
        )
        if fresh:
            write = cleanup.create(conversation_id, self.host.recording_session_id, write)
        created = await (self._timed('create', write) if meeting_task else write)
        if created or not idempotent_create:
            self.host.batch_record_capture = capture_snapshot(payload)
        else:
            if not await self._resume_writer(conversation_id):
                raise _RetryGeneration
            # An idempotent hit: another writer created this client id between the
            # probe above and this create. Snapshot the stored row like the resume
            # paths do; pinning None would hold a batch-owned recording ineligible.
            stored = await self.host.persistence.call(
                conversations_db.get_conversation,
                request.uid,
                conversation_id,
                read_site=FirestoreReadSite.LISTEN_CLIENT_ID_PROBE,
            )
            self.host.batch_record_capture = capture_snapshot(stored) if stored else None
        if await self._close_if_unowned_batch_capture():
            return
        if not server_batch_capture_compatible(self.host, self.host.batch_record_capture or {}):
            raise _RetryGeneration
        pointer_required = bool(supersede and self.host.client_conversation_id and not self.host.is_multi_channel)
        if pointer_required:
            # Admission ends the time limit. The create remains ours until publication.
            cleanup.deadline.reschedule(None)
        else:
            cleanup.accept(conversation_id)
            if supersede and fresh and created and self._rotation_task is asyncio.current_task():
                self._rotation_successor = conversation_id
        if rollover and not supersede:
            proposed = {'conversation_id': conversation_id, 'recording_session_id': self.host.recording_session_id}
            adopted = await self._continuation(proposed)
            if adopted and adopted != proposed:
                resumed = await self._resume_continuation(adopted)
                if resumed is None:
                    return
                if resumed:
                    if fresh and created:
                        await discard(self, conversation_id, proposed['recording_session_id'], wait=False)
                    return
        if not pointer_required:
            await self.host.persistence.call(redis_db.set_in_progress_conversation_id, request.uid, conversation_id)
        if source == ConversationSource.desktop and meeting:
            await self.host.persistence.call(redis_db.set_conversation_meeting_id, conversation_id, meeting['id'])
        if not await self._claim_batch_producer(conversation_id, {**payload, **(self.host.batch_record_capture or {})}):
            logger.warning('event=listen_batch_reconnect code=1013 reason=ownership_changed')
            raise WebSocketException(code=1013, reason='Recording ownership changed; retry')
        await self._persist_policy_and_arm_quiet_check(conversation_id)
        if pointer_required:
            proposed = {
                'conversation_id': conversation_id,
                'recording_session_id': self.host.recording_session_id,
            }
            own_ids = list(self.host.recording_session_ids_by_conversation)[-16:]
            self._rotation_pointer_attempted = True

            async def move():
                try:
                    return await self.host.persistence.call(
                        supersede_live_continuation,
                        request.uid,
                        self.host.client_conversation_id,
                        previous_id=supersede,
                        proposed=proposed,
                        own_ids=own_ids,
                    )
                except asyncio.CancelledError:
                    # The transaction can still commit after the socket leaves.
                    cleanup.accept(conversation_id)
                    raise

            moved = None
            write_failed = False
            try:
                moved = await move()
            except Exception as error:
                write_failed = True
                record_rotation('pointer_failed')
                logger.warning('event=v3_recording_rotation continuation=pointer_failed type=%s', type(error).__name__)
                # The transaction is idempotent for this socket's successor, so retry once
                # before treating a transport error as an unresolved pointer move.
                try:
                    moved = await move()
                except Exception as retry_error:
                    logger.warning(
                        'event=v3_recording_rotation continuation=pointer_retry_failed type=%s',
                        type(retry_error).__name__,
                    )

            if moved == 'other_owner':
                record_rotation('other_owner')
                logger.warning('event=v3_recording_rotation continuation=other_owner')
            confirmed = moved == 'moved'
            known_not_moved = False
            if not confirmed:
                # Read only the origin pointer: admission can adopt a proposed continuation and
                # would overwrite a competing generation after an explicit other_owner result.
                try:
                    persisted = await self.host.persistence.call(
                        read_live_continuation_pointer,
                        request.uid,
                        self.host.client_conversation_id,
                    )
                    confirmed = persisted == proposed
                    known_not_moved = not persisted or persisted['conversation_id'] != conversation_id
                except asyncio.CancelledError:
                    if write_failed:
                        cleanup.accept(conversation_id)
                    raise
                except Exception as read_error:
                    logger.warning(
                        'event=v3_recording_rotation continuation=pointer_readback_failed type=%s',
                        type(read_error).__name__,
                    )

            if not known_not_moved:
                cleanup.accept(conversation_id)
            if not confirmed:
                self.host.recording_session_id = previous_recording_session_id
                self.host.batch_record_capture = previous_batch_record_capture
                self._rotation_pointer_uncertain = not known_not_moved
                if not write_failed:
                    record_rotation('pointer_failed')
                    logger.warning(
                        'event=v3_recording_rotation continuation=not_confirmed outcome=%s',
                        'not_moved' if known_not_moved else 'unknown',
                    )
                return False if known_not_moved else None
            self._rotation_pointer_confirmed = True
        elif supersede:
            # No origin continuation exists for multi-channel or anonymous sessions.
            self._rotation_pointer_confirmed = True

        # Switch only after the continuation transaction or its readback confirms the successor.
        if rollover and self.host.state.current_conversation_id != previous_id:
            await self._clear_failed_successor(
                self.host.state.current_conversation_id,
                {conversation_id: self.host.recording_session_id} if fresh and created else {},
                RuntimeError('Recording changed during creation'),
            )
            return False
        await self._switch_recording(conversation_id, rotating=bool(supersede))
        if pointer_required:
            await self.host.persistence.call(redis_db.set_in_progress_conversation_id, request.uid, conversation_id)
        # Fresh v2 generation: the origin is pinned by the receiver at the
        # first accepted audio frame associated with this conversation.
        self._adopt_capture_timeline(conversation_id, None)
        if rollover:
            carried_ids: set[int] = set()
            for key in carry.get('speakers') or {}:
                try:
                    carried_ids.add(int(key))
                except (TypeError, ValueError):
                    continue
            note_carry = getattr(self.host.speakers, 'note_rollover_carry', None)
            if note_carry is not None:
                note_carry(carried_ids)
        await self._refresh_speakers(
            conversation_id,
            owner_carry_scope=carry_from[1] if automatic_donor and carry_from else None,
            owner_carry_donor=automatic_donor,
        )
        self.send_conversation_session(binding, self.host.recording_session_id)
        return True if pointer_required else None

    async def rollover_unwritable_conversation(self, *, v3_recording: bool = False) -> None:
        """Leave a row that can take no more speech (full, refused or undecodable), then finalize it normally.

        Once a rollover or reconnect has moved the origin's live pointer onto this row, an ordinary
        rollover resumes it: the row is recent, only unwritable. So the pointer is superseded first.
        The ordinary rollover remains for an origin without a pointer, or one another socket has moved.
        This also covers multi-channel sessions, which have no lifecycle sweep.
        Finalization outlives socket teardown and cannot block the persist loop.
        """
        previous_id = self.host.state.current_conversation_id
        try:
            if previous_id and self.host.client_conversation_id and not self.host.is_multi_channel:
                await self._supersede_recording(previous_id, v3_continuation=v3_recording)
            if self.host.state.current_conversation_id == previous_id:
                await self.create_new_in_progress_conversation(rollover=True)
        finally:
            if previous_id and self.host.state.current_conversation_id != previous_id:
                start_background_task(
                    self._finalize_isolated(self.process_conversation, previous_id, stage='unwritable_rollover'),
                    name='listen_unwritable_finalization',
                )

    async def prepare(self) -> Optional[str]:
        if self.host.is_multi_channel:
            await self.create_new_in_progress_conversation()
            return None
        if self.host.client_conversation_id:
            await self.create_new_in_progress_conversation()
            return None
        if self.host.request.onboarding_mode and self.host.onboarding_admitted:
            # A speech-profile recording (onboarding step or Settings redo) is its
            # own conversation. Attaching to a still-open one from a previous
            # attempt makes combine_segments() merge the new speech into that
            # conversation's last segment, and the client then shows the words
            # from last time as soon as the user starts talking again.
            # Admission, not the raw request flag, owns this decision: the
            # runtime refuses onboarding provenance for completed accounts, and
            # an unadmitted onboarding claim must keep the ordinary session's
            # existing-conversation behavior instead of dodging it.
            await self.create_new_in_progress_conversation()
            return None
        if hasattr(self.host, '_policy_resume_candidate'):
            existing = self.host._policy_resume_candidate
            del self.host._policy_resume_candidate
        else:
            existing = await self.host.persistence.call(conversation_to_resume, self.host.request.uid)
        if not existing:
            await self.create_new_in_progress_conversation()
            return None
        if not server_batch_capture_compatible(self.host, existing):
            await self.create_new_in_progress_conversation(rollover=True)
            return None
        existing_source = existing.get('source')
        if hasattr(existing_source, 'value'):
            existing_source = existing_source.value
        # Cross-source sockets (pendant + web meeting) must not share one conversation (#5388).
        if not should_attach_to_existing_in_progress(
            existing_source=existing_source if isinstance(existing_source, str) else None,
            request_source=self.host.request.source,
        ):
            await self.create_new_in_progress_conversation()
            return None
        if (
            any(existing.get(key) for key in ('deleted', 'discarded', 'is_locked'))
            or existing.get('client_device_id') != self.host.client_device_context.client_device_id
        ):
            await self.create_new_in_progress_conversation()
            return None
        existing = await self._continuity_row(existing)
        finished_at = speech_clock(self.host.request.uid, existing) or self.clock()
        seconds = (self.clock() - finished_at).total_seconds()
        if (
            decide_existing_conversation_action(
                seconds_since_last_segment=seconds,
                conversation_creation_timeout=continuation_timeout(existing, self.host.conversation_creation_timeout),
            )
            == ConversationLifecycleAction.process_and_create_new
        ):
            # This runs before STT initialization: an outage cannot indefinitely
            # defer empty-generation cleanup. The transaction still lets content win.
            if not (existing.get('transcript_segments') or existing.get('photos') or existing.get('has_content')):
                await self._finalize_isolated(self.process_conversation, existing['id'], stage='prepare_rollover')
            await self.create_new_in_progress_conversation()
            return existing['id']
        binding = await self.host.persistence.call(
            lifecycle_service.open_live_recording_session,
            self.host.request.uid,
            self.host.recording_session_id,
            existing['id'],
        )
        if binding['requires_rollover']:
            await self.create_new_in_progress_conversation(rollover=True)
            return None
        if binding.get('conversation_snapshot_known'):
            current = binding.get('conversation_snapshot')
            if (
                not current
                or current.get('status') != ConversationStatus.in_progress.value
                or any(current.get(key) for key in ('deleted', 'discarded', 'is_locked'))
            ):
                await self.create_new_in_progress_conversation(rollover=True)
                return None
            existing = current
        if not server_batch_capture_compatible(self.host, existing):
            await self.create_new_in_progress_conversation(rollover=True)
            return None
        # STT initializes after prepare and selects a provider from the capture we adopt here.
        self.host.batch_record_capture = capture_snapshot(existing)
        if not await self._resume_writer(existing['id']) or not await self._claim_batch_producer(
            existing['id'], existing
        ):
            await self.create_new_in_progress_conversation(rollover=True)
            return None
        await self._persist_policy_and_arm_quiet_check(existing['id'])
        self.host.state.current_conversation_id = existing['id']
        self.host.recording_session_ids_by_conversation[existing['id']] = self.host.recording_session_id
        self._adopt_capture_timeline(existing['id'], existing.get('started_at'))
        self.send_conversation_session(binding, self.host.recording_session_id)
        return None

    async def process_pending(self, timed_out_id: Optional[str]) -> None:
        # Interruptible delay, not a polling loop. An early wake means the session is shutting
        # down, which is precisely when the timed-out conversation and anything still stuck in
        # `processing` must be finalized, so the wake shortens the wait instead of skipping the
        # work. Returning here dropped both (pre-split this was an unconditional sleep).
        await self.host.wait(7)
        if timed_out_id:
            await self._finalize_isolated(self.process_conversation, timed_out_id, stage='timed_out')
        processing = await self.host.persistence.call(
            conversations_db.get_processing_conversations, self.host.request.uid
        )
        for conversation in processing or []:
            await self._finalize_isolated(self.schedule_finalization, conversation['id'], stage='processing')
        await self.recover_stale_in_progress()

    async def _finalize_isolated(
        self, finalize: Callable[[str], Awaitable[bool]], conversation_id: str, *, stage: str
    ) -> bool:
        """Finalize one earlier conversation without letting its failure end the live session.

        process_pending runs as a supervised finite task, so an exception escaping it is a
        supervisor crash that tears down the socket. A conversation whose finalization write
        fails every time (a document already at Firestore's 1 MiB limit) was retried by each
        reconnect and ended each session seconds after it started, so the client reconnected
        in a loop and its live transcription never ran. A transient failure (contention, an
        expired transaction) keeps the row's status for the next session's sweep; unrelated rows
        in the same sweep still run. A rejection at the 1 MiB ceiling is permanent, so that row
        goes to ``_close_oversized`` instead of being retried by every reconnect.
        """
        outcome = 'not_admitted'
        token = _background_rollover.set(stage in {'lifecycle_rollover', 'timed_out'})
        try:
            if await finalize(conversation_id):
                outcome = 'accepted'
                return True
        except asyncio.CancelledError:
            outcome = 'cancelled'
            raise
        except Exception as error:
            outcome = 'error'
            failure = classify_finalization_failure(error, conversation_id)
            if failure.conversation_at_size_limit:
                outcome = 'oversized_close_attempted'
                return await self._close_oversized(conversation_id, stage=stage)
            # Bounded tokens, never the message: Firestore names the rejected
            # document by its path, which carries the uid.
            logger.error(
                'Listen pending finalization failed stage=%s conversation=%s type=%s reason=%s document=%s',
                stage,
                conversation_id,
                type(error).__name__,
                failure.reason,
                failure.document,
            )
        finally:
            _background_rollover.reset(token)
            if stage == 'stale_in_progress':
                record_stale_recovery_outcome(outcome)
                logger.info('Listen stale recovery outcome=%s conversation=%s', outcome, conversation_id)

        return False

    async def _close_oversized(self, conversation_id: str, *, stage: str) -> bool:
        """Terminalize a row whose finalization can never commit because it is at the 1 MiB ceiling.

        Retrying is pointless (the binding write grows the document) and the row
        would stay ``in_progress``, invisible to the user, while every reconnect
        retried it. The lifecycle owner closes it as a kept, completed
        conversation with its transcript intact; its own fences decide, and any
        refusal leaves the row exactly as it was.
        """
        try:
            outcome = await self.host.persistence.call(
                lifecycle_service.close_oversized_in_progress_conversation,
                self.host.request.uid,
                conversation_id,
                quiet_for=timedelta(seconds=STALE_IN_PROGRESS_RECOVERY_AGE_SECONDS),
            )
        except Exception as error:
            logger.error(
                'Listen oversized conversation close failed stage=%s conversation=%s type=%s reason=%s',
                stage,
                conversation_id,
                type(error).__name__,
                classify_finalization_failure(error, conversation_id).reason,
            )
            return False
        logger.warning(
            'Listen pending finalization hit the document size limit stage=%s conversation=%s close=%s',
            stage,
            conversation_id,
            outcome,
        )
        if outcome != 'closed':
            return False
        record_fallback(
            component='conversation_finalization',
            from_mode='listen_finalization',
            to_mode='oversized_terminal',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        self.on_conversation_processed(conversation_id)
        return True

    async def recover_stale_in_progress(self) -> None:
        """Recover one durable page; refusals never pin the reconnect queue."""
        if os.getenv('STALE_IN_PROGRESS_RECOVERY_ENABLED', 'true').strip().lower() in {'0', 'false', 'off'}:
            return
        try:
            stale = await self.host.persistence.call(
                get_stale_recovery_page,
                self.host.request.uid,
                cutoff=self.clock() - timedelta(seconds=STALE_IN_PROGRESS_RECOVERY_AGE_SECONDS),
            )
        except Exception as error:
            # Recovery failure must not become a supervised-task socket crash.
            logger.warning('Listen stale recovery scan failed type=%s', type(error).__name__)
            return
        for conversation in stale or []:
            if conversation['id'] == self.host.state.current_conversation_id:
                record_stale_recovery_outcome('current_session')
                logger.info('Listen stale recovery outcome=current_session conversation=%s', conversation['id'])
                continue
            await self._finalize_isolated(self.process_conversation, conversation['id'], stage='stale_in_progress')

    def _skipped_for_producer(self, conversation: dict[str, Any]) -> bool:
        if not listen_reconnect.producer(conversation):
            return False
        row_id = str(conversation.get('id'))
        if row_id not in self._producer_skips and recording_rotation_enabled(self.host.request.uid):
            self._producer_skips[row_id] = None
            while len(self._producer_skips) > 64:
                self._producer_skips.pop(next(iter(self._producer_skips)))
            record_rotation('skipped_producer')
        return True

    def _v3_rotation_due(self, conversation: dict[str, Any]) -> bool:
        """A v3 recording does not define a conversation, so a long one seals at a pause.

        Its transcript, and the conversation derived from it, then appear during the capture.
        Legacy rows are one conversation per recording and never rotate.
        """
        if (
            conversation.get('recording') is not True
            or not server_batch_owned(conversation)
            or getattr(self.host.request, 'onboarding_mode', False)
            or getattr(self.host.state, 'finalization_reason', None)
            # A reconnect-protocol producer would fence the seal retries and stale recovery of an orphan.
            or self._skipped_for_producer(conversation)
            or self.host.state.last_audio_received_time is None
            or (self._rotation_retry_at is not None and self.clock() < self._rotation_retry_at)
            or not recording_rotation_enabled(self.host.request.uid)
        ):
            return False
        min_age, max_age = rotation_seconds()
        return rotation_due(
            getattr(getattr(self.host, 'receiver', None), 'speech_clock', None),
            utc(conversation.get('created_at')),
            self.clock().timestamp(),
            min_age=min_age,
            pause=v3_policy.ROTATION_PAUSE_SECONDS,
            max_age=max_age,
        )

    async def _rotate_recording(self, previous_id: str, *, timeout_rollover: bool = False) -> None:
        """Move live audio to a successor first, then seal the previous recording.

        The order of rollover_unwritable_conversation: once the binding switches, the
        archive retargets any frame still addressed to the previous id, so its custody is final
        before it seals. A failed successor keeps the current recording and backs off.
        """
        await self.host.transcripts.flush_speaker_assignments(previous_id)
        if not await self._supersede_recording(previous_id, bounded=True):
            return
        self._unsealed_rotations[previous_id] = _PendingSeal(self.clock(), timeout_rollover)
        self._rotation_retry_at = None
        await self._seal_rotated()

    async def _supersede_recording(
        self, previous_id: str, *, v3_continuation: bool = True, bounded: bool = False
    ) -> bool:
        """Switch to a successor and retarget late audio; False when this call did not switch."""
        async with self._supersede_lock:
            if self.host.state.current_conversation_id != previous_id:
                return False
            self._rotation_task = asyncio.current_task()
            self._rotation_bounded = bounded
            try:
                return await self._supersede_recording_locked(previous_id, v3_continuation=v3_continuation)
            finally:
                self._rotation_task = None

    async def _supersede_recording_locked(self, previous_id: str, *, v3_continuation: bool) -> bool:
        self._supersede_continues_v3 = v3_continuation
        self._rotation_successor = None
        previous_session = self.host.recording_session_id
        previous_capture = getattr(self.host, 'batch_record_capture', None)
        bindings = dict(getattr(self.host, 'recording_session_ids_by_conversation', {}))
        failed: BaseException | None = None
        self._rotation_pointer_confirmed = False
        self._rotation_pointer_attempted = False
        self._rotation_pointer_uncertain = False
        self._split_seconds = {}
        try:
            await self.create_new_in_progress_conversation(rollover=True, supersede=previous_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            failed = error
            logger.warning(
                'event=v3_recording_rotation outcome=create_failed type=%s seconds=%s',
                type(error).__name__,
                self._split_seconds,
            )
        successor = self.host.state.current_conversation_id
        if not self._rotation_pointer_confirmed:
            # Never infer success from an in-memory id change. A failed or ambiguous pointer write
            # leaves the old row unsealed until a later attempt confirms the pointer.
            current = getattr(self.host, 'recording_session_ids_by_conversation', {})
            strays = {cid: sid for cid, sid in current.items() if cid not in bindings and cid != previous_id}
            self.host.state.current_conversation_id = previous_id
            self.host.recording_session_id = previous_session
            self.host.batch_record_capture = previous_capture
            if not self._rotation_pointer_uncertain:
                if hasattr(self.host, 'recording_session_ids_by_conversation'):
                    current.clear()
                    current.update(bindings)
                # A pointer split only publishes to Redis after the move. Never overwrite its winner.
                if strays and not self._rotation_pointer_attempted:
                    await self._clear_failed_successor(
                        previous_id,
                        {cid: sid for cid, sid in strays.items() if cid == self._rotation_successor},
                        failed or RuntimeError('continuation pointer was not moved'),
                    )
            self._rotation_retry_at = self.clock() + timedelta(seconds=ROTATION_RETRY_SECONDS)
            if not self._rotation_pointer_attempted:
                record_rotation('create_failed' if failed is not None else 'same_row')
            if isinstance(failed, WebSocketException):
                raise failed  # ownership changed or the producer-token cap: close like any other create
            return False

        if not successor or successor == previous_id:
            # A confirmed pointer with no local successor is an invariant failure; keep the old
            # recording live and let stale recovery reconcile it instead of sealing it here.
            self._rotation_retry_at = self.clock() + timedelta(seconds=ROTATION_RETRY_SECONDS)
            record_rotation('same_row')
            return False

        archive = getattr(getattr(self.host, 'receiver', None), 'raw_archive', None)
        if archive is not None:
            await archive.retarget(previous_id, successor)
        return True

    async def _clear_failed_successor(self, previous_id: str, strays: dict[str, str], failed: BaseException) -> None:
        """Restore Redis and retire only a confirmed create that passed the capture check."""
        uid = self.host.request.uid
        try:
            if not isinstance(failed, WebSocketException):  # ownership loss: another socket owns Redis now
                await self.host.persistence.call(redis_db.set_in_progress_conversation_id, uid, previous_id)
        except Exception as error:
            logger.warning('event=v3_recording_rotation outcome=redis_restore_failed type=%s', type(error).__name__)
        finally:
            for cid, sid in strays.items():
                await discard(self, cid, sid)

    async def _seal_rotated(self, *, final: bool = False) -> None:
        """Seal retired recordings until a seal is admitted, with bounded backoff.

        Token-free rotations can hand off to stale recovery after ROTATION_SEAL_ATTEMPTS.
        A reconnect producer fences that recovery, so keep retrying its seal while connected.
        """
        archive = getattr(getattr(self.host, 'receiver', None), 'raw_archive', None)
        for conversation_id, pending in list(self._unsealed_rotations.items()):
            if not final and self.clock() < pending.due:
                continue
            sealed = False
            try:
                if archive is not None:
                    await archive.finish_recording(conversation_id)
                if pending.timeout_rollover:
                    sealed = await self._finalize_isolated(
                        self.process_conversation, conversation_id, stage='lifecycle_rollover'
                    )
                else:
                    sealed = await self._seal_rotated_recording(conversation_id)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                record_rotation('seal_failed')
                logger.warning('event=v3_recording_rotation outcome=seal_failed type=%s', type(error).__name__)
            if sealed:
                self._unsealed_rotations.pop(conversation_id, None)
                self._batch_producer_tokens.pop(conversation_id, None)
                # Quiet server-batch rollovers seal here even with v3 duration rotation disabled.
                if not pending.timeout_rollover:
                    record_rotation('rotated')
                if (cohort := getattr(getattr(self.host, 'receiver', None), 'edge_vad_cohort', None)) is not None:
                    VAD_ROTATIONS.labels(cohort).inc()
                continue
            pending.attempts += 1
            owned_timeout = pending.timeout_rollover and self.batch_producer_token(conversation_id) is not None
            if final or (pending.attempts >= ROTATION_SEAL_ATTEMPTS and not owned_timeout):
                self._unsealed_rotations.pop(conversation_id, None)
                # Teardown still calls archive.close() and needs the token to retry a failed drain.
                if not owned_timeout:
                    self._batch_producer_tokens.pop(conversation_id, None)
                record_rotation('handed_off')
                continue
            record_rotation('seal_retry')
            backoff = min(pending.attempts, ROTATION_SEAL_ATTEMPTS - 1)
            pending.due = self.clock() + timedelta(seconds=ROTATION_SEAL_BACKOFF_SECONDS * 2 ** (backoff - 1))

    async def drain_rotations(self) -> None:
        """Teardown: one last seal attempt for every retired recording; the rest wait for stale recovery."""
        if self._unsealed_rotations:
            await self._seal_rotated(final=True)

    async def _seal_rotated_recording(self, conversation_id: str) -> bool:
        # The stamp tells the v3 builder a successor follows within this cap (database/conversations_v3.py).
        await self.host.persistence.call(
            conversations_db.update_conversation,
            self.host.request.uid,
            conversation_id,
            {v3_policy.ROTATION_CAP_FIELD: rotation_seconds()[1]},
        )
        return await self.process_conversation(conversation_id)

    async def lifecycle_loop(self) -> None:
        while self.host.state.active:
            if await self.host.wait(5):
                break
            if self._unsealed_rotations:
                await self._seal_rotated()
            conversation_id = self.host.state.current_conversation_id
            if not conversation_id:
                continue
            await poll_calendar(self)
            if not await self._lifecycle_iteration(conversation_id):
                return

    async def _read_lifecycle_row(self, conversation_id: str, site: FirestoreReadSite) -> dict[str, Any] | None:
        return await self.host.persistence.call(
            conversations_db.get_conversation, self.host.request.uid, conversation_id, read_site=site
        )

    async def _lifecycle_iteration(self, conversation_id: str) -> bool:
        """One lifecycle check; False closes the socket. See routers/listen/lifecycle_epoch.py (SCA-6366)."""
        mode = epoch_config.mode()
        if mode == epoch_config.OFF:
            self._epoch = None
            row = await self._read_lifecycle_row(conversation_id, FirestoreReadSite.LISTEN_LIFECYCLE_POLL)
            return await self._lifecycle_act(conversation_id, await self._lifecycle_plan(conversation_id, row))
        observation = await self.host.persistence.call(conversation_epoch.tick, self.host.request.uid, conversation_id)
        now = self.clock()
        if mode == epoch_config.SHADOW:
            # The poll stays authoritative; the epoch decision is only compared with it.
            row = await self._read_lifecycle_row(conversation_id, FirestoreReadSite.LISTEN_LIFECYCLE_POLL)
            late = None
            if lifecycle_epoch.shadow_needs_late_observation(self._epoch, conversation_id, observation, now, row):
                late = await self.host.persistence.call(
                    conversation_epoch.observe, self.host.request.uid, conversation_id
                )
            self._epoch = lifecycle_epoch.shadow_step(self._epoch, conversation_id, observation, now, row, late)
            return await self._lifecycle_act(conversation_id, await self._lifecycle_plan(conversation_id, row))
        reason = lifecycle_epoch.reread_reason(self._epoch, conversation_id, observation, now)
        renewed: bool | None = None
        if reason is None and self._epoch is not None:
            plan = await self._lifecycle_plan(conversation_id, self._epoch.row, hydrated=True)
            if plan.action is None:
                return True
            # Confirm before acting: a stale cache may delay an action, never cause one.
            reason, renewed = 'confirm', plan.renewed
        record_epoch_reread(epoch_config.ON, reason or 'bind')
        row = await self._read_lifecycle_row(conversation_id, _EPOCH_READ_SITES.get(reason or 'bind', _EPOCH_REREAD))
        plan = await self._lifecycle_plan(conversation_id, row, renewed=renewed)
        lifecycle_epoch.served_change(self._epoch, conversation_id, reason or 'bind', plan.row)
        self._epoch = lifecycle_epoch.bound(conversation_id, observation, now, plan.row)
        return await self._lifecycle_act(conversation_id, plan)

    async def _lifecycle_plan(
        self,
        conversation_id: str,
        conversation: dict[str, Any] | None,
        *,
        hydrated: bool = False,
        renewed: bool | None = None,
    ) -> '_LifecyclePlan':
        """Decide on one row. Only producer renewal and calendar hydration write here."""
        if not conversation:
            return _LifecyclePlan('rollover', None)
        producer = listen_reconnect.producer(conversation)
        token = self.batch_producer_token(conversation_id)
        if token and producer.get('token') != token:
            return _LifecyclePlan('close', conversation, renewed)
        if token and listen_producer_wait.open_request(producer, self.clock()) is not None:
            return _LifecyclePlan('answer', conversation, renewed)
        if token and conversation.get('status') == ConversationStatus.in_progress:
            if renewed is None:
                renewed = await self._renew_batch_producer(conversation_id)
            if not renewed:
                return _LifecyclePlan('close', conversation, renewed)
        # Cloud Tasks has no socket callback. Observe its durable
        # boundary before calendar/occasion holds or successor awaits.
        notify_close = conversation.get('status') != ConversationStatus.in_progress
        if not hydrated:
            conversation = await self._continuity_row(conversation)
        finished_at = speech_clock(self.host.request.uid, conversation) or self.clock()
        if server_batch_owned(conversation) and self.host.state.last_audio_received_time is not None:
            # Batch-only audio never pauses through silence; quiet counts from speech when we can hear it.
            quiet_from = quiet_since(
                getattr(getattr(self.host, 'receiver', None), 'speech_clock', None),
                utc(conversation.get('created_at')),
                self.clock().timestamp(),
            )
            if quiet_from is None:
                quiet_from = self.host.state.last_audio_received_time
            finished_at = max(finished_at, datetime.fromtimestamp(quiet_from, timezone.utc))
        # A live batch row's stored recorded_end is its creation; a calendar window counts from speech.
        timed_row = dict(conversation, recorded_end=finished_at) if server_batch_owned(conversation) else conversation
        action = decide_lifecycle_action(
            conversation_exists=True,
            status=conversation.get('status'),
            in_progress_status=ConversationStatus.in_progress,
            seconds_since_last_update=(self.clock() - finished_at).total_seconds(),
            conversation_creation_timeout=continuation_timeout(timed_row, self.host.conversation_creation_timeout),
        )
        external_data = conversation.get('external_data')
        if isinstance(external_data, dict) and (context := external_data.get('calendar_meeting_context')):
            await self.host.persistence.call(ingest_context, self.host.request.uid, context)
        if (
            producer
            and (edge := listen_reconnect.utc(producer.get('boundary_at'))) is not None
            and self.clock() >= edge
        ):
            action = ConversationLifecycleAction.process_and_create_new
        if action == ConversationLifecycleAction.continue_current:
            rotate = self._v3_rotation_due(conversation)
            return _LifecyclePlan('rotate' if rotate else None, conversation, renewed, notify_close)
        return _LifecyclePlan(action, conversation, renewed, notify_close)

    async def _lifecycle_act(self, conversation_id: str, plan: '_LifecyclePlan') -> bool:
        background_stt = getattr(getattr(self.host, 'receiver', None), 'background_stt', None)
        if background_stt is not None:
            background_stt.note_coverage(conversation_id, plan.row if plan.action is None else None)
        if plan.action == 'close':
            self.host.state.active = False
            logger.warning('event=listen_batch_reconnect code=1013 reason=producer_fenced')
            self.host.state.close_code = 1013
            return False
        if plan.action == 'answer':
            return not await self._let_go(conversation_id)
        if plan.notify_close:
            await self._notify_recording_close(conversation_id)
        if plan.action == 'rotate':
            logger.info('event=v3_recording_rotation conversation=%s', conversation_id)
            await self._rotate_recording(conversation_id)
        elif plan.action in {'rollover', ConversationLifecycleAction.create_new}:
            if self.host.state.current_conversation_id == conversation_id:
                await self.create_new_in_progress_conversation(rollover=True)
        elif plan.action == ConversationLifecycleAction.process_and_create_new:
            if server_batch_owned(plan.row or {}) and getattr(self.host, 'server_batch_only', False) is True:
                # A socket-wide close cannot fence receive_data during the dispatch awaits.
                # Switch first, then drain only the retired binding, without a v3 duration-cap stamp.
                if self._rotation_retry_at is None or self.clock() >= self._rotation_retry_at:
                    await self._rotate_recording(conversation_id, timeout_rollover=True)
                return True
            await self.host.transcripts.flush_speaker_assignments(conversation_id)
            await self._finalize_isolated(self.process_conversation, conversation_id, stage='lifecycle_rollover')
            if self.host.state.current_conversation_id == conversation_id:
                await self.create_new_in_progress_conversation(rollover=True)
        return True

    async def send_last_conversation(self) -> None:
        last = await self.host.persistence.call(conversations_db.get_last_completed_conversation, self.host.request.uid)
        if last:
            self.host.send_event(LastConversationEvent(memory_id=last['id']))

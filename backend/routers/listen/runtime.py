"""Runtime coordinator for an accepted /v4/listen WebSocket."""

from __future__ import annotations

from utils.stt.allowance_session import Operation
from utils.conversations import quiet_finalization

import asyncio
import logging
import os
import random
import time
import uuid
from dataclasses import replace
from functools import cached_property
from typing import Any, Awaitable, Callable, Dict, List, Optional, cast

from fastapi.websockets import WebSocketDisconnect
from starlette.websockets import WebSocketState

from config.ladder_v1 import enabled as ladder_enabled
from config.refactor_modes import default_on
from database import conversation_tombstones
from database.privacy_check_metrics import with_session_census, flush_session_census, reset_session_census
from database.firestore_read_metrics import FirestoreReadSite
from database.live_language_profile import get_live_language_sessions
from models.capture_coverage import CaptureCommittedEvent
from models.message_event import (
    FREEMIUM_ACTION_SETUP_ON_DEVICE_STT,
    FreemiumThresholdReachedEvent,
    MessageEvent,
    MessageServiceStatusEvent,
    ProactiveMessageEvent,
)
from models.users import PlanType
from utils.analytics import billable_transcription_seconds, billable_transcription_window_seconds, record_usage
from utils.usage_provenance import live_usage_metadata
from utils.apps import is_audio_bytes_app_enabled
from utils.conversations import transcript_delivery
from config.server_batch import owned as server_batch_owned
from config import listen_reconnect
from routers.listen.batch_close import resumable_after_drop
from routers.listen.edge import EDGE_SESSIONS
from routers.listen.producer_wait import early_packets_pending
from routers.listen.local_preview import preview_status_fields, renew_local_preview, restore_non_preview_path
from utils.observability.background_transport import record_teardown as record_background_transport_teardown
from utils.async_tasks import WebSocketTaskSupervisor, drain_tasks, wait_for_event
from utils.byok import get_byok_keys
from utils.client_device import resolve_client_device_from_headers
from utils.journey_metrics_contract import resolve_client_kind_from_headers
from config.listen_finalization import pushd_endpoint, pushd_mirror_endpoint
from utils.cloud_tasks import is_listen_finalization_dispatch_enabled
from utils.executors import db_executor, run_blocking, start_background_task, storage_executor
from utils.fair_use import (
    FAIR_USE_CHECK_INTERVAL_SECONDS,
    FAIR_USE_ENABLED,
    FAIR_USE_RESTRICT_DAILY_DG_MS,
    check_soft_caps,
    get_enforcement_stage,
    get_rolling_speech_ms,
    is_daily_audio_ceiling_exceeded,
    is_dg_budget_exhausted,
    record_dg_usage_ms,
    record_speech_ms,
    trigger_classifier_if_needed,
)
from utils.listen_pusher_session import ListenPusherSession, ListenPusherSessionConfig, ListenPusherSessionDeps
from utils.listen_session_bootstrap import (
    finalize_listen_connect_context,
    load_first_run_live_words,
    load_listen_connect_base,
)
from utils.listen_reconnect_budget import listen_reconnect_budget
from utils.metrics import BACKEND_LISTEN_ACTIVE_WS_CONNECTIONS
from utils.notifications import send_credit_limit_notification, send_silent_user_notification
from utils.onboarding import OnboardingHandler
from utils.observability.journeys import ClientJourneyAttempt
from utils.observability.listen_close import (
    CLOSE_FRAME_DRAIN_SECONDS,
    live_failure_source,
    log_live_teardown_failure,
    note_ws_close,
    record_listen_ws_close,
    teardown_failure_cause,
)
from utils.observability.listen_loop import ensure_loop_lag_probe
from utils.observability.listen_rollout import socket_for as rollout_socket_for
from utils.observability.live_speaker_ordinals import LiveSpeakerOrdinalTracker, record_live_speaker_ordinals
from utils.observability.routing_cohort import RoutingCohort, current_routing_cohort
from utils.observability.transcription import (
    LiveSTTAttempt,
    ListenNoAudioObservation,
    LiveSessionTranscriptOutcome,
    record_live_session_transcript_outcome,
    record_live_stt_audio_seconds,
)
from utils.pusher import PusherCircuitBreakerOpen
from utils.live_speaker_suggestions import emit_speaker_suggestion as emit_live_speaker_suggestion
from utils.stt import server_text
from utils.stt.streaming import get_stt_service_for_language
import utils.stt.replay_delivery as replay_delivery
from utils.stt.live_failure import terminate_live_stt_backoff
from config.live_demand import DemandSelection
from routers.listen.demand_routing import capture_demand_admission
from utils.observability.demand_cohort import record_metric
from utils.observability.demand_cohort import (
    DemandTelemetry,
    current_demand,
    host_cohort,
    host_telemetry,
    telemetry_call,
)
from utils.stt.live_rollout import WindowSelection, managed_chain_enabled, window_allocation, window_selection_kwargs
from utils.stt.live_metrics import (
    current_listen_edge,
    COST_CANARY_OUTCOME,
    LIVE_SESSION_TERMINAL_AFTER_TEXT,
    WINDOW_CANARY_OUTCOME,
    provider_family,
)
from config.live_stt_registry import routing_on
from config.policy.listen import current_listen_policy, routing_mode_raw, listen_value
from routers.listen.policy import initialize_session_policy
from routers.listen.usage_intervals import LiveUsage
from config.live_stt_recovery import current_recovery_enabled, recovery_enabled, session_recovery_enabled
from utils.stt.language_policy import LiveLanguageObservations, LiveLanguageProfile
from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS, resolve_transcription_allowance
from utils.transcribe_decisions import (
    effective_conversation_timeout,
    normalize_codec_frame,
    normalize_language,
    should_enable_speaker_identification,
    should_force_single_language,
    should_include_speech_profile,
    should_load_speech_profile,
    validate_audio_format,
)
from utils.transcribe_store import check_credits_invalidation, conversations_db, redis_db, user_db
from database.account_deletion_policy import account_deletion_blocks_access
from utils.webhooks import get_audio_bytes_webhook_seconds
from utils.audio import AudioRingBuffer
from utils.other.storage import get_user_has_speech_profile

from .contracts import ListenLimits, ListenRequest, ListenSessionState
from .conversations import LiveConversationController
from .persistence import ListenPersistence
from .parity_capture import ListenParityCapture
from utils.stt_cap_dispatch import customer_funded
from . import receiver as receiver_module
from .receiver import ListenReceiver
from .registry import register as register_listen_session
from .registry import unregister as unregister_listen_session
from .speakers import SpeakerMatcher
from .transcripts import TranscriptProcessor
from utils.listen_audio import build_channel_config
from utils.observability.transcription import record_listen_no_audio_teardown, record_listen_session_accepted
from utils.observability.recording_stt import RecordingSTT
from utils.product_metrics import sanitize_app_build

logger = logging.getLogger(__name__)

PUSHER_ENABLED = bool(os.getenv('HOSTED_PUSHER_API_URL'))
FREEMIUM_THRESHOLD_SECONDS = 180


def should_emit_plus_meter_warning(subscription: Any) -> bool:
    """S18: the listen threshold event is the Plus (1,500-min) meter warning only.

    Basic no longer enters on-device through this event (S17). Inactive or
    missing subscriptions must not emit it.
    """
    return getattr(subscription, 'plan', None) == PlanType.plus


def meter_warning_threshold_seconds(platform: Optional[str]) -> int:
    """Seconds left at which this client may be sent the meter event.

    Released macOS apps ignore ``remaining_seconds`` and stop recording and screen
    capture on the event itself, so to them it may only mean "nothing left".
    """
    return 0 if platform == 'macos' else FREEMIUM_THRESHOLD_SECONDS


def _account_deletion_blocks_owner_persistence(uid: str) -> bool:
    status = user_db.get_user_deletion_wipe_status(uid)
    return account_deletion_blocks_access(status)


def _normalize_client_conversation_id(value: Optional[str]) -> Optional[str]:
    if not value or not value.strip():
        return None
    try:
        return str(uuid.UUID(value.strip()))
    except ValueError:
        return None


def _desktop_idle_heartbeat_mode(request: ListenRequest, *, batch_only: bool) -> str:
    """Negotiate only after admission. Both direct and LEP1 relay text in order."""
    if (
        request.source != 'desktop'
        or not request.uid
        or request.codec != 'pcm16'
        or request.channels != 1
        or request.sample_rate != 16000
        or batch_only
    ):
        return 'other'
    if request.websocket.headers.get('x-listen-idle') != 'v1':
        return 'legacy'
    return 'text' if default_on('LISTEN_IDLE_HEARTBEAT_ENABLED') else 'control'


class ListenSessionRuntime:
    """Stateful session coordinator; subcomponents only communicate through this surface."""

    demand_telemetry: DemandTelemetry | None = None
    _demand_cohort: str | None = None
    receiver: Any = None

    def __init__(self, request: ListenRequest):
        self.batch_record_capture: dict[str, Any] | None = None
        self.batch_preview_admitted = False
        self.demand_telemetry = None
        self._demand_cohort = None
        self.recovery_enabled = recovery_enabled()
        self.request = request
        self.declared_codec = request.codec
        self.limits = ListenLimits()
        self.persistence = ListenPersistence()
        self.state = ListenSessionState()
        self.recording_stt = RecordingSTT(self)
        self.session_id = str(uuid.uuid4())
        self.allowance_operation = Operation(request.uid, 'live_open', operation=f'live:{self.session_id}', live=True)
        self.allowance_operation.clock = self._allowance_billable_clock
        self.client_conversation_id = _normalize_client_conversation_id(request.client_conversation_id)
        self.rollout_socket = rollout_socket_for(request.websocket)
        if self.rollout_socket is not None:
            self.rollout_socket.listen_edge = getattr(request, 'listen_edge', False)
            self.rollout_socket.bind_capture(request.uid, self.client_conversation_id)
        self.recording_session_id = self.client_conversation_id or str(uuid.uuid4())
        self.recording_session_ids_by_conversation: Dict[str, str] = {}
        self.client_device_context = request.client_device_context or resolve_client_device_from_headers(
            request.websocket.headers
        )
        self.client_kind = resolve_client_kind_from_headers(request.websocket.headers)
        self.use_custom_stt = request.custom_stt_mode.value == 'enabled'
        self.server_batch_byok = bool(get_byok_keys())
        self.pusher_enabled = PUSHER_ENABLED
        self.is_multi_channel = request.channels >= 2
        self.language = request.language
        self.stt_service: Any = None
        self.stt_service_selected: Any = None
        self.stt_language = ''
        self.stt_model = ''
        self.language_profile: LiveLanguageProfile | None = None
        self.language_observations: LiveLanguageObservations | None = None
        self.vocabulary: List[str] = []
        self.translation_language: Optional[str] = None
        self.user_has_credits = True
        self.private_cloud_sync_enabled = False
        # Mobile local-preview lane, pinned once before STT starts (routers/listen/local_preview.py).
        self.local_preview_batch = False
        self.server_batch_only = False
        self.server_batch_initialized = False
        self.has_speech_profile = False
        self.conversation_creation_timeout = request.conversation_timeout
        self.opened_at = time.time()
        self.lc3_frame_duration_us: Optional[int] = None
        self.task_supervisor = WebSocketTaskSupervisor(
            uid=request.uid, label='listen', gauge=BACKEND_LISTEN_ACTIVE_WS_CONNECTIONS
        )
        self.state.shutdown_event = self.task_supervisor.shutdown_event
        self.request_conversation_processing: Optional[Callable[..., Awaitable[Any]]] = None
        self.request_recording_close: Optional[Callable[..., Awaitable[Any]]] = None
        self.send_external_finalization_notice: Optional[Callable[..., Awaitable[bool]]] = None
        self.transcript_send: Optional[Callable[..., Any]] = None
        self.audio_bytes_send: Optional[Callable[..., Any]] = None
        self.send_speaker_sample_request: Optional[Callable[..., Awaitable[Any]]] = None
        self.pusher_close: Optional[Callable[..., Awaitable[Any]]] = None
        self.pusher_tasks: List[asyncio.Task[Any]] = []
        self.onboarding_handler: Optional[OnboardingHandler] = None
        self.onboarding_admitted = False
        self.onboarding_session_id: Optional[str] = None
        self.first_run_live_words = False  # config/server_batch.py FIRST_RUN_LIVE_WORDS_BUILDS
        self.onboarding_omi_speaker_id = OnboardingHandler.OMI_SPEAKER_ID
        self.receiver: Any = None
        self.speakers: Any = None
        self.transcripts: Any = None
        self.conversations: Any = None
        self.parity_capture = ListenParityCapture(None)
        self.speaker_ordinal_tracker = LiveSpeakerOrdinalTracker()

    def _build_components(self) -> None:
        channels = build_channel_config(self.request.source or 'phone_call') if self.is_multi_channel else []
        self.receiver = ListenReceiver(
            self, channels, {channel.channel_id: index for index, channel in enumerate(channels)}
        )
        self.speakers = SpeakerMatcher(self)
        self.transcripts = TranscriptProcessor(self)
        self.conversations = LiveConversationController(self)

    def spawn(self, coro: Awaitable[Any], *, name: str) -> asyncio.Task[Any]:
        return self.task_supervisor.create_task(cast(Any, coro), name=name)

    async def wait(self, seconds: float) -> bool:
        return await wait_for_event(self.state.shutdown_event, seconds)

    async def drain(self, tasks: List[asyncio.Task[Any]], *, timeout: float, label: str) -> None:
        await drain_tasks(tasks, timeout=timeout, label=label, cancel=False)

    async def asend_event(self, event: MessageEvent | CaptureCommittedEvent) -> bool:
        if not self.state.active:
            return False
        if isinstance(event, ProactiveMessageEvent):
            if event.conversation_id is None:
                current = await run_blocking(db_executor, transcript_delivery.account_allowed, self.request.uid)
            else:
                current = await run_blocking(
                    db_executor, transcript_delivery.allowed, self.request.uid, event.conversation_id, None, False, True
                )
            if not current or not self.state.active:
                return False
        try:
            await self.request.websocket.send_json(event.to_json())
            return True
        except WebSocketDisconnect:
            self._phone_gone()
        except RuntimeError as error:
            # The ASGI server refuses a send after close: the socket is gone, so stop
            # queueing events for it instead of failing once per remaining event.
            self._phone_gone()
            logger.warning('Listen event delivery after close type=%s', type(error).__name__)
        except Exception as error:
            logger.error('Listen event delivery failed type=%s', type(error).__name__)
        return False

    def _phone_gone(self) -> None:
        # Sound the phone sent while it waited for its recording is stored first; the hang-up is read after it.
        if not early_packets_pending(self):
            self.state.active = False

    def send_event(self, event: MessageEvent | CaptureCommittedEvent) -> None:
        if self.state.active:
            self.spawn(self.asend_event(event), name='message_event')

    def emit_speaker_suggestion(
        self,
        speaker_id: int,
        person_id: str,
        person_name: str,
        segment_id: str,
        suggested_person_id: Optional[str] = None,
        *,
        retracted: bool = False,
    ) -> None:
        emit_live_speaker_suggestion(
            self, speaker_id, person_id, person_name, segment_id, suggested_person_id, retracted=retracted
        )

    def start_live_transcription(self) -> None:
        """Accept the journey once the listen socket has received real audio."""
        if self.use_custom_stt or getattr(self, 'server_batch_only', False):
            return
        if self.state.live_transcription_attempt is None:
            self.state.live_transcription_attempt = LiveSTTAttempt(
                provider=getattr(self.stt_service, 'value', self.stt_service),
                platform=self.client_device_context.platform,
                uid=self.request.uid,
                recording_id=self.recording_session_id,
                conversation_id=self.state.current_conversation_id,
                source=self.request.source,
                model=self.stt_model,
                language=self.stt_language,
            )
        if getattr(self.state, 'client_live_transcription_attempt', None) is None:
            self.state.client_live_transcription_attempt = ClientJourneyAttempt(
                'live_transcription',
                getattr(self, 'client_kind', 'unknown'),
            )

    def capture_client_audio(self, audio: bytes) -> None:
        try:
            self.parity_capture.observe_client_audio(audio)
        except Exception as error:
            logger.warning('Listen parity capture client event failed type=%s', type(error).__name__)

    def capture_outbound_stt(self, audio: bytes) -> None:
        try:
            self.parity_capture.observe_outbound_stt(audio)
        except Exception as error:
            logger.warning('Listen parity capture outbound event failed type=%s', type(error).__name__)

    def capture_inbound_stt(self, segments: List[Dict[str, Any]]) -> None:
        try:
            self.parity_capture.observe_inbound_stt(segments)
        except Exception as error:
            logger.warning('Listen parity capture inbound event failed type=%s', type(error).__name__)

    def complete_live_transcription(self) -> None:
        """Record the first nonempty transcript successfully delivered to the client."""
        telemetry_call(self, 'demand_telemetry', 'delivered')
        self.state.live_transcript_delivered = True
        if self.state.live_transcription_attempt is not None:
            self.state.live_transcription_attempt.finish('success', phase='transcript_delivery')
        client_attempt = getattr(self.state, 'client_live_transcription_attempt', None)
        if client_attempt is not None:
            client_attempt.succeed()

    def _finish_live_transcription(self) -> None:
        """Terminalize an accepted attempt that never delivered a transcript."""
        attempt = self.state.live_transcription_attempt
        if attempt is None:
            return
        outcome = (
            'failure'
            if self.state.live_transcription_failed or self.state.stt_terminal_failure or self.state.close_code == 1011
            else 'cancelled'
        )
        was_finished = getattr(attempt, 'finished', False) is True
        attempt.finish(outcome, phase='teardown')
        if outcome == 'failure' and not was_finished:
            self.state.live_teardown_failure = (attempt, teardown_failure_cause(self.state))
        client_attempt = getattr(self.state, 'client_live_transcription_attempt', None)
        if client_attempt is not None and not client_attempt.finished:
            if outcome == 'failure':
                client_attempt.fail('provider_error')
            else:
                client_attempt.cancel()

    # Under this wall-clock span a session is "too short" for the transcript
    # SLI: the provider barely had anything to transcribe. Matches the ~10s
    # brief guidance; quiet sessions must not count as failures.
    SESSION_TOO_SHORT_AUDIO_SECONDS = 10.0

    def _session_speech_seconds(self) -> Optional[float]:
        """Cumulative VAD speech seconds, or None when no gate measured speech.

        The managed chain exposes the total on its session object (which also
        plays the receiver's vad_gate role); the legacy path exposes it through
        VADStreamingGate.get_metrics(). Multi-channel and VAD-off sessions have
        no gate, so they are judged on audio span alone.
        """

        gate = getattr(self.receiver, 'vad_gate', None)
        if gate is None:
            return None
        total_speech_ms = getattr(gate, 'total_speech_ms', None)
        if isinstance(total_speech_ms, (int, float)):
            return float(total_speech_ms) / 1000.0
        get_metrics = getattr(gate, 'get_metrics', None)
        if callable(get_metrics):
            try:
                metrics = get_metrics()
                if isinstance(metrics, dict):
                    return float(metrics.get('speech_ms_total') or 0) / 1000.0
            except Exception as error:
                logger.warning('Listen session speech total read failed type=%s', type(error).__name__)
        return None

    def _session_ended_in_terminal_stt_failure(self) -> bool:
        # Only an STT-terminal death (chain exhausted at session start, or a
        # provider close 1011) forfeits the too_short excuse. The broader
        # live_transcription_failed flag is also set by supervisor lifetime_done
        # — including the 90s idle heartbeat reap of a silent socket — and a
        # silent session must stay too_short, not count as no_transcript.
        return self.state.stt_terminal_failure or self.state.close_code == 1011

    def _session_transcript_outcome(self) -> LiveSessionTranscriptOutcome:
        """Classify the session for the headline SLI (what the user felt)."""

        if self.state.live_transcript_delivered:
            return 'transcribed'
        if self._session_ended_in_terminal_stt_failure():
            # An STT-terminal session never gets the too_short excuse, even when
            # it died before its first audio byte: initialize_stt failures are
            # exactly the incident shape (chain exhausted at session start).
            return 'no_transcript'
        first = self.state.first_audio_byte_timestamp
        last = self.state.last_audio_received_time
        audio_span = max(0.0, last - first) if first is not None and last is not None else 0.0
        if audio_span < self.SESSION_TOO_SHORT_AUDIO_SECONDS:
            return 'too_short'
        speech_seconds = self._session_speech_seconds()
        if speech_seconds is not None and speech_seconds <= 0:
            return 'too_short'
        return 'no_transcript'

    def _capture_cost_routing_arm(self) -> None:
        self._cost_routing_arm: str | None = None
        self._routing_cohort: RoutingCohort | None = None
        if managed_chain_enabled(self):
            policy = getattr(self.state, 'listen_policy', None)
            if policy is not None:
                self._cost_routing_arm = policy.routing_arm
                self._routing_cohort = RoutingCohort(policy.routing_cohort)
                return
            try:
                self._cost_routing_arm = 'on' if routing_on(self.request.uid) else 'control'
            except (ValueError, TypeError):
                # Selection owns invalid-config diagnostics and static fallback.
                # A cohort metric must never prevent that serving path running.
                self._cost_routing_arm = 'control'
            arm = (
                'on'
                if self._cost_routing_arm == 'on'
                else 'shadow' if routing_mode_raw().lower() == 'shadow' else 'off'
            )
            self._routing_cohort = RoutingCohort(arm)

    def _record_session_transcript_outcome(self) -> None:
        """Count each supervised socket once, including reconnects. Custom STT is client owned."""
        if getattr(self, '_session_transcript_outcome_recorded', False):
            return
        self._session_transcript_outcome_recorded = True
        if getattr(self, 'use_custom_stt', False):
            return
        edge = getattr(self.request, 'listen_edge', False)
        if getattr(self, 'server_batch_only', False):
            if edge:
                # A batch socket owes no live text. Only a terminal server error is a fault.
                EDGE_SESSIONS.labels('batch_failed' if self.state.close_code == 1011 else 'batch_closed').inc()
            return
        try:
            outcome = self._session_transcript_outcome()
            if edge and outcome in ('transcribed', 'no_transcript'):
                EDGE_SESSIONS.labels(outcome).inc()
            rollout = getattr(self, 'rollout_socket', None)
            if rollout is not None:
                if rollout.terminal == 'other' and self.state.stt_terminal_failure:
                    rollout.terminal = 'explicit_stt_terminal'
                rollout.session_outcome(outcome)
            record_live_session_transcript_outcome(
                outcome=outcome,
                demand_cohort=host_cohort(self),
                uid=self.request.uid,
                source=self.request.source,
                platform=self.client_device_context.platform,
                recording_id=self.request.client_conversation_id,
            )
            telemetry_call(self, 'demand_telemetry', 'finish')
            policy = getattr(self.state, 'listen_policy', None)
            record_metric(
                WINDOW_CANARY_OUTCOME,
                {
                    'arm': (
                        'window'
                        if (policy.window_allocated if policy is not None else window_allocation(self.request.uid))
                        else 'control'
                    ),
                    'outcome': outcome,
                    'demand_cohort': host_cohort(self),
                },
                1,
            )
            arm = getattr(self, '_cost_routing_arm', None)
            if arm is not None:
                record_metric(
                    COST_CANARY_OUTCOME, {'arm': arm, 'outcome': outcome, 'demand_cohort': host_cohort(self)}, 1
                )
            if (
                session_recovery_enabled(self)
                and self.state.live_transcript_delivered
                and self.state.stt_terminal_failure
            ):
                provider = (
                    getattr(getattr(self, 'stt_service', None), 'value', None)
                    or getattr(self.state, 'stt_provider', None)
                    or getattr(self.state, 'requested_provider', None)
                    or 'unknown'
                )
                record_metric(
                    LIVE_SESSION_TERMINAL_AFTER_TEXT,
                    {'provider': provider_family(provider), 'demand_cohort': host_cohort(self)},
                    1,
                )
            cohort = getattr(self, '_routing_cohort', None)
            if cohort is not None:
                self._routing_cohort_completion = (
                    outcome,
                    bool(
                        session_recovery_enabled(self)
                        and self.state.live_transcript_delivered
                        and self.state.stt_terminal_failure
                    ),
                )
        except Exception as error:
            logger.warning('Listen session transcript outcome metric failed type=%s', type(error).__name__)

    async def _admit(self) -> bool:
        if not self.request.uid:
            await self.request.websocket.close(code=1008, reason='Bad uid')
            return False
        device_id = getattr(getattr(self, 'client_device_context', None), 'client_device_id', None)
        allowed, retry_after = listen_reconnect_budget.admit(self.request.uid, device_id)
        if not allowed:
            await terminate_live_stt_backoff(
                self.request.websocket,
                self.state,
                reason='reconnect_budget',
                retry_after=retry_after,
            )
            return False
        if self.client_conversation_id and await self.persistence.call(
            conversation_tombstones.is_deleted, self.request.uid, self.client_conversation_id
        ):
            # Check before bootstrap/registration so rejection has no session to tear down.
            # A create already past this point can still race a deletion commit.
            await self.request.websocket.close(code=1008, reason='Conversation was deleted')
            return False
        error = validate_audio_format(self.request.codec, self.request.sample_rate)
        if error:
            await self.request.websocket.close(code=1003, reason=error)
            return False
        return True

    async def _bootstrap(self) -> bool:
        self.demand_telemetry = host_telemetry(self)
        self._demand_cohort = getattr(self, '_demand_cohort', None)
        self.recovery_enabled = session_recovery_enabled(self)
        request = self.request
        base = await load_listen_connect_base(request.uid, source=request.source, use_custom_stt=self.use_custom_stt)
        if not base.user_exists:
            await request.websocket.close(code=1008, reason='Bad user')
            return False
        # ``onboarding=enabled`` is a client hint only.  Direct-user
        # provenance requires a short-lived backend admission derived from the
        # durable account state (onboarding not completed). The admission is
        # issued or refreshed here at connect time so a client that fetched
        # onboarding state more than the admission TTL ago — or never calls
        # the state endpoint at all — still gets a server-owned session, while
        # completed accounts can never re-enter onboarding provenance.
        speech_profile_redo_admitted = False
        if request.onboarding_mode and request.speech_profile_redo:
            # Re-recording an existing speech profile from Settings does not
            # claim onboarding provenance, so it never touches the completed-
            # account gate above — every account, onboarded or not, can always
            # redo their profile. The client flag alone is only a hint: the
            # redo is proven from durable state, an actually persisted speech
            # profile. Without one the claim falls through to the provenance
            # admission below, so a query parameter cannot mint the bypass.
            # OnboardingHandler mints its own session id (see
            # utils/onboarding.py) when none is supplied, and explicitly
            # clearing onboarding_session_id here keeps any resulting
            # conversation untagged as onboarding-provenance.
            if await self._has_stored_speech_profile():
                self.onboarding_admitted = True
                self.onboarding_session_id = None
                speech_profile_redo_admitted = True
        if request.onboarding_mode and not speech_profile_redo_admitted:
            try:
                admitted = await run_blocking(db_executor, user_db.ensure_backend_onboarding_admission, request.uid)
            except Exception as error:
                # Issuing is best-effort: a still-valid admission from the state
                # endpoint may exist, and the read below fails closed on its own.
                logger.warning('Onboarding admission issue failed type=%s', type(error).__name__)
                admitted = True
            self.onboarding_session_id = (
                await run_blocking(db_executor, user_db.get_backend_onboarding_admission, request.uid)
                if admitted
                else None
            )
            self.onboarding_admitted = isinstance(self.onboarding_session_id, str)
            if not self.onboarding_admitted and not request.speech_profile_redo:
                # Released apps before 1.0.552 re-record from Settings without the redo hint and
                # wait for the questions. The stored profile proves the redo just the same.
                self.onboarding_admitted = await self._has_stored_speech_profile()
        self.first_run_live_words = await load_first_run_live_words(
            request, getattr(self, 'client_device_context', None)
        )
        policy = await initialize_session_policy(self)
        current_listen_policy.set(policy)
        current_recovery_enabled.set(policy.failover_recovery_enabled)
        self.user_has_credits = base.user_has_credits
        self.language = normalize_language(request.language)
        single_language_mode = should_force_single_language(
            request.onboarding_mode,
            base.transcription_prefs.get('single_language_mode', False),
        )
        # Retained so a mid-session failover reselects under the same language policy.
        self.multi_lang_enabled = not single_language_mode
        language_profile_in_scope = not (self.is_multi_channel or self.use_custom_stt or get_byok_keys())
        learned_sessions = None
        if (
            language_profile_in_scope
            and self.multi_lang_enabled
            and str(listen_value('learned_language_profile', 'STT_LEARNED_LANGUAGE_PROFILE', 'false')).lower() == 'true'
        ):
            try:
                learned_sessions = await asyncio.wait_for(
                    run_blocking(db_executor, get_live_language_sessions, request.uid), timeout=2.0
                )
            except Exception:
                logger.warning('Live STT language profile read failed')
        self.language_profile = LiveLanguageProfile.create(
            self.language,
            multi=self.multi_lang_enabled,
            uid=request.uid,
            in_scope=language_profile_in_scope,
            learned_sessions=learned_sessions,
        )
        self.language_observations = LiveLanguageObservations(self.language_profile)
        capture_demand_admission(self)
        demand_vendor_start = self._demand_cohort == 'admitted'
        window_kwargs: WindowSelection = {} if demand_vendor_start else window_selection_kwargs(self, request.uid)
        demand_kwargs: DemandSelection = {'exclude': frozenset({'parakeet'})} if demand_vendor_start else {}
        self.stt_service, self.stt_language, self.stt_model = get_stt_service_for_language(
            self.language,
            multi_lang_enabled=self.multi_lang_enabled,
            preferred_service=request.stt_service,
            language_profile=self.language_profile,
            **window_kwargs,
            **demand_kwargs,
        )
        # The provider the serving policy chose, captured before `_create_stt_socket`
        # can walk the fallback chain. Only the *selected* value is safe to hold onto:
        # the serving one has to be read at use time (#11306).
        self.stt_service_selected = self.stt_service
        self.parity_capture = ListenParityCapture.from_environ(
            principal_id=request.uid,
            session_id=getattr(self, 'session_id', ''),
            provider=getattr(self.stt_service, 'value', self.stt_service),
            model=self.stt_model or '',
            request={
                'codec': request.codec,
                'sample_rate': request.sample_rate,
                'channels': request.channels,
                'language': self.stt_language,
                'provider': getattr(self.stt_service, 'value', self.stt_service),
                'model': self.stt_model,
            },
        )
        if not self.stt_service or not self.stt_language:
            await request.websocket.close(code=1008, reason=f'The language is not supported, {self.language}')
            return False
        context = finalize_listen_connect_context(
            base, language=self.language, onboarding_mode=request.onboarding_mode, stt_language=self.stt_language
        )
        self.language = context.language
        self.vocabulary = context.vocabulary
        self.translation_language = context.translation_language
        if self.use_custom_stt != context.transcription_prefs.get('uses_custom_stt', False):
            try:
                await self.persistence.call(user_db.set_user_custom_stt_usage, request.uid, self.use_custom_stt)
            except Exception as error:
                logger.warning('Custom STT usage stamp failed type=%s', type(error).__name__)
        self.private_cloud_sync_enabled = await self.persistence.call(
            user_db.get_user_private_cloud_sync_enabled, request.uid
        )
        include_profile = should_include_speech_profile(
            request.include_speech_profile, self.is_multi_channel, request.onboarding_mode
        )
        profile_eligible = should_load_speech_profile(
            use_custom_stt=self.use_custom_stt,
            is_multi_channel=self.is_multi_channel,
            include_speech_profile=include_profile,
        )
        if profile_eligible:
            # A Firestore voiceprint is sufficient for matching even if its GCS
            # audio cache has disappeared. Only probe audio for legacy profiles
            # whose embedding still needs to be extracted.
            try:
                embedding = await self.persistence.call(user_db.get_user_speaker_embedding, request.uid)
            except Exception as error:
                logger.error('Speaker ID user embedding availability failed type=%s', type(error).__name__)
                embedding = None
            self.has_speech_profile = bool(embedding) or await self.persistence.call(
                get_user_has_speech_profile, request.uid
            )
            if not self.has_speech_profile:
                logger.info('Speaker ID owner profile skipped reason=no_embedding_or_audio')
        self.state.speaker_id_enabled = should_enable_speaker_identification(
            use_custom_stt=self.use_custom_stt,
            private_cloud_sync_enabled=self.private_cloud_sync_enabled,
            has_speech_profile=self.has_speech_profile or profile_eligible,
        )
        if self.state.speaker_id_enabled:
            self.state.audio_ring_buffer = AudioRingBuffer(self.limits.ring_buffer_duration, request.sample_rate)
        self.conversation_creation_timeout = effective_conversation_timeout(
            request.conversation_timeout, self.is_multi_channel
        )
        decision = normalize_codec_frame(request.codec)
        self.request = replace(request, codec=decision.codec)
        self.lc3_frame_duration_us = decision.lc3_frame_duration_us
        self._build_components()
        if not self.user_has_credits and not base.credits_unread:
            try:
                subscription = await self.persistence.call(user_db.get_user_valid_subscription, request.uid)
                if should_emit_plus_meter_warning(subscription):
                    await send_credit_limit_notification(request.uid)
                    await request.websocket.send_json(
                        FreemiumThresholdReachedEvent(
                            remaining_seconds=0, action=FREEMIUM_ACTION_SETUP_ON_DEVICE_STT
                        ).to_json()
                    )
                    self.state.freemium_threshold_sent = True
            except Exception as error:
                logger.error('Credit-limit notification failed type=%s', type(error).__name__)
        if FAIR_USE_ENABLED:
            self.state.fair_use_track_dg_usage = context.fair_use_track_dg_usage
            self.state.fair_use_dg_budget_exhausted = context.fair_use_dg_budget_exhausted
        if request.onboarding_mode and self.onboarding_admitted:

            async def send_onboarding(event: Dict[str, Any]) -> None:
                if self.state.active and request.websocket.client_state == WebSocketState.CONNECTED:
                    await request.websocket.send_json(event)

            self.onboarding_handler = OnboardingHandler(
                request.uid,
                send_onboarding,
                self.transcripts.enqueue,
                session_id=self.onboarding_session_id,
            )
            self.spawn(self.onboarding_handler.send_current_question(), name='onboarding_first_question')
        return True

    async def _has_stored_speech_profile(self) -> bool:
        """Durable proof of a redo. Fail closed: an unverifiable claim is judged by the provenance gate."""
        try:
            return bool(await self.persistence.call(get_user_has_speech_profile, self.request.uid))
        except Exception as error:
            logger.warning('Speech profile redo check failed type=%s', type(error).__name__)
            return False

    async def _send_ping(self) -> bool:
        """Write one keepalive frame, owning a gone peer the same way `asend_event` does.

        The client can vanish between the `client_state` read and the write, so the
        keepalive is the writer that most often observes the disconnect first. That is
        an ordinary end of session, not a background-task crash.
        """
        try:
            await self.request.websocket.send_text('ping')
            return True
        except WebSocketDisconnect:
            self._phone_gone()
        except RuntimeError as error:
            self._phone_gone()
            logger.warning('Listen heartbeat send after close type=%s', type(error).__name__)
        return self.state.active

    def _sends_past_the_list(self) -> bool:
        """Whether this session was admitted without the check that stops its sound at each packet."""
        if getattr(self, 'server_batch_only', False):
            return True
        receiver = getattr(self, 'receiver', None)
        return receiver is not None and not self.use_custom_stt and receiver.cap_admission is None

    async def _heartbeat(self) -> None:
        while self.state.active:
            telemetry_call(getattr(self, 'receiver', None), 'lane_meter', 'flush')
            if self.request.websocket.client_state != WebSocketState.CONNECTED:
                self.state.active = False
                break
            observation = getattr(self, '_no_audio_observation', None)
            if observation is not None:
                observation.observe(
                    has_audio=self.state.first_audio_byte_timestamp is not None,
                    audio_received_at=self.state.last_audio_received_time,
                )
            if not await self._send_ping():
                break
            if self._sends_past_the_list() and server_text.refused(self.request.uid):
                # This session's sound goes to the queue or to a recogniser. The next one goes to the held store.
                await self.conversations.reconnect_for_capture_policy()
                break
            if self.state.last_activity_time and time.time() - self.state.last_activity_time > 90:
                self.state.close_code = 1001
                self.state.active = False
                break
            if await self.wait(10):
                break

    async def _allowance_watch(self) -> None:
        scope = getattr(self, 'allowance_operation', None)
        if scope is not None:
            await scope.monitor()

    def _allowance_billable_clock(self) -> float:
        admission = getattr(getattr(self, 'receiver', None), 'cap_admission', None)
        return (
            billable_transcription_window_seconds(
                self.state.last_usage_record_timestamp,
                self.state.last_audio_received_time,
                time.time(),
                getattr(self.state, 'last_audio_resume_time', None),
                held_seconds=admission.held_seconds_between if admission is not None else None,
            )
            + self.live_usage.owed_seconds
        )

    def _meter_threshold_seconds(self) -> int:
        return meter_warning_threshold_seconds(getattr(getattr(self, 'client_device_context', None), 'platform', None))

    async def _wait_for_usage_flush(self) -> bool:
        """Wait a minute; true when the session ends.

        A client that is only told when nothing is left hears it from the refresh after this
        wait, so for it the wait ends within 5 seconds of its live minutes running out.
        """
        if self._meter_threshold_seconds() > 0:
            return await self.wait(60)
        for _ in range(12):
            if await self.wait(5):
                return True
            admission = getattr(getattr(self, 'receiver', None), 'cap_admission', None)
            if admission is not None and getattr(admission, 'ran_out', False) is True:
                admission.ran_out = False  # Consume the early wake even if the balance read fails.
                break
        return False

    @cached_property
    def live_usage(self) -> LiveUsage:
        return LiveUsage()

    async def _write_usage(self, **interval: Any) -> None:
        await self.persistence.call(record_usage, self.request.uid, **interval)

    async def _record_usage_periodically(self) -> None:
        await self.persistence.call(reset_session_census)
        while self.state.active:
            if await self._wait_for_usage_flush():
                break
            await self.persistence.call(flush_session_census)
            transcription_seconds = await self._flush_usage(final=False)
            if self.use_custom_stt:
                continue
            now = time.time()
            if FAIR_USE_ENABLED and now - self.state.fair_use_last_check_ts >= FAIR_USE_CHECK_INTERVAL_SECONDS:
                self.state.fair_use_last_check_ts = now
                try:
                    if self.state.fair_use_plan is None:
                        sub = await self.persistence.call(user_db.get_user_valid_subscription, self.request.uid)
                        self.state.fair_use_plan = sub.plan if sub else None
                    totals = await self.persistence.call(get_rolling_speech_ms, self.request.uid)
                    caps = await self.persistence.call(
                        check_soft_caps, self.request.uid, speech_totals=totals, plan=self.state.fair_use_plan
                    )
                    if caps:
                        start_background_task(
                            trigger_classifier_if_needed(self.request.uid, caps, self.session_id),
                            name=f'fair_use_classifier:{self.request.uid}:{self.session_id}',
                        )
                        if FAIR_USE_RESTRICT_DAILY_DG_MS > 0:
                            self.state.fair_use_track_dg_usage = True
                    stage = await self.persistence.call(get_enforcement_stage, self.request.uid)
                    if stage == 'restrict' and FAIR_USE_RESTRICT_DAILY_DG_MS > 0:
                        self.state.fair_use_track_dg_usage = True
                        was_exhausted = self.state.fair_use_dg_budget_exhausted
                        self.state.fair_use_dg_budget_exhausted = await self.persistence.call(
                            is_dg_budget_exhausted, self.request.uid
                        )
                        if self.state.fair_use_dg_budget_exhausted and not was_exhausted:
                            logger.info('Fair-use DG budget exhausted')
                    elif caps and FAIR_USE_RESTRICT_DAILY_DG_MS > 0:
                        # Meter while the classifier decides whether this cap hit should escalate.
                        self.state.fair_use_dg_budget_exhausted = False
                    else:
                        self.state.fair_use_track_dg_usage = False
                        self.state.fair_use_dg_budget_exhausted = False
                    # Hard anti-abuse daily audio ceiling (all plans): once over the ceiling,
                    # stop forwarding audio to STT for the rest of the day. Reuses the same
                    # gate the restrict stage uses, so no socket close / reconnect loop.
                    if is_daily_audio_ceiling_exceeded(self.request.uid, speech_totals=totals):
                        if not self.state.fair_use_dg_budget_exhausted:
                            logger.info('Fair-use daily audio ceiling reached uid=%s', self.request.uid)
                        self.state.fair_use_dg_budget_exhausted = True
                except Exception as error:
                    logger.error('Fair-use listen check failed type=%s', type(error).__name__)
            await self._refresh_credits(transcription_seconds=transcription_seconds)

    async def _refresh_credits(self, *, transcription_seconds: int = 0) -> None:
        admission = getattr(getattr(self, 'receiver', None), 'cap_admission', None)
        now = time.time()
        balance = self.state.remaining_seconds_cache
        if balance is not None and transcription_seconds > 0:
            # Count down here first: a store that cannot be read must not leave an old balance in force.
            self.state.remaining_seconds_cache = max(0, balance - transcription_seconds)
        try:
            read = await self._read_credits(admission, now, balance)
        except Exception as error:
            read = False
            logger.error('Live credit refresh failed type=%s', type(error).__name__)
        if not read:
            # The capped path debits its own balance per packet; the cache was counted down above.
            counted = self._credit_admission(admission)
            remaining = self.state.remaining_seconds_cache if counted is None else counted.remaining
            unread = counted is not None and counted.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
            if remaining is not None and not unread:  # An unknown or unlimited amount is not used up.
                self.user_has_credits = remaining > 0

    def _credit_admission(self, admission: Any) -> Any:
        """The capped path's balance, when it is the one that decides this session's credits."""
        if admission is None or getattr(admission, 'reason', None) == 'legacy_dispatch_disabled':
            return None
        return admission if admission.omi_selected or not customer_funded(self.stt_service) else None

    async def _read_credits(self, admission: Any, now: float, balance: Optional[int]) -> bool:
        """Apply the stored balance; False while a read that is due waits out its earlier failures."""
        invalidated = await self.persistence.call(check_credits_invalidation, self.request.uid)
        if invalidated:
            # Due until a read succeeds: the signal may expire first. A plan change never waits.
            self.state.remaining_seconds_cache_ts = 0.0
            self.state.allowance_read_failures, self.state.allowance_retry_at = 0, 0.0
        subscription = await self.persistence.call(user_db.get_user_valid_subscription, self.request.uid)
        ladder_session = False
        if admission is not None:
            await admission.refresh(force=bool(invalidated), subscription=subscription)
            if getattr(self.receiver, 'cap_paused', False) and admission.managed and not admission.text_off:
                if await self.receiver.initialize_stt() and not getattr(self.receiver, 'cap_paused', False):
                    self.receiver.note_deferred_stream_opened()
                    self.receiver.ensure_live_demand_routing()
        credit_admission = self._credit_admission(admission)
        needs_refresh = (
            not self.state.remaining_seconds_cache_initialized
            or invalidated
            or now - self.state.remaining_seconds_cache_ts >= self.limits.credits_refresh_seconds
            or (balance is not None and balance <= 0 and now - self.state.remaining_seconds_cache_ts >= 60)
        )
        if ladder_session and credit_admission is not None:
            # The funded admission above already read this flush's shared budget.
            # Reuse it rather than scanning the same monthly rollups twice.
            self.state.remaining_seconds_cache = credit_admission.remaining
            self.state.remaining_seconds_cache_ts = now
            self.state.remaining_seconds_cache_initialized = True
        elif needs_refresh and now < self.state.allowance_retry_at:
            if credit_admission is None:
                return False
        elif needs_refresh:
            # Counted as failed until it answers: 1, 2, 4 ... minutes up to the normal refresh, spread over sessions.
            ceiling = min(self.limits.credits_refresh_seconds, 60 * 2**self.state.allowance_read_failures)
            self.state.allowance_read_failures += 1
            self.state.allowance_retry_at = now + random.uniform(ceiling / 2, ceiling)
            allowance = await self.persistence.call(
                resolve_transcription_allowance, self.request.uid, source=self.request.source
            )
            if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
                raise RuntimeError(allowance.reason)  # its 0 means unread, not used up
            self.state.allowance_read_failures, self.state.allowance_retry_at = 0, 0.0
            stored = allowance.remaining_seconds
            self.state.remaining_seconds_cache = (
                None if stored is None else max(0, stored - self.live_usage.owed_seconds)
            )
            self.state.remaining_seconds_cache_ts = now
            self.state.remaining_seconds_cache_initialized = True
        remaining = self.state.remaining_seconds_cache
        if credit_admission is not None:
            if credit_admission.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
                raise RuntimeError(credit_admission.reason)
            remaining = credit_admission.remaining
        threshold = self._meter_threshold_seconds()
        # A lost write reply can temporarily count the same seconds twice. The Mac stops on this event.
        provisional = threshold == 0 and credit_admission is not None and self.live_usage.owed_seconds > 0
        if remaining is not None and remaining <= threshold and not self.state.freemium_threshold_sent:
            if not provisional and should_emit_plus_meter_warning(subscription):
                await self.asend_event(
                    FreemiumThresholdReachedEvent(
                        remaining_seconds=int(remaining), action=FREEMIUM_ACTION_SETUP_ON_DEVICE_STT
                    )
                )
                self.state.freemium_threshold_sent = True
                try:
                    await send_credit_limit_notification(self.request.uid)
                except Exception as error:
                    logger.error('Credit-limit notification refresh failed type=%s', type(error).__name__)
        self.user_has_credits = remaining is None or remaining > 0
        if self.user_has_credits and (remaining is None or remaining > threshold):
            self.state.freemium_threshold_sent = False
        if not subscription or subscription.plan == PlanType.basic:
            last_words = self.state.last_transcript_time or self.state.first_audio_byte_timestamp
            if (
                self.state.last_audio_received_time
                and last_words
                and self.state.last_audio_received_time - last_words > 15 * 60
            ):
                try:
                    await send_silent_user_notification(self.request.uid)
                except Exception as error:
                    logger.error('Silent-user notification refresh failed type=%s', type(error).__name__)
        return True

    async def _flush_usage(self, *, final: bool) -> int:
        scope = getattr(self, 'allowance_operation', None)
        if scope is not None and final:
            scope.closed = True
        if getattr(self, 'server_batch_only', False):
            return 0  # Batch projection owns transcription usage; no live provider ran.
        try:
            if self.state.fair_use_track_dg_usage and self.state.dg_usage_ms_pending > 0:
                pending_ms = self.state.dg_usage_ms_pending
                self.state.dg_usage_ms_pending = 0  # before the await: audio sent meanwhile adds to the next flush
                await self.persistence.call(record_dg_usage_ms, self.request.uid, pending_ms)
            if self.use_custom_stt:
                # Exempt from transcription billing and live STT caps. Speech still
                # drives Omi-paid LLM post-processing: meter the isolated fair-use
                # lane and record speech_seconds (never transcription_seconds) so
                # the processing budget can cap enrichment (#7690).
                custom_speech_ms = 0
                if self.receiver.vad_gate is not None:
                    custom_speech_ms = self.receiver.vad_gate.consume_speech_ms_delta()
                    if custom_speech_ms >= 1000:
                        self.live_usage.owe(
                            speech_seconds=custom_speech_ms // 1000, usage_metadata=live_usage_metadata(self)
                        )
                    if FAIR_USE_ENABLED and custom_speech_ms:
                        await self.persistence.call(record_speech_ms, self.request.uid, custom_speech_ms, 'custom_stt')
                return 0
            if not self.state.last_usage_record_timestamp:
                if not final:
                    return 0
                seconds, owes = 0, False
            else:
                seconds, owes = await self._record_usage_interval(final=final)
        finally:
            await self._settle_usage(final=final)
        if final and scope is not None and not owes:
            await self.persistence.call(scope.billed, 0)
        if not final and scope is not None and scope.reference is None and scope.provider != 'unknown':
            await scope.reserve_async(scope.provider, customer_funded=scope.customer_funded)
        return seconds

    async def _record_usage_interval(self, *, final: bool) -> tuple[int, bool]:
        speech_seconds = 0
        speech_ms = 0
        if self.receiver.vad_gate is not None:
            speech_ms = self.receiver.vad_gate.consume_speech_ms_delta()
            speech_seconds = speech_ms // 1000
            if speech_ms and not managed_chain_enabled(self):
                # Live provider minutes: VAD speech seconds actually sent for
                # STT (not wall-clock, not fair-use transcription_seconds),
                # attributed to the provider serving at flush time — failover
                # can switch it mid-session, same read-at-use rule as
                # _serving_provider(). The consumed delta makes each
                # millisecond reach this counter exactly once. Custom-STT
                # sessions returned above: their audio runs on the user's own
                # STT and is not a provider's minutes.
                provider = getattr(self, 'stt_service', None)
                record_live_stt_audio_seconds(
                    provider=getattr(provider, 'value', provider),
                    platform=getattr(getattr(self, 'client_device_context', None), 'platform', None),
                    seconds=speech_ms / 1000,
                )
        now = time.time()
        # STT cap held (untranscribed) receipt spans are metered once, by recovery.
        # Without a cap admission, or with no held spans, billing is unchanged.
        admission = getattr(self.receiver, 'cap_admission', None)
        seconds = billable_transcription_seconds(
            self.state.last_usage_record_timestamp,
            self.state.last_audio_received_time,
            now,
            getattr(self.state, 'last_audio_resume_time', None),
            held_seconds=admission.held_seconds_between if admission is not None else None,
        )
        words = self.state.words_transcribed_since_last_record
        self.state.words_transcribed_since_last_record = 0
        usage_metadata: Dict[str, Any] = live_usage_metadata(self)
        if (
            ladder_enabled('LADDER_V1_LANE_METERING_ENABLED')
            and managed_chain_enabled(self)
            and self.receiver.vad_gate is not None
        ):
            # The managed session consumes only speech from accepted sends, excluding replay.
            usage_metadata = dict(usage_metadata, accepted_speech_seconds=speech_ms / 1000)
        # Everything above is consumed without an await: the interval is fixed, owed and closed before any store call.
        owes = bool(seconds or words or speech_seconds)
        if owes:
            self.live_usage.owe(
                transcription_seconds=seconds,
                words_transcribed=words,
                speech_seconds=speech_seconds,
                usage_metadata=usage_metadata,
                **(
                    {'allowance_operation': self.allowance_operation}
                    if getattr(self, 'allowance_operation', None) is not None
                    else {}
                ),
            )
        if admission is not None:
            # The closed interval now belongs to the retry queue. Later sends debit the next interval.
            admission.unflushed_seconds = 0.0
            admission.owed_seconds = self.live_usage.owed_seconds
        if not final:
            self.state.last_usage_record_timestamp = now
        if FAIR_USE_ENABLED and speech_ms:
            await self.persistence.call(record_speech_ms, self.request.uid, speech_ms)
        if seconds and getattr(self, 'allowance_operation', None) is None:
            from utils.stt.allowance_watch import observe_async
            from utils.stt_cap_dispatch import customer_funded

            provider = getattr(self, 'stt_service', None)
            await observe_async(
                self.request.uid, 'live_billing', provider, seconds, customer_funded=customer_funded(provider)
            )
        return seconds, owes

    async def _settle_usage(self, *, final: bool) -> None:
        settled = await self.live_usage.settle(self._write_usage)
        admission = getattr(self.receiver, 'cap_admission', None)
        if admission is not None:
            admission.owed_seconds = self.live_usage.owed_seconds
        if not settled and final:
            start_background_task(
                self.live_usage.settle_after_close(self._write_usage), name='listen_usage_after_close'
            )

    def refresh_mobile_batch_admission(self) -> bool:
        """Renew the pinned local-preview grant and restore routing on revocation."""
        was_local_preview = bool(getattr(self, 'local_preview_batch', False))
        admitted = renew_local_preview(self)
        if was_local_preview and not admitted:
            restore_non_preview_path(self.receiver)
        return admitted

    async def _start_pusher(self) -> None:
        self.refresh_mobile_batch_admission()
        if not PUSHER_ENABLED:
            return
        audio_bytes_enabled = (
            bool(await self.persistence.call(get_audio_bytes_webhook_seconds, self.request.uid))
            or await self.persistence.call(is_audio_bytes_app_enabled, self.request.uid)
            or self.private_cloud_sync_enabled
        )
        session = ListenPusherSession(
            ListenPusherSessionConfig(
                uid=self.request.uid,
                session_id=self.session_id,
                sample_rate=self.request.sample_rate,
                is_multi_channel=self.is_multi_channel,
                language=self.language,
                audio_bytes_enabled=audio_bytes_enabled,
                max_segment_buffer_size=self.limits.max_segment_buffer_size,
                max_audio_buffer_size=self.limits.max_audio_buffer_size,
                max_pending_requests=self.limits.max_pending_requests,
                max_pending_speaker_sample_requests=self.limits.max_pending_speaker_sample_requests,
                client_kind=self.client_kind,
                # v2 audio requires the capture clock (single channel, server
                # STT — always on internally) AND the AUDIO_TIMELINE_V2
                # persistence admission AND a pusher capability acknowledgment.
                audio_timeline_v2=bool(getattr(self.state, 'capture_timeline_v2', False)),
                audio_timeline_spans=bool(getattr(self.state, 'capture_timeline_spans', False)),
                mirror_url=pushd_mirror_endpoint(self.request.uid, private_cloud=self.private_cloud_sync_enabled),
                pushd_url=pushd_endpoint(
                    self.request.uid,
                    cloud_tasks=is_listen_finalization_dispatch_enabled(),
                    listen_local_byok=self.conversations.listen_local_byok,
                ),
            ),
            ListenPusherSessionDeps(
                get_current_conversation_id=lambda: self.state.current_conversation_id,
                is_active=lambda: self.state.active,
                shutdown_event=self.state.shutdown_event,
                get_byok_keys=get_byok_keys,
                on_conversation_processed=self.conversations.on_conversation_processed,
                wait_for_event=wait_for_event,
                finish_recording_audio=(
                    getattr(self.receiver, 'finish_recording_audio', None) if self.private_cloud_sync_enabled else None
                ),
            ),
        )
        self.pusher_close = session.close
        self.pusher_audio_session = session
        self.transcript_send = session.transcript_send
        self.audio_bytes_send = session.audio_bytes_send if session.config.audio_bytes_enabled else None
        self.request_conversation_processing = session.request_conversation_processing
        self.request_recording_close = session.request_recording_close
        self.send_external_finalization_notice = session.send_external_finalization_notice
        self.send_speaker_sample_request = session.send_speaker_sample_request
        try:
            await session.connect()
        except PusherCircuitBreakerOpen:
            pass
        except Exception as error:
            logger.error('Pusher initial connection failed type=%s', type(error).__name__)
        if not session.is_connected():
            session.start_degraded()
        self.pusher_tasks = [
            self.task_supervisor.create_lifetime_task(session.transcript_consume(), name='pusher_transcript'),
            self.task_supervisor.create_lifetime_task(session.pusher_receive(), name='pusher_receive'),
            self.task_supervisor.create_lifetime_task(session.pusher_heartbeat(), name='pusher_heartbeat'),
        ]
        if session.config.audio_bytes_enabled:
            self.pusher_tasks.append(
                self.task_supervisor.create_lifetime_task(session.audio_bytes_consume(), name='pusher_audio')
            )

    def _ready_event(self) -> MessageServiceStatusEvent:
        """Name the provider actually serving this session on the `ready` event (#11306).

        The client clears its terminal-failure state on `ready`, so a bare event leaves a
        fallback socket that is about to die indistinguishable from a healthy session on
        the provider the user selected. `_create_stt_socket` can walk the fallback chain
        (#11695, #11752), so the serving provider is only knowable once the socket exists
        — resolving it any earlier is the attribution bug #11359 fixed on the
        terminal-failure path, which is why this reads `_serving_provider()` here rather
        than reusing a value from bootstrap.

        Optional fields use `exclude_none=True`, preserving the legacy payload when absent.
        """
        if self.use_custom_stt:
            # Custom-STT clients produce their own transcripts; no backend provider serves.
            return MessageServiceStatusEvent(status='ready')
        idle_heartbeat = None
        platform = getattr(getattr(self, 'client_device_context', None), 'platform', None)
        if platform == 'windows':
            self.state.idle_heartbeat_mode = _desktop_idle_heartbeat_mode(
                self.request, batch_only=getattr(self, 'server_batch_only', False)
            )
            if self.state.idle_heartbeat_mode == 'text':
                idle_heartbeat = 'v1'
        local_preview = bool(getattr(self, 'local_preview_batch', False))
        if getattr(self.receiver, 'cloud_live_suppressed', False):
            # Deferred stream: nothing serves yet, so name no provider.
            return MessageServiceStatusEvent(
                status='ready',
                idle_heartbeat=idle_heartbeat,
                **preview_status_fields(self, local_preview),
                server_batch_only=True if getattr(self, 'server_batch_only', False) else None,
            )
        serving = self.receiver._serving_provider()
        selected = getattr(self.stt_service_selected, 'value', self.stt_service_selected)
        fell_back = bool(serving) and bool(selected) and serving != selected
        return MessageServiceStatusEvent(
            status='ready',
            idle_heartbeat=idle_heartbeat,
            provider=serving,
            **preview_status_fields(self, local_preview),
            reason=f'fallback_from_{selected}' if fell_back else None,
        )

    @with_session_census('listen')
    async def run(self) -> None:
        if not isinstance(getattr(self, 'recovery_enabled', None), bool):
            self.recovery_enabled = session_recovery_enabled(self)
        token = current_recovery_enabled.set(self.recovery_enabled)
        cohort_token = current_routing_cohort.set(None)
        edge_token = current_listen_edge.set(getattr(self.request, 'listen_edge', False))
        demand_token = current_demand.set(None)
        policy_token = current_listen_policy.set(None)
        self._receive_scheduled = False
        try:
            await self._run()
        finally:
            telemetry_call(self, 'recording_stt', 'finish')
            if (early := getattr(self, 'early_packets', None)) is not None:
                await early.close()
            # Also a session that ended before _teardown (prepare's 1013 refusal): the registry is process-wide.
            unregister_listen_session(self)
            current_listen_policy.reset(policy_token)
            current_demand.reset(demand_token)
            current_listen_edge.reset(edge_token)
            current_routing_cohort.reset(cohort_token)
            current_recovery_enabled.reset(token)
            if not self._receive_scheduled:
                archive = getattr(getattr(self, 'receiver', None), 'raw_archive', None)
                if archive is not None and getattr(archive, 'durable', False) is True:
                    archive.finish_idle_writers()

    async def _run(self) -> None:
        if not await self._admit() or not await self._bootstrap():
            return
        register_listen_session(self)
        try:
            self.receiver.initialize_decoders()
        except Exception as error:
            logger.error('Codec decoder initialization failed type=%s', type(error).__name__)
            reason = 'LC3 codec is not available' if self.request.codec == 'lc3' else 'unsupported_audio_format'
            await self.request.websocket.close(code=self.state.close_code, reason=reason)
            return
        self.send_event(
            MessageServiceStatusEvent(event_type='service_status', status='initiating', status_text='Service Starting')
        )
        await self.conversations.send_last_conversation()
        self.send_event(
            MessageServiceStatusEvent(
                status='in_progress_conversations_processing', status_text='Processing Conversations'
            )
        )
        timed_out = await self.conversations.prepare()
        background: List[asyncio.Task[Any]] = []
        try:
            self.task_supervisor.start_session()
            await self.asend_event(
                MessageServiceStatusEvent(status='stt_initiating', status_text='STT Service Starting')
            )
            # Intent-to-treat cohort: snapshot before selection, including
            # initialization failures and fail-open sessions in the on arm.
            self._capture_cost_routing_arm()
            current_routing_cohort.set(self._routing_cohort)
            rollout = getattr(self, 'rollout_socket', None)
            if rollout is not None:
                rollout.terminal = 'initializing'
            if not await self.receiver.initialize_stt():
                return
            if rollout is not None:
                rollout.terminal = 'other'
            demand_task = self.receiver.ensure_live_demand_routing()
            if demand_task is not None:
                background.append(demand_task)
            record_listen_session_accepted(
                source=self.request.source,
                platform=self.client_device_context.platform,
                app_build=sanitize_app_build(getattr(self.client_device_context, 'app_version', None)),
            )
            if not self.use_custom_stt:
                self._no_audio_observation = ListenNoAudioObservation()
            # Do not advertise phone-file routing until empty cleanup is fenced.
            if self.local_preview_batch:
                cid = self.state.current_conversation_id
                if not cid or not await self.persistence.call(
                    quiet_finalization.arm,
                    self.request.uid,
                    cid,
                    self.conversation_creation_timeout,
                    mobile_preview=True,
                ):
                    self.local_preview_batch = False
                    restore_non_preview_path(self.receiver)
            await self._start_pusher()
            receive_task = self.task_supervisor.create_task(self.receiver.receive_data(), name='receive')
            self._receive_scheduled = True
            background.extend(
                [
                    self.task_supervisor.create_lifetime_task(self._heartbeat(), name='heartbeat'),
                    self.task_supervisor.create_lifetime_task(
                        self.transcripts.process_loop(), name='stream_transcript'
                    ),
                    self.task_supervisor.create_lifetime_task(self._record_usage_periodically(), name='record_usage'),
                    *self.pusher_tasks,
                ]
            )
            if getattr(self, 'allowance_operation', None) is not None:
                background.append(
                    self.task_supervisor.create_lifetime_task(self._allowance_watch(), name='allowance_watch')
                )
            if self.is_multi_channel:
                self.state.speaker_id_done.set()
            else:
                background.extend(
                    [
                        self.task_supervisor.create_lifetime_task(
                            self.conversations.lifecycle_loop(), name='lifecycle'
                        ),
                        self.task_supervisor.create_finite_task(
                            self.conversations.process_pending(timed_out), name='pending_convos'
                        ),
                        self.task_supervisor.create_finite_task(self.speakers.load_and_run(), name='speaker_id'),
                    ]
                )
            self.send_event(self._ready_event())
            result = await self.task_supervisor.supervise(receive_task=receive_task)
            logger.info('Listen supervisor exited reason=%s', result.reason)
            ordinary_close = self._ordinary_client_close(result)
            if self._supervisor_failed_transcription(result, ordinary_close=ordinary_close):
                self.state.live_transcription_failed = True
                self.state.live_transcription_failure_source = live_failure_source(result.reason)
            if receive_task.done() and not receive_task.cancelled():
                receive_error = receive_task.exception()
                if receive_error is not None:
                    raise receive_error
            close_bound: Optional[float] = None
            if self.recovery_enabled:
                if self.receiver.shutdown_deadline is None:
                    self.receiver.shutdown_deadline = (
                        replay_delivery.clock() + receiver_module.SHUTDOWN_DELIVERY_SECONDS
                    )
                close_bound = self.receiver.shutdown_deadline + receiver_module.SHUTDOWN_CLEANUP_SECONDS
            if not receive_task.done():
                self.state.active = False
                if ordinary_close:
                    await self._complete_receive(receive_task, deadline=cast(float, close_bound))
                elif self.recovery_enabled:
                    receive_task.cancel()
                    await self._complete_receive(receive_task, deadline=cast(float, close_bound))
                else:
                    receive_task.cancel()
                    try:
                        await receive_task
                    except asyncio.CancelledError:
                        pass
            self.state.shutdown_event.set()
            scope = getattr(self, 'allowance_operation', None)
            if scope is not None:
                scope.closed = True
                scope.changed.set()
            if self.recovery_enabled:
                await self.task_supervisor.drain_monitored(
                    timeout=self.limits.bg_drain_timeout, cancel=False, deadline=cast(float, close_bound)
                )
            else:
                await self.task_supervisor.drain_monitored(timeout=self.limits.bg_drain_timeout, cancel=False)
        except Exception as error:
            logger.error('Listen WebSocket operation failed type=%s', type(error).__name__)
            self.state.live_transcription_failed = True
            if getattr(self.state, 'live_transcription_failure_source', None) is None:
                self.state.live_transcription_failure_source = live_failure_source(operation_error=True)
        finally:
            await self._teardown()

    def _supervisor_failed_transcription(self, result: Any, *, ordinary_close: bool) -> bool:
        # ASGI 1006 is a departed client, not evidence of a provider failure.
        # A heartbeat may finish first after that same departure. Keep drain
        # policy separate from outcome classification: abnormal peers cannot
        # receive the graceful tail, but their attempts still match control.
        if (
            self.recovery_enabled
            and result.reason in {'disconnect', 'lifetime_done'}
            and self.receiver.client_closing
            and not self.state.stt_terminal_failure
            and self.state.close_code != 1011
            and not self.request.owner_persistence_blocked.is_set()
        ):
            return False
        return not ordinary_close and (
            result.reason in {'crash', 'lifetime_done'}
            or (result.reason == 'disconnect' and self.recovery_enabled and self.state.close_code == 1011)
        )

    def _ordinary_client_close(self, result: Any) -> bool:
        if not self.recovery_enabled or result.reason != 'lifetime_done':
            return False
        if self.state.stt_terminal_failure or self.request.owner_persistence_blocked.is_set():
            return False
        if self.state.close_code not in (1000, 1001):
            return False
        return (
            getattr(self.receiver, 'client_closing', False)
            or self.request.websocket.client_state != WebSocketState.CONNECTED
        )

    async def _complete_receive(self, receive_task: asyncio.Task[Any], *, deadline: float) -> None:
        remaining = lambda: max(0.0, deadline - replay_delivery.clock())
        _, pending = await asyncio.wait({receive_task}, timeout=remaining())
        if pending:
            receive_task.cancel()
            _, _ = await asyncio.wait({receive_task}, timeout=remaining())
        if receive_task.done() and not receive_task.cancelled():
            error = receive_task.exception()
            if error is not None:
                raise error

    async def _observe_pending_client_close(self) -> None:
        # A sender's WebSocketDisconnect carries a synthetic 1006 whatever the peer
        # sent, so read the queued disconnect frame for the client's real code. Data
        # frames queue ahead of it; the receive loop has left, so they are discarded.
        websocket = self.request.websocket
        if (
            getattr(self.state, 'ws_close_initiator', None) is not None
            or getattr(self.receiver, '_receiving', False)
            or websocket.client_state != WebSocketState.CONNECTED
        ):
            return
        deadline = time.monotonic() + CLOSE_FRAME_DRAIN_SECONDS
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=remaining)
            except Exception:
                return
            if message.get('type') == 'websocket.disconnect':
                note_ws_close(self.state, 'client', message.get('code', 1000))
                return

    def _cap_held_at_close(self) -> bool:
        # Paused at onset (cap_paused) or holding denied audio mid-session (live_hold.paused).
        receiver = getattr(self, 'receiver', None)
        hold = getattr(receiver, 'live_hold', None)
        return getattr(receiver, 'cap_paused', False) is True or getattr(hold, 'paused', False) is True

    async def _teardown(self) -> None:
        observation = getattr(self, '_no_audio_observation', None)
        if observation is not None:
            observation.close()
        teardown_started_at = time.monotonic()
        held_at_close = self._cap_held_at_close()
        try:
            await self._teardown_components()
        finally:
            record_listen_ws_close(self.state, held=held_at_close, teardown_started_at=teardown_started_at)
            if (failed_attempt := getattr(self.state, 'live_teardown_failure', None)) is not None:
                log_live_teardown_failure(self.state, *failed_attempt)
            try:
                record_background_transport_teardown(self, ended_at=teardown_started_at)
            except Exception as error:
                logger.warning('Background transport telemetry failed type=%s', type(error).__name__)
            # Receiver finish/drain can settle an exhausted leg or admit a
            # pending paid onset. Count the complete socket after those seams.
            cohort = getattr(self, '_routing_cohort', None)
            completion = getattr(self, '_routing_cohort_completion', None)
            if cohort is not None and completion is not None:
                cohort.finish(completion[0], terminal_after_text=completion[1])
            if not self.request.owner_persistence_blocked.is_set():
                try:
                    await run_blocking(storage_executor, self.parity_capture.persist)
                except Exception as error:
                    logger.warning('Listen parity capture teardown failed type=%s', type(error).__name__)

    async def _teardown_components(self) -> None:
        unregister_listen_session(self)
        self.state.shutdown_event.set()
        self.task_supervisor.end_session()
        owner_persistence_blocked = self.request.owner_persistence_blocked.is_set()
        if not owner_persistence_blocked:
            try:
                owner_persistence_blocked = await self.persistence.call(
                    _account_deletion_blocks_owner_persistence, self.request.uid
                )
            except Exception as error:
                logger.error('Listen teardown deletion fence unavailable type=%s', type(error).__name__)
                owner_persistence_blocked = True
        if owner_persistence_blocked:
            self.request.owner_persistence_blocked.set()
            await self.task_supervisor.drain_all(timeout=5.0, cancel=True)
        self._finish_live_transcription()
        self._record_session_transcript_outcome()
        if not owner_persistence_blocked:
            try:
                await self.transcripts.flush_translations()
            except Exception as error:
                logger.error('Translation flush failed type=%s', type(error).__name__)
        self.state.active = False
        telemetry_call(getattr(self, 'receiver', None), 'lane_meter', 'close')
        demand = getattr(self.receiver, 'live_demand', None)
        if demand is not None:
            demand.close()
            await demand.publish()
        try:
            self.receiver.finish()
        except Exception as error:
            logger.error('STT finish failed type=%s', type(error).__name__)
        if not owner_persistence_blocked:
            try:
                await self._flush_usage(final=True)
            except Exception as error:
                # The rest of this teardown finalizes the recording.
                logger.error('Final usage flush failed type=%s', type(error).__name__)
        await self._observe_pending_client_close()
        if self.request.websocket.client_state == WebSocketState.CONNECTED and not self.state.stt_terminal_failure:
            try:
                await self.request.websocket.close(code=self.state.close_code)
                note_ws_close(self.state, 'server', self.state.close_code)
            except Exception:
                pass
        if not owner_persistence_blocked and hasattr(getattr(self, 'conversations', None), 'drain_rotations'):
            await self.conversations.drain_rotations()  # per-row errors are contained; leftovers keep their quiet check
        conversation_id = self.state.current_conversation_id
        if conversation_id and not owner_persistence_blocked:
            archive = getattr(getattr(self, 'receiver', None), 'raw_archive', None)
            if archive is not None and getattr(archive, 'hold', False) is True:
                # An error close cancels the receiver before its audio is stored.
                closing = self.receiver.shutdown_deadline
                bound = None if closing is None else closing + receiver_module.SHUTDOWN_CLEANUP_SECONDS
                await archive.leave(within=None if bound is None else bound - replay_delivery.clock())
            try:
                if self.is_multi_channel:
                    await self.persistence.call(redis_db.remove_in_progress_conversation_id, self.request.uid)
                    await self.transcripts.flush_speaker_assignments(conversation_id)
                    await self.conversations.process_conversation(conversation_id)
                else:
                    conversation = await self.persistence.call(
                        conversations_db.get_conversation,
                        self.request.uid,
                        conversation_id,
                        read_site=FirestoreReadSite.LISTEN_RUNTIME_TEARDOWN,
                    )
                    quiet_armed = False
                    if conversation and conversation.get('source') in {'omi', 'phone'} and quiet_finalization.enabled():
                        try:
                            quiet_armed = await self.persistence.call(
                                quiet_finalization.arm,
                                self.request.uid,
                                conversation_id,
                                self.conversation_creation_timeout,
                                requires_byok=bool(get_byok_keys()),
                                **({'mobile_preview': True} if getattr(self, 'local_preview_batch', False) else {}),
                            )
                        except Exception as error:
                            logger.error('Quiet disconnect check persistence failed type=%s', type(error).__name__)
                    finalization_reason = getattr(self.state, 'finalization_reason', None)
                    batch_disconnect = 'legacy'
                    if conversation and server_batch_owned(conversation):
                        batch_disconnect = await self.conversations.disconnect_batch_producer(
                            conversation_id, reason=finalization_reason
                        )
                    if conversation and finalization_reason and batch_disconnect != 'fenced':
                        await self.persistence.call(
                            conversations_db.update_conversation,
                            self.request.uid,
                            conversation_id,
                            {'external_data.conversation_finalization_reason': finalization_reason},
                        )
                    if batch_disconnect == 'held':
                        await self.transcripts.flush_speaker_assignments(conversation_id)
                    elif (
                        batch_disconnect == 'legacy'
                        and listen_reconnect.enabled()
                        and await resumable_after_drop(self, conversation_id, conversation, quiet_owned=quiet_armed)
                    ):
                        # Holding a dropped capture open is part of the reconnect protocol. With the
                        # protocol off nothing can end the hold (no producer to drain), so the row
                        # never gets its close barrier and every reconnect rolls into a new empty
                        # generation. Off means finalize on drop, as before the protocol shipped.
                        await self.transcripts.flush_speaker_assignments(conversation_id)
                    elif (
                        conversation
                        and batch_disconnect != 'fenced'
                        and (
                            server_batch_owned(conversation)
                            or (
                                self.state.close_code == 1000
                                and getattr(conversation.get('source'), 'value', conversation.get('source'))
                                == 'desktop'
                                and (conversation.get('transcript_segments') or conversation.get('photos'))
                            )
                        )
                    ):
                        await self.transcripts.flush_speaker_assignments(conversation_id)
                        if await self.conversations.process_conversation(conversation_id):
                            current = await self.persistence.call(
                                redis_db.get_in_progress_conversation_id, self.request.uid
                            )
                            if current == conversation_id:
                                await self.persistence.call(
                                    redis_db.remove_in_progress_conversation_id, self.request.uid
                                )
            except Exception as error:
                logger.error('Conversation disconnect finalization failed type=%s', type(error).__name__)
        try:
            try:
                if not owner_persistence_blocked:
                    await self.receiver.flush_multi_channel_tail()
            finally:
                if self.pusher_close:
                    try:
                        await self.pusher_close()
                    except Exception as error:
                        logger.error('Pusher close failed type=%s', type(error).__name__)
            if self.onboarding_handler:
                self.onboarding_handler.cleanup()
            if self.language_observations is not None:
                await self.language_observations.summarize(None if owner_persistence_blocked else self.request.uid)
            if not owner_persistence_blocked:
                await self.task_supervisor.drain_all(timeout=5.0, cancel=True)
        finally:
            # After the transcript loop drained and before the matcher's maps clear (also when
            # cleanup failed): the ordinal ledger needs both the final segments and final naming.
            record_live_speaker_ordinals(getattr(self, 'speaker_ordinal_tracker', None), self.speakers)
        self.receiver.clear()
        self.transcripts.clear()
        self.speakers.clear()


async def run_listen_session(request: ListenRequest) -> None:
    runtime: Optional[ListenSessionRuntime] = None
    try:
        ensure_loop_lag_probe()
    except Exception as error:
        logger.warning('listen loop lag probe start failed: %s', type(error).__name__)
    try:
        runtime = ListenSessionRuntime(request)
        await runtime.run()
    finally:
        if runtime is not None and runtime.state.first_audio_byte_timestamp is None:
            record_listen_no_audio_teardown(
                source=request.source, platform=runtime.client_device_context.platform, state=runtime.state
            )

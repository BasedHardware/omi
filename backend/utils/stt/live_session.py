"""Managed live-leg construction, VAD ownership and provider epoch timelines."""

from __future__ import annotations

from config.policy.listen import service_models, listen_value

import asyncio
import os
import time
from collections import deque
from typing import TYPE_CHECKING, Any, Awaitable, Callable, cast

from starlette.websockets import WebSocketState

from utils.ws_drain import listen_restart_started
from utils.observability.fallback import FirstTextDeadlineDiagnostics, ReplayLagDiagnostics, record_fallback
from utils.observability.transcription import record_live_stt_audio_seconds
from utils.observability.routing_cohort import current_routing_cohort
from utils.observability.demand_cohort import current_transport_origin, telemetry_call
from utils.stt_cap_dispatch import CapSocket, session_admission, suppress_socket_audio, set_cap_capture
from utils.stt import streaming as st
from utils.dream_vocabulary import enabled as vocabulary_stt_enabled, keyterms
from utils.stt.live_failure import PendingLiveFailover, settle_terminal_socket
from utils.stt.live_outcome import LiveLegOutcome, record_managed_leg_handoff
from utils.stt.live_metrics import MANAGED_LEGS_OPEN, NONWINDOW_REPLAY_SETTLES
from utils.stt.live_reason import normalize_live_stt_reason
from utils.stt.live_rollout import window_allocation, window_language_supported
from config.live_stt_gpu_fleet import parakeet_window_endpoint
from utils.stt import replay_delivery
from utils.stt.replay_delivery import abort_replay_socket
from utils.stt.resilient_stream import trim_window_replay_to_anchor
from utils.stt.live_health import health, bounded_language
from utils.stt.live_router import connecting_target, target_circuit, TargetEngineMismatch, engine_matches
from utils.stt.live_target_connect import connect_modulate
from config.live_stt_registry import DEFAULT_IDS, Target, registry, routing_on
from config.stt_provider_policy import provider_for_model_token
from utils.stt.live_chain import connect_configured_chain
from config.audio_timeline import soniox_wire_ledger_enabled
from utils.stt.soniox_wire_ledger import capture_spans
from utils.stt.soniox_capture_axis import disable_socket_diagnostics, enabled as capture_axis_diagnostics_enabled
from config.live_stt_replay import (
    ReplayLimits,
    nonwindow_emitted_text_accounting_enabled,
    nonwindow_replay_settle_enabled,
)
from config.audio_timeline import live_capture_window_translator_sends_enabled
from config.live_stt_recovery import session_recovery_enabled
from config.live_stt_idle import idle_parakeet_failback_enabled
from utils.stt.recovery_state import current_recovery
from utils.stt.stream_close import ACCOUNT_REJECTION_REASONS
from utils.stt.no_text_rescue import NoTextRescue
from utils.stt.replay_capture_accounting import note_observed_spans
from utils.stt.local_send_diagnostics import record_local_send_failure
from utils.stt.socket import STTSocket, record_live_stt_socket_closed, record_live_stt_socket_open
from utils.stt.speaker_identity import SpeakerProviderEpoch
from utils.stt.vad_gate import VAD_GATE_MODE, VADStreamingGate, is_gate_enabled
from utils.transcribe_decisions import should_initialize_vad_gate, vad_gate_mode

if TYPE_CHECKING:
    from utils.stt.parakeet_window import SessionPcmGain

# Windowed TDT admits speech-only audio with a short hangover. The billed Deepgram
# gate keeps VAD_GATE_SPEECH_THRESHOLD (0.65) and a 4s tail; this leg keeps the same
# start threshold but a much shorter tail, because a growing window re-posts its own
# prefix and does not need 4s of trailing silence to avoid clipping a word.
#
# The threshold was briefly lowered to 0.5/0.35 to admit quiet far-field speech. That
# is no longer what admits it: the gate now scores a level-corrected copy (see
# SessionPcmGain), which lifts far-field admission from 73.7s to 91.7s on its own. The
# extra hysteresis bought only 5.6s more on that clip while costing words on dense
# speech, so the start threshold stays at the Deepgram value and gain does the work.
WINDOW_VAD_HANGOVER_MS = 300
WINDOW_VAD_SPEECH_THRESHOLD = 0.65
WINDOW_VAD_CONTINUE_THRESHOLD = 0.65


class LiveChainSession:
    def __init__(self, receiver: Any) -> None:
        self.receiver = receiver
        self.recovery_enabled = session_recovery_enabled(receiver)
        self.no_text_rescue = NoTextRescue(recovery_enabled=self.recovery_enabled)
        if not hasattr(receiver, '_stt_failed_targets'):
            receiver._stt_failed_targets = set()
        self.audio_seconds = 0.0
        self.last_end = 0.0
        self.generation = 0
        self.speech_ms = 0
        self.total_speech_ms = 0
        self.vad_mode = 'off'
        self._routing_target_entry: Target | None = None
        self.speaker_provider_epoch: SpeakerProviderEpoch | None = None
        self.parakeet_failbacks = 0

    def window_eligible(self) -> bool:
        host = self.receiver.host
        demand = getattr(self.receiver, 'live_demand', None)
        if demand is not None and not demand.eligible:
            demand = None
        uid = host.request.uid
        return bool(
            window_allocation(uid)
            and (demand.window_permitted if demand is not None else True)
            and window_language_supported(host.language, host.stt_language)
            and parakeet_window_endpoint()
        )

    def parakeet_failback_due(self, service: st.STTService) -> bool:
        """Spend this session's one idle-onset return to Parakeet (see config.live_stt_idle)."""
        if self.parakeet_failbacks or service != st.STTService.soniox or not idle_parakeet_failback_enabled():
            return False
        if st.normalized_stt_language(self.receiver.host.language) != 'en' or not self.window_eligible():
            return False
        if 'parakeet-window' not in {model.strip() for model in service_models(st.stt_service_models)}:
            return False  # The chain could not select the window: a handoff would only spend the attempt.
        from utils.stt import parakeet_window

        if not parakeet_window.admission.available() or st.parakeet_family_circuit_state() != 'closed':
            return False
        try:  # A benched or trial-stage window would reselect Soniox again: pure churn.
            target = next(entry for entry in registry() if entry.id == 'parakeet-window')
            state = health.cost_snapshot([target], 'en').get(target.id)
        except Exception:
            return False
        if state is None or state.stage < 100:
            return False
        self.parakeet_failbacks += 1
        return True

    def consume_speech_ms_delta(self) -> int:
        delta, self.speech_ms = self.speech_ms, 0
        return delta

    def get_metrics(self) -> dict[str, Any]:
        return {'mode': self.vad_mode, 'speech_ms_total': self.total_speech_ms}

    def to_json_log(self) -> dict[str, Any]:
        return {'event': 'managed_live_vad_metrics', **self.get_metrics()}

    @session_admission
    async def connect(
        self,
        sample_rate: int,
        epoch: Any = None,
        *,
        same_provider: bool = False,
        replay_start_sample: int = 0,
        demand_lane: str | None = None,
    ) -> STTSocket:
        host = self.receiver.host
        constructed: list[LiveLegSocket] = []
        language = host.stt_language
        uid = host.request.uid
        models = [m.strip() for m in service_models(st.stt_service_models)]
        keywords: list[str] = await keyterms(uid, host.vocabulary[:100] if host.vocabulary else [])
        dg_model = st.deepgram_fallback_model(language)
        demand = getattr(self.receiver, 'live_demand', None)
        if demand is not None and not demand.eligible:
            demand = None
        if demand is not None:
            self.no_text_rescue.enabled = False
        window_eligible = (
            window_allocation(uid)
            and (demand.window_permitted if demand is not None else True)
            and window_language_supported(host.language, language)
            and bool(parakeet_window_endpoint())
        )
        if demand is not None and not window_eligible:
            models = [model for model in models if model not in {'parakeet', 'parakeet-window'}]
        if demand_lane == 'parakeet':
            models = ['parakeet-window']
        elif demand_lane == 'vendor':
            models = [model for model in models if model not in {'parakeet', 'parakeet-window'}]
        rnnt_eligible = demand is None and st.parakeet_is_configured_fallback(language)
        parakeet_models = ([host.stt_model] if host.stt_service == st.STTService.parakeet else []) + models
        parakeet_token = next(
            (
                token
                for token in parakeet_models
                if (token == 'parakeet-window' and window_eligible) or (token == 'parakeet' and rnnt_eligible)
            ),
            None,
        )
        window = parakeet_token == 'parakeet-window'
        parakeet_allowed = parakeet_token is not None
        engine_models = {
            'parakeet': parakeet_token,
            'modulate': 'velma-2',
            'soniox': 'soniox',
            'deepgram': dg_model,
        }
        if any(token in models for token in ('parakeet', 'parakeet-window')) and not parakeet_allowed:
            record_fallback(
                component='stt_selection',
                from_mode='parakeet',
                to_mode=host.stt_service.value,
                reason=(
                    'capability_mismatch'
                    if not (
                        window_language_supported(host.language, language)
                        if 'parakeet-window' in models
                        else st.parakeet_supports_language(st.STTServingSurface.STREAMING, language)
                    )
                    else 'allocation_rejected'
                ),
                outcome='degraded',
            )
        generation = self.generation + 1
        offset = replay_start_sample / sample_rate if same_provider else self.audio_seconds

        def build_gate(is_window: bool) -> VADStreamingGate | None:
            if is_window:
                # No four-second silence tail: each early-flushed window must
                # contain speech, with only a short boundary hangover.
                gate = VADStreamingGate(
                    sample_rate=sample_rate,
                    channels=1,
                    mode='active',
                    speech_threshold=WINDOW_VAD_SPEECH_THRESHOLD,
                    continue_threshold=WINDOW_VAD_CONTINUE_THRESHOLD,
                    hangover_ms=WINDOW_VAD_HANGOVER_MS,
                )
                self.vad_mode = 'active'
                return gate
            override = getattr(getattr(host, 'request', None), 'vad_gate_override', None)
            if not should_initialize_vad_gate(override=override, global_gate_enabled=is_gate_enabled()):
                replay_ring = getattr(self.receiver, '_window_ring', None)
                if callable(replay_ring) and replay_ring() is not None:
                    # Accounting only: downstream providers still receive
                    # every byte and no new finalize signals. Otherwise an
                    # idle replacement with VAD disabled treats all silence
                    # as pending speech and fills the retained window ring.
                    self.vad_mode = 'shadow'
                    return VADStreamingGate(
                        sample_rate=sample_rate,
                        channels=1,
                        mode='shadow',
                        speech_threshold=WINDOW_VAD_SPEECH_THRESHOLD,
                        continue_threshold=WINDOW_VAD_CONTINUE_THRESHOLD,
                    )
                self.vad_mode = 'off'
                return None
            try:
                gate = VADStreamingGate(
                    sample_rate=sample_rate,
                    channels=1,
                    mode=vad_gate_mode(override=override, default_mode=VAD_GATE_MODE),
                )
            except Exception:
                self.vad_mode = 'off'
                record_fallback(
                    component='vad', from_mode='gated', to_mode='direct', reason='config_incomplete', outcome='degraded'
                )
                return None
            self.vad_mode = gate.mode
            return gate

        async def build(service: st.STTService) -> STTSocket:
            is_window = service == st.STTService.parakeet and window
            if same_provider and self.speaker_provider_epoch is not None:
                stream_epoch = self.speaker_provider_epoch
            else:
                stream_epoch = SpeakerProviderEpoch()
                self.speaker_provider_epoch = stream_epoch
            target = connecting_target.get()
            if target is not None and (
                target.family != service.value
                or not engine_matches(target, engine_models)
                or (target.id == 'parakeet-window' and not parakeet_window_endpoint())
            ):
                raise TargetEngineMismatch('Selected target differs from the session engine')
            try:
                gate = build_gate(is_window)
            except Exception:
                if is_window:
                    raise st.ParakeetConnectionError('config_incomplete')
                gate = None
                self.vad_mode = 'off'
                record_fallback(
                    component='vad', from_mode='gated', to_mode='direct', reason='config_incomplete', outcome='degraded'
                )
            passthrough = service == st.STTService.modulate
            if epoch is not None:
                epoch.set_validation_callback(
                    lambda provider, interval: self.receiver._record_elapsed_validation(provider, interval, gate)
                )

            def callback(segments: list[dict[str, Any]]) -> None:
                if leg.retired_for_replay:
                    return
                if generation != self.generation and not (epoch is not None and epoch.project_times):
                    return
                if epoch is not None:
                    epoch.provider_label = service.value
                if epoch is not None and epoch.project_times:
                    # Audio-timeline v2: the translator maps provider
                    # times through its accepted send spans onto the capture
                    # timeline's wall axis. It replaces this leg's own
                    # offset/last_end clock, so no generation offset is added.
                    # The translate itself reads unsynchronized timeline state,
                    # so it runs on the listen loop (Deepgram calls this from
                    # its SDK thread); the enqueue then follows the receiver's
                    # pinned persistence mode (v2 owner fencing vs clock-only).
                    def translate_on_loop(seg_list: list[dict[str, Any]]) -> None:
                        if leg.retired_for_replay:
                            return
                        translated = epoch.translate(seg_list)
                        if translated:
                            leg.note_selection_transcript(translated)
                            self.receiver._enqueue_epoch_segments(
                                translated, provider=service.value, speaker_epoch=stream_epoch
                            )

                    self.receiver._run_on_listen_loop(translate_on_loop, segments)
                    return
                if epoch is not None:
                    # Clock-only capture clock: attach the window from the
                    # provider's own timestamps, then keep this leg's legacy
                    # offset/last_end rebase (and gate remap) exactly as the
                    # pre-timeline managed chain did — flag-off emitted times
                    # stay monotonic across legs and byte-identical to main.
                    def attach_then_rebase(seg_list: list[dict[str, Any]]) -> None:
                        if leg.retired_for_replay:
                            return
                        translated = epoch.translate(seg_list)
                        if not translated:
                            return
                        epoch.place_visible_times(
                            translated, gate.remap_segments if gate is not None and not passthrough else None
                        )
                        translated.sort(key=lambda item: item['start'])
                        retained = []
                        for segment in translated:
                            segment_offset = 0.0 if epoch.replay_origin_sample is not None else offset
                            raw_start = segment_offset + max(0.0, float(segment['start']))
                            raw_end = segment_offset + max(0.0, float(segment['end']))
                            if raw_end <= self.last_end:
                                continue
                            start = max(self.last_end, raw_start)
                            end = max(start, raw_end)
                            if end <= start:
                                continue
                            segment['start'], segment['end'] = start, end
                            self.last_end = end
                            retained.append(segment)
                        if retained:
                            leg.note_selection_transcript(retained)
                            self.receiver._enqueue_epoch_segments(
                                retained, provider=service.value, speaker_epoch=stream_epoch
                            )

                    self.receiver._run_on_listen_loop(attach_then_rebase, segments)
                    return
                if gate is not None and not passthrough:
                    gate.remap_segments(segments)
                segments.sort(key=lambda item: item['start'])
                retained = []
                for segment in segments:
                    raw_start = offset + max(0.0, float(segment['start']))
                    raw_end = offset + max(0.0, float(segment['end']))
                    if raw_end <= self.last_end:
                        continue
                    start = max(self.last_end, raw_start)
                    end = max(start, raw_end)
                    if end <= start:
                        continue
                    segment['start'], segment['end'] = start, end
                    self.last_end = end
                    retained.append(segment)
                if retained:
                    leg.note_selection_transcript(retained)
                    self.receiver._enqueue_stt_segments(retained, provider=service.value, speaker_epoch=stream_epoch)

            raw = None
            origin = current_transport_origin.get()
            origin_token = current_transport_origin.set(
                'idle_reopened' if origin == 'idle_reopened' else ('replacement' if self.generation else 'initial')
            )
            try:
                if is_window:
                    from utils.stt.parakeet_window import connect_window

                    def new_window():
                        window_raw = connect_window(callback, sample_rate)
                        if self.no_text_rescue.enabled:
                            window_raw.allow_no_text_rescue = self.no_text_rescue.allow_window_rescue
                            window_raw.progress_deadline_enabled = True
                        return window_raw

                    admission = getattr(self.receiver, 'cap_admission', None)
                    if admission is None:
                        raw = new_window()
                    else:

                        async def open_window():
                            return new_window()

                        raw = CapSocket(
                            admission,
                            'parakeet',
                            sample_rate,
                            open_window,
                            new_window() if admission.allowed('parakeet') else None,
                        )
                elif service == st.STTService.parakeet:
                    raw = await st.process_audio_parakeet(callback, language, sample_rate, 1, keywords=keywords)
                elif service == st.STTService.soniox:
                    raw = await st.process_audio_soniox(
                        callback,
                        sample_rate,
                        language,
                        profile=host.language_profile,
                        idle_budget=getattr(self.receiver, 'soniox_idle_budget', None),
                    )
                elif service == st.STTService.modulate:
                    raw = await connect_modulate(
                        callback,
                        sample_rate,
                        language,
                        custom_terms=keywords if vocabulary_stt_enabled() else None,
                    )
                else:
                    raw = await st.process_audio_dg(
                        callback,
                        language,
                        sample_rate,
                        1,
                        model=dg_model or host.stt_model,
                        keywords=keywords,
                        is_active=lambda: host.state.active,
                    )
                if raw is None:
                    raise RuntimeError('Provider returned no socket')
                if epoch is not None:
                    # The selected fallback may differ from the receiver's
                    # initial service. Set its clock policy before first send.
                    epoch.provider_label = service.value
                leg = LiveLegSocket(raw, gate, self, service, sample_rate, is_window, passthrough, send_tracker=epoch)
                leg.speaker_provider_epoch = stream_epoch
                self.receiver.speaker_provider_epoch = stream_epoch
                replay_ring = getattr(self.receiver, '_window_ring', None)
                if not is_window and callable(replay_ring) and replay_ring() is not None:
                    # An empty snapshot still carries the obligation to retain
                    # future speech until this replacement emits text.
                    leg.enable_window_replay_tracking()
                constructed.append(leg)
                return leg
            except BaseException:
                if raw is not None:
                    raw.finish()
                raise
            finally:
                current_transport_origin.reset(origin_token)

        callbacks: dict[st.STTService, Callable[[], Awaitable[STTSocket]] | None] = {
            st.STTService.parakeet: (lambda: build(st.STTService.parakeet)) if parakeet_allowed else None,
            st.STTService.soniox: (
                (lambda: build(st.STTService.soniox)) if 'soniox' in models and os.getenv('SONIOX_API_KEY') else None
            ),
            st.STTService.modulate: (
                (lambda: build(st.STTService.modulate))
                if st.modulate_is_configured_fallback(language) and os.getenv('MODULATE_API_KEY')
                else None
            ),
            st.STTService.deepgram: (lambda: build(st.STTService.deepgram)) if dg_model else None,
        }
        if self.no_text_rescue.returning:
            # The lease is exhausted. Failback cannot silently re-admit a
            # paid successor when cheap capacity/permission is unavailable.
            callbacks = {
                service: callback if service == st.STTService.parakeet else None
                for service, callback in callbacks.items()
            }
            models = ['parakeet-window']
        primary_service = host.stt_service
        if demand_lane is not None:
            service = next(
                (
                    st.STTService(provider_for_model_token(model))
                    for model in models
                    if provider_for_model_token(model) in {'parakeet', 'soniox', 'modulate', 'deepgram'}
                ),
                None,
            )
            if service is None:
                raise st.ParakeetConnectionError('config_incomplete')
            primary_service = service
            callbacks = {
                key: value if (key == st.STTService.parakeet) == (demand_lane == 'parakeet') else None
                for key, value in callbacks.items()
            }
        primary = callbacks.get(primary_service)
        primary_missing = primary is None
        if primary_missing:

            async def unavailable() -> STTSocket:
                raise st.ParakeetConnectionError('config_incomplete')

            primary = unavailable
        try:
            if same_provider:
                if primary_missing:
                    raise st.ParakeetConnectionError('config_incomplete')
                try:
                    target = self._routing_target_entry if routing_on(uid) else None
                except ValueError:
                    target = None
                recovery = current_recovery.get()
                if recovery is not None:
                    if target is not None:
                        identity = target.id
                    elif host.stt_service.value == 'parakeet':
                        identity = engine_models.get('parakeet') or 'parakeet'
                    else:
                        identity = DEFAULT_IDS.get(host.stt_service.value) or host.stt_service.value
                    if not recovery.reserve(identity, host.stt_service.value):
                        raise st.ParakeetConnectionError('config_incomplete')
                token = connecting_target.set(target)
                try:
                    dial_budget = recovery.dial_budget() if recovery is not None else None
                    if dial_budget is not None:
                        async with asyncio.timeout(dial_budget):
                            socket, actual = await primary(), host.stt_service
                    else:
                        socket, actual = await primary(), host.stt_service
                    record_managed_leg_handoff(socket)
                finally:
                    connecting_target.reset(token)
            elif demand_lane is not None:
                socket, actual = await connect_configured_chain(
                    primary_service=primary_service,
                    connect_primary=primary,
                    callbacks=callbacks,
                    failed=set(),
                    models=models,
                    routing_models=engine_models,
                    routing_language=host.language,
                    routing_uid=uid if demand_lane == 'vendor' else None,
                    optional_handover=True,
                )
            else:
                socket, actual = await st.connect_stt_socket_with_fallback(
                    primary_service=host.stt_service,
                    connect_primary=primary,
                    connect_parakeet=callbacks[st.STTService.parakeet],
                    connect_soniox=callbacks[st.STTService.soniox],
                    connect_modulate=callbacks[st.STTService.modulate],
                    connect_deepgram=callbacks[st.STTService.deepgram],
                    failed=self.receiver._stt_failed_providers,
                    use_config=True,
                    routing_uid=uid,
                    routing_language=host.language,
                    routing_languages=tuple(getattr(host.language_profile, 'expected', ())),
                    routing_models=engine_models,
                    failed_targets=self.receiver._stt_failed_targets,
                )
        except asyncio.CancelledError:
            # A setup timeout/disconnect can arrive after a raw socket opens
            # but before the connector hands it back to the receiver.
            background_stt = getattr(self.receiver, 'background_stt', None)
            if self.recovery_enabled or (background_stt is not None and background_stt.paused):
                for candidate in constructed:
                    candidate.retire_for_replay()
                    candidate.mark_owner_teardown()
                    await abort_replay_socket(candidate)
            raise
        host.stt_service = actual
        if self.no_text_rescue.returning:
            self.no_text_rescue.returning = False
        self._routing_target_entry = getattr(socket, '_routing_target_entry', None)
        host.stt_model = {
            st.STTService.parakeet: 'parakeet-window' if window else 'parakeet',
            st.STTService.soniox: 'soniox',
            st.STTService.modulate: 'velma-2',
            st.STTService.deepgram: dg_model,
        }[actual]
        selected_epoch = getattr(socket, 'speaker_provider_epoch', None)
        if selected_epoch is not None:
            self.receiver.speaker_provider_epoch = selected_epoch
        self.generation = generation
        self.receiver.vad_gate = self
        return socket


# A provider gets this long after the last send of a span before an empty,
# fully-final answer for it counts as settled (real-time providers finalize
# within seconds; replayed audio is sent faster than real time).
NONWINDOW_SETTLE_GRACE_SECONDS = 15.0
_replay_clock = time.monotonic


class LiveLegSocket(STTSocket):
    manages_vad = True

    def __init__(
        self,
        raw: STTSocket,
        gate: VADStreamingGate | None,
        session: LiveChainSession,
        service: st.STTService,
        sample_rate: int,
        window: bool,
        passthrough: bool,
        send_tracker: Any = None,
    ) -> None:
        self.raw, self.gate, self.session = raw, gate, session
        self.service, self.sample_rate, self.window, self.passthrough = service, sample_rate, window, passthrough
        # Audio-timeline v2: the provider epoch translator that records
        # accepted sends and maps provider times to the capture timeline.
        self._send_tracker = send_tracker
        self._soniox_wire_ledger = service == st.STTService.soniox and soniox_wire_ledger_enabled()
        if self._soniox_wire_ledger and send_tracker is not None:
            bind_wire = getattr(raw, 'set_wire_ledger', None)
            if not callable(bind_wire):
                raise RuntimeError('Managed Soniox transport has no wire ledger')
            cast(Callable[[Any], None], bind_wire)(send_tracker)
        try:
            if service == st.STTService.soniox and send_tracker is not None and capture_axis_diagnostics_enabled():
                bind = getattr(raw, 'set_capture_axis_ledger', None)
                if callable(bind):
                    bind(
                        lambda: (
                            send_tracker.wire_audio_samples
                            if self._soniox_wire_ledger
                            else (send_tracker.send_map.last_provider_sample or 0)
                        )
                    )
        except Exception:
            disable_socket_diagnostics(raw)
        self.speaker_provider_epoch: SpeakerProviderEpoch | None = None
        self._dead = False
        self._local_death_reason: str | None = None
        self._terminal_reason: str | None = None
        self._seconds = 0.0
        self._replaying = False
        self._pending_selection: PendingLiveFailover | None = None
        self._ingest_gain: SessionPcmGain | None = None
        self._open_gauge_released = False
        self._first_speech_at: float | None = None
        self._speech_ms_for_health = 0
        self._transcript_outcome: str | None = None
        target = connecting_target.get()
        self._routing_target_entry = target
        self._routing_cohort = current_routing_cohort.get()
        self.routing_target = (
            target.id
            if target
            else (
                'parakeet'
                if service.value == 'parakeet' and not window
                else DEFAULT_IDS.get(service.value, service.value)
            )
        )
        self.routing_model = (
            'parakeet-window' if window else 'parakeet' if service.value == 'parakeet' else service.value
        )
        self.routing_endpoint = getattr(raw, 'routing_endpoint', None)
        self._health_language = bounded_language(session.receiver.host.language)
        self._cost_generations = health.cost_generations(self.routing_target, self._health_language)
        self.leg_outcome = LiveLegOutcome(
            self.routing_target,
            self._health_language,
            getattr(getattr(session.receiver.host, 'request', None), 'uid', None),
            self._cost_generations,
            health.record_session,
            client_has_left=self._client_has_left,
            text_seen=lambda: self._cost_text_seen,
        )
        self.recovery_enabled = session_recovery_enabled(session.receiver)
        self.leg_outcome.recovery_enabled = self.recovery_enabled
        self._cost_text_seen = False
        self._target_death_recorded = False
        self._closing_for_health = False
        try:
            self._routing_active = target is not None and routing_on(
                getattr(getattr(session.receiver.host, 'request', None), 'uid', None)
            )
        except ValueError:
            self._routing_active = False
        self._health_success: Callable[[], None] = lambda: None
        self._health_close: Callable[[], None] = lambda: None
        self.retired_for_replay = False
        self._no_text_rescue = getattr(session, 'no_text_rescue', None) or NoTextRescue(recovery_enabled=False)
        self._rescue_timer = None
        if self._no_text_rescue.active and not window:
            self._rescue_timer = asyncio.get_running_loop().call_later(
                self._no_text_rescue.remaining(), self._expire_rescue
            )
        self._replay_failure_reason: str | None = None
        self._replay_capacity_subtype: str | None = None
        self._emitted_capture_sample = 0
        # Non-window legs: quiet capture settled at the replay horizon because
        # the provider answered it with nothing (see window_replay_settle_through).
        self._settled_capture_sample = 0
        # Soniox legs: tracked speech sends older than the settle grace when
        # the provider last emitted final text (see _account_aged_sends).
        self._text_accounted_sample = 0
        self._settling = False
        self._pending_capture_sample: int | None = None
        self._speech_capture_end = 0
        # [first start sample, opened at, last noted at] per ~1 s of tracked speech sends.
        self._replay_capture_notes: deque[list[float]] = deque()
        self._last_text_at: float | None = None
        self._text_segments = 0
        self._placed_text_segments = 0
        self._tracks_window_replay = False
        self._replay_passthrough = False
        record_live_stt_socket_open(service.value)
        if window:
            from utils.stt.parakeet_window import SessionPcmGain, WINDOW_INGEST_AGC, WindowedParakeetSocket

            if isinstance(raw, CapSocket):
                raw.on_open(
                    lambda transport: transport.set_replay_progress_callback(self._trim_window_replay_to_anchor)
                )
            elif isinstance(raw, WindowedParakeetSocket):
                raw.set_replay_progress_callback(self._trim_window_replay_to_anchor)
            if WINDOW_INGEST_AGC:
                self._ingest_gain = SessionPcmGain()

    def window_replay_anchor_sample(self) -> int | None:
        from utils.stt.parakeet_window import WindowedParakeetSocket

        if not isinstance(self.raw, WindowedParakeetSocket) or self._send_tracker is None:
            return self._emitted_capture_sample if not self.window else None
        provider_sample = self.raw.replay_anchor_sample()
        if provider_sample is None:
            return None
        return self._send_tracker.send_map.map_sample(provider_sample)

    def window_replay_pending_sample(self) -> int | None:
        if not self.window:
            return self._pending_capture_sample
        boundary = getattr(self.raw, 'replay_pending_sample', None)
        if not self.window or self._send_tracker is None or not callable(boundary):
            return None
        sample = cast(Callable[[], int | None], boundary)()
        return self._send_tracker.send_map.map_sample(sample) if sample is not None else None

    def window_replay_accounted_span(self) -> tuple[int, int] | None:
        boundary = getattr(self.raw, 'replay_accounted_span', None)
        if not self.window or self._send_tracker is None or not callable(boundary):
            return None
        span = cast(Callable[[], tuple[int, int] | None], boundary)()
        if span is None:
            return None
        # Map the last included sample, avoiding the next accepted span across
        # a gated gap at a provider boundary. An evicted start keeps more audio.
        first = self._send_tracker.send_map.map_sample(span[0])
        last = self._send_tracker.send_map.map_sample(span[1] - 1)
        if last is None:
            return None
        return (0 if first is None else first, last + 1)

    def window_replay_diagnostics(self, first: int, end: int, projected_samples: int) -> ReplayLagDiagnostics | None:
        from utils.stt.parakeet_window import WindowedParakeetSocket

        if not self.window:
            return self._nonwindow_replay_diagnostics(first, end, projected_samples)
        if not isinstance(self.raw, WindowedParakeetSocket) or self._send_tracker is None:
            return None
        send_map = self._send_tracker.send_map
        admitted = send_map.accepted_samples_in_capture_range(first, end)
        rate = send_map.provider_sample_rate
        return self.raw.replay_diagnostics(projected_samples / rate, admitted / rate)

    def _nonwindow_replay_diagnostics(
        self, first: int, end: int, projected_samples: int
    ) -> ReplayLagDiagnostics | None:
        if not self._tracks_window_replay:
            return None
        rate = self.sample_rate
        admitted = -1.0
        if self._send_tracker is not None:
            send_map = self._send_tracker.send_map
            admitted = send_map.accepted_samples_in_capture_range(first, end) / send_map.provider_sample_rate
        pending_output = getattr(self.raw, 'has_pending_provider_output', None)
        return ReplayLagDiagnostics(
            capture_seconds=projected_samples / rate,
            admitted_seconds=admitted,
            seconds_since_text=-1.0 if self._last_text_at is None else _replay_clock() - self._last_text_at,
            posts_since_anchor=0,
            empty_posts_since_anchor=0,
            post_in_flight=False,
            empty_streak=0,
            cut_pending=False,
            pacing_wait=False,
            leg='nonwindow',
            speech_unemitted_seconds=max(0, self._speech_capture_end - self._replay_accounted_sample()) / rate,
            text_segments=self._text_segments,
            placed_text_segments=self._placed_text_segments,
            provider_output_pending=bool(pending_output()) if callable(pending_output) else None,
        )

    def _replay_accounted_sample(self) -> int:
        return max(self._emitted_capture_sample, self._settled_capture_sample, self._text_accounted_sample)

    def _account_aged_sends(self) -> None:
        """Account tracked speech sent at least the settle grace before final text.

        Soniox finalizes tokens in stream order within seconds, so final text
        now proves every send older than the grace was transcribed or answered
        empty, even when the translator could not place the text on the capture
        axis (prod 2026-10-20 overflow lines: median 224 text segments but 11
        placed, last text 2.9 s earlier, ~85 s of speech still unaccounted).
        Ring retention and the settle's no-pending-output rule are unchanged;
        only the unresolved-speech boundary advances.
        """
        if self.service != st.STTService.soniox or not nonwindow_emitted_text_accounting_enabled():
            return
        notes = self._replay_capture_notes
        cutoff = _replay_clock() - NONWINDOW_SETTLE_GRACE_SECONDS
        while notes and notes[0][2] <= cutoff:
            notes.popleft()
        bound = min((int(note[0]) for note in notes), default=self._speech_capture_end)
        self._text_accounted_sample = max(self._text_accounted_sample, min(bound, self._speech_capture_end))

    def window_replay_settle_through(self, floor: int) -> bool:
        """Settle a non-window leg's quiet replay span once it ages past the ring.

        VAD-positive noise, a cough or hangover that the provider correctly
        ignores never gets a text segment, so on its own it would hold the
        replay ring until it overflows into failover. Capture before ``floor``
        settles like an answered-empty window only when the leg is serving,
        the provider owes no partial or unflushed output, and every speech
        send before ``floor`` is older than the grace. Spans with pending
        provider output keep their replay obligation.
        """
        if self.window or not self._tracks_window_replay or not self.has_untranscribed_speech():
            return False
        pending = self._pending_capture_sample
        if pending is not None and pending >= floor:
            return False
        if not nonwindow_replay_settle_enabled() or self.is_connection_dead:
            return False
        pending_output = getattr(self.raw, 'has_pending_provider_output', None)
        if not callable(pending_output) or pending_output():
            return False
        notes = self._replay_capture_notes
        cutoff = _replay_clock() - NONWINDOW_SETTLE_GRACE_SECONDS
        while notes and notes[0][2] <= cutoff:
            notes.popleft()
        if notes and notes[0][0] < floor:
            return False
        if not self._settling:
            # Count episodes, not the per-packet advance of a span already settled.
            self._settling = True
            NONWINDOW_REPLAY_SETTLES.labels(provider=self.service.value).inc()
        self._settled_capture_sample = max(self._settled_capture_sample, floor)
        self._pending_capture_sample = self._settled_capture_sample if self.has_untranscribed_speech() else None
        return True

    @property
    def replay_lag_diagnostics(self) -> ReplayLagDiagnostics | None:
        return getattr(self.raw, 'replay_lag_diagnostics', None)

    @property
    def connection_cause(self) -> str | None:
        return getattr(self.raw, 'connection_cause', None)

    @property
    def first_text_diagnostics(self) -> FirstTextDeadlineDiagnostics | None:
        return getattr(self.raw, 'first_text_diagnostics', None)

    @property
    def capacity_subtype(self) -> str | None:
        return self._replay_capacity_subtype or getattr(self.raw, 'capacity_subtype', None)

    def has_untranscribed_speech(self) -> bool:
        if self.window:
            return bool(getattr(self.raw, 'has_untranscribed_speech')())
        return self._speech_capture_end > self._replay_accounted_sample()

    def fail(self, reason: str, *, capacity_subtype: str | None = None) -> None:
        if self.window:
            getattr(self.raw, 'fail')(reason, capacity_subtype=capacity_subtype)
            return
        if self._replay_failure_reason is None:
            self._replay_failure_reason = reason
            self._replay_capacity_subtype = capacity_subtype
        self._dead = True
        self._finish_transport()

    def retire_for_replay(self) -> None:
        # A failed epoch's accepted audio is being replayed elsewhere. Fence
        # callbacks already queued on the listen loop as well as future ones.
        self.retired_for_replay = True

    def _trim_window_replay_to_anchor(self) -> None:
        trim_window_replay_to_anchor(self.session.receiver._window_ring(), self)

    @property
    def is_connection_dead(self) -> bool:
        # Observing liveness never settles evidence. Only the serving owner
        # knows whether this death caused failover or was found during teardown.
        raw_dead = self.raw.is_connection_dead
        if raw_dead:
            self._latch_failure()
        elif self._dead and self._terminal_reason is not None:
            self.leg_outcome.observe_death()
        return self._dead or raw_dead

    def record_target_death(self, reason: str) -> bool:
        target = self._routing_target_entry
        if (
            not self._routing_active
            or target is None
            or (target.id == DEFAULT_IDS.get(target.family) and target.endpoint is None)
        ):
            return False
        if self._target_death_recorded:
            return True
        self._target_death_recorded = True
        circuit = target_circuit(target)
        if reason in ACCOUNT_REJECTION_REASONS:
            circuit.record_account_failure(
                float(listen_value('account_circuit_cooldown_seconds', 'STT_ACCOUNT_CIRCUIT_COOLDOWN_SECONDS', '1800')),
                error_class=reason,
            )
            health.quarantine_target(target.id, circuit.account_cooldown_seconds_remaining)
            health.quarantine(self.service.value, 'account', circuit.account_cooldown_seconds_remaining)
        elif getattr(self.raw, 'idle_reopen_failed', False) is True:
            circuit.record_failure()
        else:
            circuit.record_serve_failure(error_class=reason)
            health.quarantine(
                self.service.value, 'selection', circuit.serve_error_bench_seconds, endpoint=self.routing_endpoint
            )
        return True

    def _release_open_gauge(self) -> None:
        if not self._open_gauge_released:
            self._open_gauge_released = True
            record_live_stt_socket_closed(self.service.value)
            if self.leg_outcome.handed_off and not self.leg_outcome.transport_released:
                self.leg_outcome.transport_released = True
                MANAGED_LEGS_OPEN.labels(target=self.routing_target).dec()

    @property
    def death_reason(self) -> str | None:
        return self._terminal_reason or self._replay_failure_reason or self._local_death_reason or self.raw.death_reason

    @property
    def typed_death_reason(self) -> str | None:
        return (
            self._terminal_reason
            or self._replay_failure_reason
            or getattr(self.raw, 'typed_death_reason', None)
            or self._local_death_reason
        )

    @property
    def normalized_death_reason(self) -> str:
        # The serving decision owns the cause; observing raw liveness is pure.
        return (
            self.leg_outcome.reason
            or self._terminal_reason
            or normalize_live_stt_reason(self.typed_death_reason, self.death_reason)
        )

    def set_selection_outcome(self, pending: PendingLiveFailover) -> None:
        self._pending_selection = pending

    def note_selection_transcript(self, segments: list[dict[str, Any]]) -> None:
        if any(str(segment.get('text') or '').strip() for segment in segments):
            self._cost_text_seen = True
            if self._no_text_rescue.active and not self.window:
                self._no_text_rescue.note_transcript(segments)
        if self._tracks_window_replay:
            for segment in segments:
                end = segment.get('_capture_end_sample')
                if str(segment.get('text') or '').strip():
                    self._last_text_at = _replay_clock()
                    self._text_segments = min(1000000, self._text_segments + 1)
                    if isinstance(end, int):
                        self._placed_text_segments = min(1000000, self._placed_text_segments + 1)
                        self._emitted_capture_sample = max(self._emitted_capture_sample, end)
            if any(str(segment.get('text') or '').strip() for segment in segments):
                self._account_aged_sends()
            if not self.has_untranscribed_speech():
                self._pending_capture_sample = None
                self._settling = False
            elif self._pending_capture_sample is not None:
                self._pending_capture_sample = max(self._pending_capture_sample, self._replay_accounted_sample())
        if any(str(segment.get('text') or '').strip() for segment in segments) and self._transcript_outcome is None:
            deadline = max(1.0, float(listen_value('no_text_seconds', 'STT_NO_TEXT_SECONDS', '30')))
            if self._first_speech_at is not None and time.monotonic() - self._first_speech_at <= deadline:
                self._record_transcript_outcome('text')
            elif self._first_speech_at is not None:
                self._record_transcript_outcome('no_text')
        if self._pending_selection is not None:
            self._pending_selection.note_transcript(segments)

    def _record_transcript_outcome(self, outcome: str) -> None:
        if self._transcript_outcome is not None:
            return
        pause = getattr(self.session.receiver, 'background_stt', None)
        if outcome == 'no_text' and pause is not None and pause.paused:
            return  # A planned drain is not provider-health evidence.
        self._transcript_outcome = outcome
        if self.routing_endpoint:
            health.record(
                self.service.value, self.session.receiver.host.language, outcome, endpoint=self.routing_endpoint
            )
        else:
            health.record(self.service.value, self.session.receiver.host.language, outcome)
        if self._routing_active:
            if outcome == 'text':
                self._health_success()
            else:
                self._health_close()

    def _check_no_text_deadline(self) -> None:
        if self._first_speech_at is None or self._transcript_outcome is not None:
            return
        if time.monotonic() - self._first_speech_at >= max(
            1.0, float(listen_value('no_text_seconds', 'STT_NO_TEXT_SECONDS', '30'))
        ):
            self._record_transcript_outcome('no_text')

    @property
    def defers_selection_success(self) -> bool:
        return self.window or self._routing_active

    def set_health_callbacks(self, on_success: Callable[[], None], on_close: Callable[[], None]) -> None:
        from utils.stt.parakeet_window import WindowedParakeetSocket

        if self._routing_active:
            self._health_success, self._health_close = on_success, on_close
        elif self.window and isinstance(self.raw, CapSocket):
            self.raw.on_open(lambda transport: transport.set_health_callbacks(on_success, on_close))
        elif isinstance(self.raw, WindowedParakeetSocket):
            self.raw.set_health_callbacks(on_success, on_close)

    def _note_replay_capture(self, data: bytes, start_sample: int | None) -> None:
        if start_sample is None:
            return
        if self._pending_capture_sample is None:
            self._pending_capture_sample = max(start_sample, self._replay_accounted_sample())
            self._settling = False
        self._speech_capture_end = max(self._speech_capture_end, start_sample + len(data) // 2)
        self._note_replay_send(start_sample)

    def _note_replay_send(self, start_sample: int) -> None:
        if self.window:
            return
        now = _replay_clock()
        notes = self._replay_capture_notes
        while notes and notes[0][2] <= now - NONWINDOW_SETTLE_GRACE_SECONDS:
            notes.popleft()
        if notes and now - notes[-1][1] < 1.0:
            notes[-1][2] = now
        else:
            notes.append([start_sample, now, now])

    def _send_unscored_replay_capture(self, data: bytes, start_sample: int | None = None) -> bool:
        self._note_replay_capture(data, start_sample)
        return LiveLegSocket.send(self, data, start_sample=start_sample)

    def enable_window_replay_tracking(self) -> None:
        """Retain future speech on a window-origin replacement, even without replay."""
        if self._tracks_window_replay:
            return
        self._tracks_window_replay = True
        gate = self.gate
        if gate is None:
            # Only a window-origin replacement without VAD uses this wrapper.
            setattr(self, 'send', self._send_unscored_replay_capture)
            return
        process = gate.process_audio

        def process_replay_capture(data, wall_time, score_pcm=None, *, start_sample=None):
            try:
                if self._replay_passthrough:
                    mode = gate.mode
                    gate.mode = 'shadow'
                    try:
                        output = process(data, wall_time, score_pcm, start_sample=start_sample)
                    finally:
                        gate.mode = mode
                else:
                    output = process(data, wall_time, score_pcm, start_sample=start_sample)
            except Exception:
                # send() keeps its existing VAD fail-open policy. Account this
                # unscored packet and future direct packets conservatively.
                self._note_replay_capture(data, start_sample)
                setattr(self, 'send', self._send_unscored_replay_capture)
                raise
            if output.is_speech:
                self._note_replay_capture(data, start_sample)
            return output

        # Install once, after failover. Never-failed sessions retain the original
        # send path, with no additional per-send branches or progress writes.
        setattr(gate, 'process_audio', process_replay_capture)

    def send(self, data: bytes, start_sample: int | None = None) -> bool:
        if suppress_socket_audio(self.raw, data, start_sample=start_sample):
            return True
        if self._closing_for_health:
            return False
        if self.is_connection_dead:
            return False
        from utils.stt.parakeet_window import WindowedParakeetSocket

        score_pcm: bytes | None = None
        if self._ingest_gain is not None:
            # Gain a copy for Silero only. Stored / posted bytes stay original
            # so the posted stage is the only scale the decoder sees.
            score_pcm = self._ingest_gain.apply(data)
            if isinstance(self.raw, WindowedParakeetSocket):
                self.raw.observe_session_peak(self._ingest_gain.peak)
        output = None
        if self.gate is not None:
            try:
                # Synthetic wall clock follows received audio. Positive epoch
                # avoids VAD's zero sentinel. Silero scores the level-corrected
                # copy; pre-roll and audio_to_send stay original-level.
                output = self.gate.process_audio(data, 1.0 + self._seconds, score_pcm, start_sample=start_sample)
            except Exception:
                telemetry_call(self.session.receiver.host, 'recording_stt', 'gate_lost')
                if self.window:
                    self._local_death_reason = 'vad_failed'
                    self._dead = True
                    try:
                        self.raw.finish()
                    finally:
                        self._latch_failure()
                        self._release_open_gauge()
                    record_fallback(
                        component='vad',
                        from_mode='gated',
                        to_mode='none',
                        reason='connection_lost',
                        outcome='exhausted',
                    )
                    return False
                record_fallback(
                    component='vad', from_mode='gated', to_mode='direct', reason='other', outcome='degraded'
                )
                self.gate.mode = 'off'
                self.gate = None
                self.session.vad_mode = 'off'
        if output is not None and not self._replaying:
            telemetry_call(self.session.receiver.host, 'recording_stt', 'score', len(data) // 2, output.is_speech)
        observe = getattr(self.raw, 'observe_vad', None)
        if (
            getattr(self.raw, 'idle_close_enabled', False) is True
            and callable(observe)
            and output is not None
            and self.gate is not None
            and not self._replaying
        ):
            observe(output, self.gate.mode)
        audio = data if output is None or self.passthrough else output.audio_to_send
        if output is not None and output.is_speech and self._first_speech_at is None:
            self._first_speech_at = time.monotonic()
        if output is not None and output.is_speech:
            self._speech_ms_for_health += int(len(data) / (self.sample_rate * 2) * 1000)
        self._check_no_text_deadline()
        if self.window and output is not None and output.is_speech:
            if isinstance(self.raw, WindowedParakeetSocket):
                self.raw.mark_speech()
        sent_spans: tuple[tuple[int, int], ...] = ()
        if start_sample is not None and audio:
            if audio is data:
                sent_spans = ((start_sample, len(data) // 2),)
            else:
                sent_spans = tuple(output.send_spans) if output is not None else ()
        record_before_finalize = live_capture_window_translator_sends_enabled()
        send_phase = 'usage_accounting'
        try:
            if audio:
                if not self.window and not self._no_text_rescue.can_admit(len(audio) / (self.sample_rate * 2)):
                    self._expire_rescue()
                    return False
                try:
                    send_phase = 'capture_mapping'
                    token = capture_spans.set(sent_spans) if self._soniox_wire_ledger else None
                    try:
                        self._configure_idle_cost_reselect()
                        set_cap_capture(self.raw, audio, sent_spans)
                        send_phase = 'raw_send'
                        sent = self.raw.send(audio)
                    finally:
                        if token is not None:
                            capture_spans.reset(token)
                except Exception as error:
                    record_local_send_failure(self.service, send_phase, self.raw, error)
                    # A raised send is transport evidence unless the socket
                    # already owns a more specific bounded cause.
                    self._latch_failure(reason='connection_lost')
                    self._dead = True
                    self._finish_transport()
                    return False
                if sent is not True:
                    record_local_send_failure(self.service, 'raw_refused', self.raw)
                    # False is a send symptom only while the raw socket still
                    # reports alive. A dead socket with unknown diagnostics is
                    # a connection loss, and typed causes win in normalization.
                    try:
                        raw_dead = bool(self.raw.is_connection_dead)
                    except Exception:
                        raw_dead = True
                    self._latch_failure(reason='connection_lost' if raw_dead else 'send_failed')
                    self._finish_transport()
                    self._dead = True
                    return False
                send_phase = 'usage_accounting'
                if self._routing_cohort is not None and getattr(self.raw, 'idle_close_enabled', False) is not True:
                    self._routing_cohort.paid_audio(self.service.value, len(audio) / (self.sample_rate * 2))
                if not self.window:
                    self._no_text_rescue.audio(self.service.value, len(audio) / (self.sample_rate * 2))
            if record_before_finalize and self._send_tracker is not None and not self._soniox_wire_ledger:
                send_phase = 'capture_mapping'
                note_observed_spans(self._send_tracker, sent_spans, 'managed_chain')
            if output is not None and output.should_finalize:
                send_phase = 'finalize'
                if self.window and isinstance(self.raw, WindowedParakeetSocket):
                    self.raw.finalize(vad_pause=True)
                else:
                    self.raw.finalize()
        except Exception as error:
            record_local_send_failure(self.service, send_phase, self.raw, error)
            self._local_death_reason = 'send_failed'
            self._dead = True
            self._finish_transport()
            return False
        self._idle_send_spans = sent_spans
        if (
            sent_spans
            and self._send_tracker is not None
            and not record_before_finalize
            and not self._soniox_wire_ledger
        ):
            self._send_tracker.send_path = 'managed_chain'
            self._send_tracker.note_accepted_spans(sent_spans)
        duration = len(data) / (self.sample_rate * 2)
        if self.window and output is not None and isinstance(self.raw, WindowedParakeetSocket):
            self.raw.observe_capture(output.is_speech, duration)
        self._seconds += duration
        speech_ms = self.gate.consume_speech_ms_delta() if self.gate is not None else 0
        if not self._replaying:
            self.session.audio_seconds += duration
            self.session.speech_ms += speech_ms
            self.session.total_speech_ms += speech_ms
        if speech_ms and not self._replaying:
            record_live_stt_audio_seconds(
                provider=self.service.value,
                platform=self.session.receiver._telemetry_platform(),
                seconds=speech_ms / 1000,
            )
        return True

    @property
    def replay_limits(self) -> Any:
        """Typed endpoint limits: the selected target's declaration first."""
        target = self._routing_target_entry
        declared = getattr(target, 'replay', None) if target is not None else None
        if isinstance(declared, ReplayLimits):
            return declared
        declared = getattr(self.raw, 'replay_limits', None)
        if isinstance(declared, ReplayLimits):
            return declared
        return ReplayLimits(max_frame_bytes=replay_delivery.REPLAY_PACKET_BYTES)

    def _leg_recovery_enabled(self) -> bool:
        pinned = getattr(getattr(self, 'leg_outcome', None), 'recovery_enabled', None)
        if isinstance(pinned, bool):
            return pinned
        enabled = getattr(self, 'recovery_enabled', None)
        if isinstance(enabled, bool):
            return enabled
        return session_recovery_enabled(getattr(self, 'session', None))

    async def wait_send_capacity(self, limit: int | None = None, timeout: float | None = None) -> bool:
        if not self._leg_recovery_enabled():
            return not self.is_connection_dead
        wait = getattr(self.raw, 'wait_send_capacity', None)
        if not callable(wait):
            return not self.is_connection_dead
        try:
            return await cast(Callable[..., Awaitable[bool]], wait)(limit=limit, timeout=timeout)
        except TypeError:
            return await cast(Callable[[], Awaitable[bool]], wait)()

    def replay_send(self, data: bytes, start_sample: int) -> bool:
        ring = getattr(self.session.receiver, '_window_ring', None)
        # Source admission and capture retention already decided this replay
        # span. A different VAD score must not discard or finalize its middle.
        self._replay_passthrough = callable(ring) and ring() is not None
        if self._replay_passthrough and not self.window:
            self.enable_window_replay_tracking()
            # The source epoch admitted this span. A different VAD decision
            # during replay cannot erase its still-unfulfilled obligation.
            if self._pending_capture_sample is None:
                self._pending_capture_sample = start_sample
            self._speech_capture_end = max(self._speech_capture_end, start_sample + len(data) // 2)
            # Record send time even when this leg's VAD scores the span silent:
            # the settle grace must cover every replayed obligation.
            self._note_replay_send(start_sample)
        self._replaying = True
        try:
            return self.send(data, start_sample=start_sample)
        finally:
            self._replaying = False
            self._replay_passthrough = False

    @property
    def idle_close_enabled(self) -> bool:
        return getattr(self.raw, 'idle_close_enabled', False) is True

    @property
    def idle_cost_reselect_requested(self) -> bool:
        return getattr(self.raw, 'idle_cost_reselect_requested', False) is True

    def _configure_idle_cost_reselect(self) -> None:
        configure = getattr(self.raw, 'set_cost_reselect_managed', None)
        if callable(configure):
            configure(
                self.session.recovery_enabled and getattr(self.session.receiver, 'recovery', None) is not None,
                lambda: self.session.parakeet_failback_due(self.service),
            )

    def note_dropped(self, start_sample: int, samples: int, *, resent: bool = False) -> None:
        """Audio the live tail discarded: later words, and later legs, start after it."""
        if not resent:  # Resent audio was counted when the refused connection took it.
            self.session.audio_seconds += samples / self.sample_rate
        if self._send_tracker is not None:
            self._send_tracker.note_dropped(start_sample, samples)

    async def complete_send(self) -> bool:
        if getattr(self.raw, 'idle_reopen_cost_reselect_pending', False) is True:
            request = cast(Callable[[], Awaitable[bool]], getattr(self.raw, 'request_cost_reselect'))
            return await request()
        offset = getattr(self.raw, 'set_resume_provider_offset', None)
        if self._send_tracker is not None and callable(offset):
            offset(
                self._send_tracker.wire_provider_samples or 0
                if self._soniox_wire_ledger
                else self._send_tracker.last_send_provider_start
            )
        complete = getattr(self.raw, 'complete_send', None)
        completed = (
            await cast(Callable[[], Awaitable[bool]], complete)() if callable(complete) else not self.is_connection_dead
        )
        if not completed and getattr(self.raw, 'idle_reopen_failed', False) is True:
            self.leg_outcome.claim(self.typed_death_reason or 'connection_lost', connect=True)
        return completed

    def commit_send(self) -> None:
        commit = getattr(self.raw, 'commit_send', None)
        if callable(commit):
            commit()

    def send_admitted_audio(self, data: bytes, spans: Any) -> bool:
        if suppress_socket_audio(self.raw, data):
            return True
        from utils.stt.soniox_idle import unaccepted_onset

        data, spans = unaccepted_onset(data, spans, self._send_tracker)
        if not data:
            return True
        self._idle_send_spans = spans
        token = capture_spans.set(tuple(spans)) if self._soniox_wire_ledger else None
        try:
            self._configure_idle_cost_reselect()
            set_cap_capture(self.raw, data, spans)
            accepted = self.raw.send(data)
        finally:
            if token is not None:
                capture_spans.reset(token)
        if accepted and self._routing_cohort is not None and getattr(self.raw, 'idle_close_enabled', False) is not True:
            self._routing_cohort.paid_audio(self.service.value, len(data) / (self.sample_rate * 2))
        if accepted and self._send_tracker is not None and spans:
            if not self._soniox_wire_ledger:
                self._send_tracker.note_accepted_spans(spans)
            self._note_replay_capture(data, spans[0][0])
        return accepted

    def take_unsent_packet(self) -> Any:
        data = self.take_unsent_audio()
        return (data, getattr(self, '_idle_send_spans', ())) if data else None

    def take_unsent_audio(self) -> bytes:
        take = getattr(self.raw, 'take_unsent_audio', None)
        return cast(Callable[[], bytes], take)() if callable(take) else b''

    def finalize(self) -> None:
        self.raw.finalize()

    def _expire_rescue(self) -> None:
        self._rescue_timer = None
        if not self.retired_for_replay and not self._closing_for_health and not self._client_has_left():
            self.fail('no_text_rescue_complete')

    def _latch_failure(self, *, reason: str | None = None) -> None:
        if self._terminal_reason is None:
            self._terminal_reason = normalize_live_stt_reason(self.typed_death_reason, self.death_reason, reason)
        self.leg_outcome.observe_death()

    def _finish_transport(self) -> None:
        if self._rescue_timer is not None:
            self._rescue_timer.cancel()
            self._rescue_timer = None
        self._closing_for_health = True
        try:
            self.raw.finish()
        finally:
            self._check_no_text_deadline()
            if (
                self._transcript_outcome is None
                and self._first_speech_at is not None
                and self._speech_ms_for_health >= 1000
            ):
                self._record_transcript_outcome('no_text')
            if self._transcript_outcome is None and self._routing_active:
                self._health_close()
            self._release_open_gauge()

    def _client_has_left(self) -> bool:
        controller = getattr(self.session.receiver, 'recovery', None)
        if controller is not None:
            return controller.client_has_left()
        host = self.session.receiver.host
        state = getattr(host, 'state', None)
        if getattr(state, 'active', None) is False:
            return True
        shutdown = getattr(state, 'shutdown_event', None)
        if shutdown is not None and shutdown.is_set() is True:
            return True
        client = getattr(getattr(host, 'request', None), 'websocket', None)
        return (
            listen_restart_started(client)
            or getattr(client, 'client_state', None) == WebSocketState.DISCONNECTED
            or getattr(client, 'application_state', None) == WebSocketState.DISCONNECTED
        )

    def mark_owner_teardown(self) -> None:
        if self.leg_outcome.owner_closing:
            return
        # Snapshot the already-published death latch before the owner fence or
        # any close/await. Provider callbacks run on this same serving loop.
        # A pre-existing death stays evidence if the client is still eligible
        # at the first claim, even if the 1s monitor lost the race.
        if not self.leg_outcome.claimed and self.is_connection_dead:
            self._latch_failure()
            if self._leg_recovery_enabled():
                settle_terminal_socket(self, self.service.value, self.normalized_death_reason, departing=True)
            else:
                settle_terminal_socket(self, self.service.value, self.normalized_death_reason)
        self.leg_outcome.owner_closing = True

    def finish(self) -> None:
        if not self.leg_outcome.claimed:
            self.mark_owner_teardown()
        try:
            self._finish_transport()
        finally:
            if self._pending_selection is not None:
                self._pending_selection.note_failure(None)
            self.leg_outcome.close(self._cost_text_seen)

    async def drain_and_close(self) -> None:
        if not self.leg_outcome.claimed:
            self.mark_owner_teardown()
        self._closing_for_health = True
        try:
            await st.drain_stt_socket(self.raw)
        finally:
            self.finish()

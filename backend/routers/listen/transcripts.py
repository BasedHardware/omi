"""Transcript, translation, and live-content persistence for listen sessions."""

from __future__ import annotations

import asyncio
import functools
import logging
import math
import time
import uuid
from utils.speakers.context import name_only_allowed
from collections import deque
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple, cast

from fastapi.websockets import WebSocketDisconnect

from config.translation import resolve_ondemand_config
from config.recorded_time import late_audio_intake_enabled
from routers.listen.capture_merges import snapshot_proofs, acknowledge_proofs
from models.capture_window_proof import CaptureWindowProof
from config.live_capture import capture_window_reason
from routers.listen.coverage import publish_committed, committed_snapshot
from utils.stt.transcript_admission import AdmissionState, admit_segments
from config.refactor_modes import serving_for
from utils.metrics import OMI_CAPTURE_EVIDENCE_ENVELOPES_TOTAL


from google.api_core.exceptions import Forbidden, Unauthorized

from database.live_producer import LiveProducer
from models.finalization_owner import FinalizationOwnedElsewhere
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    require_active_account,
    require_conversation_not_tombstoned,
)
from database.outbox_firestore import FirestoreEnrichmentOutbox
from database.firestore_read_metrics import FirestoreReadSite
from models.conversation import Conversation
from models.conversation_enums import ConversationSource
from models.conversation_photo import ConversationPhoto
from models.message_event import (
    SegmentsDeletedEvent,
    SpeakerLabelSuggestionEvent,
    TranslationEvent,
)
from models.transcript_segment import (
    SpeakerIdentityStatus,
    TranscriptSegment,
    Translation,
    transcript_segment_for_client,
)
from routers.listen.persistence import ConversationCache
from routers.listen.contracts import WS_WRITE_TIMEOUT_SECONDS, persisted_started_seconds
from routers.listen.producer_wait import early_packets_pending
from utils.app_integrations import trigger_realtime_integrations
from utils.enrichment import outbox as enrichment, tail_repair
from utils.audio_timeline import UNPLACED_SEGMENT_OFFSET
from utils.conversations.factory import deserialize_conversation
from utils.conversations.recorded_time import is_late, recorded_span
from utils.sync.late_audio import ingest_late_transcript
from utils.sync.stage import InvalidSyncStage
from utils.sync.assignment_errors import SyncAssignmentSuperseded
from utils.metrics import (
    OMI_AUDIO_TIMELINE_SEGMENTS_TOTAL,
    OMI_LIVE_AUDIO_CAPTURE_WINDOWS_TOTAL,
    OMI_LIVE_AUDIO_CAPTURE_ATTRIBUTION_TOTAL,
)
from utils.observability.demand_cohort import telemetry_call
from utils.observability.fallback import record_fallback
from utils.manual_speaker_assignments import LiveTranscriptMerge
import config.speaker_match_scores as match_scores
from utils.speaker_assignment import process_speaker_assigned_segments, should_update_speaker_to_person_map
from utils.speaker_identification import detect_speaker_introduction
from utils.stt.streaming import sort_segments_by_start
from utils.stt.speaker_identity import ConversationSpeakerIdAllocator
from utils.transcribe_decisions import (
    is_user_self_match,
    person_id_for_client,
    resolve_photo_conversation_source,
    should_queue_speaker_embedding,
    should_skip_speaker_detection,
)
from database._client import is_document_size_limit_error, is_permanent_firestore_write_rejection
from utils.transcribe_store import conversations_db, user_db
from utils.translation import TranslationService
from utils.translation_cache import ConversationLanguageState, TranscriptSegmentLanguageCache
from utils.translation_coordinator import TranslationCoordinator
from utils.translation_demand import DemandPolicy
from utils.product_telemetry import emit_product_event

logger = logging.getLogger(__name__)
MAX_V2_PERSIST_ATTEMPTS = 5
# At most one rollover per interval away from a row that permanently refuses speech (full, denied or
# corrupt): the fresh row normally accepts the retained batch at once, and when it cannot be opened the
# session must not churn generations.
OVERSIZED_ROLLOVER_PROBE_SECONDS = 60.0
# Once the session is ending, host.wait() returns at once: this pause keeps the final drain from spinning
# the event loop, and the backoff cap keeps the last retries inside the bounded drain.
SHUTDOWN_DRAIN_PAUSE_SECONDS = 0.05
SHUTDOWN_FALLBACK_BURST = 16
SHUTDOWN_RETRY_SECONDS = 1.0
LEGACY_VALUE_ERROR_ROLLOVER_FAILURES = 5


def _legacy_persist_reason(error: Exception) -> str:
    # Only audited, fixed prefixes may reach logs. SDK/validation/codec errors
    # can include document paths or user content even before their first colon.
    reason = str(error).split(':', 1)[0][:60]
    if reason in {
        'undecodable transcript_segments',
        'undecodable json blob',
        'undecodable manual_speaker_assignments',
        'Cyclic transcript segment absorption',
    }:
        return reason
    return 'other'


def _observe_refusal(speaker, reason, scope=None):
    observation = getattr(speaker, 'diagnostics', None)
    if observation:
        observation.observe(reason, scope or '')


def _observe_embedding_admission(speaker, raw, enabled):
    if not enabled:
        _observe_refusal(speaker, 'disabled', raw.get('speaker_id_scope'))
    elif not speaker.person_embeddings:
        _observe_refusal(speaker, 'no_prints', raw.get('speaker_id_scope'))
    elif raw.get('person_id') or raw.get('is_user'):
        _observe_refusal(speaker, 'already_labeled', raw.get('speaker_id_scope'))
    elif raw.get('speaker_id') in speaker.speaker_to_person:
        _observe_refusal(speaker, 'already_mapped', raw.get('speaker_id_scope'))


def _stage_tail_rewrite(
    uid: str, conversation_id: str, client, transaction, current: dict, updates: dict, deferred: bool
):
    try:
        if not enrichment.owns_runtime():
            return None
    except InvalidSyncStage:
        # Without a known stage neither the queue nor a repair marker has a
        # safe destination. Keep the speech and report only after commit.
        return functools.partial(
            record_fallback,
            component='sync_dispatch',
            from_mode='end_tail',
            to_mode='none',
            reason='unconfigured',
            outcome='degraded',
            log=logger,
        )
    if deferred:
        return tail_repair.remember(client, transaction, uid, conversation_id, current, updates, time.time())
    require_active_account(transaction, client, uid)
    require_conversation_not_tombstoned(transaction, client, uid, conversation_id)
    now = time.time()
    try:
        wake = tail_repair.enqueue(FirestoreEnrichmentOutbox(client), transaction, uid, conversation_id, current, now)
    except (ConversationEffectFenced, FinalizationOwnedElsewhere, Forbidden, Unauthorized, PermissionError):
        raise
    except Exception as error:
        raise enrichment.tail_refresh.EnqueueFailed() from error
    if current.get(enrichment.tail_refresh.PENDING):
        transaction.delete(tail_repair.marker(client, uid, conversation_id))
        updates[enrichment.tail_refresh.PENDING] = None
    return wake


class LateTranscriptReplyError(RuntimeError):
    """Late speech committed, but its read-side reply could not be built."""


class LateTranscriptSuperseded(LateTranscriptReplyError):
    """Late speech's anchor is user-managed: acknowledge it, never replay it."""


class LegacyPhotoPersistError(RuntimeError):
    """Speech committed; retry the photos without replaying that speech."""


class TranscriptProcessor:
    # The legacy batch being saved, apart from the buffers new speech arrives in: only a confirmed write
    # clears it, so no failure, retry or cancellation between the drain and the commit can lose it.
    unsaved_segments: Sequence[Dict[str, Any]] = ()
    unsaved_photos: Sequence[ConversationPhoto] = ()
    _legacy_persist_failures = 0

    def _producer_kwargs(self) -> dict[str, LiveProducer]:
        producer = getattr(self, 'live_producer', None)
        return {'live_producer': producer} if producer is not None else {}

    def __init__(self, host: Any, *, live_producer: Optional[LiveProducer] = None):
        self.host = host
        self.live_producer = live_producer
        self.checkpoint_inflight: dict[str, str | None] = {}
        self.checkpoint_pending: set[str] | None = None
        self.checkpoint_owner: str | None = None
        self.checkpoint_commits = 0
        self.media_admission = AdmissionState()
        self.segment_buffer: deque[Dict[str, Any]] = deque(maxlen=host.limits.max_segment_buffer_size)
        self.photo_buffer: deque[ConversationPhoto] = deque(maxlen=host.limits.max_photo_buffer_size)
        self.cache = ConversationCache(self._load_conversation)
        self.current_session_segments: Dict[str, bool] = {}
        self._capture_merge_tails: Dict[str, Dict[str, CaptureWindowProof]] = {}
        self.suggested_segments: set[str] = set()
        self.speaker_id_allocator = ConversationSpeakerIdAllocator()
        self.language_cache = TranscriptSegmentLanguageCache()
        self.translation_service = TranslationService()
        self.translation_lock = asyncio.Lock()
        self.translation_enabled = host.translation_language is not None
        self.translation_coordinator: Optional[TranslationCoordinator] = None
        self._last_translation_demand_generation = -1
        self._last_translation_demand_conversation: Optional[str] = None
        if self.translation_enabled:
            self.translation_coordinator = TranslationCoordinator(
                target_language=host.translation_language or 'en',
                translation_service=self.translation_service,
                on_translation_ready=self._on_translation_ready,
                language_state=ConversationLanguageState(host.translation_language or 'en'),
                expected_languages=getattr(getattr(host, 'language_profile', None), 'expected', ()),
                realtime_interpreter=getattr(getattr(host, 'request', None), 'source', None) == 'phone_call',
                uid=str(getattr(host.request, 'uid', '') or ''),
                demand=getattr(getattr(host, 'receiver', None), 'translation_demand', None),
                spawn_task=getattr(host, 'spawn', None),
            )
        self._flush_failures = 0
        self._flush_backoff_until = 0.0
        self._v2_retry_counts: Dict[str, int] = {}
        self._v2_legacy_fallback: deque[Dict[str, Any]] = deque(maxlen=host.limits.max_segment_buffer_size)
        self._v2_legacy_fallback_ids: set[str] = set()
        self._v2_fallback_retry_until: Dict[str, float] = {}
        self._v2_fallback_failures: Dict[str, int] = {}
        self._v2_retry_until = 0.0
        self._v2_committed_ids: set[str] = set()
        self._v2_photos_committed = False
        self._v2_photos_requeued = False
        self._v2_photo_failures = 0
        # Legacy (flag-off) live persist: a failed drain is retained and retried with backoff so
        # one poison document (Firestore 1 MiB) or a transient error cannot crash the supervised
        # stream_transcript task and tear the session down.
        self._legacy_retry_until = 0.0
        self._legacy_persist_failures = 0
        # Paces the rollover that leaves a row Firestore permanently refuses to grow.
        self._oversized_rollover_probe_at = 0.0

    def _queue_v2_retry(self, segments: List[Dict[str, Any]]) -> None:
        """Retry uncommitted text, then retain it for unplaced v1 persistence."""
        queued_ids = {str(raw.get('id') or '') for raw in self.segment_buffer}
        for raw in reversed(segments):
            key = str(raw.get('id') or '')
            if key in self._v2_committed_ids:
                continue
            if key in self._v2_legacy_fallback_ids:
                continue
            if key and key in queued_ids:
                continue
            attempts = self._v2_retry_counts.get(key, 0) + 1
            if attempts > MAX_V2_PERSIST_ATTEMPTS:
                self._v2_retry_counts.pop(key, None)
                OMI_AUDIO_TIMELINE_SEGMENTS_TOTAL.labels(mode='v2', outcome='persist_retry_exhausted').inc()
                # The v2 batch path has exhausted its bounded budget. Keep a
                # pristine copy until the ordinary segment transaction can
                # persist it without claiming any capture placement.
                self._queue_v2_fallback(raw, reason='other')
                continue
            self._v2_retry_counts[key] = attempts
            self._v2_retry_until = max(self._v2_retry_until, time.monotonic() + min(8.0, 0.5 * 2 ** (attempts - 1)))
            if len(self.segment_buffer) == self.segment_buffer.maxlen:
                # A concurrent provider callback may have filled the buffer
                # while this batch was in flight. Never let maxlen evict text.
                self._queue_v2_fallback(raw)
            else:
                self.segment_buffer.appendleft(raw)
                if key:
                    queued_ids.add(key)

    def _queue_v2_fallback(self, raw: Dict[str, Any], *, reason: str = 'capacity_full') -> None:
        """Move overflow to the bounded, unplaced legacy persistence lane."""
        key = str(raw.get('id') or '')
        if key in self._v2_legacy_fallback_ids:
            return
        if len(self._v2_legacy_fallback) == self._v2_legacy_fallback.maxlen:
            OMI_AUDIO_TIMELINE_SEGMENTS_TOTAL.labels(mode='v2', outcome='persist_fallback_exhausted').inc()
            logger.error('Audio-timeline transcript capacity exhausted; refusing provider batch')
            raise RuntimeError('Audio-timeline transcript persistence capacity exhausted')
        self._v2_retry_counts.pop(key, None)
        self._v2_legacy_fallback.append(dict(raw))
        self._v2_legacy_fallback_ids.add(key)
        record_fallback(
            component='other',
            from_mode='v2_segment_persist',
            to_mode='v1_unplaced_persist',
            reason=reason,
            outcome='degraded',
        )

    async def _persist_v1_unplaced(self, raw: Dict[str, Any]) -> None:
        """Use the legacy segment transaction, keeping the SEND owner and ID."""
        owner = raw.get('_conversation_id') or self.host.state.current_conversation_id
        if not owner:
            raise RuntimeError('No conversation owner for unplaced transcript fallback')
        is_current = owner == self.host.state.current_conversation_id
        data = await self.cache.get(owner, force_refresh=True) if is_current else await self._load_conversation(owner)
        if not data:
            raise RuntimeError('Conversation unavailable for unplaced transcript fallback')
        unplaced = dict(raw)
        unplaced.update(start=UNPLACED_SEGMENT_OFFSET, end=UNPLACED_SEGMENT_OFFSET, audio_alignment='unplaced')
        unplaced.pop('audio_capture_run', None)
        if raw.get('_checkpoint_owner') and isinstance(data.get('started_at'), datetime):
            base = data['started_at'].timestamp()
            start = raw.get('_capture_abs_start')
            end = raw.get('_capture_abs_end')
            if isinstance(start, (float, int)) and isinstance(end, (float, int)):
                unplaced.update(start=start - base, end=end - base, audio_capture_start=start, audio_capture_end=end)
                unplaced.pop('audio_alignment', None)
        segment = TranscriptSegment(**unplaced, speech_profile_processed=True)
        result = await self._update_live_conversation(
            deserialize_conversation(data),
            [segment],
            [],
            datetime.now(timezone.utc),
            None,
            audio_timeline=None,
            update_finished_at=False,
        )
        if result is None:
            raise RuntimeError('Legacy unplaced transcript persistence returned no receipt')
        self.current_session_segments[str(segment.id)] = segment.speech_profile_processed
        if is_current and not self._owner_persistence_blocked():
            await self._deliver_segments([item.model_dump() for item in result[1]])

    def _queue_v2_photos(self, photos: List[ConversationPhoto]) -> None:
        if not photos or self._v2_photos_committed or self._v2_photos_requeued:
            return
        self._v2_photos_requeued = True
        self._v2_photo_failures += 1
        if self._v2_photo_failures > MAX_V2_PERSIST_ATTEMPTS:
            logger.error('Audio-timeline photo persist exhausted retries count=%s', len(photos))
            record_fallback(
                component='other', from_mode='v2_photo_persist', to_mode='none', reason='other', outcome='exhausted'
            )
            return
        self._v2_retry_until = max(
            self._v2_retry_until, time.monotonic() + min(8.0, 0.5 * 2 ** (self._v2_photo_failures - 1))
        )
        self.photo_buffer.extendleft(reversed(photos))

    async def _load_conversation(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        data = await self.host.persistence.call(
            conversations_db.get_conversation,
            self.host.request.uid,
            conversation_id,
            read_site=FirestoreReadSite.LISTEN_TRANSCRIPT_CACHE_LOAD,
        )
        if data is not None and data.get('transcript_segments') is None:
            # A row can be persisted with the field explicitly null rather than
            # merely absent; every caller here treats it as a list (Conversation
            # model validation, ConversationSpeakerIdAllocator.hydrate).
            data['transcript_segments'] = []
        return data

    def enqueue(self, segments: List[Dict[str, Any]]) -> None:
        for raw in segments:
            if not raw.get('id'):
                raw['id'] = str(uuid.uuid4())
        # refactor: superseded by utils.stt.transcript_admission when MEDIA_NOISE_MODE=serve
        segments = admit_segments(self.host.request.uid, segments, origin='live', state=self.media_admission)
        if (pending := getattr(self, 'checkpoint_pending', None)) is not None:
            pending.update(
                str(raw['id'])
                for raw in segments
                if (raw.get('_conversation_id') or raw.get('_checkpoint_owner') or self.checkpoint_owner)
                == self.checkpoint_owner
            )
        if not getattr(self.host.state, 'capture_timeline_v2', False):
            self._report_evicted_segments(len(segments))
            for raw in segments:
                owner = raw.get('_checkpoint_owner') or getattr(self, 'checkpoint_owner', None)
                if owner:
                    raw['_checkpoint_owner'] = owner
                self.segment_buffer.append(raw)
            return
        # The callback is synchronous. Admit the whole batch before changing
        # either queue; if both bounded lanes are full, fail visibly rather
        # than silently evicting a previously accepted transcript.
        pending_cap = self.segment_buffer.maxlen
        fallback_cap = self._v2_legacy_fallback.maxlen
        if pending_cap is None or fallback_cap is None:
            raise RuntimeError('Audio-timeline transcript queues must be bounded')
        free_v2 = pending_cap - len(self.segment_buffer)
        free_fallback = fallback_cap - len(self._v2_legacy_fallback)
        if len(segments) > free_v2 + free_fallback:
            OMI_AUDIO_TIMELINE_SEGMENTS_TOTAL.labels(mode='v2', outcome='persist_fallback_exhausted').inc()
            logger.error('Audio-timeline transcript capacity exhausted; refusing provider batch')
            raise RuntimeError('Audio-timeline transcript persistence capacity exhausted')
        for raw in segments[:free_v2]:
            self.segment_buffer.append(raw)
        for raw in segments[free_v2:]:
            self._queue_v2_fallback(raw)

    async def _on_translation_ready(
        self, segment_id: str, translated_text: str, _detected_language: str, conversation_id: str
    ) -> bool:
        if not self.host.translation_language:
            return False
        if not self.host.state.active and not (
            getattr(self, 'translation_coordinator', None)
            and self.translation_coordinator._flushing  # type: ignore[reportPrivateUsage]
        ):
            return False
        # TranslationCoordinator invokes this callback from a bare task and only catches
        # (RuntimeError, ValueError), so a persist failure escaping here aborts the batch loop and
        # silently drops the translations for every remaining segment. Keep the failure contained.
        try:
            async with self.translation_lock:
                if self._owner_persistence_blocked():
                    return False
                config = resolve_ondemand_config()
                coordinator = getattr(self, 'translation_coordinator', None)
                context = coordinator.result_context(segment_id, conversation_id) if coordinator else None
                if context is not None and context[1] == 'viewed_v1' and not config.gate_enabled:
                    return False
                if config.gate_enabled:
                    if context is None:
                        current = await self.cache.get(conversation_id, force_refresh=True)
                        source = next(
                            (
                                s.get('text', '')
                                for s in (current or {}).get('transcript_segments', [])
                                if s.get('id') == segment_id
                            ),
                            '',
                        )
                        context = (source, 'legacy', None)
                    if self._owner_persistence_blocked():
                        return False
                    source_text, policy_version, reservation = context
                    committed = await self.host.persistence.call(
                        conversations_db.materialize_translation,
                        self.host.request.uid,
                        conversation_id,
                        segment_id,
                        source_text,
                        self.host.translation_language,
                        translated_text,
                        source_hint=(coordinator.source_language if coordinator else ''),
                        policy_version=policy_version,
                        reservation=reservation,
                        **self._producer_kwargs(),
                    )
                    if self._owner_persistence_blocked():
                        return committed is not None
                    if committed is not None and conversation_id == self.host.state.current_conversation_id:
                        await self.cache.get(conversation_id, force_refresh=True)
                        if not self._owner_persistence_blocked():
                            self.host.send_event(TranslationEvent(segments=[committed]))
                    return committed is not None
                conversation = (
                    await self.cache.get(conversation_id)
                    if conversation_id == self.host.state.current_conversation_id
                    else await self._load_conversation(conversation_id)
                )
                if not conversation or self._owner_persistence_blocked():
                    return False
                for index, segment in enumerate(conversation.get('transcript_segments', [])):
                    if segment['id'] != segment_id:
                        continue
                    translations = segment.get('translations', [])
                    translation = Translation(lang=self.host.translation_language, text=translated_text).model_dump()
                    replacement = next(
                        (
                            i
                            for i, value in enumerate(translations)
                            if value.get('lang') == self.host.translation_language
                        ),
                        None,
                    )
                    if replacement is None:
                        translations.append(translation)
                    else:
                        translations[replacement] = translation
                    conversation['transcript_segments'][index]['translations'] = translations
                    written = await self.host.persistence.call(
                        conversations_db.update_conversation_segments,
                        self.host.request.uid,
                        conversation_id,
                        conversation['transcript_segments'],
                        data_protection_level=(
                            self.cache.protection_level
                            if conversation_id == self.host.state.current_conversation_id
                            else None
                        ),
                        # Opt out of the unconditional DELETE_FIELD sentinel so this ~0.6s
                        # write loop stays cheap when no projection is present. The segment
                        # transaction still clears a projection that is actually on the
                        # document (a finalize overlapping capture).
                        invalidate_client_processing=False,
                        segment_update_fields=('translations',),
                        **self._producer_kwargs(),
                        return_segments=True,
                    )
                    if isinstance(written, list) and conversation_id == self.host.state.current_conversation_id:
                        self.cache.update_segments(conversation_id, written)
                        accepted = next((s for s in written if s['id'] == segment_id), None)
                        if accepted is not None and not self._owner_persistence_blocked():
                            self.host.send_event(TranslationEvent(segments=[accepted]))
                        return accepted is not None
                    return bool(written)
        except Exception as error:
            logger.error(
                'Translation persist failed segment=%s uid=%s type=%s',
                segment_id,
                self.host.request.uid,
                type(error).__name__,
            )
        return False

    def _owner_persistence_blocked(self) -> bool:
        blocked = getattr(self.host.request, 'owner_persistence_blocked', None)
        return blocked is not None and blocked.is_set()

    async def _update_live_conversation(
        self,
        conversation: Conversation,
        segments: List[TranscriptSegment],
        photos: List[ConversationPhoto],
        finished_at: datetime,
        started_at: Optional[datetime],
        audio_timeline: Optional[Dict[str, Any]] = None,
        update_finished_at: bool = True,
    ) -> Optional[tuple[Conversation, List[TranscriptSegment], List[str]]]:
        # The owner read can yield to deletion. Use the existing cancellation
        # paths to retain unconfirmed speech and photos without dispatching.
        if self._owner_persistence_blocked():
            raise asyncio.CancelledError
        origin = started_at or getattr(conversation, 'started_at', None)
        fresh_segments = [segment.model_dump() for segment in segments]
        if late_audio_intake_enabled() and not photos and is_late(recorded_span(origin, fresh_segments), finished_at):
            # A socket is transport, not proof that this speech is happening
            # now. Keep its historical words out of live lifecycle/episodes.
            snapshot = conversation.model_dump()
            snapshot['started_at'] = origin
            snapshot['data_protection_level'] = self.cache.protection_level
            try:
                assigned = await self.host.persistence.call(
                    ingest_late_transcript,
                    self.host.request.uid,
                    snapshot,
                    fresh_segments,
                    custom_stt=getattr(self.host, 'use_custom_stt', None),
                    session_sync=getattr(self.host, 'private_cloud_sync_enabled', None),
                )
            except SyncAssignmentSuperseded:
                # The retry anchor is user-managed, so the chunk is already
                # owned by that row. Acknowledge the batch and stop: replaying
                # it can only raise the same user-authority guard again.
                if getattr(self.host.state, 'capture_timeline_v2', False):
                    self._v2_committed_ids.update(str(segment.id) for segment in segments)
                logger.debug('event=late_transcript outcome=superseded')
                telemetry_call(self.host, 'recording_stt', 'unsaved', conversation.id)
                raise LateTranscriptSuperseded('late transcript anchor is user managed') from None
            telemetry_call(self.host, 'recording_stt', 'committed', assigned, segments)
            if getattr(self.host.state, 'capture_timeline_v2', False):
                self._v2_committed_ids.update(str(segment.id) for segment in segments)
            try:
                # Assignment returns a write plan: encrypted fields and delete
                # transforms are not a Conversation. Let the normal read path
                # resolve transforms and decode every protected field.
                read_row = await self._load_conversation(assigned['id'])
                if not read_row:
                    raise ValueError('Committed late conversation unavailable for reply')
                saved = deserialize_conversation(read_row)
            except Exception as error:
                record_fallback(
                    component='other',
                    from_mode='late_transcript_reply',
                    to_mode='none',
                    reason='other',
                    outcome='degraded',
                    log=logger,
                )
                logger.warning('Late transcript committed; reply unavailable type=%s', type(error).__name__)
                raise LateTranscriptReplyError from error
            late_ids = getattr(self, '_late_conversation_ids', set())
            if len(late_ids) >= 256:
                late_ids.pop()
            late_ids.add(saved.id)
            self._late_conversation_ids = late_ids
            return saved, saved.transcript_segments, []
        updated: List[TranscriptSegment] = []
        removed: List[str] = []
        if segments:
            # Transcript delivery stays live. Coverage publication below waits
            # for the original audio's window receipt before releasing WAL.
            # Preserve unmerged speech until the transaction reads the current receipt.
            # Apply live identity to the fresh copy as well: the merge compares
            # speaker_match_source, and a recognized persisted word has
            # live_embedding while a raw provider word does not.
            speaker = self.host.speakers
            speaker_version = getattr(self.host.state, 'speaker_map_version', 0)
            speaker_dirty = self.host.state.speaker_map_dirty
            targets = (
                [*conversation.transcript_segments, *segments]
                if speaker_dirty
                else [*conversation.transcript_segments[-1:], *segments]
            )
            process_speaker_assigned_segments(targets, speaker.segment_assignments, speaker.speaker_to_person)
            self._apply_speaker_identity_statuses(targets)
            fresh = [segment.model_dump() for segment in segments]
            self._capture_merge_tails = getattr(self, "_capture_merge_tails", {})
            source_map = self.host.state.source_position_map
            capture_evidence = committed_snapshot(self.host, conversation.id, segments)
            written = await self.host.persistence.call(
                conversations_db.update_conversation_segments,
                self.host.request.uid,
                conversation.id,
                [segment.model_dump() for segment in targets],
                live_segments=fresh,
                **self._producer_kwargs(),
                stage_tail_rewrite=functools.partial(_stage_tail_rewrite, self.host.request.uid, conversation.id),
                live_capture_reasons={str(s.id): s.capture_window_reason for s in segments},
                **snapshot_proofs(self._capture_merge_tails, conversation.id, segments),
                started_at=started_at,
                audio_timeline=audio_timeline,
                capture_evidence=capture_evidence,
                finished_at=finished_at if update_finished_at else None,
                data_protection_level=self.cache.protection_level,
                invalidate_client_processing=False,
            )
            OMI_CAPTURE_EVIDENCE_ENVELOPES_TOTAL.labels(
                path='live',
                status=(
                    'mapped'
                    if self.host.state.source_position_map and self.host.state.source_position_map.runs
                    else 'unknown'
                ),
            ).inc()
            if not isinstance(written, LiveTranscriptMerge):
                return None
            telemetry_call(self.host, 'recording_stt', 'committed', conversation.id, segments)
            committed = {str(segment.id) for segment in segments}
            if hasattr(self, 'checkpoint_inflight'):
                for sid in committed:
                    self.checkpoint_inflight.pop(sid, None)
            if getattr(self, 'checkpoint_owner', None) == conversation.id and self.checkpoint_pending is not None:
                self.checkpoint_commits += len(self.checkpoint_pending & committed)
                self.checkpoint_pending.difference_update(committed)
            if not getattr(self.host.state, 'capture_timeline_v2', False):
                # Later reply/photo/coverage work can fail after this commit.
                # Such faults must never earn a cross-generation text replay.
                self._legacy_segments_committed = True
            if getattr(self.host.state, 'capture_timeline_v2', False):
                self._v2_committed_ids.update(str(segment.id) for segment in segments)
            acknowledge_proofs(self._capture_merge_tails, conversation.id, written.capture_proofs)
            serialised = written.segments
            by_id = {s['id']: TranscriptSegment(**s) for s in serialised}
            if not getattr(self.host.state, 'capture_timeline_v2', False):
                source_windows = {s.id: s.audio_capture_start for s in targets}
                for sid in written.updated_ids:
                    segment = by_id[sid]
                    known = segment.audio_capture_start is not None and segment.audio_capture_end is not None
                    reason = (
                        'known_window'
                        if known
                        else ('merge_unavailable' if source_windows.get(sid) is not None else 'missing_window')
                    )
                    OMI_LIVE_AUDIO_CAPTURE_WINDOWS_TOTAL.labels(
                        outcome='persisted' if known else 'unavailable', reason=reason
                    ).inc()
                    attribution = 'known_window' if known else capture_window_reason(written.capture_reasons.get(sid))
                    OMI_LIVE_AUDIO_CAPTURE_ATTRIBUTION_TOTAL.labels(population='version', reason=attribution).inc()
                    if sid in written.created_ids:
                        OMI_LIVE_AUDIO_CAPTURE_ATTRIBUTION_TOTAL.labels(population='segment', reason=attribution).inc()
            if not self._owner_persistence_blocked():
                await publish_committed(self.host, conversation.id, capture_evidence)
                if source_map is not None:
                    source_map.acknowledge(conversation.id, capture_evidence)
            conversation.transcript_segments = list(by_id.values())
            updated = [s for sid, s in by_id.items() if sid in written.updated_ids or speaker_dirty]
            removed = written.removed_ids
            if speaker_dirty and getattr(self.host.state, 'speaker_map_version', 0) == speaker_version:
                self.host.state.speaker_map_dirty = False
            self.cache.update_segments(conversation.id, serialised)
        if photos:
            if self._owner_persistence_blocked():
                raise asyncio.CancelledError
            stored = await self.host.persistence.call(
                conversations_db.store_conversation_photos, self.host.request.uid, conversation.id, photos
            )
            if not stored:
                if getattr(self.host.state, 'capture_timeline_v2', False):
                    # Segment commit succeeded already. Retry only photos;
                    # treating this as a failed group would roll over and
                    # duplicate text on a different conversation.
                    self._queue_v2_photos(photos)
                else:
                    if getattr(self, '_legacy_segments_committed', False):
                        raise LegacyPhotoPersistError
                    return None
            else:
                if getattr(self.host.state, 'capture_timeline_v2', False):
                    self._v2_photos_committed = True
                if self._owner_persistence_blocked():
                    return conversation, updated, removed
                source = resolve_photo_conversation_source(conversation.source.value if conversation.source else None)
                if source is not None and conversation.source != ConversationSource(source):
                    conversation.source = ConversationSource(source)
                    await self.host.persistence.call(
                        conversations_db.update_conversation,
                        self.host.request.uid,
                        conversation.id,
                        {'source': conversation.source},
                    )
        if self._owner_persistence_blocked():
            return conversation, updated, removed
        if update_finished_at and not (segments and serving_for('LIFECYCLE_V2_MODE', self.host.request.uid)):
            if segments:
                # The segment transaction already wrote the clocks and invalidated people stats.
                # A v3 recording row is a hidden source the search projection never upserts
                # (build_conversation_index_document drops recording=True); its derived rows and
                # finalization paths converge the index. A per-flush sync there only re-read the
                # user and the row and sent one Typesense delete per segment flush.
                if getattr(conversation, 'recording', None) is not True:
                    await self.host.persistence.call(
                        conversations_db.sync_conversation_search_index_public, self.host.request.uid, conversation.id
                    )
            else:
                await self.host.persistence.call(
                    conversations_db.update_conversation_finished_at,
                    self.host.request.uid,
                    conversation.id,
                    finished_at,
                )
        return conversation, updated, removed

    async def flush_speaker_assignments(self, conversation_id: Optional[str], *, _retry: int = 0) -> None:
        if self._owner_persistence_blocked():
            return
        speaker = self.host.speakers
        observation = getattr(speaker, 'diagnostics', None)
        diagnostic_snapshot = observation.snapshot(conversation_id) if observation and conversation_id else None
        if not conversation_id or not (
            speaker.speaker_to_person
            or speaker.segment_assignments
            or speaker.segment_identity_status
            or getattr(speaker, 'voice_identity_status', None)
        ):
            boundary_snapshot = (
                observation.boundary_snapshot(conversation_id) if observation and conversation_id else None
            )
            if boundary_snapshot and observation:
                try:
                    await self.host.persistence.call(
                        conversations_db.update_owner_recognition_diagnostics,
                        self.host.request.uid,
                        conversation_id,
                        boundary_snapshot,
                        **self._producer_kwargs(),
                    )
                except Exception:
                    observation.flush_failed(boundary_snapshot)
            return
        data = await self.cache.get(conversation_id, force_refresh=True)
        if not data or self._owner_persistence_blocked():
            return
        conversation = deserialize_conversation(data)
        speaker_version = getattr(self.host.state, 'speaker_map_version', 0)
        before = {
            cast(str, segment.id): (segment.person_id, segment.is_user, str(segment.speaker_identity_status))
            for segment in conversation.transcript_segments
        }
        process_speaker_assigned_segments(
            conversation.transcript_segments, speaker.segment_assignments, speaker.speaker_to_person
        )
        self._apply_speaker_identity_statuses(conversation.transcript_segments)
        serialised = [segment.model_dump() for segment in conversation.transcript_segments]
        written = await self.host.persistence.call(
            conversations_db.update_conversation_segments,
            self.host.request.uid,
            conversation.id,
            serialised,
            data_protection_level=self.cache.protection_level,
            # Opt out of the unconditional DELETE_FIELD sentinel so this ~0.6s
            # write loop stays cheap when no projection is present. The segment
            # transaction still clears a projection that is actually on the
            # document (a finalize overlapping capture).
            invalidate_client_processing=False,
            **({'owner_recognition_diagnostics': diagnostic_snapshot} if diagnostic_snapshot else {}),
            segment_update_fields=('person_id', 'is_user', 'speaker_identity_status', 'speaker_match_source'),
            **self._producer_kwargs(),
            return_segments=True,
        )
        if not written:
            failures = self._flush_failures + 1
            self._flush_failures = min(failures, 4)
            self._flush_backoff_until = time.monotonic() + min(5.0, 0.6 * (2 ** (self._flush_failures - 1)))
            return
        if isinstance(written, list):
            serialised = written
        self.cache.update_segments(conversation.id, serialised)
        changed_while_writing = getattr(self.host.state, 'speaker_map_version', 0) != speaker_version
        if not changed_while_writing:
            self.host.state.speaker_map_dirty = False
        self._flush_failures = 0
        self._flush_backoff_until = 0.0
        changed = [
            item
            for item in serialised
            if before.get(str(item.get('id') or ''))
            != (item.get('person_id'), item.get('is_user'), str(item.get('speaker_identity_status') or ''))
        ]
        if self._owner_persistence_blocked():
            return
        if self.host.state.active and changed:
            await self._deliver_segments(changed)
        if changed_while_writing and _retry < 1:
            await self.flush_speaker_assignments(conversation_id, _retry=_retry + 1)

    def _apply_speaker_identity_statuses(self, segments: List[TranscriptSegment]) -> None:
        speaker = self.host.speakers
        for segment in segments:
            try:
                segment.speaker_match_scores = next(
                    (
                        row
                        for row in getattr(speaker, 'match_scores', [])
                        if row['speaker_id'] == segment.speaker_id
                        and row['speaker_id_scope'] == (segment.speaker_id_scope or '')[:128]
                    ),
                    None,
                )
            except Exception:
                match_scores.record_failure(logger, reason='malformed_doc')
            person_id = speaker.segment_assignments.get(cast(str, segment.id))
            if person_id is None and segment.speaker_id in speaker.speaker_to_person:
                person_id = speaker.speaker_to_person[cast(int, segment.speaker_id)][0]
            if person_id is not None:
                if segment.speaker_label_source == 'auto' or (
                    segment.speaker_label_source is None and segment.speaker_match_source == 'live_embedding'
                ):
                    # Correct an earlier automatic accept after the full print
                    # roster or owner arbitration changes its identity.
                    segment.is_user = is_user_self_match(person_id)
                    segment.person_id = None if segment.is_user else person_id
                segment.speaker_identity_status = (
                    SpeakerIdentityStatus.user if is_user_self_match(person_id) else SpeakerIdentityStatus.not_user
                )
                if segment.id not in speaker.segment_assignments and segment.speaker_id in getattr(
                    speaker, 'voice_identity_status', {}
                ):
                    segment.speaker_match_source = 'live_embedding'
                continue
            status = getattr(speaker, 'voice_identity_status', {}).get(segment.speaker_id)
            if status is None:
                status = speaker.segment_identity_status.get(cast(str, segment.id))
            # Pinned-speaker prior (flagged): what an unlabeled voice resembles, for the suggestion card.
            candidates = getattr(speaker, 'voice_candidates', {}).get(segment.speaker_id)
            if candidates is not None and not segment.is_user and not segment.person_id:
                segment.voice_candidates = candidates
            if status is not None:
                if status not in (SpeakerIdentityStatus.user, SpeakerIdentityStatus.not_user):
                    # Clear an earlier automatic accept on *every* segment of
                    # this voice, retaining manual/carried and channel labels.
                    automatic_live = segment.speaker_label_source in (None, 'auto') and (
                        segment.speaker_match_source == 'live_embedding'
                    )
                    unlabeled = not segment.is_user and not segment.person_id
                    if segment.speaker_label_source not in ('manual', 'carried') and (automatic_live or unlabeled):
                        segment.is_user = False
                        segment.person_id = None
                        segment.speaker_match_source = 'live_embedding'
                    else:
                        continue
                segment.speaker_identity_status = status

    async def _translate(self, segments: List[TranscriptSegment], conversation_id: str, removed: List[str]) -> None:
        if self.translation_coordinator:
            await self.translation_coordinator.observe(segments, removed, conversation_id)
            if self._owner_persistence_blocked():
                return
            if (
                self._last_translation_demand_conversation != conversation_id
                and self.translation_coordinator._admission() == DemandPolicy.viewed  # type: ignore[reportPrivateUsage]
            ):
                self.host.spawn(self.on_translation_demand_changed(), name='translation_demand_conversation')

    async def on_translation_demand_changed(self) -> None:
        coordinator = self.translation_coordinator
        if coordinator is None or self._owner_persistence_blocked():
            return
        coordinator.demand_changed()
        config = resolve_ondemand_config()
        if not config.gate_enabled or coordinator.realtime_interpreter:
            return
        demand = coordinator.demand
        if demand is None:
            return
        snapshot = demand.snapshot()
        if snapshot.policy != DemandPolicy.viewed:
            return
        conversation_id = self.host.state.current_conversation_id
        if not conversation_id:
            return
        if (snapshot.generation, conversation_id) == (
            self._last_translation_demand_generation,
            self._last_translation_demand_conversation,
        ):
            return
        self._last_translation_demand_generation = snapshot.generation
        self._last_translation_demand_conversation = conversation_id
        conversation = await self.cache.get(conversation_id, force_refresh=True)
        if not conversation:
            return
        # Install newest persisted speech first, then page older history while
        # this socket still holds the same fresh visibility generation. Each
        # pass is capped at `max_catchup_pages` pages; a still-fresh demand
        # reschedules another capped pass, so no single task can page an
        # unbounded recording (Luna R2).
        raw_segments = conversation.get('transcript_segments', [])
        pages_done = 0
        end = len(raw_segments)
        while end > 0 and pages_done < config.max_catchup_pages:
            current = resolve_ondemand_config()
            if (
                self._owner_persistence_blocked()
                or not current.gate_enabled
                or demand.snapshot().policy != DemandPolicy.viewed
                or demand.snapshot().generation != snapshot.generation
                or self.host.state.current_conversation_id != conversation_id
            ):
                return
            page = raw_segments[max(0, end - config.max_segments) : end]
            end -= config.max_segments
            pages_done += 1
            policy = 'viewed_v1'
            segments = [
                TranscriptSegment(**raw)
                for raw in page
                if isinstance(raw, dict)
                and raw.get('id')
                and not conversations_db.translation_materialization_is_current(
                    self.host.request.uid,
                    conversation,
                    raw,
                    coordinator.target_language,
                    policy,
                    coordinator.source_language,
                )
            ]
            if not segments:
                continue
            await coordinator.observe(segments, [], conversation_id)
            pending = coordinator._batch_task  # type: ignore[reportPrivateUsage]
            if pending is not None:
                try:
                    await pending
                except asyncio.CancelledError:
                    # A newer live delta superseded this timer; it owns the next dispatch.
                    await coordinator.wait_inflight()
        if end > 0 and pages_done >= config.max_catchup_pages and not self._owner_persistence_blocked():
            # Older history remains: continue only while demand is still fresh,
            # from the oldest unprocessed segment, again bounded.
            self._last_translation_demand_generation = -1
            self.host.spawn(self.on_translation_demand_changed(), name='translation_catchup_continue')

    async def _deliver_segments(self, client_segments: List[Dict[str, Any]]) -> bool:
        """Push live segments to the client without letting a gone client kill the loop.

        A disconnect is normal, and the ASGI server answers a send after close with a
        RuntimeError. Either way the socket is finished, not this loop: `process_loop`
        still owes the session its final speaker-assignment flush.
        """
        try:
            async with asyncio.timeout(WS_WRITE_TIMEOUT_SECONDS):
                await self.host.request.websocket.send_json(
                    [transcript_segment_for_client(segment) for segment in client_segments]
                )
            return True
        except asyncio.TimeoutError:
            if not early_packets_pending(self.host):
                self.host.state.active = False
            logger.warning('Listen segment delivery timed out')
        except WebSocketDisconnect:
            self.host.state.active = False
        except RuntimeError as error:
            self.host.state.active = False
            logger.warning('Listen segment delivery after close type=%s', type(error).__name__)
        return False

    async def _deliver_live_updates(
        self,
        conversation: Conversation,
        updated: List[TranscriptSegment],
        removed: List[str],
        new_segments: List[TranscriptSegment],
        conversation_id: str,
    ) -> None:
        """Deliver one batch's live updates: client WS, pusher/realtime, onboarding, translation.

        Shared by the legacy loop and the v2 batch path so the two persistence
        modes never drift in what a delivered segment triggers downstream.
        """
        if conversation.id in getattr(self, '_late_conversation_ids', ()):
            # Intake scheduled recorded-time recovery. Historical speech must
            # not appear as fresh words in the current client capture either.
            return
        client_segments = [segment.model_dump() for segment in updated]
        delivered = await self._deliver_segments(client_segments)
        if self._owner_persistence_blocked():
            return
        if delivered and client_segments:
            self.host.complete_live_transcription()
        if self.host.transcript_send is not None and self.host.user_has_credits:
            self.host.transcript_send([transcript_segment_for_client(segment.model_dump()) for segment in new_segments])
        elif not self.host.pusher_enabled and self.host.user_has_credits:
            try:
                from utils.conversations.outgoing import live_batch_check

                segments = [transcript_segment_for_client(segment.model_dump()) for segment in new_segments]
                await trigger_realtime_integrations(
                    self.host.request.uid,
                    segments,
                    conversation_id,
                    source=self.host.request.source,
                    client_kind=self.host.client_kind,
                    live_check=live_batch_check(self.host.request.uid, conversation_id, segments),
                )
            except Exception as error:
                logger.error('Realtime integration trigger failed type=%s', type(error).__name__)
            if self._owner_persistence_blocked():
                return
        if self.host.onboarding_handler and not self.host.onboarding_handler.completed:
            self.host.onboarding_handler.on_segments_received(
                [transcript_segment_for_client(segment.model_dump()) for segment in new_segments]
            )
        await self._translate(updated, conversation.id, removed)

    def _has_unsaved_work(self) -> bool:
        return bool(
            self.segment_buffer
            or self.photo_buffer
            or self.unsaved_segments
            or self.unsaved_photos
            or self._v2_legacy_fallback
        )

    @staticmethod
    def _refused_for_good(error: Exception) -> Optional[str]:
        """Why this row will never take the batch, or None when the same write may still succeed."""
        if is_document_size_limit_error(error):
            return 'document_size_limit'
        return 'other' if is_permanent_firestore_write_rejection(error) else None

    def _confirm_unsaved_segments(self) -> None:
        """The store holds the batch: count its words once and let the next one in."""
        self.host.state.words_transcribed_since_last_record += sum(
            len(str(raw.get('text') or '').split()) for raw in self.unsaved_segments
        )
        self.unsaved_segments = ()

    def _back_off_legacy_persist(self) -> None:
        self._legacy_persist_failures += 1
        self._legacy_retry_until = time.monotonic() + min(8.0, 0.5 * 2 ** min(self._legacy_persist_failures - 1, 4))

    def _report_evicted_segments(self, incoming: int) -> None:
        """Say so when the waiting buffer is full: its oldest lines go, never the batch being saved."""
        cap = self.segment_buffer.maxlen
        lost = len(self.segment_buffer) + incoming - cap if cap is not None else 0
        if lost > 0:
            self._report_lost_segments(lost, 'capacity_full')

    def _report_lost_segments(self, count: int, reason: str) -> None:
        logger.error('Live transcript lost %d unsaved segment(s) reason=%s', count, reason)
        record_fallback(
            component='other',
            from_mode='live_transcript_buffer',
            to_mode='none',
            reason=reason,
            outcome='exhausted',
            log=logger,
        )

    def _stt_drain_pending(self) -> bool:
        receiver = getattr(self.host, 'receiver', None)
        if getattr(receiver, 'recovery', None) is None:
            return False
        drain = getattr(receiver, 'stt_drain_complete', None)
        return drain is not None and not drain.is_set()

    async def process_loop(self) -> None:
        diarized_speaker_ids_by_conversation: Dict[str, set[int]] = {}
        value_error_conversation_id: Optional[str] = None
        value_error_failures = 0
        fallback_successes = 0
        while self.host.state.active or self._has_unsaved_work() or self._stt_drain_pending():
            ending = await self.host.wait(0.6)
            if ending and not self._has_unsaved_work():
                if not self._stt_drain_pending():
                    break
                receiver = getattr(self.host, 'receiver', None)
                drain = getattr(receiver, 'stt_drain_complete', None)
                if drain is not None:
                    try:
                        await asyncio.wait_for(drain.wait(), 0.5)
                    except asyncio.TimeoutError:
                        pass
                continue
            if ending:
                # Keep one fallback per turn so speech and photos still run.
                # Yield even on progress so the supervisor can cancel at its deadline.
                if fallback_successes >= SHUTDOWN_FALLBACK_BURST or not self._v2_legacy_fallback:
                    fallback_successes = 0
                await asyncio.sleep(0 if fallback_successes else SHUTDOWN_DRAIN_PAUSE_SECONDS)
                retry_by = time.monotonic() + SHUTDOWN_RETRY_SECONDS
                self._legacy_retry_until = min(self._legacy_retry_until, retry_by)
                self._v2_retry_until = min(self._v2_retry_until, retry_by)
                for key, until in self._v2_fallback_retry_until.items():
                    self._v2_fallback_retry_until[key] = min(until, retry_by)
            if self._owner_persistence_blocked():
                return
            # A failed or entirely deferred turn restores the full pause.
            previous_successes = fallback_successes
            fallback_successes = 0
            # One eligible fallback attempt per tick. A failing owner backs
            # off independently and cannot prevent normal transcript/photo
            # draining or eligible fallback items behind it from progressing.
            for _ in range(len(self._v2_legacy_fallback)):
                raw = self._v2_legacy_fallback[0]
                key = str(raw.get('id') or '')
                if time.monotonic() < self._v2_fallback_retry_until.get(key, 0.0):
                    self._v2_legacy_fallback.rotate(-1)
                    continue
                try:
                    await self._persist_v1_unplaced(raw)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    failures = self._v2_fallback_failures.get(key, 0) + 1
                    self._v2_fallback_failures[key] = failures
                    self._v2_fallback_retry_until[key] = time.monotonic() + min(8.0, 0.5 * 2 ** min(failures - 1, 4))
                    self._v2_legacy_fallback.rotate(-1)
                    logger.error('Unplaced transcript fallback persist failed type=%s', type(error).__name__)
                else:
                    self._v2_legacy_fallback.popleft()
                    if ending:
                        fallback_successes = previous_successes + 1
                    self._v2_legacy_fallback_ids.discard(key)
                    self._v2_fallback_retry_until.pop(key, None)
                    self._v2_fallback_failures.pop(key, None)
                    OMI_AUDIO_TIMELINE_SEGMENTS_TOTAL.labels(mode='v2', outcome='persist_fallback_recovered').inc()
                # Account for the dispatched attempt before stopping this turn.
                if self._owner_persistence_blocked():
                    return
                break
            if getattr(self.host.state, 'capture_timeline_v2', False) and time.monotonic() < self._v2_retry_until:
                continue
            if not getattr(self.host.state, 'capture_timeline_v2', False) and time.monotonic() < getattr(
                self, '_legacy_retry_until', 0.0
            ):
                continue
            # Revoke cached derived identities before another batch can project
            # them, including voices which are already mapped and never requeued.
            refresh_enrollment = getattr(self.host.speakers, 'refresh_enrollment_authority', None)
            if refresh_enrollment is not None and (
                self.segment_buffer or self.unsaved_segments or self.host.state.speaker_map_dirty
            ):
                await refresh_enrollment()
                if self._owner_persistence_blocked():
                    return
            retrying = bool(self.unsaved_segments or self.unsaved_photos)
            if not retrying and not self.segment_buffer and not self.photo_buffer:
                if self.host.state.speaker_map_dirty and time.monotonic() >= self._flush_backoff_until:
                    try:
                        await self.flush_speaker_assignments(self.host.state.current_conversation_id)
                    except Exception as error:
                        logger.error('Live speaker flush failed type=%s', type(error).__name__)
                continue
            if retrying:
                raw_segments = [dict(raw) for raw in self.unsaved_segments]
                photos = list(self.unsaved_photos)
            else:
                raw_segments = sort_segments_by_start(list(self.segment_buffer))
                photos = list(self.photo_buffer)
                self.segment_buffer.clear()
                self.photo_buffer.clear()
            if not getattr(self.host.state, 'capture_timeline_v2', False) and any(
                raw.get('_checkpoint_owner') for raw in raw_segments
            ):
                current = []
                for raw in raw_segments:
                    owner = raw.get('_checkpoint_owner')
                    if owner and owner != self.host.state.current_conversation_id:
                        raw['_conversation_id'] = owner
                        self._queue_v2_fallback(raw)
                    else:
                        current.append(raw)
                raw_segments = current
            if not getattr(self.host.state, 'capture_timeline_v2', False):
                # Pristine copies (pre-offset, capture windows intact): a retry must not apply the offset twice.
                self.unsaved_segments = [dict(raw) for raw in raw_segments]
                self.unsaved_photos = photos
            if getattr(self.host.state, 'capture_timeline_v2', False):
                for raw in raw_segments:
                    if not raw.get('id'):
                        raw['id'] = str(uuid.uuid4())
            conversation_id = self.host.state.current_conversation_id
            self.checkpoint_inflight = {
                str(raw.get('id')): raw.get('_conversation_id') or raw.get('_checkpoint_owner') or conversation_id
                for raw in raw_segments
            }
            if getattr(self.host.state, 'capture_timeline_v2', False):
                # Audio-timeline v2 persistence: segments already carry
                # absolute projected wall times and their owning conversation
                # from the capture span; offsets are computed against the
                # pinned origin below. Dispatched before the first-audio guard
                # below, since it has its own pre-audio handling (photo-only
                # drains, re-queuing segments until the origin is pinned).
                # _process_v2_batches rebases raw dictionaries before its DB
                # call. Retain pristine copies so any exception can retry the
                # whole drain with stable ids and absolute times.
                retry_segments = [dict(raw) for raw in raw_segments]
                self._v2_committed_ids.clear()
                self._v2_photos_committed = False
                self._v2_photos_requeued = False
                try:
                    await self._process_v2_batches(raw_segments, photos, diarized_speaker_ids_by_conversation)
                except asyncio.CancelledError:
                    self._queue_v2_retry(
                        [raw for raw in retry_segments if str(raw.get('id')) not in self._v2_committed_ids]
                    )
                    self._queue_v2_photos(photos)
                    raise
                except Exception as error:
                    self._queue_v2_retry(
                        [raw for raw in retry_segments if str(raw.get('id')) not in self._v2_committed_ids]
                    )
                    self._queue_v2_photos(photos)
                    logger.error(
                        'Audio-timeline batch persist failed; retained for retry type=%s', type(error).__name__
                    )
                finally:
                    for committed_id in self._v2_committed_ids:
                        self._v2_retry_counts.pop(committed_id, None)
                    if self._v2_photos_committed:
                        self._v2_photo_failures = 0
                continue
            if not self.host.state.first_audio_byte_timestamp:
                self.unsaved_segments = self.unsaved_photos = ()
                continue
            # Legacy persistence (flag off, resumed rows, custom/multi channel).
            # Segments may still carry a capture-clock window attached by the
            # receiver: the transcript math below is byte-identical to the
            # flag-off baseline, and the window only relocates speaker-ID
            # clips so they survive provider failovers that restart provider
            # time at zero.
            capture_windows: Dict[str, Tuple[float, float]] = {}
            for raw in raw_segments:
                raw.pop('audio_capture_start', None)
                raw.pop('audio_capture_end', None)
                abs_start = raw.pop('_capture_abs_start', None)
                abs_end = raw.pop('_capture_abs_end', None)
                if abs_start is not None and abs_end is not None:
                    capture_windows[cast(str, raw.get('id'))] = (float(abs_start), float(abs_end))
                    if math.isfinite(float(abs_start)) and math.isfinite(float(abs_end)) and abs_end > abs_start:
                        raw['audio_capture_start'] = float(abs_start)
                        raw['audio_capture_end'] = float(abs_end)
            missing_capture_windows = any(raw.get('_capture_window_unavailable') for raw in raw_segments)
            read_error: Optional[Exception] = None
            data: Optional[Dict[str, Any]] = None
            try:
                data = await self.cache.get(conversation_id)
                if not data and conversation_id:
                    # The row is gone, not unreadable: the same rollover a write that finds no row takes.
                    if self._owner_persistence_blocked():
                        return
                    await self.host.conversations.create_new_in_progress_conversation(rollover=True)
                    conversation_id = self.host.state.current_conversation_id
                    data = await self.cache.get(conversation_id, force_refresh=True)
            except Exception as error:
                read_error = error
            if not data:
                self._back_off_legacy_persist()
                logger.error(
                    'Live conversation read failed; retained %d segment(s) for retry type=%s',
                    len(self.unsaved_segments),
                    type(read_error).__name__ if read_error else 'missing',
                )
                continue
            finished_at = datetime.now(timezone.utc)
            started_at: Optional[datetime] = None
            offset = 0.0
            new_segments: List[TranscriptSegment] = []
            if raw_segments:
                self.host.state.last_transcript_time = time.time()
                if not data.get('transcript_segments'):
                    # Delayed first words (or a reconnect before any words) must
                    # not replace the capture start with the later merge time.
                    # Project the new words against the retained origin below.
                    first_word = self.host.state.first_audio_byte_timestamp + raw_segments[0]['start']
                    capture_start = persisted_started_seconds(data.get('started_at'))
                    if capture_start is None:
                        capture_start = self.host.state.first_audio_byte_timestamp
                    started_at = datetime.fromtimestamp(min(capture_start, first_word), tz=timezone.utc)
                    data['started_at'] = started_at
                started_ts = (
                    persisted_started_seconds(data.get('started_at')) or self.host.state.first_audio_byte_timestamp
                )
                offset = self.host.state.first_audio_byte_timestamp - started_ts
                self.speaker_id_allocator.hydrate(data.get('transcript_segments', []))
                self.speaker_id_allocator.hydrate_receipt(data.get('manual_speaker_assignments') or {})
                for raw in raw_segments:
                    self.speaker_id_allocator.assign(raw)
                    raw['start'] += offset
                    raw['end'] += offset
                    attribution = raw.pop('_capture_window_reason', None)
                    if getattr(self.host, 'use_custom_stt', False):
                        attribution = 'custom_stt'
                    elif getattr(self.host, 'is_multi_channel', False):
                        attribution = 'multi_channel'
                    proof = raw.pop('_capture_merge_proof', None)
                    segment = TranscriptSegment(**raw, speech_profile_processed=True)
                    if isinstance(proof, CaptureWindowProof) and proof.matches(segment.capture_window_bounds()):
                        segment.capture_merge_proof = proof
                    segment.capture_window_reason = capture_window_reason(attribution)
                    if (
                        self.host.onboarding_handler is not None
                        and raw.get('speaker_id') != self.host.onboarding_omi_speaker_id
                    ):
                        segment.is_user = True
                        segment.speaker_identity_status = SpeakerIdentityStatus.user
                    new_segments.append(segment)
                    self.current_session_segments[cast(str, segment.id)] = segment.speech_profile_processed
                if conversation_id:
                    diarized_speaker_ids_by_conversation.setdefault(conversation_id, set()).update(
                        segment.speaker_id for segment in new_segments if isinstance(segment.speaker_id, int)
                    )
            transcript_segments = new_segments
            self._legacy_segments_committed = False
            try:
                current = deserialize_conversation(data)
                result = await self._update_live_conversation(
                    current, transcript_segments, photos, finished_at, started_at
                )
                rolled_over = False
                if result is None:
                    if self._owner_persistence_blocked():
                        return
                    await self.host.conversations.create_new_in_progress_conversation(rollover=True)
                    result = await self._write_fresh(transcript_segments, photos, finished_at, started_at)
                    rolled_over = True
            except LateTranscriptReplyError:
                # The assignment is durable. Retrying this batch here would
                # wedge live persistence on an unrelated read/validation fault.
                self._confirm_unsaved_segments()
                self.unsaved_photos = ()
                self._legacy_persist_failures = 0
                self._legacy_retry_until = 0.0
                value_error_failures = 0
                continue
            except asyncio.CancelledError:
                if self._legacy_segments_committed:
                    self._confirm_unsaved_segments()
                raise
            except Exception as error:
                if (
                    isinstance(error, conversations_db.TranscriptSegmentsDecodeError)
                    and not self._legacy_segments_committed
                ):
                    value_error_failures = (
                        value_error_failures + 1 if value_error_conversation_id == conversation_id else 1
                    )
                    value_error_conversation_id = conversation_id
                else:
                    value_error_failures = 0
                # The segment transaction already authorized this speech. A
                # later permanent photo/reply fault cannot enter any speech
                # retry path, including the existing size-limit escape.
                if self._legacy_segments_committed:
                    self._confirm_unsaved_segments()
                refusal = self._refused_for_good(error)
                self._back_off_legacy_persist()
                logger.error(
                    'Live transcript persist failed; retained %d segment(s) for retry type=%s reason=%s',
                    len(self.unsaved_segments),
                    type(error).__name__,
                    _legacy_persist_reason(error),
                )
                if (
                    (
                        (refusal and self.unsaved_segments)
                        or value_error_failures >= LEGACY_VALUE_ERROR_ROLLOVER_FAILURES
                    )
                    and conversation_id
                    and self.host.state.current_conversation_id == conversation_id
                    and not self._owner_persistence_blocked()
                    and time.monotonic() >= self._oversized_rollover_probe_at
                ):
                    # This row will never take the batch: it is full or policy refuses it, or a strict
                    # decoder must not coerce its corrupt text into an empty authorized merge. The whole
                    # batch is still held; carry it to a fresh generation. Neither a failed nor
                    # a no-op rollover consumes speech, and the next one waits out the pacing interval.
                    self._oversized_rollover_probe_at = time.monotonic() + OVERSIZED_ROLLOVER_PROBE_SECONDS
                    try:
                        await self.host.conversations.rollover_unwritable_conversation(
                            v3_recording=bool(data.get('recording'))
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception as probe_error:
                        logger.error('Live transcript rollover probe failed type=%s', type(probe_error).__name__)
                    else:
                        escaped = self.host.state.current_conversation_id != conversation_id
                        if escaped:
                            value_error_failures = 0
                            self._legacy_retry_until = 0.0  # the backoff was for the row left behind
                        record_fallback(
                            component='other',
                            from_mode='live_transcript_persist',
                            to_mode='fresh_generation' if escaped else 'none',
                            reason=refusal or 'other',
                            outcome='degraded',
                            log=logger,
                        )
                continue
            value_error_failures = 0
            if rolled_over:
                record_fallback(
                    component='other',
                    from_mode='fenced_generation',
                    to_mode='fresh_generation',
                    reason='local_heal',
                    outcome='recovered' if result else 'exhausted',
                    log=logger,
                )
            if not result or not result[0]:
                self._back_off_legacy_persist()  # the fresh row is missing too; the batch waits
                continue
            self._confirm_unsaved_segments()
            self.unsaved_photos = ()
            self._legacy_persist_failures = 0
            self._legacy_retry_until = 0.0
            conversation, updated, removed = result
            if self._owner_persistence_blocked():
                return
            if removed:
                self.host.send_event(SegmentsDeletedEvent(segment_ids=removed))
            if not transcript_segments:
                continue
            await self._deliver_live_updates(conversation, updated, removed, transcript_segments, conversation.id)
            if self._owner_persistence_blocked():
                return
            if conversation.id in getattr(self, '_late_conversation_ids', ()):
                continue
            await self._speaker_detection(
                updated,
                self.host.state.first_audio_byte_timestamp - offset,
                capture_windows=capture_windows,
                queue_from_raw=raw_segments if capture_windows or missing_capture_windows else None,
            )
        if self._owner_persistence_blocked():
            return
        if self.host.speakers.tasks:
            try:
                await asyncio.wait_for(self.host.state.speaker_id_done.wait(), timeout=15.0)
            except asyncio.TimeoutError:
                logger.warning('Timed out waiting for listen speaker identification to finish')
            if self._owner_persistence_blocked():
                return
        await self.host.speakers.drain(timeout=10, label='listen_speaker_final')
        if self._owner_persistence_blocked():
            return
        observation = getattr(self.host.speakers, 'diagnostics', None)
        if observation:
            observation.stop('drain', self.host.speakers.queue, self.host.speakers.tasks)
        try:
            await self.flush_speaker_assignments(self.host.state.current_conversation_id)
        except Exception as error:
            logger.error('Final speaker flush failed type=%s', type(error).__name__)
        if self._owner_persistence_blocked():
            return
        for conversation_id, diarized_speaker_ids in diarized_speaker_ids_by_conversation.items():
            if not diarized_speaker_ids:
                continue
            emit_product_event(
                uid=self.host.request.uid,
                event='Diarization Completed',
                properties={
                    'recording_id': getattr(self.host, 'recording_session_id', None),
                    'conversation_id': conversation_id,
                    'speaker_count': len(diarized_speaker_ids),
                    'source': 'stt_provider',
                },
            )

    def _reroute_unplaced(self, segments: List[Dict[str, Any]], *, base: float = 0.0) -> None:
        """Retain text with its SEND owner without claiming audio."""
        for raw in segments:
            raw['start'] = float(raw['start']) + base
            raw['end'] = raw['start']
            raw['audio_alignment'] = 'unplaced'
            raw.pop('audio_capture_run', None)
            # The buffer may be retried after rollover. Never silently adopt
            # whichever conversation happens to be current at retry time.
            OMI_AUDIO_TIMELINE_SEGMENTS_TOTAL.labels(mode='v2', outcome='unplaced').inc()
        self._queue_v2_retry(segments)

    async def _process_v2_batches(
        self,
        raw_segments: List[Dict[str, Any]],
        photos: List[ConversationPhoto],
        diarized_by_conversation: Dict[str, set[int]],
    ) -> None:
        """Audio-timeline v2 persistence for one drain of the segment buffer.

        Epoch-translated segments carry absolute projected wall start/end plus
        the owning conversation resolved from their capture span. The current
        generation gets the full live path (persist, deliver, translate,
        speaker detection) with offsets projected against the conversation's
        pinned first-audio origin; a late batch stays with its SEND owner.
        Terminal owners receive unplaced text without reopening the row or
        changing its finished time.

        Late-but-open owners are **persist-only**: their segments are written
        and speaker-detected on the row that owns them, but WebSocket
        delivery, realtime integrations, onboarding and translation run for
        the session's current conversation only — a client watching this
        socket is watching the current conversation, and the late row's own
        finalization owns its post-processing.

        Only a conversation admitted as v2 from its first audio (a pinnable
        origin, or an already-pinned marker) may carry the v2 marker. A
        resumed row adopts its persisted ``started_at`` as the projection
        base and stays legacy for its lifetime — no marker, no origin move.
        """
        state = self.host.state
        groups: Dict[str, List[Dict[str, Any]]] = {}
        order: List[str] = []
        for raw in raw_segments:
            owner = raw.get('_conversation_id')
            if not owner:
                self._queue_v2_retry([raw])
                continue
            if owner not in groups:
                groups[owner] = []
                order.append(owner)
            groups[owner].append(raw)
        if photos and state.current_conversation_id and state.current_conversation_id not in groups:
            # Photo-only drain, or a batch of late segments for a previous
            # owner: the current conversation's photos must still be written,
            # so run its write with an empty segment list.
            groups[state.current_conversation_id] = []
            order.append(state.current_conversation_id)

        fallback_owners = {
            str(raw.get('_conversation_id') or state.current_conversation_id or '')
            for raw in getattr(self, '_v2_legacy_fallback', ())
        }
        for owner in order:
            if self._owner_persistence_blocked():
                raise asyncio.CancelledError
            segments = groups[owner]
            is_current = owner == state.current_conversation_id
            if owner in fallback_owners and segments:
                for raw in reversed(segments):
                    key = str(raw.get('id') or '')
                    if key in self._v2_committed_ids or key in self._v2_legacy_fallback_ids:
                        continue
                    if len(self.segment_buffer) == self.segment_buffer.maxlen:
                        self._queue_v2_fallback(raw)
                    else:
                        self.segment_buffer.appendleft(dict(raw))
                groups[owner] = []
                segments = []
                if not (is_current and photos):
                    continue
            data = await self.cache.get(owner) if is_current else await self._load_conversation(owner)
            if not data:
                if is_current and segments:
                    # The conversation row may be a beat behind its binding;
                    # re-queue rather than drop live speech.
                    self._queue_v2_retry(segments)
                else:
                    self._reroute_unplaced(segments)
                continue
            marker = data.get('audio_timeline')
            pinned = isinstance(marker, dict) and marker.get('version') == 2
            origin = state.conversation_capture_origins.get(owner)
            origin_wall = origin.wall if origin is not None else None
            if pinned:
                started_ts = persisted_started_seconds(data.get('started_at'))
                if started_ts is None:
                    self._reroute_unplaced(segments)
                    continue
                pin_started_at: Optional[datetime] = None
                pin_marker: Optional[Dict[str, Any]] = None
            elif origin_wall is not None:
                started_ts = origin_wall
                if origin.pinnable:
                    # Fresh v2 generation: pin the marker and the first-audio
                    # origin atomically with this batch's write.
                    pin_started_at = datetime.fromtimestamp(origin_wall, tz=timezone.utc)
                    pin_marker = {'version': 2}
                else:
                    # Adopted (resumed) row: project against its own persisted
                    # started_at; never pin the marker or move the origin.
                    pin_started_at = None
                    pin_marker = None
            elif not segments:
                # Photo-only drain before any audio: photos keep ordinary wall
                # lifecycle times and pin nothing.
                started_ts = persisted_started_seconds(data.get('started_at'))
                if started_ts is None:
                    continue
                pin_started_at = None
                pin_marker = None
            elif owner in state.conversations_legacy_locked:
                # Resumed with an unparseable started_at: keep the transcript
                # on the legacy projection base; never pin v2. The row's own
                # started_at stays as-is — the shadow datetime below only
                # makes the in-memory row model parseable, and no write in
                # this path touches started_at.
                started_ts = float(state.first_audio_byte_timestamp or 0.0)
                data['started_at'] = datetime.fromtimestamp(started_ts, tz=timezone.utc)
                pin_started_at = None
                pin_marker = None
            else:
                if is_current and segments:
                    # First audio not observed yet; the origin is pinned by the
                    # receiver at the next accepted frame.
                    self._queue_v2_retry(segments)
                    continue
                self._reroute_unplaced(segments)
                continue
            if not is_current and data.get('status') != 'in_progress':
                # Late text belongs to the SEND owner even after its lifecycle
                # advanced. The segment transaction invalidates stale client
                # processing; do not reopen the row or move finished_at.
                for raw in segments:
                    if data.get('end_checkpoint_at') and raw.get('audio_alignment') != 'unplaced':
                        raw['audio_capture_start'], raw['audio_capture_end'] = raw['start'], raw['end']
                    raw['audio_alignment'] = 'unplaced'
                    raw.pop('audio_capture_run', None)

            finished_at = datetime.now(timezone.utc)
            new_segments: List[TranscriptSegment] = []
            if segments:
                state.last_transcript_time = time.time()
                self.speaker_id_allocator.hydrate(data.get('transcript_segments', []))
                self.speaker_id_allocator.hydrate_receipt(data.get('manual_speaker_assignments') or {})
                for raw in segments:
                    self.speaker_id_allocator.assign(raw)
                    raw['start'] = float(raw['start']) - started_ts
                    raw['end'] = float(raw['end']) - started_ts
                    if raw.get('audio_alignment') == 'unplaced':
                        # Released Flutter/macOS clients seek by start alone.
                        # V2 capture spans begin at >=0, so this offset cannot
                        # resolve to audio even when the marker is invisible.
                        raw['start'] = raw['end'] = UNPLACED_SEGMENT_OFFSET
                    attribution = raw.pop('_capture_window_reason', None)
                    if getattr(self.host, 'use_custom_stt', False):
                        attribution = 'custom_stt'
                    elif getattr(self.host, 'is_multi_channel', False):
                        attribution = 'multi_channel'
                    proof = raw.pop('_capture_merge_proof', None)
                    segment = TranscriptSegment(**raw, speech_profile_processed=True)
                    if isinstance(proof, CaptureWindowProof) and proof.matches(segment.capture_window_bounds()):
                        segment.capture_merge_proof = proof
                    segment.capture_window_reason = capture_window_reason(attribution)
                    if (
                        self.host.onboarding_handler is not None
                        and raw.get('speaker_id') != self.host.onboarding_omi_speaker_id
                    ):
                        segment.is_user = True
                        segment.speaker_identity_status = SpeakerIdentityStatus.user
                    new_segments.append(segment)
            current = deserialize_conversation(data)
            try:
                result = await self._update_live_conversation(
                    current,
                    new_segments,
                    photos if is_current else [],
                    finished_at,
                    pin_started_at,
                    audio_timeline=pin_marker,
                    update_finished_at=is_current or data.get('status') == 'in_progress',
                )
            except LateTranscriptReplyError:
                # _v2_committed_ids already records the durable assignment.
                continue
            if result is None:
                if not is_current:
                    self._reroute_unplaced(segments, base=started_ts)
                    continue
                if self._owner_persistence_blocked():
                    raise asyncio.CancelledError
                await self.host.conversations.create_new_in_progress_conversation(rollover=True)
                # Old offsets and marker describe the failed owner's audio.
                # The fresh row has no verified capture origin for this batch.
                recovered_segments = [
                    segment.model_copy(
                        update={
                            'start': UNPLACED_SEGMENT_OFFSET,
                            'end': UNPLACED_SEGMENT_OFFSET,
                            'audio_alignment': 'unplaced',
                            'audio_capture_run': None,
                        }
                    )
                    for segment in new_segments
                ]
                result = await self._write_fresh(recovered_segments, [], finished_at, None, audio_timeline=None)
                if result is not None:
                    owner = state.current_conversation_id
                    new_segments = recovered_segments
                    for raw in segments:
                        raw['audio_alignment'] = 'unplaced'
                        raw['start'] = raw['end'] = UNPLACED_SEGMENT_OFFSET
                        raw.pop('audio_capture_run', None)
                record_fallback(
                    component='other',
                    from_mode='fenced_generation',
                    to_mode='fresh_generation',
                    reason='local_heal',
                    outcome='recovered' if result else 'exhausted',
                    log=logger,
                )
            if not result or not result[0]:
                self._reroute_unplaced(segments, base=started_ts)
                continue
            conversation, updated, removed = result
            for segment in new_segments:
                self.current_session_segments[cast(str, segment.id)] = segment.speech_profile_processed
            state.words_transcribed_since_last_record += len(' '.join(segment.text for segment in new_segments).split())
            # Cancellation requeues only the other groups and unconfirmed photos.
            if self._owner_persistence_blocked():
                raise asyncio.CancelledError
            diarized_by_conversation.setdefault(owner, set()).update(
                segment.speaker_id for segment in new_segments if isinstance(segment.speaker_id, int)
            )
            if removed:
                self.host.send_event(SegmentsDeletedEvent(segment_ids=removed))
            if not new_segments:
                continue
            if is_current:
                await self._deliver_live_updates(conversation, updated, removed, new_segments, owner)
                if self._owner_persistence_blocked():
                    raise asyncio.CancelledError
            if conversation.id in getattr(self, '_late_conversation_ids', ()):
                continue
            await self._speaker_detection(
                updated,
                started_ts,
                queue_from_raw=segments,
            )

    async def _write_fresh(
        self,
        segments: List[TranscriptSegment],
        photos: List[ConversationPhoto],
        finished_at: datetime,
        started_at: Optional[datetime],
        audio_timeline: Optional[Dict[str, Any]] = None,
    ) -> Optional[tuple[Conversation, List[TranscriptSegment], List[str]]]:
        data = await self.cache.get(self.host.state.current_conversation_id, force_refresh=True)
        return (
            await self._update_live_conversation(
                deserialize_conversation(data), segments, photos, finished_at, started_at, audio_timeline=audio_timeline
            )
            if data
            else None
        )

    async def _speaker_detection(
        self,
        segments: List[TranscriptSegment],
        abs_base: float,
        capture_windows: Optional[Dict[str, Tuple[float, float]]] = None,
        queue_from_raw: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Queue speaker embedding work at absolute wall seconds.

        abs_base is the wall second of offset 0 for these segments: for v1 it
        is first_audio_byte_timestamp - offset (== started_at), for v2 the
        pinned conversation origin. Speaker clips cut from the ring buffer use
        the same projection as the stored offsets.

        capture_windows override that projection per segment id: when the
        receiver located the segment's audio on the capture clock (every
        server-STT session, flag or not), the clip window is that position,
        which stays correct across provider failovers whose timestamps restart
        at zero — the legacy first-audio + provider-time formula does not.

        queue_from_raw queues embedding work from the provider's raw segments
        instead of the post-merge ``segments``: the live merge re-labels a
        merged turn with the absorbing id, whose window is not in this batch's
        id-keyed map, while each raw segment keeps its own capture window (the
        matcher's covered-audio subtraction dedupes overlapping re-sends).
        """
        speaker = self.host.speakers
        observer = getattr(speaker, 'observe_segment', None)
        ordinal_tracker = getattr(self.host, 'speaker_ordinal_tracker', None)
        if observer is not None:
            observed = queue_from_raw if queue_from_raw is not None else [s.model_dump() for s in segments]
            for raw in observed:
                if raw.get('speaker_id') is not None:
                    observer(raw['speaker_id'], raw.get('speaker_id_scope') or '', raw.get('id') or '')
                    if ordinal_tracker is not None:
                        ordinal_tracker.observe(raw)
        for segment in segments:
            segment_id = cast(str, segment.id)
            if queue_from_raw is None:
                _observe_embedding_admission(
                    speaker,
                    dict(
                        person_id=segment.person_id,
                        is_user=segment.is_user,
                        speaker_id=segment.speaker_id,
                        speaker_id_scope=segment.speaker_id_scope,
                    ),
                    self.host.state.speaker_id_enabled,
                )
            if should_skip_speaker_detection(
                person_id=segment.person_id,
                is_user=segment.is_user,
                segment_id=segment_id,
                suggested_segments=cast(Sequence[str], self.suggested_segments),
            ):
                continue
            if segment.speaker_id in speaker.speaker_to_person:
                person_id, person_name = speaker.speaker_to_person[segment.speaker_id]
                if is_user_self_match(person_id):
                    segment.is_user = True
                    segment.speaker_identity_status = SpeakerIdentityStatus.user
                else:
                    segment.speaker_identity_status = SpeakerIdentityStatus.not_user
                    self.host.emit_speaker_suggestion(segment.speaker_id, person_id, person_name, segment_id)
                self.suggested_segments.add(segment_id)
                continue
            # queue_from_raw only re-homes the *embedding* work (the raw
            # segments keep their own capture windows through the live merge);
            # introduction detection must run on these merged segments exactly
            # as it does without capture windows.
            if queue_from_raw is None and should_queue_speaker_embedding(
                speaker_id=segment.speaker_id,
                person_id=segment.person_id,
                is_user=segment.is_user,
                speaker_id_enabled=self.host.state.speaker_id_enabled,
                has_person_embeddings=bool(speaker.person_embeddings),
                speaker_already_mapped=segment.speaker_id in speaker.speaker_to_person,
            ):
                if segment.audio_alignment == 'unplaced':
                    _observe_refusal(speaker, 'unplaced', segment.speaker_id_scope)
                    continue
                window = (capture_windows or {}).get(segment_id)
                if window is not None:
                    abs_start, abs_end = window
                else:
                    abs_start = abs_base + segment.start
                    abs_end = abs_base + segment.end
                try:
                    speaker.queue.put_nowait(
                        {
                            'id': segment.id,
                            'conversation_id': self.host.state.current_conversation_id,
                            'speaker_id': segment.speaker_id,
                            'speaker_id_scope': segment.speaker_id_scope,
                            'abs_start': abs_start,
                            'abs_end': abs_end,
                            'duration': segment.end - segment.start,
                        }
                    )
                    _observe_refusal(speaker, 'enqueued', segment.speaker_id_scope)
                except asyncio.QueueFull:
                    _observe_refusal(speaker, 'queue_full', segment.speaker_id_scope)
            detection = detect_speaker_introduction(segment.text, language=self.host.language)
            if not detection:
                continue
            if not name_only_allowed(self.host.request.uid):
                continue
            allowed = await speaker.named_speakers_allowed()
            if self._owner_persistence_blocked():
                return
            if not allowed:
                continue
            name = detection.name
            # The owner is identified by voice, never by hearing their own name: minting
            # a person for it produced a second "David" alongside "David (You)".
            owner_name = await speaker.resolve_owner_name()
            if self._owner_persistence_blocked():
                return
            if owner_name and name.casefold() == owner_name.casefold():
                continue
            person = await self.host.persistence.call(user_db.get_person_by_name, self.host.request.uid, name)
            if self._owner_persistence_blocked():
                return
            # Only an explicit self-introduction may create a person. A bare copula
            # ("I'm Chinese") still resolves one the user already has, so a real name
            # keeps working, but it can no longer fill the picker with regex guesses.
            may_create = self.host.request.create_speakers and detection.explicit
            person_id = person['id'] if person else (str(uuid.uuid4()) if may_create else None)
            if person_id and not person:
                await self.host.persistence.call(
                    user_db.create_person,
                    self.host.request.uid,
                    {
                        'id': person_id,
                        'name': name,
                        'created_at': datetime.now(timezone.utc),
                        'updated_at': datetime.now(timezone.utc),
                    },
                )
                if self._owner_persistence_blocked():
                    return
            self.host.send_event(
                SpeakerLabelSuggestionEvent(
                    speaker_id=cast(int, segment.speaker_id),
                    person_id=person_id_for_client(person_id, self.host.request.speaker_auto_assign_enabled),
                    person_name=name,
                    is_user=False,  # Contact-only; owner decisions use the owner wire adapter.
                    segment_id=segment_id,
                )
            )
            if person_id:
                if should_update_speaker_to_person_map(segment.speaker_id):
                    speaker.speaker_to_person[cast(int, segment.speaker_id)] = (person_id, name)
                speaker.segment_assignments[segment_id] = person_id
                self.host.state.speaker_map_dirty = True
                self.host.state.speaker_map_version = getattr(self.host.state, 'speaker_map_version', 0) + 1
                self.suggested_segments.add(segment_id)
        if queue_from_raw is not None:
            self._queue_raw_detections(queue_from_raw, capture_windows, abs_base)

    def _queue_raw_detections(
        self,
        raw_segments: List[Dict[str, Any]],
        capture_windows: Optional[Dict[str, Tuple[float, float]]],
        abs_base: float,
    ) -> None:
        speaker = self.host.speakers
        for raw in raw_segments:
            _observe_embedding_admission(speaker, raw, self.host.state.speaker_id_enabled)
            if raw.get('audio_alignment') == 'unplaced' or raw.get('_capture_window_unavailable'):
                _observe_refusal(speaker, 'unplaced', raw.get('speaker_id_scope'))
                continue
            if should_skip_speaker_detection(
                person_id=raw.get('person_id'),
                is_user=raw.get('is_user', False),
                segment_id=cast(str, raw.get('id')),
                suggested_segments=cast(Sequence[str], self.suggested_segments),
            ):
                continue
            speaker_id = raw.get('speaker_id')
            if should_queue_speaker_embedding(
                speaker_id=speaker_id,
                person_id=raw.get('person_id'),
                is_user=raw.get('is_user', False),
                speaker_id_enabled=self.host.state.speaker_id_enabled,
                has_person_embeddings=bool(speaker.person_embeddings),
                speaker_already_mapped=speaker_id in speaker.speaker_to_person,
            ):
                window = (capture_windows or {}).get(cast(str, raw.get('id')))
                if window is not None:
                    abs_start, abs_end = window
                else:
                    abs_start = abs_base + float(raw['start'])
                    abs_end = abs_base + float(raw['end'])
                try:
                    speaker.queue.put_nowait(
                        {
                            'id': raw.get('id'),
                            'conversation_id': self.host.state.current_conversation_id,
                            'speaker_id': speaker_id,
                            'speaker_id_scope': raw.get('speaker_id_scope'),
                            'abs_start': abs_start,
                            'abs_end': abs_end,
                            'duration': float(raw['end']) - float(raw['start']),
                        }
                    )
                    _observe_refusal(speaker, 'enqueued', raw.get('speaker_id_scope'))
                except asyncio.QueueFull:
                    _observe_refusal(speaker, 'queue_full', raw.get('speaker_id_scope'))

    async def flush_translations(self) -> None:
        if self.translation_coordinator and not self._owner_persistence_blocked():
            await self.translation_coordinator.flush()

    def clear(self) -> None:
        if unsaved := len(self.unsaved_segments) + len(self.segment_buffer) + len(self._v2_legacy_fallback):
            telemetry_call(self.host, 'recording_stt', 'unsaved')
            self._report_lost_segments(unsaved, 'other')
        self.unsaved_segments = self.unsaved_photos = ()
        self.segment_buffer.clear()
        self.photo_buffer.clear()
        self.current_session_segments.clear()
        self.suggested_segments.clear()
        self.cache.clear()
        self.language_cache.cache.clear()
        self.translation_service.clear_session_cache()

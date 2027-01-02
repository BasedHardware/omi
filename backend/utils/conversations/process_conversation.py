"""Synchronous enrichment coordinator for a completed conversation: structuring,
summary, memories, action items, and app/goal triggers.

A ProcessingTrigger (default CAPTURE_END) selects the PROCESSING_MODES row that
fixes run-now, reprocess, first-open bypass and relevance policy, and expensive child
work fans out to the named executor lanes instead of running inline. The managed
vs custom-STT credit gates sit here so one path cannot bill the wrong budget
(backend/utils/conversations/ARCHITECTURE.md).
"""

from utils import funded_processing
from utils.generated_compute import idle_dispatch_scope
from utils.sync import processing_hold
from utils.conversations.summary_delivery import ACCEPT_CONTEXT, PROCESS_CONTEXT, late_rebuild, late_reminder_passed
from utils.llm import structure_flex
from utils.processing_backlog import defer_estimate
import os
import time
import json
from contextlib import AbstractContextManager, nullcontext, suppress
from contextvars import copy_context
import re
import sys
import uuid
import logging
import asyncio
from importlib import import_module
from datetime import timezone, timedelta, datetime
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union, cast

from functools import cache, partial, wraps

from fastapi import HTTPException

from utils.sync.repeat_work_metrics import (
    bind_generation,
    conversation_scope,
    record_feature,
    record_final,
    scoped_conversation,
)

import database._client as db_client_module
from database import redis_db
from database import recording_writes
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    ConversationEffectSource,
    ConversationEffectSourceChanged,
    UndeletedConversation,
    require_active_account,
)
from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from database.conversation_revisions import SnapshotRow
from database.conversations_v3_fence import PersistenceDecline, persisted_quietly, record_persistence_outcome
from database.firestore_read_metrics import FirestoreReadSite
from database.auth import get_user_name
from utils.conversations.transcript_for_llm import (
    conversation_transcript_and_speaker_map,
    conversation_transcript_for_llm,
    conversation_transcripts_for_llm,
    memory_transcript_from_segments,
    owner_safe_transcript_segments,
)
from utils.conversations.wake_word import has_structural_wake_word_marker
import database.conversations as conversations_db
import database.notifications as notification_db
import database.users as users_db
import database.goals as goals_db
import database.action_items as action_items_db
import database.action_item_refresh as action_item_refresh_db
from database import finalization_tasks
from database.action_item_refresh import Rewrite
import database.folders as folders_db
import database.calendar_meetings as calendar_db
import database.screen_activity as screen_activity_db
from database.vector_db import delete_action_item_vectors_batch, upsert_action_item_vectors_batch
from database.apps import record_app_usage, get_omi_personas_by_uid_db
from database.vector_db import upsert_vector2, update_vector_metadata, delete_vector, vector_index_available
from utils.conversations import generation_disclosure, search_disclosure
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from models.app import App, UsageHistoryType
from models.memories import MemoryCaptureContext, MemoryDB, Memory, MemoryCategory, SubjectAttribution
from models.action_item import EvidenceKind, EvidenceRef, EvidenceScope
from models.memory_contracts import L1MemoryArchiveClass, deterministic_contract_id
from models.workstream_association import AssociationEvidence
from models.product_memory import MemoryTier
from models.calendar_context import CalendarMeetingContext
from models.client_processing import ClientProcessing
from models.finalization_owner import FinalizationOwnedElsewhere
from models.audio_file import AudioFile
from models.conversation import AppResult, Conversation, CreateConversation, ExternalIntegrationCreateConversation
from models.conversation_enums import ConversationSource, ConversationStatus, ExternalIntegrationConversationSource
from config.llm_spend import pinecone_enabled
from config.parked_conversations import parked_terminal_status_enabled
from config.refactor_modes import serving_for
from config.background_llm_switches import auto_folder_enabled, goals_background_llm_enabled
from utils.conversations.empty_structure_minimum import (
    apply_empty_structure_minimum,
    recovery_minimum_would_drop_metadata,
)
from utils.conversations.relevance import content_minimum
from utils.conversations.relevance_salience import finish_home_salience
from utils.conversations.relevance_content import exclude_from_derived, noise_hidden_from_home
from utils.conversations.relevance_media_metrics import observe_owner_memory_admission
from utils.conversations import admission as life_graph_admission, l1_admission, quality_levers
from utils.llm.finalization_notes_operation import notes_input_revision, notes_operation_active
from utils.llm.notes_short_clip import quiet_minimum, has_explicit_reminder
from utils.llm.notes_short_clip_policy import english_word_floor, selected_summary_app
from utils.conversations.minimum_derived import is_server_minimum, no_side_calls, skip_goal_call
from utils.llm.output_language import capture_output_language, normalize_language, resolve_output_language
from utils.conversations.deterministic_minimum import (
    build_deterministic_minimum_structured,
    build_deferred_structured,
    deterministic_minimum_title,
)
from utils.conversations.duration import conversation_duration_seconds
from utils.conversations.home_titles import title_for_stability
from utils.summary_quality import (
    clean_structured,
    stable_title,
    valid_title,
    title_or_fallback,
    content_units,
    title_basis,
)
from utils.conversations.duplicate_capture import link_duplicate_captures
from utils.conversations.sync_hold_completion import complete_explicit, defer_held_budget_denial
from utils.conversations import historical_minimum
from utils.conversations.merge_before_processing import before_notes, ConversationAbsorbed
from utils.enrichment.admission import SyncConversationPersistenceFenced
from utils.enrichment import early_abort
from utils.conversations.processing_trigger import PROCESSING_MODES, ProcessingTrigger, is_recovery_trigger
from utils.conversations.recovery import (
    RECOVERY_QUIET_MINIMUM_MAX_WORDS,
    RecoveryStructureUnavailableError,
    recovery_batch_audio_pending,
    recovery_minimum_terminal_enabled,
    recovery_rule_discard,
    recovery_transcript_below_content_floor,
    recovery_transcript_word_count,
    stored_structure_is_replaceable,
    structured_is_rich,
    verified_recovery_discard,
)
from utils.conversations.relevance import (
    RELEVANCE_DECISION_FIELD,
    Neighbor,
    RelevanceDecision,
    decide_relevance,
    final_relevance,
)
from utils.conversations.relevance_jev import jev_discard_probability, jev_tier_applies, relevance_transcript
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_FIELD
from utils.conversations.reprocess_contract import (
    DERIVED_EFFECTS_TRANSCRIPT_FIELD,
    EmptyAppResult,
    derived_effects_transcript_digest,
)
from config.jev_decisions import relevance_arm, relevance_experiment_active
from utils.conversations.relevance_io import (
    adjacent_conversation,
    apply_relevance,
    emit_recorded_decision,
    record_decision,
    rules_only_relevance,
    short_clip_relevance,
    occasion_retention,
)
from utils.conversations.projection_payload import (
    clear_summary_retryable,
    client_processing_mutation,
    omit_null_processing_state,
    strip_client_processing,
)
from utils.conversations import task_dates
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.subjects import infer_subject_from_segments
from utils.conversations.owner_attribution import (
    OwnerAttributionEvidence,
    may_attribute_to_owner,
    confident_owner_segments,
    speaker_role_projection,
    grounded_quote_segments,
    normalized_evidence_quote,
    owner_spoken_for_quotes,
    quote_source_attribution,
    explicitly_self_referential,
)
from utils.conversations.owner_subject_metrics import observe_owner_subject
from utils.conversations.processing_speakers import resolve_speakers_for_processing
from utils.observability.owner_identity_retry import identity_pass
from utils.memory import memory_service as _memory_service_module
from utils.memory.memory_service import MemoryService
from utils.memory.decision_path_telemetry import (
    classify_model_about,
    emit_memory_capture_decision,
    model_about_disagrees_with_attribution,
)
from utils.memory.rejected_memory_feedback import get_recent_rejected_memory_examples
from testing.parity_pack_v0.live_capture import SurfaceParityCapture
from utils.memory.canonical_memory_adapter import extraction_memory_id
from utils.observability.fallback import record_fallback
from utils.observability.owner_recognition import (
    emit_finalized_owner_recognition,
    lookup_owner_voiceprint,
    owner_recognition_already_observed,
    owner_recognition_needs_profile,
)
from utils.metrics import (
    OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL,
    record_lazy_desktop_deferral,
)
from utils.observability.capture_loss import record_capture_loss
from utils.observability.finalization import FinalizationFailureReason, record_finalization_failure
from utils.product_telemetry import emit_product_event
from utils.release_probe import is_release_probe_uid
from utils.task_intelligence.workstream_association import associate_canonical_evidence
from utils.subscription import should_defer_desktop_processing, should_skip_omi_paid_postprocessing
from utils.free_tier_processing_policy import client_summaries_at_cap_enabled

# The injected ``decision_for`` closure and its funding-owner resolution live in
# ``utils/managed_compute`` (next to ``authorize_managed_compute`` and the BYOK
# lookup they compose) and are shared with the app-integration, X-connector and
# twitter-persona memory producers (flip-review F-3). Imported under the historic
# private name so the coordinator's call sites and this module's tests read
# unchanged.
from utils.managed_compute import (
    managed_compute_decision_for as _managed_compute_decision_for,
)
from models.other import Person
from models.structured import Section, Structured  # type: ignore[reportAttributeAccessIssue]  # SDK/fallback export is runtime-complete.
from utils.default_summary_template import DEFAULT_SUMMARY_APP_ID, default_summary_app
from utils.apps import get_available_app_model_by_id, get_available_apps, update_persona_prompt
from utils import ai_profile_refresh
from utils.executor_marks import no_provider_call
from utils.executors import llm_executor, postprocess_executor, submit_with_context
from utils.llm.conversation_processing import (
    get_app_result,
    should_discard_conversation,
    get_conversation_notes,
    validate_structured_source_segment_ids,
)
from utils.conversations.notes_task_context import fetch_dedup_candidates_for_query as _fetch_dedup_candidates_for_query
from utils.llm.conversation_prompt_context import ConversationPromptPrefix, build_conversation_prompt_prefix
from utils.llm.known_spellings import conversation_known_spellings, spelling_context, spelling_context_run
from utils.conversations.processing_steps import Steps, blocking_step, inline_steps, run_inline
from utils.llm.margin_attribution import SummaryCapReached
from utils.llm.gateway_error_contract import conversation_processing_http_exception
from utils.llm.conversation_folder import assign_conversation_to_folder
from utils.analytics import record_usage
from utils.llm.usage_tracker import track_usage, Features
from models.memory_contracts import MemoryExtractionError
from utils.llm.memories import (
    extract_canonical_l1_memory_candidates,
    extract_memories_from_text,
)
from utils.llm.temporal import date_in_tz
from utils.conversations.memory_extraction_telemetry import (
    PATH_CANONICAL,
    ConversationMemoryExtractionResult,
    emit_conversation_memories_extracted,
    source_for_conversation,
)
from utils.llm.external_integrations import summarize_experience_text
from utils.llm.goals import extract_and_update_goal_progress
from utils.llm.chat import (
    retrieve_metadata_from_text,
    retrieve_metadata_from_message,
    retrieve_metadata_fields_from_structured,
)
from utils.llm.external_integrations import get_message_structure
from utils.llm.clients import generate_embedding
from utils.other.request_deadline import (
    RequestDeadlineExceeded,
    future_result_within_request_deadline,
    require_request_budget,
)
from utils.webhooks import announce_conversation_ready, conversation_created_webhook
from utils.notifications import send_action_item_data_message, sync_action_item_reminder
from utils.task_sync import auto_sync_action_items_batch
from utils.conversations.export_marker import deleted_after_wait, may_send_tasks
from utils.conversations.task_export_age import conversation_ended_at, skip_old_creation, skip_old_export
from utils.task_intelligence import conversation_capture
from utils.conversations.action_item_refresh import count_left_alone, drop_known
from utils.conversations.action_item_refresh import preserve as preserve_refresh_tasks
from utils.conversations.action_item_extraction import action_items_for_write, filter_extracted_items, keep_only
from utils.conversations.action_item_identity import (
    cancel_replaced_reminders,
    follow_notes,
    report as report_task_rewrite,
)
from utils.conversations.calendar_linking import get_overlapping_calendar_event
from utils.conversations.meeting_treatment import (
    MIN_MEETING_DURATION_SECONDS,
    MIN_TRANSCRIBED_SPEECH_SECONDS,
    deduplicated_transcribed_speech_seconds,
)
from utils.conversations.meeting_context import (
    MAX_SCREEN_CONTEXT_ROWS,
    MEETING_SEARCH_TOLERANCE_MINUTES,
    context_from_calendar_link,
    context_from_screen_activity,
    resolve_meeting_context,
    select_overlapping_meeting,
)
from utils.conversations.meeting_context import (
    drop_refused_stamp as _drop_refused_stamp,
    meeting_context_from_redis_mapping as _meeting_context_from_redis_mapping,
    meeting_context_from_time_overlap as _meeting_context_from_time_overlap,
    stored_meeting_context as _stored_meeting_context,
    store_meeting_context as _store_meeting_context,
)
from utils.conversations.capture_group_meeting_context import (
    dispatch_primary_notes_refresh,
    merged_member_contexts,
    MEMBER_CONTEXT_FIELD,
)
from utils.conversations.meeting_notes_wiring import (
    notes_agent_inputs,
    rich_notes_inputs,
    rich_roster_inputs,
)
from utils.conversations.meeting_participants import MeetingRoster
from config.playback_index import read_mode
from utils.audio_index import warm
from utils.cloud_tasks import is_audio_merge_dispatch_enabled
from utils.other.storage import (
    compute_audio_files_fingerprint,
    enqueue_conversation_artifact_build,
    precache_conversation_audio,
)

from utils.conversations.v3 import Conflict as V3Conflict
from utils.conversations.v3 import live_tail as v3_live_tail
from utils.conversations.v3 import policy as v3_policy, service as v3_service
from utils.conversations.v3.word_floor import MIN_HOME_WORDS, MIN_TASK_WORDS, text_word_count

logger = logging.getLogger(__name__)


def _flag_enabled(name: str, *, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {'1', 'true', 'yes', 'on'}


class AppUsageAttribution(str, Enum):
    """Why an app execution is eligible (or ineligible) for usage history."""

    AUTOMATIC_PROCESSING = 'automatic_processing'
    EXPLICIT_SELECTION = 'explicit_selection'
    NON_USER_REPROCESS = 'non_user_reprocess'


class DerivedEffectsDisposition(str, Enum):
    """What the durable finalizer should do after the coordinator persists.

    RUN is the paid/legacy bundle (or the empty-bundle memory-extraction
    fallback). TERMINAL_NO_DERIVED_EFFECTS is a successful persist that must
    not extract memories or fan out the intelligence bundle. The finalizer
    still writes the summary vector behind its winning claim.
    Reporting persistence True alone is unsafe: the finalizer treats an empty
    bundle as "extract memories now". The terminal value is also written onto
    the Firestore document (see ``TERMINAL_NO_DERIVED_EFFECTS_FIELD``) so a
    Cloud Tasks retry after a completed minimum still suppresses the bundle.
    """

    RUN = 'run'
    TERMINAL_NO_DERIVED_EFFECTS = 'terminal_no_derived_effects'


# Unmodeled Firestore field. Conversation does not declare it, so the persist dict
# is the only write path. A Cloud Tasks
# retry after a completed minimum must still see this marker; otherwise the
# finalizer defaults disposition to RUN and extracts memories.
TERMINAL_NO_DERIVED_EFFECTS_FIELD = 'terminal_no_derived_effects'


class ExplicitAppSelectionFailedError(RuntimeError):
    """A reprocess that named one summarization app ended without its result.

    Raised by `trigger_conversation_apps` when an explicit `app_id` selection leaves no
    non-empty result for that app.
    First-party notes are a display fallback, not a substitute for the
    selection the user made, so the reprocess boundary must surface a real
    error instead of returning success with empty `apps_results` (SCA-359).
    """

    def __init__(self, message: str, *, empty_result: EmptyAppResult | None = None):
        super().__init__(message)
        self.empty_result = empty_result


def _stored_meeting_lookup_enabled() -> bool:
    # Defaults ON: this is a bounded, read-only query of the user's own stored
    # meetings, wrapped in try/except, and it is the only identity source that
    # does not require a Google OAuth grant or a Redis mapping that may never
    # have been written. The env var exists as a kill switch.
    return _flag_enabled('CONVERSATION_STORED_MEETING_CONTEXT_ENABLED', default=True)


def _proposes_task_candidates(conversation: Any) -> bool:
    """Whether this conversation's action items become Candidates instead of tasks.

    Desktop has a Suggested surface to review them on. Every other client — phone,
    pendant, watch — has none, so a proposal there is invisible and expires unseen:
    what the extractor admits is a task.
    """
    return getattr(conversation, 'source', None) == ConversationSource.desktop


def _get_structured_steps(
    uid: str,
    language_code: str,
    conversation: Union[Conversation, CreateConversation, ExternalIntegrationCreateConversation],
    people: Optional[List[Person]] = None,
    conversation_id: Optional[str] = None,
    *,
    trigger: ProcessingTrigger = ProcessingTrigger.CAPTURE_END,
    user_kept: bool = False,
    live_recap: bool = False,
    summary_app_selected: bool = False,
    relevance_observer: Optional[Callable[[RelevanceDecision], None]] = None,
    output_language_observer: Callable[[str], None] | None = None,
    recovery_transcript_decoded: bool = True,
    recovery_minimum_fallback_observer: Optional[Callable[[], None]] = None,
    llm_hashes: dict[str, str] | None = None,
    open_loop_out: Optional[dict[str, Any]] = None,
    meeting_context_override: Optional[CalendarMeetingContext | str] = None,
    finalization_fence: tuple[str, int, int] | None = None,
    revision_checkpoint: Optional[Callable[[str], None]] = None,
) -> Steps[Tuple[Structured, bool]]:
    try:
        require_request_budget()
        if is_recovery_trigger(trigger) and not recovery_transcript_decoded:
            return Structured(), False
        if not generation_disclosure.conversation_allowed(uid, conversation) or (
            isinstance(conversation, Conversation)
            and (conversation_id == conversation.id or isinstance(conversation._speech_evidence, SnapshotRow))
            and not generation_disclosure.current(uid, conversation)
        ):
            raise ConversationEffectSourceChanged('speech unavailable')
        full_v3_notes = v3_policy.full_notes(conversation, trigger)
        user_kept = user_kept or v3_policy.manual_intent(conversation)

        @cache
        def occasion_reason():
            return occasion_retention(uid, conversation, conversation_id)

        media_minimum = (
            None
            if full_v3_notes or is_release_probe_uid(uid)
            else content_minimum(uid, conversation, user_kept=user_kept)
        )
        if media_minimum is not None:
            hidden = noise_hidden_from_home(
                uid,
                conversation,
                user_kept=user_kept,
                client_supports_discarded=getattr(conversation, 'client_platform', None) in ('ios', 'android'),
            )
            hidden = hidden and not occasion_reason()
            if relevance_observer is not None:
                relevance_observer(RelevanceDecision('discard' if hidden else 'keep', 'rule', 'content_kind', trigger))
            return media_minimum, hidden
        require_request_budget()
        task_intelligence_capture = not live_recap and _proposes_task_candidates(conversation)
        tz = notification_db.get_user_time_zone(uid)
        tz_str: str = tz or ''
        require_request_budget()
        user_language = resolve_output_language(uid, language_code, getattr(conversation, 'transcript_segments', None))
        if output_language_observer is not None:
            output_language_observer(user_language)
        yield
        require_request_budget()
        if not live_recap:
            summary_app_selected = selected_summary_app(uid, summary_app_selected, redis_db.get_user_preferred_app)
        minimum = (
            None
            if full_v3_notes
            else quiet_minimum(
                uid,
                conversation,
                tz=tz,
                user_kept=user_kept,
                summary_app_selected=summary_app_selected,
            )
        )
        if minimum is not None:
            decision = short_clip_relevance(uid, conversation, trigger, calendar_overlap_retains_conversation)
            if relevance_observer is not None:
                relevance_observer(decision)
            if not decision.discard and is_recovery_trigger(trigger) and recovery_minimum_fallback_observer is not None:
                recovery_minimum_fallback_observer()
            return minimum, decision.discard
        if v3_policy.flag(conversation, 'v3_derived'):
            words = sum(text_word_count(s.text) for s in conversation.transcript_segments)
            if not full_v3_notes and (conversation.kind in {'media', 'background'} or words < MIN_TASK_WORDS):
                return conversation.structured, True
            if words < MIN_HOME_WORDS and not full_v3_notes:
                return v3_service.models.short_tasks(uid, conversation, tz=tz), False
            covers = getattr(conversation, 'summary_covers_through', None)
            if (
                not v3_service.models.foreground()
                and not v3_policy.explicit_retry(conversation, trigger)
                and covers
                and conversation.finished_at
                and covers >= conversation.finished_at
            ):
                return conversation.structured, False
        prompt_conversation_id = (
            conversation_id
            or getattr(conversation, 'id', None)
            or getattr(conversation, 'processing_conversation_id', None)
            or str(uuid.uuid4())
        )

        calendar_context = None if isinstance(meeting_context_override, str) else meeting_context_override
        if calendar_context is None:
            direct_calendar_context = getattr(conversation, 'calendar_meeting_context', None)
            calendar_context = (
                direct_calendar_context
                if isinstance(direct_calendar_context, CalendarMeetingContext)
                else (
                    CalendarMeetingContext(**direct_calendar_context)
                    if isinstance(direct_calendar_context, dict) and direct_calendar_context
                    else None
                )
            )
            if hasattr(conversation, 'external_data'):
                external_data_value = cast(Optional[Dict[str, Any]], getattr(conversation, 'external_data', None))
                if external_data_value:
                    calendar_data = external_data_value.get('calendar_meeting_context')
                    if calendar_data:
                        calendar_context = CalendarMeetingContext(**calendar_data)

        # Segment uploads can carry provenance without external text-only fields.
        if isinstance(conversation, ExternalIntegrationCreateConversation) and (
            conversation.source == ConversationSource.workflow
            or conversation.source == ConversationSource.external_integration
        ):
            if relevance_observer is not None:
                # Text integrations bypass transcript relevance intentionally;
                # record that authorized policy instead of an empty verdict.
                relevance_observer(RelevanceDecision('keep', 'policy', 'external_text_default', trigger))
            ext_conv = conversation
            started_at = cast(datetime, ext_conv.started_at)
            if ext_conv.text_source == ExternalIntegrationConversationSource.audio:

                roster: Optional[MeetingRoster] = None
                meeting_context_block: Optional[str] = None
                roster, meeting_context_block, _desktop_capture, _frames, _frame_count = rich_notes_inputs(
                    uid,
                    conversation,
                    calendar_context,
                    tz_str,
                    include_background=True,
                    include_screen_text=True,
                )
                prefix = build_conversation_prompt_prefix(
                    known_spellings=conversation_known_spellings(uid),
                    uid=uid,
                    conversation_id=prompt_conversation_id,
                    transcript=ext_conv.text,
                    started_at=started_at,
                    timezone_name=tz_str,
                    language_code=language_code,
                    calendar_context=calendar_context,
                    roster=roster,
                )
                with track_usage(uid, Features.CONVERSATION_STRUCTURE):
                    structured = get_conversation_notes(
                        prefix,
                        uid=uid,
                        started_at=started_at,
                        language_code=language_code,
                        output_language_code=user_language,
                        tz=tz_str,
                        task_intelligence_capture=task_intelligence_capture,
                        existing_action_items=_fetch_dedup_candidates_for_query(uid, ext_conv.text, conversation),
                        meeting_context=meeting_context_block,
                        rich_context_enabled=roster is not None,
                        roster=roster,
                        screen_frames=_frames,
                        screen_frame_count=_frame_count,
                        open_loop_out=open_loop_out,
                    )
                validate_structured_source_segment_ids(structured, ())
                return structured, False

            if ext_conv.text_source == ExternalIntegrationConversationSource.message:
                with track_usage(uid, Features.CONVERSATION_STRUCTURE):
                    structured = get_message_structure(
                        ext_conv.text,
                        started_at,
                        language_code,
                        tz_str,
                        ext_conv.text_source_spec,
                        output_language_code=user_language,
                    )
                validate_structured_source_segment_ids(structured, ())
                return structured, False

            if ext_conv.text_source == ExternalIntegrationConversationSource.other:
                with track_usage(uid, Features.CONVERSATION_STRUCTURE):
                    structured = summarize_experience_text(ext_conv.text, ext_conv.text_source_spec, tz=tz)
                validate_structured_source_segment_ids(structured, ())
                return structured, False

            # not supported conversation source
            raise HTTPException(status_code=400, detail=f'Invalid conversation source: {ext_conv.text_source}')

        main_conv = cast(Union[Conversation, CreateConversation], conversation)
        transcript_segment_ids = [
            segment_id
            for segment_id in (getattr(segment, 'id', None) for segment in (main_conv.transcript_segments or []))
            if isinstance(segment_id, str) and segment_id
        ]
        transcript_text, action_items_transcript, speaker_map = conversation_transcripts_for_llm(uid, main_conv, people)
        has_wake_word_marker = has_structural_wake_word_marker(action_items_transcript)

        # Use transcript span: session wall windows inflate short clips (#4056).
        duration_seconds: Optional[float] = conversation_duration_seconds(main_conv)
        segments = main_conv.transcript_segments or []
        discard_transcript = action_items_transcript if has_wake_word_marker else transcript_text

        def model_discards(on_error: Callable[[Exception], None], neighbor: Optional[Neighbor]) -> bool:
            with track_usage(uid, Features.CONVERSATION_DISCARD):
                return should_discard_conversation(
                    discard_transcript,
                    main_conv.photos,
                    duration_seconds,
                    trusted_wake_word_markers=has_wake_word_marker,
                    on_error=on_error,
                    neighbor_gap_seconds=neighbor.gap_seconds if neighbor else None,
                    neighbor_position=neighbor.position if neighbor else None,
                )

        has_described_photos = any((photo.description or '').strip() for photo in main_conv.photos or [])
        if trigger is ProcessingTrigger.SERVER_RECOVERY and recovery_minimum_terminal_enabled():
            # Content-free rule discards remain restorable in recovery, without paid calls.
            ordinary = decide_relevance(
                trigger=ProcessingTrigger.CAPTURE_END,
                texts=[segment.text for segment in segments],
                speech_seconds=None,
                # An undescribed photo is user data, never obvious transcript filler.
                has_photos=bool(main_conv.photos),
                user_kept=user_kept,
                exempt=is_release_probe_uid(uid),
                trusted_wake_word=has_wake_word_marker,
                model_discards=None,
                occasion_retains=occasion_reason,
                calendar_retains=lambda: calendar_overlap_retains_conversation(
                    uid, main_conv.started_at, main_conv.finished_at
                ),
            )
            # A batch-owned capture's live text is a preview; its audio still owes a transcript.
            batch_audio_owed = recovery_rule_discard(ordinary) and recovery_batch_audio_pending(main_conv)
            if recovery_rule_discard(ordinary) and not batch_audio_owed:
                logger.info('selfheal recovery skipped paid notes reason=ordinary_rule_discard')
                if relevance_observer is not None:
                    relevance_observer(
                        RelevanceDecision('discard', 'rule', ordinary.reason, ProcessingTrigger.SERVER_RECOVERY)
                    )
                return Structured(), True
            stored_structured = getattr(main_conv, 'structured', None)
            stored_content_is_replaceable = stored_structure_is_replaceable(stored_structured)
            # Batch audio still owed follows the existing handoff path. The short
            # transcript minimum also needs to preserve prior notes metadata.
            if stored_content_is_replaceable and (
                batch_audio_owed
                or recovery_transcript_decoded
                and not is_release_probe_uid(uid)
                and not user_kept
                and not getattr(main_conv, 'photos', None)
                and not has_explicit_reminder(main_conv.transcript_segments)
                and not summary_app_selected
                and english_word_floor(main_conv, discard_transcript)
                and recovery_transcript_below_content_floor(main_conv)
                and not recovery_minimum_would_drop_metadata(main_conv)
            ):
                reason = 'batch_audio_owed' if batch_audio_owed else 'content_below_floor'
                if relevance_observer is not None:
                    relevance_observer(RelevanceDecision('keep', 'rule', reason, ProcessingTrigger.SERVER_RECOVERY))
                if recovery_minimum_fallback_observer is not None:
                    recovery_minimum_fallback_observer()
                return (
                    build_deterministic_minimum_structured(
                        main_conv,
                        uid=uid,
                        tz_name_provider=lambda: notification_db.get_user_time_zone(uid),
                    ),
                    False,
                )
        # Jev covers transcript-only captures; photos/wake words keep their model (#14835).
        arm = relevance_arm(prompt_conversation_id)
        jev_discard: Optional[Callable[[], Optional[float]]] = None
        jev_transcript = relevance_transcript(segments)
        if not live_recap and arm == 'jev' and not has_described_photos and not has_wake_word_marker:
            if jev_tier_applies(jev_transcript):
                jev_discard = lambda: jev_discard_probability(jev_transcript, record_outcome=True)

        yield
        require_request_budget()
        decision = decide_relevance(
            trigger=trigger,
            texts=[segment.text for segment in segments],
            speech_seconds=sum(max(0.0, segment.end - segment.start) for segment in segments) if segments else None,
            has_photos=has_described_photos,
            user_kept=user_kept,
            # Release-probe STT yield varies; every tier must retain it (run 35583992730).
            exempt=is_release_probe_uid(uid),
            trusted_wake_word=has_wake_word_marker,
            model_discards=None if live_recap else model_discards,
            occasion_retains=occasion_reason,
            calendar_retains=lambda: calendar_overlap_retains_conversation(
                uid, main_conv.started_at, main_conv.finished_at
            ),
            neighbor=lambda: adjacent_conversation(uid, main_conv, conversation_id),
            jev_discard_probability=jev_discard,
            arm=arm,
            record_arm=relevance_experiment_active(),
        )
        if relevance_observer is not None:
            relevance_observer(decision)
        if decision.reason == 'calendar_overlap':
            logger.info(
                'Calendar overlap overrides discard for uid=%s conversation=%s window=[%s, %s]',
                uid,
                getattr(conversation, 'id', '?'),
                main_conv.started_at,
                main_conv.finished_at,
            )
        if decision.discard:
            from models.conversation_emoji import relevance_discard_emoji

            return Structured(emoji=relevance_discard_emoji()), True

        yield
        require_request_budget()
        if revision_checkpoint is not None:
            # A newer sync revision owns this conversation; stop before the notes agent (the dominant LLM call).
            revision_checkpoint('pre_notes')
        conv_started_at = cast(datetime, main_conv.started_at)

        if live_recap:
            # Preview generation owns no merge, account context, or auxiliary
            # model work. Finished notes use the full processing path.
            roster, meeting_context_block, desktop_capture, screen_frames, screen_frame_count = None, None, False, [], 0
        else:
            require_request_budget()
            if before_notes(uid, main_conv, trigger, finalization_fence=finalization_fence) is False:
                raise ConversationEffectSourceChanged('donor changed')
            require_request_budget()
            roster, meeting_context_block, desktop_capture, screen_frames, screen_frame_count = rich_notes_inputs(
                uid,
                main_conv,
                calendar_context,
                tz_str,
                include_background=not v3_policy.flag(conversation, 'v3_derived'),
                include_screen_text=True,
            )
        if not live_recap and v3_policy.flag(conversation, 'v3_derived'):
            from utils.conversations.v3 import context as v3_context

            corrections_block = meeting_context_block or ''
            meeting_context_block = (
                meeting_context_override
                if isinstance(meeting_context_override, str)
                else v3_context.summary(uid, conversation, user_language, tz_str)
            ) + corrections_block
        yield
        require_request_budget()
        known_spellings = conversation_known_spellings(uid)
        prefix = build_conversation_prompt_prefix(
            known_spellings=known_spellings,
            uid=uid,
            conversation_id=prompt_conversation_id,
            # Reliability experiment live_words_cascade: while the v3 summary pass writes the notes of a
            # conversation a user End closed, the words the phone was showing that no stored line covers
            # yet follow the transcript in this prompt, marked as a draft (utils/conversations/v3/
            # live_tail.py). The prompt is the only reader, so only what the notes say can reflect those
            # words: the wake-word and discard checks above, memory extraction and the stored transcript
            # use the transcript alone. Outside that pass, and with the experiment off, this returns the
            # transcript unchanged.
            transcript=v3_live_tail.in_prompt(action_items_transcript),
            started_at=conv_started_at,
            timezone_name=tz_str,
            language_code=language_code,
            calendar_context=calendar_context,
            photos=main_conv.photos,
            speaker_map=speaker_map,
            transcript_segment_ids=transcript_segment_ids,
            roster=roster,
            desktop_meeting_capture=desktop_capture,
        )
        from utils.conversations import llm_input_dedupe

        require_request_budget()
        yield
        require_request_budget()
        with track_usage(uid, Features.CONVERSATION_STRUCTURE):
            notes_inputs = dict(
                started_at=conv_started_at,
                language_code=language_code,
                output_language_code=user_language,
                tz=tz_str,
                task_intelligence_capture=task_intelligence_capture,
                existing_action_items=(
                    [] if live_recap else _fetch_dedup_candidates_for_query(uid, transcript_text, conversation)
                ),
                trusted_wake_word_markers=has_wake_word_marker,
                meeting_context=meeting_context_block,
                rich_context_enabled=roster is not None,
                roster=roster,
                screen_frames=screen_frames,
                screen_frame_count=screen_frame_count,
                open_loop_out=open_loop_out,
                **notes_agent_inputs(main_conv, desktop_capture),
                **quality_levers.notes_inputs(main_conv),
            )
            require_request_budget()
            with (
                notes_input_revision(getattr(main_conv, 'sync_content_revision', None)),
                structure_flex.notes_scope(
                    uid,
                    getattr(main_conv, 'finished_at', None),
                    trigger,
                    outbox=ACCEPT_CONTEXT.get() is not None,
                    waited=live_recap or user_kept or full_v3_notes,
                    single_dispatch=notes_operation_active(),
                ),
            ):
                structured = llm_input_dedupe.notes(
                    uid, main_conv, prefix, get_conversation_notes, llm_hashes, **notes_inputs
                )
        validate_structured_source_segment_ids(structured, transcript_segment_ids)
        return structured, False
    except (
        ConversationAbsorbed,
        ConversationEffectFenced,
        ConversationMarkersUnavailable,
        SyncConversationPersistenceFenced,
        RequestDeadlineExceeded,
        V3Conflict,
        v3_service.models.BackfillNotesDeletionBlocked,
        v3_service.models.BackfillNotesAdmissionTimeout,
        SummaryCapReached,
    ):
        raise
    except Exception as e:
        if funded_processing.enabled(uid, 'batch') and funded_processing.is_budget_denial(e):
            raise
        raise conversation_processing_http_exception(e) from e


_get_structured = spelling_context_run(inline_steps(_get_structured_steps))
get_structured = _get_structured


def _get_conversation_obj(
    uid: str,
    structured: Structured,
    conversation: Union[Conversation, CreateConversation, ExternalIntegrationCreateConversation],
    conversation_id: Optional[str] = None,
    *,
    relevance_discarded: Optional[bool] = None,
    user_kept: bool = False,
) -> Conversation:
    proposed_title = structured.title if relevance_discarded is False else ''
    if relevance_discarded is False:
        cleaned = clean_structured(structured.model_dump())
        if not valid_title(structured.title):
            cleaned['title'] = title_or_fallback(
                deterministic_minimum_title(
                    conversation, tz_name_provider=lambda: notification_db.get_user_time_zone(uid)
                )
            )
        old_title = title_for_stability(conversation)
        cleaned['title'], title_reason = stable_title(
            old_title,
            cleaned['title'],
            previous_units=getattr(conversation, 'title_content_units', 0),
            current_units=content_units(getattr(conversation, 'transcript_segments', [])),
        )
        if isinstance(conversation, Conversation):
            conversation.title_content_units = title_basis(
                conversation.title_content_units, content_units(conversation.transcript_segments), title_reason
            )
        if str(getattr(conversation, 'user_title', '') or '').strip():
            cleaned['title'] = conversation.user_title
        # Preserve private notes identity carried on the model instance.
        for key in ('title', 'overview', 'gist'):
            if key in cleaned:
                setattr(structured, key, cleaned[key])
        if 'sections' in cleaned:
            structured.sections = [Section.model_validate(section) for section in cleaned['sections']]
    structured = finish_home_salience(uid, structured, conversation, user_kept=user_kept)
    # Apply the durable v3 lock after generated-title cleanup and salience projection.
    if v3_policy.flag(conversation, 'title_locked'):
        structured.title = conversation.structured.title
        structured.emoji = conversation.structured.emoji
    structured.title = quality_levers.synthesized_title(
        conversation, structured.title, proposed_title, overview=structured.overview
    )
    if relevance_discarded is False and not structured.title.strip():
        # Give kept partial outputs a deterministic title; explicit discards keep theirs empty.
        structured.title = deterministic_minimum_title(
            conversation,
            tz_name_provider=lambda: notification_db.get_user_time_zone(uid),
        )
    discarded = (
        relevance_discarded
        if relevance_discarded is not None
        else structured.title == '' and not is_release_probe_uid(uid)
    )
    if isinstance(conversation, CreateConversation):
        conversation_dict = conversation.dict()
        calendar_context = conversation_dict.pop('calendar_meeting_context', None)

        # Use started_at as created_at for imported conversations to preserve original timestamp
        created_at = conversation.started_at if conversation.started_at else datetime.now(timezone.utc)
        result: Conversation = Conversation(
            id=conversation_id or str(uuid.uuid4()),
            uid=uid,
            structured=structured,
            created_at=created_at,
            discarded=discarded,
            **conversation_dict,
        )

        # Add calendar metadata to external_data
        if calendar_context:
            if not result.external_data:
                result.external_data = {}
            result.external_data['calendar_meeting_context'] = calendar_context

        if result.photos:
            conversations_db.store_conversation_photos(uid, result.id, result.photos)
        return result
    elif isinstance(conversation, ExternalIntegrationCreateConversation):
        create_conversation = conversation
        # Carried as a field on the create model; the persisted Conversation
        # carries it in external_data, the shape every reader already uses.
        calendar_context = getattr(conversation, 'calendar_meeting_context', None)
        conversation_dict = conversation.dict()
        conversation_dict.pop('calendar_meeting_context', None)
        # Use started_at as created_at for external integrations to preserve original timestamp
        created_at = conversation.started_at if conversation.started_at else datetime.now(timezone.utc)
        result = Conversation(
            id=conversation_id or str(uuid.uuid4()),
            **conversation_dict,
            created_at=created_at,
            structured=structured,
            discarded=discarded,
        )
        result.external_data = conversation_dict
        if calendar_context is not None:
            # The model's hand-built storage shape, not a dump: a storage write
            # for meeting metadata must not sweep up fields added later.
            result.external_data['calendar_meeting_context'] = calendar_context.to_storage_dict()
        result.app_id = create_conversation.app_id
        return result
    else:
        main_conv = conversation
        main_conv.structured = structured
        main_conv.discarded = discarded
        return main_conv


@spelling_context_run
def trigger_conversation_apps(
    uid: str,
    conversation: Conversation,
    is_reprocess: bool = False,
    app_id: Optional[str] = None,
    explicit_app: Optional[App] = None,
    usage_attribution: Optional[AppUsageAttribution] = None,
    language_code: str = 'en',
    people: Optional[List[Person]] = None,
    preserve_existing_results: bool = False,
    replace_selected_result: bool = False,
    resumable_result_commit: Optional[Callable[[str, Mapping[str, Any]], bool]] = None,
    resumable_usage_commit: Optional[Callable[[str, UsageHistoryType], bool]] = None,
    resumable_effect_authorizer: Optional[Callable[[], None]] = None,
    first_party_only: bool = False,
    output_language_code: str | None = None,
) -> bool:
    """Run the selected summary app for ``conversation``.

    ``first_party_only`` ("Summarize with Omi") skips preferred apps and suggestions.
    """
    if is_server_minimum(conversation) and not (app_id or first_party_only):
        return True
    language_code = normalize_language(conversation.language) or normalize_language(language_code) or 'en'
    if first_party_only and app_id:
        raise ValueError('first_party_only excludes an explicit app selection')
    if usage_attribution is None:
        usage_attribution = (
            AppUsageAttribution.NON_USER_REPROCESS if is_reprocess else AppUsageAttribution.AUTOMATIC_PROCESSING
        )

    apps = get_available_apps(uid, enabled_only=True)
    all_apps_dict = {app.id: app for app in apps if app.works_with_memories() and app.enabled}
    app_to_run: Optional[App] = None
    if app_id:
        if explicit_app is None or explicit_app.id != app_id:
            raise ValueError('explicit app selection must be validated before conversation processing')
        app_to_run = explicit_app
    elif first_party_only:
        logger.info('First-party summary requested; skipping preferred and suggested apps')
    else:
        # Summarization apps are opt-in: only a usable preferred app runs automatically.
        preferred_app_id = redis_db.get_user_preferred_app(uid)
        if preferred_app_id == DEFAULT_SUMMARY_APP_ID:
            app_to_run = default_summary_app()
        elif preferred_app_id and preferred_app_id in all_apps_dict:
            app_to_run = cast(App, all_apps_dict.get(preferred_app_id))
            logger.info(f"Using user's preferred app: {app_to_run.name} (id: {preferred_app_id})")
        elif preferred_app_id:
            # The setter accepts visible apps outside the enabled slice (#10074).
            # Use its authority even if template enablement failed.
            candidate = get_available_app_model_by_id(preferred_app_id, uid)
            if candidate and candidate.works_with_memories():
                app_to_run = candidate
                logger.info(
                    f"Using user's preferred app outside the installed slice: {candidate.name} (id: {preferred_app_id})"
                )
            else:
                logger.warning(
                    f"Preferred app {preferred_app_id} is set but unusable "
                    f"(missing={candidate is None}); skipping automatic app selection {uid}"
                )
        if app_to_run is None:
            logger.info('Summarization apps are opt-in only; skipping automatic app selection')

    completed_app_ids = {result.app_id for result in conversation.apps_results} if preserve_existing_results else set()
    filtered_apps: List[App] = [app_to_run] if app_to_run and app_to_run.id not in completed_app_ids else []

    if not filtered_apps:
        logger.info(f"No summarization app selected for conversation {conversation.id} {uid}")

    # Released clients display the first result. Put the selected app first and preserve other apps.
    # Plain regenerate without a preferred app clears results to show Omi notes.
    # Automatic refresh replaces its own result only after it has new text.
    automatic_refresh = is_reprocess and not replace_selected_result and not app_id
    replace_mode = (replace_selected_result or automatic_refresh) and not preserve_existing_results
    if not preserve_existing_results and not automatic_refresh and not (replace_mode and filtered_apps):
        conversation.apps_results = []
    produced_results: Dict[str, str] = {}
    empty_results: dict[str, EmptyAppResult] = {}

    def execute_app(app: App) -> None:
        if resumable_effect_authorizer is not None:
            resumable_effect_authorizer()
        with track_usage(uid, Features.CONVERSATION_APPS):
            transcript = conversation_transcript_for_llm(uid, conversation, people)
            prompt_prefix = None
            if conversation.started_at:
                app_transcript, app_speaker_map = conversation_transcript_and_speaker_map(uid, conversation, people)
                app_calendar_context = _stored_meeting_context(conversation)
                app_roster: Optional[MeetingRoster] = None
                app_desktop_capture = False
                app_roster, app_desktop_capture = rich_roster_inputs(uid, conversation, app_calendar_context)
                prompt_prefix = build_conversation_prompt_prefix(
                    known_spellings=conversation_known_spellings(uid),
                    conversation_id=conversation.id,
                    transcript=app_transcript,
                    started_at=conversation.started_at,
                    timezone_name=notification_db.get_user_time_zone(uid) or '',
                    language_code=language_code,
                    calendar_context=app_calendar_context,
                    photos=conversation.photos,
                    speaker_map=app_speaker_map,
                    transcript_segment_ids=[
                        getattr(segment, 'id', None) for segment in conversation.transcript_segments
                    ],
                    roster=app_roster,
                    desktop_meeting_capture=app_desktop_capture,
                )
            app_result = get_app_result(
                transcript,
                conversation.photos,
                app,
                language_code=normalize_language(output_language_code) or language_code,
                prompt_prefix=prompt_prefix,
            )
        if isinstance(app_result, EmptyAppResult):
            empty_results[app.id] = app_result
            result = ''
        else:
            result = app_result.strip()
            if not result:
                empty_results[app.id] = EmptyAppResult.MODEL_OUTPUT
        if replace_mode:
            # An empty answer must not evict the app's previous result.
            if result:
                produced_results[app.id] = result
                conversation.apps_results = [AppResult(app_id=app.id, content=result)] + [
                    item for item in conversation.apps_results if item.app_id != app.id
                ]
        else:
            conversation.apps_results.append(AppResult(app_id=app.id, content=result))
        if preserve_existing_results:
            # Persist the generated app result before any later telemetry or
            # aggregate effect receipt. A process crash can then resume from
            # this durable per-app output instead of paying for the same LLM
            # mutation again.
            result_patch = {
                'apps_results': [item.dict() for item in conversation.apps_results],
                'suggested_summarization_apps': conversation.suggested_summarization_apps,
            }
            persisted = (
                resumable_result_commit(app.id, result_patch)
                if resumable_result_commit is not None
                else conversations_db.update_conversation(uid, conversation.id, result_patch)
            )
            if not persisted:
                raise RuntimeError('conversation disappeared while persisting app result')
        if not result and app.id == app_id:
            return
        if app.id != 'omi-default-summary' and usage_attribution in {
            AppUsageAttribution.AUTOMATIC_PROCESSING,
            AppUsageAttribution.EXPLICIT_SELECTION,
        }:
            usage_type = UsageHistoryType.memory_created_prompt
            if resumable_usage_commit is not None:
                recorded = resumable_usage_commit(app.id, usage_type)
            else:
                record_app_usage(uid, app.id, usage_type, conversation_id=conversation.id)
                recorded = True
            if not recorded:
                raise RuntimeError('first-open authority lost while recording app usage')

    def run_app(app: App) -> Exception | None:
        try:
            execute_app(app)
        except Exception as error:
            # The caller awaits this outcome and owns its logging. Returning it
            # keeps the executor's background exception logger off this path.
            return error
        return None

    futures = {app.id: submit_with_context(llm_executor, run_app, app) for app in filtered_apps}
    failures: dict[str, Exception] = {}
    for executed_app_id, future in futures.items():
        try:
            error = future_result_within_request_deadline(future)
        except RequestDeadlineExceeded:
            raise
        except Exception as future_error:
            error = future_error
        if isinstance(error, RequestDeadlineExceeded):
            raise error
        require_request_budget()
        if error is not None:
            failures[executed_app_id] = error
            if executed_app_id != app_id:
                logger.error('Error executing app: %s', type(error).__name__)

    if app_id:
        if cause := failures.get(app_id):
            raise ExplicitAppSelectionFailedError('Selected app execution failed') from cause
        # Explicit selection is fail-closed: the client asked for THIS app's summary, so a
        # missing result (execution failed above) or empty content must not masquerade as
        # success while first-party notes shadow the selection the user made (SCA-359).
        # In replace mode an older result for this app may still be present
        # (kept on failure), so only a result produced by this run counts.
        if replace_mode:
            selected_content = produced_results.get(app_id, '')
        else:
            selected_result = next((r for r in conversation.apps_results if r.app_id == app_id), None)
            selected_content = selected_result.content if selected_result is not None else ''
        if not selected_content.strip():
            raise ExplicitAppSelectionFailedError(
                'Selected app produced no summary content',
                empty_result=empty_results.get(app_id),
            )

    return not failures


def update_goal_progress(
    uid: str,
    conversation: Conversation,
    *,
    idempotency_key_prefix: Optional[str] = None,
    effect_source: ConversationEffectSource | None = None,
) -> bool:
    """Extract and update goal progress from conversation text."""
    if is_pre_pairing_quarantined(conversation) or skip_goal_call(conversation) or not goals_background_llm_enabled():
        return True
    try:
        # Eager uses a Redis lock; first-open uses durable per-goal events.
        if idempotency_key_prefix is None and not redis_db.try_acquire_conversation_goal_lock(uid, conversation.id):
            logger.info(f"[GOAL] Skipping already-processed conversation {conversation.id}")
            return True

        # Get conversation text
        text = ""
        if conversation.structured and conversation.structured.overview:
            text = conversation.structured.overview
        elif conversation.transcript_segments:
            text = " ".join([s.text for s in conversation.transcript_segments[:20]])

        if not text or len(text) < 10:
            return True

        # Use utility function to extract and update goal progress
        with track_usage(uid, Features.GOALS):
            account_generation = (
                goals_db.get_task_workflow_account_generation(uid) if idempotency_key_prefix is not None else None
            )
            source_time = (
                getattr(conversation, 'finished_at', None)
                or getattr(conversation, 'started_at', None)
                or getattr(conversation, 'created_at', None)
            )
            result = extract_and_update_goal_progress(
                uid,
                text,
                idempotency_key_prefix=idempotency_key_prefix,
                account_generation=account_generation,
                allow_decrease=False,
                source_time=source_time,
                **({"effect_source": effect_source} if effect_source is not None else {}),
            )
            if isinstance(result, dict) and result.get('status') == 'partial':
                if idempotency_key_prefix is None:
                    redis_db.release_conversation_goal_lock(uid, conversation.id)
                return False
        return True
    except ConversationEffectFenced:
        logger.info('event=goal_progress outcome=source_fenced uid=%s conversation=%s', uid, conversation.id)
        if idempotency_key_prefix is None:
            redis_db.release_conversation_goal_lock(uid, conversation.id)
        return False
    except Exception as e:
        logger.error(f"[GOAL] Error updating progress: {e}")
        if idempotency_key_prefix is None:
            redis_db.release_conversation_goal_lock(uid, conversation.id)
        return False


def _parity_transcript_segments(conversation: Conversation) -> list[dict[str, Any]]:
    segments = getattr(conversation, "transcript_segments", None) or []
    return [
        {
            "start": segment.start,
            "end": segment.end,
            "speaker": segment.speaker,
            "text": (segment.text or "")[:8192],
        }
        for segment in segments[:1000]
    ]


def _parity_accepted_memories(memories: List[MemoryDB]) -> list[dict[str, Any]]:
    return [
        {
            "id": memory.id,
            "content": (memory.content or "")[:8192],
            "category": memory.category.value,
            "visibility": memory.visibility,
        }
        for memory in memories[:100]
    ]


def _sweep_owned_writer_mode(uid: str) -> Optional[str]:
    """Writer mode when a non-compatibility authority owns memory formation.

    A ledger-cutover (or transitioning) user must not pay for eager
    per-conversation extraction: writer admission would refuse the
    compatibility write AFTER the model call was already spent, failing the
    whole finalization, and the daily sweep owns those users' memory
    formation. Only a positively-read non-compatibility mode is reported;
    any control-state read failure returns None so the legacy eager path is
    preserved.
    """
    try:
        from models.memory_apply import WriterMode
        from utils.memory.memory_system import ensure_canonical_apply_control_state

        db_client = getattr(db_client_module, 'db', None)
        control = ensure_canonical_apply_control_state(uid, db_client=db_client)
        writer_mode = getattr(control, 'writer_mode', WriterMode.compatibility)
        if writer_mode != WriterMode.compatibility:
            return getattr(writer_mode, 'value', str(writer_mode))
    except Exception:
        return None
    return None


@spelling_context_run
@conversation_scope
def extract_memories(
    uid: str,
    conversation: Conversation,
    *,
    effect_source: ConversationEffectSource | None = None,
    raise_when_extractor_unavailable: bool = False,
    before_model_call: Callable[[], None] | None = None,
) -> None:
    """Extract one conversation's memories through the selected memory system.

    Finalization workers and legacy async callers share this admission boundary.
    Inline finalization keeps going when the extractor fails. A caller that
    holds a durable retry obligation (the v3 memory stage) passes
    ``raise_when_extractor_unavailable`` so that failure stays retryable
    instead of reading as "extracted, nothing to remember". Its
    ``before_model_call`` runs right before the paid call and may refuse it by raising.
    """
    if is_pre_pairing_quarantined(conversation):
        return
    if not generation_disclosure.conversation_allowed(uid, conversation):
        if raise_when_extractor_unavailable:
            raise ConversationEffectSourceChanged('memory speech unavailable')
        return
    if no_side_calls(conversation) or exclude_from_derived(uid, conversation, consumer='memories'):
        return
    # The deployment-wide capability fence is mandatory even when this
    # account's non-compatibility writer delegates formation to the sweep.
    # Otherwise a reused release-probe principal could skip the exact static
    # configuration contract that Pusher qualification is meant to exercise.
    db_client = _memory_extraction_client(effect_source)
    MemoryService(db_client=db_client).ensure_canonical_mutation_ready(uid)
    if serving_for('SPEAKER_EVIDENCE_MODE', uid) and conversation.source != ConversationSource.external_integration:
        owner_segments = confident_owner_segments(conversation.transcript_segments)
        observe_owner_memory_admission(len(conversation.transcript_segments), len(owner_segments))
        if not owner_segments:
            # No new memory and no empty replacement of earlier memories. A
            # later confident resolution/manual correction may retry normally.
            return
        # Quote grounding and the L1 fingerprint must see this same owner-only
        # input. Never mutate the retained transcript or the notes/task input.
        conversation = conversation.model_copy(update={'transcript_segments': owner_segments})
    if l1_admission.skip(uid, conversation):
        # Noise or short owner speech: nothing to remember, nothing written.
        return
    sweep_owned_mode = _sweep_owned_writer_mode(uid)
    if sweep_owned_mode is not None:
        logger.info(
            'memory extraction skipped: writer_mode=%s owns formation uid=%s conv=%s',
            sweep_owned_mode,
            uid,
            conversation.id,
        )
        return
    source = source_for_conversation(conversation)
    parity_capture = SurfaceParityCapture.from_environ(
        principal_id=uid,
        session_id=conversation.id,
        surface="conversation_finalization",
        source=f"conversation_{source}",
        provider_lane="memory",
        route_or_model="memory-extraction",
        request={
            "conversation_source": str(source),
            "segment_count": len(getattr(conversation, "transcript_segments", None) or []),
            "locked": bool(getattr(conversation, "is_locked", False)),
        },
    )
    parity_capture.observe(
        "client",
        {"type": "conversation_transcript", "segments": _parity_transcript_segments(conversation)},
    )
    try:
        with track_usage(uid, Features.MEMORIES):
            extraction_kwargs = {}
            if effect_source is not None:
                extraction_kwargs["effect_source"] = effect_source
            if parity_capture.enabled:
                extraction_kwargs["parity_capture"] = parity_capture
            if before_model_call is not None:
                extraction_kwargs["before_model_call"] = before_model_call
            result = _extract_memories_inner(uid, conversation, **extraction_kwargs)
        parity_capture.observe(
            "inbound",
            {"type": "memory_extraction_result", "count": result.count, "path": result.path},
        )
    finally:
        parity_capture.persist()
    if raise_when_extractor_unavailable and result is not None and result.extractor_error is not None:
        # Chain the provider fault so the stage route classifies it as retryable.
        raise MemoryExtractionError("canonical_memory_extraction") from result.extractor_error
    if result is not None and result.count > 0:
        emit_conversation_memories_extracted(
            uid, conversation.id, result, source_platform=getattr(conversation, 'client_platform', None) or 'unknown'
        )


def _extract_memories(
    uid: str, conversation: Conversation, *, effect_source: ConversationEffectSource | None = None
) -> None:
    extract_memories(uid, conversation, **({"effect_source": effect_source} if effect_source is not None else {}))


def _normalized_l1_subject_label(value: Optional[str]) -> str:
    return re.sub(r"[\W_]+", " ", (value or "").casefold()).strip()


def _source_scoped_l1_subject_id(*, source_id: str, kind: str, label: str) -> str:
    digest = deterministic_contract_id(
        "canonical-l1-source-scoped-subject",
        {
            "source_id": source_id,
            "kind": kind,
            "label": _normalized_l1_subject_label(label),
        },
    )
    return f"source:{digest[:24]}"


def _l1_subject_from_matched_segments(
    *,
    source_id: str,
    matched_segments: List[Any],
    owner_evidence: OwnerAttributionEvidence,
) -> Tuple[Optional[str], SubjectAttribution, str]:
    resolved_subjects: Set[Tuple[str, SubjectAttribution, str]] = set()
    for segment in matched_segments:
        if may_attribute_to_owner(owner_evidence, segment=segment):
            resolved_subjects.add(("user", SubjectAttribution.user, "user"))
            continue
        person_id = getattr(segment, "person_id", None)
        if person_id:
            resolved_subjects.add((f"person:{person_id}", SubjectAttribution.third_party, "person"))
            continue
        if getattr(segment, "is_user", False):
            return None, SubjectAttribution.unknown, "unknown"
        raw_speaker = str(getattr(segment, "speaker", "") or "").strip()
        speaker_id = getattr(segment, "speaker_id", None)
        speaker_label = raw_speaker or (f"speaker_{speaker_id}" if speaker_id is not None else "")
        if not speaker_label:
            return None, SubjectAttribution.unknown, "unknown"
        resolved_subjects.add(
            (
                _source_scoped_l1_subject_id(
                    source_id=source_id,
                    kind="speaker",
                    label=speaker_label,
                ),
                SubjectAttribution.third_party,
                "speaker",
            )
        )
    if len(resolved_subjects) == 1:
        return next(iter(resolved_subjects))
    return None, SubjectAttribution.unknown, "unknown"


def _l1_quote_matched_segments(evidence_quotes: List[str], segments: List[Any]) -> List[Any]:
    return [
        segment
        for segment in segments
        if any(
            f" {normalized_evidence_quote(quote)} "
            in f" {normalized_evidence_quote(str(getattr(segment, 'text', '') or ''))} "
            for quote in evidence_quotes
            if normalized_evidence_quote(quote)
        )
    ]


def _legacy_l1_candidate_subject(
    *,
    source_id: str,
    about: str,
    speaker_label: Optional[str],
    evidence_quotes: List[str],
    user_name: Optional[str],
    segments: List[Any],
) -> Tuple[Optional[str], SubjectAttribution, str]:
    """Resolve one L1 candidate without assigning the whole conversation's subject."""
    owner_evidence = OwnerAttributionEvidence.from_segments(segments)
    about_norm = _normalized_l1_subject_label(about)
    speaker_norm = _normalized_l1_subject_label(speaker_label)
    user_aliases = {"user", "the user", "primary user"}
    normalized_user_name = _normalized_l1_subject_label(user_name)
    if normalized_user_name:
        user_aliases.add(normalized_user_name)

    quote_matched_segments = _l1_quote_matched_segments(evidence_quotes, segments)
    matched_segments: List[Any] = []
    source_speaker_labels: Set[str] = set()
    for segment in segments:
        raw_speaker = getattr(segment, "speaker", None)
        speaker_id = getattr(segment, "speaker_id", None)
        labels = {
            _normalized_l1_subject_label(raw_speaker),
            _normalized_l1_subject_label(f"speaker_{speaker_id}") if speaker_id is not None else "",
            _normalized_l1_subject_label(f"ent_speaker_{speaker_id}") if speaker_id is not None else "",
        }
        labels.discard("")
        source_speaker_labels.update(labels)
        if speaker_norm and speaker_norm in labels:
            matched_segments.append(segment)
            continue
        if about_norm and any(f" {label} " in f" {about_norm} " for label in labels):
            matched_segments.append(segment)

    if about_norm in user_aliases:
        if not may_attribute_to_owner(owner_evidence):
            if quote_matched_segments and all(
                getattr(segment, "person_id", None) for segment in quote_matched_segments
            ):
                return _l1_subject_from_matched_segments(
                    source_id=source_id, matched_segments=quote_matched_segments, owner_evidence=owner_evidence
                )
            return None, SubjectAttribution.unknown, "unknown"
        if quote_matched_segments:
            # Quote-bearing source segments outrank both model-authored
            # ``about`` and ``speaker_label`` fields. This applies even when
            # the model invents a user speaker label that happens to match a
            # different segment elsewhere in the conversation.
            return _l1_subject_from_matched_segments(
                source_id=source_id,
                owner_evidence=owner_evidence,
                matched_segments=quote_matched_segments,
            )
        if speaker_norm and matched_segments:
            # A known source speaker is more authoritative than a contradictory
            # model-authored about=user label.
            return _l1_subject_from_matched_segments(
                source_id=source_id,
                owner_evidence=owner_evidence,
                matched_segments=matched_segments,
            )
        if may_attribute_to_owner(owner_evidence):
            return "user", SubjectAttribution.user, "user"
        return None, SubjectAttribution.unknown, "unknown"

    about_names_model_speaker = bool(
        about_norm and speaker_norm and (about_norm == speaker_norm or f" {speaker_norm} " in f" {about_norm} ")
    )
    if quote_matched_segments and about_names_model_speaker:
        # Identified contacts are rendered into the extraction transcript by
        # name (for example ``Sarah:``), while the source segment retains the
        # durable ``person_id``. Bind that model-visible name back to the
        # uniquely grounded source speaker instead of degrading it to a
        # source-scoped entity.
        return _l1_subject_from_matched_segments(
            source_id=source_id,
            owner_evidence=owner_evidence,
            matched_segments=quote_matched_segments,
        )

    about_names_source_speaker = any(
        label == about_norm or f" {label} " in f" {about_norm} " for label in source_speaker_labels
    )
    about_is_source_speaker = (
        not about_norm
        or about_norm in {"unknown", "unclear", "uncertain"}
        or about_names_source_speaker
        or about_norm in {"speaker", "the speaker", "unidentified non primary speaker"}
    )
    if about_is_source_speaker:
        if quote_matched_segments:
            return _l1_subject_from_matched_segments(
                source_id=source_id,
                owner_evidence=owner_evidence,
                matched_segments=quote_matched_segments,
            )
        if matched_segments:
            return _l1_subject_from_matched_segments(
                source_id=source_id,
                owner_evidence=owner_evidence,
                matched_segments=matched_segments,
            )
        return None, SubjectAttribution.unknown, "unknown"

    if about_norm and about_norm not in {"unknown", "unclear", "uncertain"}:
        return (
            _source_scoped_l1_subject_id(source_id=source_id, kind="about", label=about),
            SubjectAttribution.third_party,
            "entity",
        )
    if speaker_norm:
        return (
            _source_scoped_l1_subject_id(source_id=source_id, kind="speaker", label=speaker_label or speaker_norm),
            SubjectAttribution.third_party,
            "speaker",
        )
    return None, SubjectAttribution.unknown, "unknown"


def _l1_candidate_subject(
    *,
    source_id: str,
    about: str,
    speaker_label: Optional[str],
    evidence_quotes: List[str],
    user_name: Optional[str],
    segments: List[Any],
) -> Tuple[Optional[str], SubjectAttribution, str]:
    roles = speaker_role_projection(segments)
    about_norm = _normalized_l1_subject_label(about)
    if roles is not None and about_norm in {
        '',
        'unknown',
        'unclear',
        'uncertain',
        'speaker',
        'the speaker',
        'unidentified non primary speaker',
    }:
        # Utterance authorship is evidence about who spoke, not what the
        # extracted claim is about. Preserve unknown aboutness instead of
        # replacing it with the quote author's identity.
        return None, SubjectAttribution.unknown, 'unknown'
    prompt_segments = owner_safe_transcript_segments(segments)[0] if roles is not None else segments
    subject = _legacy_l1_candidate_subject(
        source_id=source_id,
        about=about,
        speaker_label=speaker_label,
        evidence_quotes=evidence_quotes,
        user_name=user_name,
        segments=prompt_segments,
    )
    if roles is not None:
        about_norm = _normalized_l1_subject_label(about)
        user_alias = _normalized_l1_subject_label(user_name)
        owner_about = about_norm in {'user', 'the user', 'primary user'} or bool(
            user_alias and about_norm == user_alias
        )
        if owner_about or subject[1] == SubjectAttribution.user:
            observe_owner_subject(subject[1], evidence_quotes, segments)
        if owner_about and not explicitly_self_referential(evidence_quotes, segments):
            # A speaker can report somebody else's fact. An ungrounded model
            # subject must not be silently replaced with the quote's author.
            return None, SubjectAttribution.unknown, 'unknown'
    if roles is not None and subject[1] == SubjectAttribution.user:
        # Aboutness and utterance source are separate. Even the owner's own
        # voice can be reporting another person's circumstances. No fallback
        # from a model's about=user or speaker label may create an owner fact.
        if not explicitly_self_referential(evidence_quotes, segments) or not owner_spoken_for_quotes(
            evidence_quotes, segments
        ):
            return None, SubjectAttribution.unknown, 'unknown'
    return subject


def _l1_candidate_sensitivity_labels(candidate: Any) -> List[str]:
    labels = [
        str(label).strip().lower() for label in (getattr(candidate, "risk_flags", []) or []) if str(label).strip()
    ]
    archive_class = getattr(candidate, "archive_class", L1MemoryArchiveClass.general)
    archive_class_value = getattr(archive_class, "value", archive_class)
    if archive_class_value == L1MemoryArchiveClass.sensitive.value:
        # Fail closed when the broad extractor marks an item sensitive without
        # naming a narrower restricted risk class.
        labels.append("secret")
    return list(dict.fromkeys(labels))


def _normalized_l1_evidence_quote(value: str) -> str:
    return normalized_evidence_quote(value)


def _grounded_l1_evidence_quotes(evidence_quotes: List[str], segments: List[Any]) -> List[str]:
    """Return quotes only when each has one unambiguous authoritative source segment."""
    if grounded_quote_segments(evidence_quotes, segments) is None:
        return []
    grounded: List[str] = []
    seen: Set[str] = set()
    for raw_quote in evidence_quotes:
        quote = raw_quote.strip()
        normalized_quote = _normalized_l1_evidence_quote(quote)
        if normalized_quote in seen:
            continue
        seen.add(normalized_quote)
        grounded.append(quote)
    return grounded


def _l1_owner_spoken_for_grounded_quotes(evidence_quotes: List[str], segments: List[Any]) -> bool:
    """Return true only when every grounded quote is spoken by the owner.

    Subject resolution may conservatively fall back to ``about=user`` when a
    transcript has a uniquely identified owner but no quote-bound speaker. That
    is enough to scope a claim, but it is not evidence that the owner uttered
    the source text. Source attribution therefore requires quote-level binding
    to the owner's cluster.
    """

    return owner_spoken_for_quotes(evidence_quotes, segments)


def _canonical_quote_ref(
    *,
    quote: str,
    source_id: str,
    segments: List[Any],
) -> Dict[str, Any]:
    matched_segments = grounded_quote_segments([quote], segments)
    if not matched_segments:
        raise RuntimeError("canonical conversation quote lost its unique source binding")
    segment = matched_segments[0]
    raw_speaker = getattr(segment, "speaker", None)
    speaker_id = getattr(segment, "speaker_id", None)
    authoritative_speaker = (
        str(raw_speaker).strip()
        if isinstance(raw_speaker, str) and raw_speaker.strip()
        else f"speaker_{speaker_id}" if speaker_id is not None else None
    )
    segment_id = getattr(segment, "id", None)
    return {
        "text": quote,
        "source_id": source_id,
        **({"segment_id": str(segment_id)} if segment_id else {}),
        **({"speaker_label": authoritative_speaker, "speaker_scope": "source-local"} if authoritative_speaker else {}),
    }


# A memory extracted from a conversation older than this is a backfill, not something learned now.
MEMORY_BACKFILL_AGE = timedelta(days=3)


def _canonical_conversation_write_payload(
    memory: MemoryDB,
    *,
    source_id: str,
    evidence_quotes: List[str],
    subject_kind: str,
    sensitivity_labels: List[str],
    segments: List[Any],
) -> Dict[str, Any]:
    payload = memory.model_dump(mode="json")
    payload["sensitivity_labels"] = sensitivity_labels
    payload["subject_kind"] = subject_kind
    captured_at = memory.evidence[0].captured_at if memory.evidence else None
    if captured_at is not None and memory.created_at - captured_at > MEMORY_BACKFILL_AGE:
        # Storage time still orders lists and starts the short-term clock; validity starts when it was said.
        payload["valid_from"] = captured_at.isoformat()
    raw_evidence = payload.get("evidence")
    if not isinstance(raw_evidence, list) or len(raw_evidence) != 1 or not isinstance(raw_evidence[0], dict):
        raise RuntimeError("canonical conversation capture requires exactly one source evidence item")
    evidence = cast(Dict[str, Any], raw_evidence[0])
    evidence.update(
        {
            "quote_refs": [
                _canonical_quote_ref(
                    quote=quote,
                    source_id=source_id,
                    segments=segments,
                )
                for quote in evidence_quotes
            ],
        }
    )
    return payload


def _canonical_extraction_unavailable(
    conversation: Conversation, source: Any, exc: Exception
) -> ConversationMemoryExtractionResult:
    """The extractor never produced a batch, so this run has no verdict to apply.

    ``strict=True`` exists so a provider failure cannot be mistaken for "no
    memories" and submit the empty replacement that would retract the source's
    existing memories. Skipping the replacement achieves that on its own;
    raising additionally cancels the caller's finalization, which also drops
    that conversation's action items, goal progress, audio files and created
    webhook — an outcome a timed-out LLM call has no standing to decide.
    """
    logger.warning(
        "canonical memory extraction skipped replacement: extractor unavailable conversation=%s reason=%s",
        conversation.id,
        type(exc).__name__,
    )
    record_fallback(
        component='other',
        from_mode='canonical_memory_extraction',
        to_mode='replacement_skipped',
        reason='provider_5xx',
        outcome='degraded',
    )
    record_finalization_failure(FinalizationFailureReason.provider)
    return ConversationMemoryExtractionResult(count=0, source=source, path=PATH_CANONICAL, extractor_error=exc)


def _rejected_memory_examples_for_l1(uid: str, *, db_client: Any) -> Tuple[str, ...]:
    """Fetch volatile owner feedback at the conversation orchestration boundary."""
    try:
        return get_recent_rejected_memory_examples(uid, db_client=db_client)
    except Exception as exc:
        logger.warning("canonical L1 rejection feedback unavailable uid=%s reason=%s", uid, type(exc).__name__)
        record_fallback(
            component="other",
            from_mode="canonical_l1_rejection_feedback",
            to_mode="extraction_without_rejection_feedback",
            reason="other",
            outcome="degraded",
        )
        return ()


def _extract_memories_canonical(
    uid: str,
    conversation: Conversation,
    *,
    db_client: Any,
    parity_capture: SurfaceParityCapture | None = None,
    effect_source: ConversationEffectSource | None = None,
    before_model_call: Callable[[], None] | None = None,
) -> ConversationMemoryExtractionResult:
    """Universal canonical extraction with one atomic source replacement."""
    from config.sync_reprocess import dedupe_enabled
    from utils.conversations import llm_input_dedupe

    l1_digest = None
    memory_gate = quality_levers.MemoryGate(
        uid,
        conversation.id,
        db_client,
        canonical_reader=getattr(_memory_service_module, 'iter_authoritative_product_memory_items_newest_first', None),
    )
    source = source_for_conversation(conversation)
    memory_service = MemoryService(db_client=db_client)
    before_model_call = _memory_model_dispatch_guard(
        uid, db_client, effect_source, before_model_call, conversation=conversation
    )

    language = users_db.get_user_language_preference(uid)
    # With no preference, memories follow the notes' language. The fingerprint below keeps the preference alone: it
    # already holds the capture language and segments, and a new key would buy every earlier extraction again.
    memory_language = language or capture_output_language(conversation.language, conversation.transcript_segments)
    if dedupe_enabled():
        # Prevent the extractor's None fallback from resolving a second,
        # potentially different preference after we fingerprint the input.
        language = language or 'en'
    source_captured_at = getattr(conversation, "started_at", None) or getattr(conversation, "created_at", None)
    capture_candidates: List[Tuple[Memory, List[str], str, List[str], bool]] = []
    capture_decisions_by_memory_object: Dict[int, Tuple[str, bool]] = {}
    gate_user_name: Optional[str] = None

    # Relative dates in delayed external content must resolve against capture
    # time, not the worker's current wall clock.  Keep this date grounding on
    # the universal extractor path as well as the retired legacy path.
    content_date = None
    if conversation.started_at is not None:
        try:
            content_date = date_in_tz(conversation.started_at, notification_db.get_user_time_zone(uid))
        except Exception as exc:
            logger.warning("canonical memory extraction content_date_failed uid=%s reason=%s", uid, exc)

    if conversation.source == ConversationSource.external_integration:
        ext_data = conversation.external_data or {}
        text_content = ext_data.get('text')
        if text_content and len(text_content) > 0:
            text_source = ext_data.get('text_source', 'other')
            # Resolve hidden profile/date inputs once, then pass those exact
            # values to both the fingerprint and the extractor.
            external_kwargs = {}
            if dedupe_enabled():
                from utils.llm.memories import get_prompt_memories
                from utils.llm.temporal import current_date_for_uid

                prompt_name, prompt_memories = get_prompt_memories(uid)
                external_kwargs = {'user_name': prompt_name, 'memories_str': prompt_memories}
                content_date = content_date or current_date_for_uid(uid)
            known_spellings = conversation_known_spellings(uid)
            gate_user_name = get_user_name(uid)
            if dedupe_enabled():
                l1_digest, matched = llm_input_dedupe.l1_input(
                    uid,
                    conversation,
                    {
                        'text': text_content,
                        'source': text_source,
                        'language': language,
                        'content_date': content_date,
                        'known_spellings': known_spellings,
                        'profile': external_kwargs,
                        **({'memory_hygiene': True} if memory_gate.enabled else {}),
                    },
                    db_client=db_client,
                )
                if matched:
                    return ConversationMemoryExtractionResult(count=0, source=source, path=PATH_CANONICAL)
            try:
                extracted_memories = extract_memories_from_text(
                    uid,
                    text_content,
                    text_source,
                    language=language,
                    content_date=content_date,
                    strict=True,
                    known_spellings=known_spellings,
                    before_model_call=before_model_call,
                    **external_kwargs,
                )
            except MemoryExtractionError as exc:
                return _canonical_extraction_unavailable(conversation, source, exc)
            capture_candidates = [(memory, [], "unknown", [], False) for memory in extracted_memories]
    else:
        raw_user_name = get_user_name(uid)
        user_name = raw_user_name.strip() if isinstance(raw_user_name, str) and raw_user_name.strip() else "the user"
        gate_user_name = user_name
        prompt_prefix: Optional[ConversationPromptPrefix] = None
        if conversation.started_at or conversation.created_at:
            person_ids = conversation.get_person_ids()
            people_records = users_db.get_people_by_ids(uid, list(set(person_ids))) if person_ids else []
            prompt_people = Person.deserialize_many_safe(people_records)
            calendar_context = _stored_meeting_context(conversation)
            prompt_transcript, prompt_speaker_map = conversation_transcript_and_speaker_map(
                uid, conversation, prompt_people
            )
            if not may_attribute_to_owner(OwnerAttributionEvidence.from_segments(conversation.transcript_segments)):
                prompt_transcript = memory_transcript_from_segments(
                    conversation.transcript_segments, user_name=user_name, people=prompt_people
                )
                prompt_speaker_map = {}
            prompt_roster: Optional[MeetingRoster] = None
            prompt_desktop_capture = False
            prompt_roster, prompt_desktop_capture = rich_roster_inputs(uid, conversation, calendar_context)
            prompt_prefix = build_conversation_prompt_prefix(
                known_spellings=conversation_known_spellings(uid),
                conversation_id=conversation.id,
                transcript=prompt_transcript,
                started_at=conversation.started_at or conversation.created_at,
                timezone_name=notification_db.get_user_time_zone(uid) or '',
                language_code=conversation.language or 'en',
                calendar_context=calendar_context,
                photos=conversation.photos,
                speaker_map=prompt_speaker_map,
                transcript_segment_ids=[getattr(segment, 'id', None) for segment in conversation.transcript_segments],
                roster=prompt_roster,
                desktop_meeting_capture=prompt_desktop_capture,
            )
        rejected_examples = _rejected_memory_examples_for_l1(uid, db_client=db_client)
        if dedupe_enabled() and prompt_prefix is not None:
            l1_digest, matched = llm_input_dedupe.l1_input(
                uid,
                conversation,
                {
                    'prefix': prompt_prefix,
                    'segments': conversation.transcript_segments,
                    'user_name': user_name,
                    'language': language,
                    'content_date': content_date,
                    'rejected_examples': rejected_examples,
                    **({'memory_hygiene': True} if memory_gate.enabled else {}),
                },
                db_client=db_client,
            )
            if matched:
                return ConversationMemoryExtractionResult(count=0, source=source, path=PATH_CANONICAL)
        try:
            extracted_candidates = extract_canonical_l1_memory_candidates(
                uid,
                conversation.id,
                conversation.transcript_segments,
                user_name=user_name,
                language=memory_language,
                strict=True,
                prompt_prefix=prompt_prefix,
                rejected_memory_examples=rejected_examples,
                before_model_call=before_model_call,
            )
        except MemoryExtractionError as exc:
            return _canonical_extraction_unavailable(conversation, source, exc)
        ungrounded_candidates = 0
        seen_candidates = 0
        for candidate in extracted_candidates:
            seen_candidates += 1
            evidence_quotes = _grounded_l1_evidence_quotes(
                candidate.evidence_quotes,
                conversation.transcript_segments,
            )
            if not evidence_quotes:
                # A quote that binds to no single segment is a verdict on this
                # candidate, not on the run. Dropping it keeps the capture fence
                # intact — nothing unbound is written — without discarding the
                # grounded siblings and the rest of conversation finalization.
                ungrounded_candidates += 1
                continue
            subject_entity_id, subject_attribution, subject_kind = _l1_candidate_subject(
                source_id=conversation.id,
                about=candidate.about,
                speaker_label=candidate.speaker_label,
                evidence_quotes=evidence_quotes,
                user_name=user_name,
                segments=conversation.transcript_segments,
            )
            memory = Memory(
                content=candidate.content,
                category=(
                    MemoryCategory.system
                    if subject_attribution == SubjectAttribution.user
                    else MemoryCategory.interesting
                ),
                visibility="private",
                subject_entity_id=subject_entity_id,
                subject_attribution=subject_attribution,
            )
            # Carry the candidate's proposition shape onto the persisted
            # memory: object qualifiers and decision states must not be
            # silently dropped by canonical conversation capture. Arguments
            # are already scoped/bounded by the extractor.
            memory.predicate = getattr(candidate, "predicate", None)
            memory.arguments = dict(getattr(candidate, "arguments", None) or {})
            # The transcript is the original evidence family for this
            # candidate. Build capture context from the server-owned
            # conversation and the resolved speaker attribution; never trust
            # source identifiers emitted by the model. The canonical adapter
            # preserves this context on MemoryEvidence.
            source_attribution = (
                "user_spoken"
                if _l1_owner_spoken_for_grounded_quotes(evidence_quotes, conversation.transcript_segments)
                else "third_party" if subject_attribution == SubjectAttribution.third_party else "unknown"
            )
            if speaker_role_projection(conversation.transcript_segments) is not None:
                source_attribution = quote_source_attribution(evidence_quotes, conversation.transcript_segments)
            memory.capture_context = MemoryCaptureContext(
                source_type="conversation",
                captured_at=source_captured_at,
                source_id=conversation.id,
                source_version="v1",
                source_signal="transcription",
                independence_group=conversation.id,
                lineage_id=conversation.id,
                attribution=source_attribution,
            )
            model_about = classify_model_about(
                candidate.about,
                user_name=user_name,
                speaker_label=candidate.speaker_label,
            )
            capture_decisions_by_memory_object[id(memory)] = (
                model_about,
                model_about_disagrees_with_attribution(model_about, subject_attribution),
            )
            capture_candidates.append(
                (
                    memory,
                    evidence_quotes,
                    subject_kind,
                    _l1_candidate_sensitivity_labels(candidate),
                    True,
                )
            )
        if seen_candidates and not capture_candidates:
            # Every candidate failed grounding: the run itself is untrustworthy,
            # so it must not submit the empty replacement that would retract the
            # source's existing memories. Skipping the replacement is the whole
            # verdict — it leaves prior memories intact. Raising instead would
            # abort the caller's finalization and additionally drop that
            # conversation's action items, goal progress, audio files and
            # created webhook, which this extraction has no standing to decide.
            # Count what the loop actually yielded — the extractor's return
            # value is only known to be iterable, so its truthiness is not a
            # statement about how many candidates it holds.
            logger.warning(
                "canonical memory extraction skipped replacement: all %s candidates ungrounded conversation=%s",
                seen_candidates,
                conversation.id,
            )
            record_fallback(
                component='other',
                from_mode='canonical_memory_extraction',
                to_mode='replacement_skipped',
                reason='other',
                outcome='degraded',
            )
            return ConversationMemoryExtractionResult(count=0, source=source, path=PATH_CANONICAL)
        if ungrounded_candidates:
            logger.warning(
                "canonical memory extraction dropped %s of %s ungrounded candidates conversation=%s",
                ungrounded_candidates,
                seen_candidates,
                conversation.id,
            )
            record_fallback(
                component='other',
                from_mode='canonical_memory_extraction',
                to_mode='grounded_candidates_only',
                reason='other',
                outcome='degraded',
            )

    is_locked = conversation.is_locked
    parsed_memories: List[Tuple[MemoryDB, List[str], str, List[str]]] = []
    capture_decisions_by_memory_id: Dict[str, Tuple[str, bool]] = {}
    seen_norm: Set[Tuple[str, str]] = set()
    subject_entity_id, subject_attribution = infer_subject_from_segments(conversation.transcript_segments)
    # Keep the service boundary bounded even when a provider or test double
    # bypasses the structured extractor's output cap.
    from utils.llm.working_observations import MAX_WORKING_OBSERVATION_ITEMS

    for (
        memory,
        evidence_quotes,
        subject_kind,
        sensitivity_labels,
        has_candidate_subject,
    ) in capture_candidates:
        norm = ' '.join((memory.content or '').lower().split())
        candidate_subject_entity_id = memory.subject_entity_id if has_candidate_subject else subject_entity_id
        candidate_attribution = memory.subject_attribution if has_candidate_subject else subject_attribution
        proposition_key = (norm, candidate_subject_entity_id or "")
        if (
            not norm
            or proposition_key in seen_norm
            or memory_gate.drop(
                memory,
                candidate_attribution,
                candidate_subject_entity_id,
                user_name=gate_user_name,
                evidence_segments=(
                    _l1_quote_matched_segments(evidence_quotes, conversation.transcript_segments)
                    if has_candidate_subject
                    else None
                ),
            )
        ):
            continue
        seen_norm.add(proposition_key)
        if len(parsed_memories) >= MAX_WORKING_OBSERVATION_ITEMS:
            break

        memory_db_obj = MemoryDB.from_memory(
            memory,
            uid,
            conversation.id,
            False,
            source_id=conversation.id,
            source_type="conversation",
            source_signal="transcription",
            artifact_ref=_transcript_artifact_ref(conversation),
            extractor_id="canonical_l1_memory_extractor" if has_candidate_subject else "new_memories_extractor",
            extractor_version="v1",
            source_captured_at=source_captured_at,
            subject_entity_id=candidate_subject_entity_id,
            subject_attribution=candidate_attribution,
            client_device_id=getattr(conversation, "client_device_id", None),
        )
        memory_db_obj.is_locked = is_locked
        memory_db_obj.id = extraction_memory_id(
            uid=uid,
            source_id=conversation.id,
            content=memory_db_obj.content,
            subject_entity_id=candidate_subject_entity_id,
        )
        memory_db_obj.memory_tier = MemoryTier.short_term
        if memory_db_obj.id:
            capture_decisions_by_memory_id[memory_db_obj.id] = capture_decisions_by_memory_object.get(
                id(memory),
                ("not_applicable", False),
            )
        parsed_memories.append((memory_db_obj, evidence_quotes, subject_kind, sensitivity_labels))

    replacement_payloads = [
        _canonical_conversation_write_payload(
            memory_db_obj,
            source_id=conversation.id,
            evidence_quotes=evidence_quotes,
            subject_kind=subject_kind,
            sensitivity_labels=sensitivity_labels,
            segments=conversation.transcript_segments,
        )
        for (
            memory_db_obj,
            evidence_quotes,
            subject_kind,
            sensitivity_labels,
        ) in parsed_memories
    ]
    replacement = memory_service.replace_conversation_memories(
        uid,
        conversation.id,
        replacement_payloads,
        **({"effect_source": effect_source} if effect_source is not None else {}),
    )
    # A memory the user already corrected, rejected or deleted was not written again.
    skipped_ids = set(replacement.get('skipped_memory_ids') or [])
    parsed_memories = [row for row in parsed_memories if row[0].id not in skipped_ids]
    # Decision work starts only after durable capture. Failure retains the source
    # and is observable; Dream's paid/allowlist cleanup ramp cannot gate intake.
    if replacement_payloads and not is_locked:
        from utils.memory.canonical_consolidation import complete_observation_intake

        complete_observation_intake(
            uid,
            memory_ids=[memory.id for memory, *_ in parsed_memories if memory.id],
            db_client=db_client,
            now=datetime.now(timezone.utc),
            run_id=f'observation-intake:{conversation.id}',
            **({'effect_source': effect_source} if effect_source is not None else {}),
        )
    if llm_input_dedupe.l1_succeeded(uid, conversation, l1_digest, db_client=db_client):
        record_feature(uid, conversation, 'l1', 'durable')
        conversation.l1_llm_input_hash = l1_digest
    capture_regime = getattr(conversation.source, "value", conversation.source) or ConversationSource.unknown.value
    owner_evidence = OwnerAttributionEvidence.from_segments(conversation.transcript_segments)
    for memory_db_obj, _, _, _ in parsed_memories:
        if not memory_db_obj.id:
            continue
        model_about, attribution_disagreed = capture_decisions_by_memory_id.get(
            memory_db_obj.id,
            ("not_applicable", False),
        )
        emit_memory_capture_decision(
            logger,
            uid=uid,
            memory_id=memory_db_obj.id,
            conversation_id=conversation.id,
            capture_regime=str(capture_regime),
            subject_attribution=memory_db_obj.subject_attribution,
            model_about=model_about,
            attribution_disagreed=attribution_disagreed,
            distinct_speaker_ids=owner_evidence.distinct_speaker_ids,
            owner_speaker_ids=owner_evidence.owner_speaker_ids,
            owner_trust=owner_evidence.trust,
        )
    if len(parsed_memories) == 0:
        logger.info(f"No canonical memories extracted for conversation {conversation.id}")
        return ConversationMemoryExtractionResult(count=0, source=source, path=PATH_CANONICAL)

    logger.info(f"Saving {len(parsed_memories)} canonical memories for conversation {conversation.id}")
    if parity_capture is not None:
        parity_capture.observe(
            "inbound",
            {
                "type": "accepted_memories",
                "memories": _parity_accepted_memories([memory for memory, *_ in parsed_memories]),
            },
        )

    if not is_locked:
        memory_refs = [
            EvidenceRef(
                kind=EvidenceKind.memory_item,
                id=cast(str, memory_db_obj.id),
                scope=EvidenceScope.canonical,
            )
            for memory_db_obj, _, _, _ in parsed_memories[:49]
        ]
        evidence_summary = '\n'.join(
            memory.content.strip() for memory, _, _, _ in parsed_memories if memory.content.strip()
        )[:2000]
        try:
            associate_canonical_evidence(
                uid,
                AssociationEvidence(
                    evidence_id=conversation.id,
                    summary=evidence_summary,
                    evidence_refs=[
                        EvidenceRef(
                            kind=EvidenceKind.conversation,
                            id=conversation.id,
                            scope=EvidenceScope.canonical,
                        ),
                        *memory_refs,
                    ],
                ),
                firestore_client=db_client,
            )
        except Exception:
            record_fallback(
                component='other',
                from_mode='canonical_memory_workflow_association',
                to_mode='memory_write_only',
                reason='other',
                outcome='degraded',
            )

    record_usage(uid, memories_created=len(parsed_memories))
    return ConversationMemoryExtractionResult(count=len(parsed_memories), source=source, path=PATH_CANONICAL)


def _memory_extraction_client(effect_source: ConversationEffectSource | None) -> Any:
    if effect_source is not None:
        return db_client_module.get_data_plane_firestore_client()
    return getattr(db_client_module, 'db', None)


def _memory_model_dispatch_guard(uid, db_client, effect_source, before_model_call=None, *, conversation=None):
    """Revalidate deletion and source authority at the last boundary before a memory model call."""
    if effect_source is None:
        if not isinstance(getattr(conversation, '_speech_evidence', None), SnapshotRow):
            return before_model_call
        effect_source = UndeletedConversation(conversation.id)

    def check():
        # Leave transient failures retryable. The write fence cannot take back a prompt.
        require_active_account(None, db_client, uid)
        effect_source.validate(None, db_client, uid)
        if conversation is not None and (
            not generation_disclosure.conversation_allowed(uid, conversation)
            or not generation_disclosure.current(uid, conversation, client=db_client, check_marker=False)
        ):
            raise ConversationEffectSourceChanged('memory speech unavailable')
        if before_model_call is not None:
            before_model_call()

    return check


def _extract_memories_inner(
    uid: str,
    conversation: Conversation,
    *,
    parity_capture: SurfaceParityCapture | None = None,
    effect_source: ConversationEffectSource | None = None,
    before_model_call: Callable[[], None] | None = None,
) -> ConversationMemoryExtractionResult:
    db_client = _memory_extraction_client(effect_source)
    memory_service = MemoryService(db_client=db_client)
    memory_service.ensure_canonical_mutation_ready(uid)
    return _extract_memories_canonical(
        uid,
        conversation,
        db_client=db_client,
        parity_capture=parity_capture,
        **({"effect_source": effect_source} if effect_source is not None else {}),
        **({"before_model_call": before_model_call} if before_model_call is not None else {}),
    )


def _transcript_artifact_ref(conversation: Conversation) -> Dict[str, Any]:
    segments = conversation.transcript_segments or []
    return {
        "kind": "transcript_segments",
        "conversation_id": conversation.id,
        "segment_ids": [segment.id for segment in segments if segment.id],
        "start": min((segment.start for segment in segments), default=None),
        "end": max((segment.end for segment in segments), default=None),
    }


def _deleted(uid: str, conversation: Conversation) -> bool:
    """Read the deletion marker now. An unreadable one raises: the summary has not started, and its caller retries."""
    return bool(deleted_ids(uid, [conversation.id])) or not generation_disclosure.conversation_allowed(
        uid, conversation
    )


def _withhold_effects(uid: str, conversation: Conversation) -> bool:
    # Keep the existing short retry window for work after the summary was persisted.
    return (
        not generation_disclosure.conversation_allowed(uid, conversation)
        or deleted_after_wait(uid, conversation.id)
        or (
            isinstance(conversation, Conversation)
            and not generation_disclosure.current(uid, conversation, check_marker=False)
        )
    )


def _write_action_items(
    uid: str,
    conversation: Conversation,
    trigger: Optional[ProcessingTrigger] = None,
    *,
    finalization_job_id: str | None = None,
    automatic_retry: bool = False,
):
    """First capture, automatic refresh and replacement share the same extraction guards."""
    now = datetime.now(timezone.utc)
    action_items_data = action_items_for_write(
        uid, conversation, now, conversation_capture.canonical_conversation_fields
    )
    if v3_policy.flag(conversation, 'v3_quiet_repair'):
        return  # A quiet repair makes no tasks, and leaves the ones a conversation has as they are.
    # Before any write or delete: an old conversation's existing tasks stay exactly as they were.
    if skip_old_creation(conversation, trigger, action_items_data, automatic_retry=automatic_retry):
        if finalization_job_id is None:
            return
        action_items_data = []

    if finalization_job_id is not None:
        # The transaction consumes the marker even when policy filtered every item.
        result = finalization_tasks.commit_capture(uid, conversation.id, finalization_job_id, action_items_data)
    elif preserve_refresh_tasks(uid, conversation, action_items_data, trigger, upsert_action_item_vectors_batch):
        return
    elif not action_items_data:
        return
    else:
        result = action_item_refresh_db.replace(uid, conversation.id, action_items_data)

    report_task_rewrite(result, trigger)
    follow_notes(uid, conversation, result.notes)
    if result.removed:
        cancel_replaced_reminders(uid, result.removed, sync_action_item_reminder)
        delete_action_item_vectors_batch(uid, [row['id'] for row in result.removed])
    if result.live:
        # A retry of a rewrite delivers again what an interrupted attempt committed, so an attempt that
        # fails at the vectors queues nothing. A retry of a capture finds its marker consumed.
        rewritten = bool(result.removed or result.kept or len(result.live) > len(result.created))
        ask = not rewritten and trigger not in (ProcessingTrigger.USER_REPROCESS, ProcessingTrigger.MERGE)
        _deliver_written_action_items(
            uid, conversation, result, after_vectors=rewritten and not finalization_job_id, ask=ask
        )


def _deliver_written_action_items(
    uid: str, conversation: Conversation, result: Rewrite, *, after_vectors: bool, ask: bool = False
) -> None:
    action_item_ids = [row['id'] for row in result.live]
    logger.info(f"Saved {len(result.created)} action items for conversation {conversation.id}")

    if result.created:
        emit_product_event(
            uid=uid,
            event='Task Extracted',
            properties={
                'task_count': len(result.created),
                'conversation_id': conversation.id,
                'task_source': 'transcript',
                'source_platform': getattr(conversation, 'client_platform', None) or 'unknown',
                'persistence_path': 'action_items',
            },
        )

    asking = ask and bool(task_dates.undated(conversation, result.live))
    already_due = {row['id'] for row in result.live if asking and row.get('due_at')}
    try:
        if deleted_after_wait(uid, conversation.id):
            return
        saved_items = [] if asking else action_items_db.get_action_items_by_ids(uid, action_item_ids)
    except Exception:
        # Tasks are already committed. Defer reminders rather than guessing from
        # extraction state or turning this derived read into a processing failure.
        logger.warning('action_item_reminder_state_read_unavailable conversation_id=%s', conversation.id)
        record_fallback(
            component='other',
            from_mode='task_reminder_state_read',
            to_mode='task_write_only',
            reason='other',
            outcome='degraded',
        )
        saved_items = []

    def remind(action_item):
        if action_item.get('due_at') and not late_reminder_passed(conversation.id, action_item['due_at']):
            send_action_item_data_message(
                user_id=uid,
                action_item_id=action_item['id'],
                description=action_item.get('description', ''),
                due_at=action_item['due_at'].isoformat(),
                completed=bool(action_item.get('completed')),
                status=action_item.get('status'),
                deleted=bool(action_item.get('deleted')),
            )

    for action_item in saved_items:
        remind(action_item)

    @no_provider_call  # a task-integration export: never holds the summary permit's drain (SCA-3508)
    def _run_auto_sync(items=None, dated=()):
        items = result.live if items is None else items
        export = not skip_old_export(
            'process_conversation', conversation.id, conversation_ended_at(conversation), items
        )
        if not (export or dated or already_due) or not may_send_tasks(uid, conversation.id):
            return
        if export:
            asyncio.run(auto_sync_action_items_batch(uid, items))
        for row in items:
            if row['id'] in dated or row['id'] in already_due:
                remind(row)

    def _date_then_sync():
        # The date transaction checks the deletion marker before asking. Delivery checks it again.
        task_dates.ask_then(uid, conversation, result.live, _run_auto_sync)

    job = _date_then_sync if asking else _run_auto_sync
    if not after_vectors:
        submit_with_context(postprocess_executor, job)
    live_vectors = [{'action_item_id': item['id'], 'description': item['description']} for item in result.live]
    if upsert_action_item_vectors_batch(uid, live_vectors) == 0 and live_vectors and vector_index_available():
        raise RuntimeError(f'Action item vector batch upsert failed for uid={uid} conversation={conversation.id}')
    if after_vectors:
        submit_with_context(postprocess_executor, job)


def _conversation_people(uid: str, conversation: Conversation) -> list[Person]:
    person_ids = conversation.get_person_ids()
    return Person.deserialize_many_safe(users_db.get_people_by_ids(uid, list(set(person_ids)))) if person_ids else []


def _run_step(_name: str, run: Callable[..., Any]) -> None:
    run()


def apply_settled_enrichment(
    uid: str,
    conversation: Conversation,
    *,
    include_vector: bool = True,
    people: Sequence[Person] | None = None,
    effect_source: ConversationEffectSource | None = None,
    step: Callable[[str, Callable[..., Any]], None] = _run_step,
) -> None:
    """Apply canonical enrichment and refresh the vector for demand enrichment by default.

    ``step`` runs each named part, or skips one that an earlier attempt finished (lazy_enrichment.py).
    """
    if v3_policy.flag(conversation, 'v3_quiet_repair'):
        return

    def save_vector() -> None:
        if save_structured_vector(uid, conversation) is False:
            raise RuntimeError('conversation vector is not ready')

    source = effect_source or UndeletedConversation(conversation.id)
    step('memories', partial(extract_memories, uid, conversation, effect_source=source))
    if people is None:
        people = _conversation_people(uid, conversation)
    step('tasks', partial(_save_action_items, uid, conversation, people, ProcessingTrigger.SYNC_UPDATE))
    if include_vector:
        step('vector', save_vector)


def apply_eager_sync_enrichment(
    uid: str,
    conversation: Conversation,
    *,
    effect_source: ConversationEffectSource,
    step: Callable[[str, Callable[..., Any]], None] = _run_step,
) -> None:
    """Generate the ordinary sync effects for a revision reserved by workerd."""
    if v3_policy.flag(conversation, 'v3_quiet_repair'):
        return
    people = _conversation_people(uid, conversation)
    options = {'is_reprocess': True, 'people': people, 'language_code': conversation.language or 'en'}
    step('app', partial(trigger_conversation_apps, uid, conversation, **options))
    apply_settled_enrichment(
        uid, conversation, include_vector=False, people=people, effect_source=effect_source, step=step
    )
    step('goals', partial(update_goal_progress, uid, conversation, effect_source=effect_source))
    ai_profile_refresh.refresh_for_finalization(uid, effect_source=effect_source)


def replay_finalization_tasks(uid: str, conversation: Conversation, trigger: ProcessingTrigger, job_id: str) -> None:
    """Restore the desktop speaker context lost with the first delivery's closure."""
    people = _conversation_people(uid, conversation) if _proposes_task_candidates(conversation) else ()
    _save_action_items(uid, conversation, people, trigger, finalization_job_id=job_id)


def _save_action_items(
    uid: str,
    conversation: Conversation,
    people: Sequence[Person] = (),
    trigger: Optional[ProcessingTrigger] = None,
    *,
    finalization_job_id: str | None = None,
    automatic_retry: bool = False,
):
    """Persist admitted tasks directly except on desktop, which only proposes Candidates."""
    # A reprocess can win the race with finalization replay. Both must use
    # the same conditional transaction, even if this snapshot is now stale.
    if finalization_job_id is None:
        finalization_job_id = getattr(conversation, '_pending_task_capture', None)
    if conversation.structured and not exclude_from_derived(uid, conversation, consumer='action_items'):
        if finalization_job_id is None and late_rebuild(conversation.id).get('keep_tasks'):
            # Late words rebuilt notes that already had tasks. The new wording would copy them or bring back
            # deleted ones, so all stay as they are. A task first spoken in the late words is missed.
            now = datetime.now(timezone.utc)
            items = action_items_for_write(uid, conversation, now, conversation_capture.canonical_conversation_fields)
            count_left_alone(uid, conversation, items)
            return
        if not _proposes_task_candidates(conversation):
            if trigger is ProcessingTrigger.MERGE and _withhold_effects(uid, conversation):
                return
            _write_action_items(
                uid, conversation, trigger, finalization_job_id=finalization_job_id, automatic_retry=automatic_retry
            )
            return
        if trigger is ProcessingTrigger.MERGE:
            drop_known(uid, conversation)
        # Proposals have per-item idempotency keys, so partial attempts can repeat.
        _propose_action_items(uid, conversation, people, retryable=finalization_job_id is not None)
    if finalization_job_id is not None:
        finalization_tasks.commit_capture(uid, conversation.id, finalization_job_id, [])


def _propose_action_items(uid: str, conversation: Conversation, people: Sequence[Person], *, retryable: bool) -> None:
    if _withhold_effects(uid, conversation):
        return
    keep_only(conversation, filter_extracted_items(uid, conversation.structured.action_items))

    try:
        wake_word_gate = conversation_capture.prepare_wake_word_capture_gate(uid, conversation, people)
    except Exception:
        logger.exception(f"wake-word capture gate failed for conversation {conversation.id}")
        record_fallback(
            component='other',
            from_mode='wake_word_gate',
            to_mode='ungated_capture',
            reason='other',
            outcome='degraded',
        )
        wake_word_gate = None
    if not conversation.structured.action_items:
        return

    try:
        conversation_capture.process_conversation_before_legacy(uid, conversation, wake_word_gate)
    except ConversationEffectFenced:
        return
    except Exception:
        if retryable:
            raise  # The finalizer owns the retry and emits a bounded failure diagnostic.
        # INV-TASK-2: a capture failure must not fall through to a writer. Defer
        # and retry; silence is the correct failure. #12014's evidence clamp
        # already stops the ValidationError that used to abort this path.
        logger.exception(f"canonical task capture failed for conversation {conversation.id}")
        record_fallback(
            component='other',
            from_mode='canonical_task_capture',
            to_mode='defer_retry',
            reason='other',
            outcome='degraded',
        )
        return
    emit_product_event(
        uid=uid,
        event='Task Extracted',
        properties={
            'task_count': len(conversation.structured.action_items),
            'conversation_id': conversation.id,
            'task_source': 'transcript',
            'source_platform': getattr(conversation, 'client_platform', None) or 'unknown',
            'persistence_path': 'canonical_candidate',
        },
    )


def save_structured_vector(uid: str, conversation: Conversation, update_only: bool = False) -> bool:
    if is_pre_pairing_quarantined(conversation):
        return False
    # Pinecone Exit: no summary embedding and no ns1 metadata (chat_extraction) LLM call.
    if not pinecone_enabled():
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_pinecone_disabled').inc()
        return True
    if v3_policy.flag(conversation, 'recording'):
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_recording').inc()
        return True
    if is_server_minimum(conversation):
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_server_minimum').inc()
        return True
    # Backlog consent outlives a reset: even a fresh available balance must not
    # embed the raw placeholder or change its vector metadata while waiting.
    if getattr(conversation, 'processing_deferred', False) is True:
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_processing_deferred').inc()
        return False
    if not update_only and conversation.discarded:
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_discarded').inc()
        return False
    if not update_only and not conversation.structured:
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_no_structured').inc()
        return False
    try:
        current = search_disclosure.vector_source(uid, conversation.id)
        if current is None:
            delete_vector(uid, conversation.id)
            return False
        conversation = Conversation(**current)
        vector = generate_embedding(str(conversation.structured)) if not update_only else None
        tz = notification_db.get_user_time_zone(uid) or ''

        metadata: Dict[str, Any] = {}

        # Extract metadata based on conversation source
        if conversation.source == ConversationSource.external_integration:
            ext_data: Dict[str, Any] = conversation.external_data or {}
            text_source = ext_data.get('text_source')
            text_content = ext_data.get('text')
            if text_content and len(text_content) > 0 and text_content and len(text_content) > 0:
                text_source_spec = ext_data.get('text_source_spec') or ''
                if text_source == ExternalIntegrationConversationSource.message.value:
                    metadata = retrieve_metadata_from_message(
                        uid, conversation.created_at, text_content, tz, text_source_spec
                    )
                elif text_source == ExternalIntegrationConversationSource.other.value:
                    metadata = retrieve_metadata_from_text(
                        uid, conversation.created_at, text_content, tz, text_source_spec
                    )
        else:
            metadata = retrieve_metadata_fields_from_structured(
                uid, conversation.created_at, conversation.structured, tz
            )

        metadata['created_at'] = int(conversation.created_at.timestamp())
    except Exception:
        if not update_only:
            OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='error').inc()
        raise

    if not update_only:
        logger.info('save_structured_vector creating vector')
        if not upsert_vector2(uid, conversation.id, cast(List[float], vector), metadata):
            return False
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='success').inc()
    else:
        logger.info('save_structured_vector updating metadata')
        update_vector_metadata(uid, conversation.id, metadata)
    return True


def _update_personas_async(uid: str):  # type: ignore[reportUnusedFunction]  # referenced in tests
    logger.info(f"[PERSONAS] Starting persona updates in background thread for uid={uid}")
    personas = get_omi_personas_by_uid_db(uid)
    if personas:

        async def _batch():
            await asyncio.gather(*[update_persona_prompt(persona) for persona in personas])

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_batch())
        finally:
            loop.close()
        logger.info(f"[PERSONAS] Finished persona updates in background thread for uid={uid}")


def _attach_client_projection(conversation: Conversation, client_projection: ClientProcessing | None) -> None:
    """Stamp a validated display projection on the server-authored conversation.

    Called only after `_get_conversation_obj` so `_get_structured` never sees it.
    The field is display-only: persist serialises it; no managed seam reads it.
    """
    if client_projection is None:
        return
    conversation.client_processing = client_projection


_INGRESS_CREATE_TYPES = (CreateConversation, ExternalIntegrationCreateConversation)


def _is_ingress_create(
    conversation: Union[Conversation, CreateConversation, ExternalIntegrationCreateConversation],
) -> bool:
    """True iff this persist is creating the conversation document.

    That is the only processor-adjacent write allowed to carry a projection:
    no prior row exists, so this persist cannot last-writer-wins over a later
    ingest mutation. An existing ``Conversation`` is a processor completing
    work on a row that already exists — that persist must omit the field.
    Bound to the same type check that selects ``create_*_conversation`` vs
    ``persist_processed_conversation`` so the two cannot drift. Existing-row
    callers stamp via ``client_processing_mutation`` (from-segments, finalize).
    """
    return isinstance(conversation, _INGRESS_CREATE_TYPES)


# Bound for reject-log provenance only. Schema caps are larger; logs must stay
# a single line even when the payload never passed validation.
def _store_budget_waiting(uid, conversation, *, client_projection=None, before_persist=None):
    initial = _is_ingress_create(conversation)
    estimate = defer_estimate(conversation)
    # Model-free title only; preserve every transcript and external text field.
    structured = build_deferred_structured(conversation)
    result = _get_conversation_obj(uid, structured, conversation, relevance_discarded=False)
    effective_projection = (
        client_projection
        if client_summaries_at_cap_enabled() and client_projection is not None
        else getattr(conversation, 'client_processing', None)
    )
    _attach_client_projection(result, effective_projection)
    result.processing_deferred = True
    result.deferred = False
    result.discarded = False
    result.status = ConversationStatus.completed
    result.external_data = {**(result.external_data or {}), 'processing_backlog_estimate': estimate}
    payload = omit_null_processing_state(strip_client_processing(result.model_dump()))
    payload[TERMINAL_NO_DERIVED_EFFECTS_FIELD] = True
    if before_persist is not None:
        before_persist(result)
    if initial:
        if client_summaries_at_cap_enabled() and client_projection is not None:
            payload.update(client_processing_mutation(client_projection))
        persisted = lifecycle_service.create_completed_conversation(uid, payload, idempotent=True)
    else:
        persisted = lifecycle_service.persist_processed_conversation(uid, payload)
    return result, persisted


def _store_deferred_conversation(
    uid: str,
    conversation: Union[Conversation, CreateConversation, ExternalIntegrationCreateConversation],
    *,
    client_projection: ClientProcessing | None = None,
    trigger: ProcessingTrigger = ProcessingTrigger.CAPTURE_END,
    user_kept: bool = False,
) -> Conversation:
    """Persist a desktop conversation with a cheap (no-LLM) title and `deferred=True`, skipping
    all enrichment. Mirrors the tail of process_conversation's persistence (cheap structured →
    `_get_conversation_obj` → upsert) without any LLM / Pinecone / app work. The enrichment runs
    later via the lazy trigger in `get_conversation_by_id`."""
    is_initial_creation = _is_ingress_create(conversation)
    decision = rules_only_relevance(
        uid,
        conversation,
        trigger,
        user_kept,
        lambda: calendar_overlap_retains_conversation(
            uid, getattr(conversation, 'started_at', None), getattr(conversation, 'finished_at', None)
        ),
    )
    structured = build_deferred_structured(conversation)
    conversation = _get_conversation_obj(uid, structured, conversation)
    _attach_client_projection(conversation, client_projection)
    conversation.deferred = True
    # The recording and transcript are ready. The deferred fence stays in place
    # until the by-id route claims the optional first-open enrichment.
    if parked_terminal_status_enabled() and not conversation.record_lane_owner and not conversation.recording:
        conversation.status = ConversationStatus.completed
    else:
        conversation.status = ConversationStatus.processing
    # Generic persist: never write ``client_processing``. A later ingest
    # mutation (or a genuine clear) must not be last-writer-loser to this
    # in-memory snapshot. A None ``processing_state`` is likewise never
    # stamped: merge=True would write the explicit null as a real key.
    payload = omit_null_processing_state(strip_client_processing(conversation.dict()))
    apply_relevance(conversation, payload, decision)
    if is_initial_creation:
        create = (
            lifecycle_service.create_completed_conversation
            if conversation.status == ConversationStatus.completed
            else lifecycle_service.create_processing_conversation
        )
        persisted = create(uid, payload, idempotent=True)
    else:
        persisted = lifecycle_service.persist_processed_conversation(uid, payload)
    if not persisted:
        logger.info('lazy: deferred conversation creation fenced uid=%s conv=%s', uid, conversation.id)
        record_lazy_desktop_deferral(event='fenced')
        return conversation

    emit_recorded_decision(uid, conversation.id, decision)

    logger.info("lazy: stored deferred desktop conversation uid=%s conv=%s", uid, conversation.id)
    record_lazy_desktop_deferral(event='stored')
    return conversation


def _normal_persist_payload(conversation: Conversation, *, clear_terminal_marker: bool) -> dict[str, Any]:
    """Generic persist dict for completed funded enrichment.

    Always strips ``client_processing``. This is a processor result, not the
    projection's owner: a long-running worker's in-memory snapshot must not
    overwrite a later ingest mutation.

    Successful explicit enrichment clears the durable no-effects marker,
    including markers from the retired terminal policy. Unchosen budget-waiting
    work returns before enrichment, so refresh and retry cannot grant consent.

    ``processing_state`` is the same distinction with the polarity reversed:
    the modeled field's None default is omitted (never stamped), while a real
    deserialized value — a ``local_pending`` minimum enriched after an upgrade
    — is written back as an explicit None. Enrichment must clear the state
    (the model promises it is absent on every enriched conversation), and
    merge=True keeps an omitted key, so the explicit null is the only write
    that lands the clear.
    """
    payload = conversation.dict()
    # The field is excluded from client projections; write it explicitly so a
    # reprocess after group separation clears the prior derived context.
    payload[MEMBER_CONTEXT_FIELD] = getattr(conversation, '_capture_group_member_context', None)
    if clear_terminal_marker:
        payload[TERMINAL_NO_DERIVED_EFFECTS_FIELD] = None
    if payload.get('processing_state') is None:
        payload.pop('processing_state', None)
    else:
        payload['processing_state'] = None
    return clear_summary_retryable(strip_client_processing(payload))


def calendar_overlap_retains_conversation(
    uid: str, started_at: Optional[datetime], finished_at: Optional[datetime]
) -> bool:
    """Whether a non-declined calendar meeting overlaps [started_at, finished_at].

    The discard override's only source of truth (SCA-381): stored meeting intent
    in `users/{uid}/meetings` first (a cheap Firestore read, no provider
    traffic), then a read-only Google Calendar lookup restricted to events the
    user has not declined or cancelled. Fails closed to False on every error —
    the override must never keep a conversation *because* a lookup failed, and
    must never fail the conversation itself. No writes in this path.
    """
    if not isinstance(started_at, datetime) or not isinstance(finished_at, datetime):
        return False

    try:
        tolerance = timedelta(minutes=MEETING_SEARCH_TOLERANCE_MINUTES)
        records = calendar_db.get_meetings_in_time_range(uid, started_at - tolerance, finished_at + tolerance)
        if select_overlapping_meeting(records, started_at=started_at, finished_at=finished_at) is not None:
            return True
    except Exception as exc:
        logger.error('Error reading stored meetings for discard override uid=%s: %s', uid, exc)

    try:
        linked = asyncio.run(get_overlapping_calendar_event(uid, started_at, finished_at, require_accepted=True))
        return linked is not None
    except Exception as exc:
        logger.error('Error reading Google Calendar for discard override uid=%s: %s', uid, exc)
        return False


def _enrich_meeting_context(uid: str, conversation: Any) -> Optional[CalendarMeetingContext]:
    """Read identity context before summarization without mutating calendar providers.

    Sources, best first — each merges only the participants the better sources did
    not already supply, and any failure degrades to the next source rather than
    failing the conversation:
      1. stored calendar-backed meeting (exact Redis mapping, else time overlap)
      2. `calendar_meeting_context` sent directly on the create request
      3. `calendar_meeting_context` carried by confirmed same-event capture-group
         members (the desktop meeting halves of this event)
      4. Google Calendar event overlapping the conversation window (read-only)
      5. stored on-device screen-derived meeting identity
      6. conferencing-window OCR already synced to the server (legacy fallback)
    """
    started_at = getattr(conversation, 'started_at', None)
    finished_at = getattr(conversation, 'finished_at', None)
    has_window = bool(started_at and finished_at)
    _drop_refused_stamp(conversation)

    # This is a pre-finalization cost gate, not a treatment verdict: discard is
    # not known until summarization completes. Keep expensive provider reads off
    # short/silent desktop meeting-role captures without writing or consuming the
    # durable final verdict owned by the finalization-job receipt.
    source = getattr(conversation, 'source', None)
    external_data = getattr(conversation, 'external_data', None) or {}
    if (
        getattr(source, 'value', source) == 'desktop'
        and isinstance(external_data, Mapping)
        and external_data.get('conversation_role') == 'meeting'
    ):
        try:
            # Transcript span, not the capture-session window (#4056): `started_at` is the
            # streaming origin, so a short call inside a long socket would otherwise pay
            # for calendar/screen reads the final treatment verdict then discards.
            duration_s = conversation_duration_seconds(conversation) or 0.0
        except TypeError:
            duration_s = 0.0
        speech_s = deduplicated_transcribed_speech_seconds(getattr(conversation, 'transcript_segments', None) or [])
        if duration_s < MIN_MEETING_DURATION_SECONDS or speech_s < MIN_TRANSCRIBED_SPEECH_SECONDS:
            return

    def _stored() -> Optional[CalendarMeetingContext]:
        mapped = _meeting_context_from_redis_mapping(uid, conversation)
        if mapped is not None:
            return mapped
        return _meeting_context_from_time_overlap(uid, started_at, finished_at, conversation)

    def _calendar() -> Optional[CalendarMeetingContext]:
        linked = asyncio.run(get_overlapping_calendar_event(uid, started_at, finished_at, conversation=conversation))
        return context_from_calendar_link(linked) if linked else None

    def _screen() -> Optional[CalendarMeetingContext]:
        rows = screen_activity_db.get_screen_activity(
            uid,
            start_date=started_at,
            end_date=finished_at,
            limit=MAX_SCREEN_CONTEXT_ROWS,
        )
        return context_from_screen_activity(
            rows,
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=conversation_duration_seconds(conversation),
        )

    cached: dict[str, Any] = {}

    def once(name: str, supplier):
        def read():
            if name not in cached:
                try:
                    cached[name] = (True, supplier())
                except Exception as exc:
                    cached[name] = (False, exc)
            succeeded, value = cached[name]
            if not succeeded:
                raise value
            return value

        return read

    stored_supplier = once('stored', _stored) if _stored_meeting_lookup_enabled() else None
    calendar_supplier = once('calendar', _calendar) if has_window else None
    screen_supplier = once('screen', _screen) if has_window else None

    if stored_supplier is not None:
        # Before the direct context is read: this read also clears a stamp the conversation is not specific to.
        stored_supplier()

    def resolve_context():
        direct_context = _stored_meeting_context(conversation)
        on_error = lambda source, exc: logger.error(
            'Error reading %s meeting context before summarization: %s', source, exc
        )
        own_context = resolve_meeting_context(
            direct=direct_context,
            stored=stored_supplier,
            calendar=calendar_supplier,
            screen=screen_supplier,
            on_error=on_error,
        )
        member_context = merged_member_contexts(uid, conversation)
        context = resolve_meeting_context(
            direct=direct_context,
            stored=stored_supplier,
            member_contexts=lambda: member_context,
            calendar=calendar_supplier,
            screen=screen_supplier,
            on_error=on_error,
        )
        return own_context, member_context, context

    own_context, member_context, context = resolve_context()
    if own_context:
        _store_meeting_context(conversation, own_context)
    if isinstance(conversation, Conversation):
        conversation._capture_group_member_context = (
            member_context.model_dump(mode='json') if member_context is not None else None
        )
    return context


def _preserve_capture_steps(function):
    @wraps(function)
    def preserve_capture(uid, language_code, conversation, *args, **kwargs):
        if not funded_processing.enabled(uid, 'batch'):
            return (yield from function(uid, language_code, conversation, *args, **kwargs))
        # A later model dispatch can observe a cap crossed by earlier usage.
        # Keep the ingress snapshot, even when a downstream step mutated it.
        captured = conversation.model_copy(deep=True)
        try:
            return (yield from function(uid, language_code, conversation, *args, **kwargs))
        except HTTPException as error:
            if not funded_processing.is_budget_denial(error):
                raise
            raw = (
                _is_ingress_create(captured)
                or captured.processing_deferred
                or (captured.status == ConversationStatus.processing and captured.structured == Structured())
            )
            if not raw:
                defer_held_budget_denial()
            persisted = False
            if raw:
                captured, persisted = _store_budget_waiting(
                    uid,
                    captured,
                    client_projection=kwargs.get('client_projection'),
                    before_persist=kwargs.get('before_persist'),
                )
            if kwargs.get('persistence_observer') is not None:
                kwargs['persistence_observer'](persisted)
            if kwargs.get('derived_effects_disposition_observer') is not None:
                kwargs['derived_effects_disposition_observer'](DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS)
            return captured

    return preserve_capture


def _preserve_capture_on_budget_denial(function):
    return inline_steps(_preserve_capture_steps(blocking_step(function)))


def _process_conversation_steps(
    uid: str,
    language_code: str,
    conversation: Union[Conversation, CreateConversation, ExternalIntegrationCreateConversation],
    app_id: Optional[str] = None,
    explicit_app: Optional[App] = None,
    app_usage_attribution: Optional[AppUsageAttribution] = None,
    persistence_observer: Callable[[bool], None] | None = None,
    defer_memory_extraction: bool = False,
    defer_derived_effects: bool = False,
    derived_effects_observer: Callable[[Callable[[], None]], None] | None = None,
    derived_effects_disposition_observer: Callable[[DerivedEffectsDisposition], None] | None = None,
    *,
    before_persist: Callable[[Conversation], None] | None = None,
    client_projection: ClientProcessing | None = None,
    trigger: ProcessingTrigger = ProcessingTrigger.CAPTURE_END,
    user_kept: bool = False,
    restores_discarded: bool = False,
    speaker_receipt_observer: Callable[[bool], None] | None = None,
    smart_merge_refresh: tuple[int, str] | None = None,
    capture_group_refresh_fence: tuple[str, int, str] | None = None,
    recovery_transcript_decoded: bool = True,
    prior_relevance_decision: Mapping[str, Any] | None = None,
    when_permanent: Callable[[Callable[[], None]], None] | None = None,
    first_party_only: bool = False,
    automatic_retry: bool = False,
    derived_effects_transcript_sha256: str | None = None,
    finalization_fence: tuple[str, int, int] | None = None,
    recovery_final_attempt: bool = True,
    memory_deferred_observer: Callable[[], None] | None = None,
    idle_first_open_at: datetime | None = None,
    memory_flex: Callable[[], AbstractContextManager[Any]] | None = None,
) -> Steps[Conversation]:
    """Process using trigger policy and stored user-kept authority.

    ``automatic_retry`` marks a USER_REPROCESS nobody asked for.
    ``first_party_only`` requests Omi notes; the derived-effects digest identifies
    the transcript last used for memories, tasks and goal progress.
    """
    if isinstance(conversation, Conversation) and not conversation.python_finalization_owned:
        raise FinalizationOwnedElsewhere()
    require_request_budget()
    if is_pre_pairing_quarantined(conversation):
        if persistence_observer is not None:
            persistence_observer(False)
        if derived_effects_disposition_observer is not None:
            derived_effects_disposition_observer(DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS)
        return cast(Conversation, conversation)
    generated_conversation_id = str(uuid.uuid4()) if _is_ingress_create(conversation) else None
    bind_generation(uid, generated_conversation_id)
    silent_backfill = trigger is ProcessingTrigger.SILENT_BACKFILL
    # A v3 backfill window runs the live notes path (same trigger, relevance, speakers, meeting
    # context and floors) but is historical: like silent backfill it takes no derived effects.
    historical_tier = historical_minimum.historical_tier.is_historical(conversation)
    v3_backfilled = v3_policy.flag(conversation, 'v3_derived') and v3_policy.flag(conversation, 'backfilled')
    held_summary = historical_minimum.held_summary(conversation, trigger)  # first-party, summary-only seam
    first_party_only = first_party_only or held_summary
    historical = silent_backfill or historical_tier or v3_backfilled or held_summary
    backlog_authorized = trigger is ProcessingTrigger.BACKLOG_CHOICE
    mode = PROCESSING_MODES[trigger]
    force_process, is_reprocess = mode.run_now, mode.reprocess
    settle_manual_deferral = trigger is ProcessingTrigger.USER_REPROCESS and getattr(conversation, 'deferred', False)
    # Snapshot before this call replaces structured or status. Sync intake's
    # completed status is not an observation; see owner_recognition_already_observed.
    already_observed = owner_recognition_already_observed(
        conversation,
        is_reprocess=is_reprocess,
        trigger=trigger,
        prior_relevance_decision=prior_relevance_decision,
    )
    if app_usage_attribution is None:
        app_usage_attribution = (
            AppUsageAttribution.NON_USER_REPROCESS if is_reprocess else AppUsageAttribution.AUTOMATIC_PROCESSING
        )

    def _observe_owner_recognition_completion(completed: Conversation) -> None:
        # Keep current-revision observation inside the telemetry boundary:
        # importing or emitting optional metrics must not interrupt persistence.
        try:
            from database.owner_identity_availability import observe_safely

            observe_safely(uid, completed.id)
        except Exception:
            logger.warning('event=owner_identity_availability outcome=observation_unavailable')
        # One observation per conversation, on every successful persist. The
        # completed stores return through report_persistence, so a new
        # early return that reports a
        # completed write is observed too. Telemetry must not fail the write.
        try:
            profile = None
            if owner_recognition_needs_profile(completed):
                profile = lookup_owner_voiceprint(uid, read_embedding=users_db.get_user_speaker_embedding)
            emit_finalized_owner_recognition(
                completed,
                uid=uid,
                already_observed=already_observed,
                owner_profile_present=profile,
            )
        except Exception:
            try:
                logger.warning(
                    'owner_recognition_outcome emit_failed uid=%s conversation=%s',
                    uid,
                    getattr(completed, 'id', None),
                )
            except Exception:
                return

    final_pass_settlements: list[Callable[[bool], None]] = []

    def report_persistence(
        current: bool,
        *,
        completed: Conversation | None = None,
        derived_effects: DerivedEffectsDisposition = DerivedEffectsDisposition.RUN,
    ) -> None:
        for settle in final_pass_settlements:
            settle(current)
        final_pass_settlements.clear()
        # Only v3 backfill copies skip this; silent-backfill recovery keeps its telemetry.
        if current and completed is not None and not v3_backfilled:
            record_capture_loss(completed)
            _observe_owner_recognition_completion(completed)
        if persistence_observer is not None:
            persistence_observer(current)
        if derived_effects_disposition_observer is not None:
            derived_effects_disposition_observer(derived_effects)
        # Sync/REST callers finalize here; leased jobs defer this metadata work
        # to finalizer.py after the fanout fence, including completed replays.
        if current and completed is not None and not defer_derived_effects and not historical:
            if v3_policy.flag(completed, 'v3_quiet_repair'):
                return
            link_duplicate_captures(uid, completed)
            dispatch_primary_notes_refresh(uid, completed)

    def persist_with_fences(payload: dict) -> bool:
        if before_persist is not None:
            before_persist(cast(Conversation, conversation))
        # A capture-group or smart-merge refresh may only land on the revision it reserved.
        if capture_group_refresh_fence is not None:
            group_id, group_revision, reservation_id = capture_group_refresh_fence
            return lifecycle_service.persist_processed_conversation(
                uid,
                payload,
                expected_capture_group=(group_id, group_revision),
                capture_group_notes_refresh=(group_id, reservation_id),
            )
        if smart_merge_refresh is not None:
            return lifecycle_service.persist_processed_conversation(
                uid, payload, smart_merge_refresh=smart_merge_refresh
            )
        return lifecycle_service.persist_processed_conversation(uid, payload)

    idle = historical_minimum.idle_policy(uid, conversation, trigger, idle_first_open_at)
    if idle.automatic or historical_minimum.short_circuits(conversation, trigger):
        persisted = True
        if not idle.opened:
            conversation.status = ConversationStatus.completed
            payload = historical_minimum.payload(uid, cast(Conversation, conversation))
            if idle.automatic:
                historical_minimum.apply_idle_minimum(uid, cast(Conversation, conversation), payload, idle)
            persisted = persist_with_fences(payload)
        report_persistence(persisted, derived_effects=DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS)
        return cast(Conversation, conversation)
    is_initial_creation = _is_ingress_create(conversation)
    if not idle.exempt and funded_processing.enabled(uid, 'batch'):
        waiting = bool(getattr(conversation, 'processing_deferred', False))
        if (waiting and not backlog_authorized) or not funded_processing.processing_allowed(uid):
            if silent_backfill:
                raise RecoveryStructureUnavailableError('silent backfill processing budget unavailable')
            raw_capture = (
                not is_initial_creation
                and conversation.status == ConversationStatus.processing
                and conversation.structured == Structured()
            )
            if is_initial_creation or waiting or raw_capture:
                stored, persisted = _store_budget_waiting(
                    uid, conversation, client_projection=client_projection, before_persist=before_persist
                )
                report_persistence(persisted, derived_effects=DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS)
                return stored
            # A retry/reprocess of an existing enriched row must not replace its
            # structure, discard state or derived-work markers with a raw shell.
            # Its transcript is already persisted by ingress; deny this attempt.
            defer_held_budget_denial()
            report_persistence(False, derived_effects=DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS)
            return conversation
        if waiting:
            conversation.processing_deferred = False
    # The synthetic release-probe identity (dev pusher release lane) is
    # exempt from the desktop deferral gates below so the probe certifies
    # the full terminal desktop path end to end. New desktop gates must
    # check is_release_probe_uid(uid) (utils/release_probe.py) or the probe
    # fails loudly in CI — that is intended.
    probe_uid = is_release_probe_uid(uid)
    if probe_uid:
        logger.info('release probe: desktop post-processing exemption active uid=%s', uid)
    clear_stale_terminal_marker = backlog_authorized or force_process or is_reprocess
    # Lazy desktop processing (freemium cost cut): desktop users without a desktop-entitled
    # paid plan (basic / Neo) get ONLY the raw transcript on capture. The expensive LLM
    # enrichment (summary, action items, memories, embeddings, app results) is deferred until
    # they first OPEN the conversation (the FIRST_OPEN trigger). Paid desktop plans
    # (Operator / Architect), BYOK users, and all non-desktop sources are processed
    # normally here. Every trigger whose mode runs now or reprocesses bypasses this
    # so the enrichment actually runs. Funded derived effects follow the same
    # processing pass after upstream's first-open rollout retirement.
    if (
        not force_process
        and not backlog_authorized
        and not is_reprocess
        and hasattr(conversation, 'source')
        and conversation.source == ConversationSource.desktop
        and not probe_uid
        and should_defer_desktop_processing(uid)
    ):
        deferred = _store_deferred_conversation(
            uid, conversation, client_projection=client_projection, trigger=trigger, user_kept=user_kept
        )
        # The original capture job owns no enrichment fanout for this row.
        # Only a successful first-open claim can start that work.
        report_persistence(False)
        return deferred
    # Custom-STT skips managed-STT credits at listen connect. The LLM work that
    # follows (structure / summary / memory) still consults the processing
    # budget so those sessions cannot run uncapped on Omi's bill (#7690).
    # Paid unlimited plans and LLM BYOK stay allowed — this is not the
    # #10962 blanket skip that removed summaries for every custom-STT user.
    #
    # Funded budget denial already returned above. Regular conversations never consult this gate (STT credits bound
    # them at listen connect); keep that contract at the call site so a stubbed/truthy helper cannot abort fan-out.
    # A denied custom-STT row is stored completed and transcript-only, so an admitted `processing` row never strands.
    # A silent-backfill recovery is the exception: it must not report success on a summary it never produced.
    custom_stt = bool(getattr(conversation, 'uses_custom_stt', False))
    source_token = getattr(getattr(conversation, 'source', None), 'value', getattr(conversation, 'source', None))
    if custom_stt and should_skip_omi_paid_postprocessing(
        uid,
        uses_custom_stt=custom_stt,
        source=source_token if isinstance(source_token, str) else None,
    ):
        if silent_backfill:
            # Same contract as the funded gate above: the row keeps its in-progress
            # content untouched and the finalization workflow's dead-letter path
            # owns the terminal disposition instead of a transcript-only success.
            raise RecoveryStructureUnavailableError('silent backfill custom-STT processing budget unavailable')
        logger.info(
            "custom-STT processing budget exhausted: skipping Omi-paid post-processing uid=%s conv=%s",
            uid,
            getattr(conversation, 'id', '?'),
        )
        conversation = cast(Conversation, conversation)
        conversation.status = ConversationStatus.completed
        if not (conversation.structured.title or '').strip():
            conversation.structured = build_deferred_structured(conversation)
        payload = omit_null_processing_state(strip_client_processing(conversation.model_dump()))
        payload[TERMINAL_NO_DERIVED_EFFECTS_FIELD] = True
        persisted = persist_with_fences(payload)
        report_persistence(persisted, derived_effects=DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS)
        return conversation

    yield
    require_request_budget()
    # An unreadable recovery has no model input. Preserve the terminal empty-structure
    # disposition without attempting speaker resolution or meeting enrichment.
    decode_failed = is_recovery_trigger(trigger) and not recovery_transcript_decoded
    if not is_initial_creation and (
        deleted_ids(uid, [conversation.id]) if decode_failed else _deleted(uid, conversation)
    ):
        record_persistence_outcome(uid, conversation.id, PersistenceDecline('deleted', None))
        report_persistence(False)
        return cast(Conversation, conversation)
    meeting_context_override = None
    if not silent_backfill and not decode_failed:
        meeting_context_override = _enrich_meeting_context(uid, conversation)
    # Everything below reads speaker_id as one voice; capture only guarantees that per piece.
    yield
    require_request_budget()
    with identity_pass(None if already_observed else 'first'):
        speaker_receipt_applied = (
            False
            if silent_backfill or decode_failed
            else resolve_speakers_for_processing(uid, conversation, on_persist=final_pass_settlements.append)
        )
    if speaker_receipt_observer is not None:
        speaker_receipt_observer(speaker_receipt_applied)

    yield
    require_request_budget()
    people = _conversation_people(uid, conversation)

    # Reuse the notes decision for the selected template, including deferred effects.
    # The prefix still describes the capture. Do not fetch the preference a second time.
    notes_language: str | None = None

    def remember_language(code: str) -> None:
        nonlocal notes_language
        notes_language = code

    decisions: list[RelevanceDecision] = []
    llm_hashes: dict[str, str] = {}
    # Empty on dedupe/minimum paths: preserve stored open-loop extractions.
    open_loop_sink: dict[str, Any] = {}
    recovery_minimum_fallback = False

    def _mark_recovery_minimum_fallback() -> None:
        nonlocal recovery_minimum_fallback
        recovery_minimum_fallback = True

    yield
    require_request_budget()
    revision_checkpoint = early_abort.checkpoint_for(uid, conversation)

    def before_model(stage: str) -> None:
        # A row that is only being created has no id yet, so nobody can have deleted it.
        if not is_initial_creation and (
            _deleted(uid, conversation) or not generation_disclosure.current(uid, conversation, check_marker=False)
        ):
            raise ConversationEffectSourceChanged('conversation deleted')
        if revision_checkpoint is not None:
            revision_checkpoint(stage)

    structure_inputs = dict(
        people=people,
        conversation_id=generated_conversation_id,
        trigger=trigger,
        user_kept=user_kept,
        summary_app_selected=bool(app_id or first_party_only),
        relevance_observer=decisions.append,
        output_language_observer=remember_language,
        recovery_transcript_decoded=recovery_transcript_decoded,
        recovery_minimum_fallback_observer=_mark_recovery_minimum_fallback,
        llm_hashes=None if v3_policy.explicit_retry(conversation, trigger) else llm_hashes,
        open_loop_out=open_loop_sink,
        meeting_context_override=meeting_context_override,
        finalization_fence=finalization_fence,
        revision_checkpoint=before_model,
    )
    try:
        if recording_writes.admission.get() is not None:
            fields = ['recording', 'deleted']
            current = conversations_db.get_conversation_raw_snapshot(uid, conversation.id, field_paths=fields)
            if current is None or current.get('deleted'):
                raise recording_writes.SourceChanged
            if recording_writes.recording_refused(current, 'before_model'):
                raise recording_writes.SourceChanged
        structured, discarded = _get_structured(uid, language_code, conversation, **structure_inputs)
    except ConversationEffectSourceChanged:
        # Same outcome as a delete that lands before the save: nothing is stored and no effect runs. No row
        # version was read, so a v3 settle ignores this decline and the next claim of the pass ends it.
        record_persistence_outcome(uid, conversation.id, PersistenceDecline('deleted', None))
        report_persistence(False)
        return cast(Conversation, conversation)
    yield
    if revision_checkpoint is not None:
        # The notes agent ran for minutes; a sync write that landed meanwhile makes the persist fence refuse
        # this result anyway. Stop before the persist and the apps/memories LLM work it would trigger.
        revision_checkpoint('pre_persist')
    require_request_budget()
    if recovery_minimum_fallback:
        sys.stdout.write(
            json.dumps(
                {
                    'event': 'selfheal_guard',
                    'outcome': 'kept_minimum',
                    'reason': decisions[-1].reason if decisions else 'content_below_floor',
                    'transcript_words': recovery_transcript_word_count(conversation),
                    'content_floor_words': RECOVERY_QUIET_MINIMUM_MAX_WORDS,
                }
            )
            + '\n'
        )
        sys.stdout.flush()
    structured, empty_structure_minimum_applied = apply_empty_structure_minimum(
        uid,
        trigger,
        conversation,
        structured,
        discarded,
        decisions,
        app_id,
        recovery_transcript_decoded,
        recovery_minimum_fallback,
        recovery_final_attempt,
    )
    conversation = _get_conversation_obj(
        uid,
        structured,
        conversation,
        conversation_id=generated_conversation_id,
        relevance_discarded=discarded,
        user_kept=user_kept,
    )
    _attach_client_projection(conversation, client_projection)
    life_graph_admission.apply_at_write(conversation, trigger, user_kept=user_kept)  # ruling: R-20261026-02
    relevance = final_relevance(decisions[0] if decisions else None, discarded=conversation.discarded)
    explicit_recovery_discard = verified_recovery_discard(
        conversation.discarded, relevance.as_record() if relevance is not None else None
    )
    if (
        is_recovery_trigger(trigger)
        and not structured_is_rich(structured)
        and not explicit_recovery_discard
        and not recovery_minimum_fallback
        and not empty_structure_minimum_applied
    ):
        sys.stdout.write(
            json.dumps(
                {
                    'event': 'selfheal_guard',
                    'outcome': 'refused',
                    'reason': 'empty_structured',
                    'structure_reason': (
                        'no_enriched_structure' if recovery_transcript_decoded else 'transcript_decode_failed'
                    ),
                    'relevance_verdict': relevance.verdict if relevance is not None else 'missing',
                    'uid': uid,
                    'conversation_id': conversation.id,
                },
                default=str,
            )
            + '\n'
        )
        sys.stdout.flush()
        raise RecoveryStructureUnavailableError('server recovery produced no enriched structure')
    if is_recovery_trigger(trigger) and explicit_recovery_discard and not structured_is_rich(structured):
        sys.stdout.write(
            json.dumps({'event': 'selfheal_guard', 'outcome': 'accepted', 'reason': 'explicit_discard'}) + '\n'
        )
        sys.stdout.flush()
    if relevance is not None:
        record_decision(relevance)

    # Persist the completed generation before it can trigger any derived work.
    # A discard or replacement that wins this transaction must not create
    # integrations, vectors, memories, action items, audio artifacts, folders,
    # calendar links, usage, or webhooks from a stale in-memory snapshot.
    conversation.status = ConversationStatus.completed
    content_excluded = exclude_from_derived(uid, conversation, consumer='notes')
    quiet = v3_policy.flag(conversation, 'v3_quiet_repair')
    explicit = quiet and trigger is ProcessingTrigger.USER_REPROCESS and not automatic_retry
    if explicit:
        conversation.v3_quiet_repair = quiet = False
    payload = _normal_persist_payload(conversation, clear_terminal_marker=clear_stale_terminal_marker)
    if explicit:
        payload['v3_quiet_repair'] = False
        # The person asked for the tasks of an old conversation. Their webhooks and apps must not get it as a new one.
        payload['v3_created_withheld'] = True
    if settle_manual_deferral:
        payload['deferred'] = False
    if user_kept and not conversation.discarded:
        # Commit restore authority before derived work can fail. A discarded row being
        # restored stays hidden here: visibility waits for the router's restore, which
        # registers its recording obligation before it commits the metadata.
        payload['sync_relevance_user_kept'] = True
        if conversation.sync_relevance == 'review':
            conversation.sync_relevance = 'keep'
            payload['sync_relevance'] = 'keep'
        if restores_discarded:
            payload['discarded'] = True
    if serving_for('MEDIA_NOISE_MODE', uid):
        payload[TERMINAL_NO_DERIVED_EFFECTS_FIELD] = True if content_excluded else None
    from config.sync_reprocess import dedupe_enabled
    from utils.conversations.llm_input_dedupe import NOTES_HASH, NOTES_OUTPUT_HASH, L1_HASH, output_fingerprint

    if NOTES_OUTPUT_HASH in llm_hashes:
        llm_hashes[NOTES_OUTPUT_HASH] = output_fingerprint(structured)
    payload.update(llm_hashes)
    if not conversation.discarded:
        payload['content_word_units'] = content_units(conversation.transcript_segments)
    if 'extractions' in open_loop_sink:
        # Server-only derived field, deliberately outside the client wire
        # model, like RELEVANCE_DECISION_FIELD below. None is a fresh parse
        # that found nothing; it clears a stale prior value on reprocess.
        # Content excluded from derived consumers must not seed open loops either.
        payload[OPEN_LOOP_EXTRACTIONS_FIELD] = None if quiet or content_excluded else open_loop_sink['extractions']

    if not dedupe_enabled() and not is_initial_creation:
        # Rollback keeps generating normally; clear server-only checkpoints in
        # this existing write so they cannot describe replacement outputs.
        payload.update({NOTES_HASH: None, NOTES_OUTPUT_HASH: None, L1_HASH: None})
    notes_identity = getattr(structured, '_notes_identity', None)
    if notes_identity is not None and not conversation.discarded:
        payload['_notes_identity'] = notes_identity
    if relevance is not None:
        # Server-side audit record, deliberately outside the client wire model.
        payload[RELEVANCE_DECISION_FIELD] = relevance.as_record()
    if recovery_minimum_fallback or historical or empty_structure_minimum_applied:
        payload[TERMINAL_NO_DERIVED_EFFECTS_FIELD] = True
    # Persist the obligation with the notes. An unmarked completed row may be
    # an older capture whose tasks the user already deleted.
    if (
        finalization_fence is not None
        and not is_reprocess
        and not conversation.discarded
        and not payload.get(TERMINAL_NO_DERIVED_EFFECTS_FIELD)
        and conversation.structured
        and conversation.structured.action_items
    ):
        payload[finalization_tasks.PENDING_JOB] = finalization_fence[0]
        payload[finalization_tasks.CAPTURE_OWNER] = finalization_fence[0]
        conversation._pending_task_capture = finalization_fence[0]
    if conversation.processing_state is not None:
        # The payload merge-clears the stale state (an upgraded-then-reprocessed
        # minimum's local_pending); the object the caller returns must agree,
        # not answer the stale pending state back to the client.
        conversation.processing_state = None
    conversation.summary_retryable = None  # merge-cleared by the payload the same way
    yield
    if is_initial_creation:
        persisted = lifecycle_service.create_completed_conversation(uid, payload, idempotent=True)
    else:
        persisted = persist_with_fences(payload)
        if persisted and persisted_quietly():
            conversation.v3_quiet_repair = quiet = True
    if persisted and settle_manual_deferral:
        conversation.deferred = False
    if quiet or recovery_minimum_fallback or historical or content_excluded or empty_structure_minimum_applied:
        report_persistence(
            persisted,
            completed=conversation,
            derived_effects=DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS,
        )
    else:
        report_persistence(persisted, completed=conversation)
    if not persisted:
        logger.info(
            'processing result fenced before canonical completion side effects uid=%s conversation=%s',
            uid,
            conversation.id,
        )
        return conversation

    if quiet and not (historical or content_excluded):
        with suppress(Exception):  # Search and chat find it, but the notes stand without it. The saver counts errors.
            save_structured_vector(uid, conversation)
    if quiet or historical or content_excluded:
        # Summary-only: no extraction, reminder, app, goal, webhook, lazy effect or notification can escape this seam.
        if derived_effects_disposition_observer is not None:
            derived_effects_disposition_observer(DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS)
        if historical_tier:
            complete_explicit(uid, conversation, trigger)
        return conversation

    yield
    record_final(uid, conversation)
    if llm_hashes:
        record_feature(uid, conversation, 'notes', 'durable')
        for field, value in llm_hashes.items():
            setattr(conversation, field, value)

    user_reprocess = trigger is ProcessingTrigger.USER_REPROCESS
    explicit_reprocess = user_reprocess and bool(app_id)

    if relevance is not None:
        emit_recorded_decision(uid, conversation.id, relevance)

    # The finalizer defers effects until its ownership claim (#10468 r5). Explicit
    # app failures propagate after the bundle; automatic selection is fail-open.
    explicit_selection_failures: list[ExplicitAppSelectionFailedError] = []
    effect_kwargs = {}
    if trigger in {
        ProcessingTrigger.SYNC_UPDATE,
        ProcessingTrigger.BACKLOG_CHOICE,
    }:
        effect_kwargs['effect_source'] = ConversationEffectSource(
            conversation.id, conversation.sync_content_revision, conversation.finalization_owner_epoch
        )
    live_kwargs = effect_kwargs or {'effect_source': UndeletedConversation(conversation.id)}
    # User reprocess preserves template results on failure.

    def submit_when_permanent(effect: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Start it now, or hand it to a caller that can still roll this record back (a merge target)."""
        if when_permanent is None:
            submit_with_context(postprocess_executor, effect, *args, **kwargs)
        else:
            context = copy_context()  # The caller starts it after this run's scopes have closed.
            when_permanent(lambda: context.run(submit_with_context, postprocess_executor, effect, *args, **kwargs))

    def derived_effects_steps() -> Steps[None]:
        if _withhold_effects(uid, conversation):
            return
        assigned_folder_id = None
        if not discarded and not is_reprocess and not conversation.folder_id and not no_side_calls(conversation):
            try:
                user_folders = folders_db.get_folders(uid)
                if not user_folders:
                    user_folders = folders_db.initialize_system_folders(uid)

                # Folder seeding stays (the developer API relies on it); only the LLM pick is switched.
                if user_folders and conversation.structured and auto_folder_enabled():
                    cat = conversation.structured.category.value if conversation.structured.category else 'other'
                    with track_usage(uid, Features.CONVERSATION_FOLDER):
                        folder_id, confidence, _reasoning = assign_conversation_to_folder(
                            title=conversation.structured.title or '',
                            overview=conversation.structured.overview or '',
                            category=cat,
                            user_folders=user_folders,
                            category_folder_id=folders_db.resolve_category_folder_id(cat, user_folders),
                        )
                    if folder_id and conversations_db.update_conversation(
                        uid, conversation.id, {'folder_id': folder_id}, only_if_folder_unassigned=True
                    ):
                        conversation.folder_id = folder_id
                        assigned_folder_id = folder_id
                        logger.info(
                            f"AI assigned conversation {conversation.id} to folder {folder_id} (confidence: {confidence:.2f})"
                        )
            except Exception as e:
                logger.error(f"Error during folder assignment for conversation {conversation.id}: {e}")

        yield
        if not discarded:
            # Analytics tracking
            insights_gained = 0
            if conversation.structured:
                # Count sentences with more than 5 words from title and overview
                for text in [conversation.structured.title, conversation.structured.overview]:
                    if text:
                        sentences = re.split(r'[.!?]+', text)
                        for sentence in sentences:
                            if len(sentence.split()) > 5:
                                insights_gained += 1

                # Count number of action items and events
                insights_gained += len(conversation.structured.action_items)
                insights_gained += len(conversation.structured.events)

            # Count sentences with more than 5 words from app results
            for app_result in conversation.apps_results:
                if app_result.content:
                    sentences = re.split(r'[.!?]+', app_result.content)
                    for sentence in sentences:
                        if len(sentence.split()) > 5:
                            insights_gained += 1

            if insights_gained > 0 and not explicit_reprocess:
                record_usage(uid, insights_gained=insights_gained)

            yield
            # A request-scoped budget (from-segments, reprocess) must stop before the
            # selected app's own call: starting it with a spent budget would answer a
            # 502 app failure instead of the retryable budget answer.
            require_request_budget()
            if _withhold_effects(uid, conversation):
                return
            # Late words refresh the Omi notes only. A template summary is the owner's choice, and may hold
            # their edits, so it stays. It then lacks the late words until they run the template again.
            keep_template = bool(late_rebuild(conversation.id)) and any(r.content for r in conversation.apps_results)
            try:
                if not keep_template:
                    trigger_conversation_apps(
                        uid,
                        conversation,
                        is_reprocess=is_reprocess,
                        app_id=app_id,
                        explicit_app=explicit_app,
                        usage_attribution=app_usage_attribution,
                        language_code=language_code,
                        output_language_code=notes_language,
                        people=people,
                        replace_selected_result=user_reprocess,
                        first_party_only=first_party_only and not app_id,
                    )
            except ExplicitAppSelectionFailedError as error:
                # Fail closed without stranding the bundle: the write-back below still
                # persists apps_results exactly as it does today (opt-in clears a stale
                # selection). The error is re-raised after the bundle so the boundary returns a real
                # failure instead of success-with-notes (SCA-359).
                explicit_selection_failures.append(error)
            yield
            # Persist app output after the canonical conversation write.
            app_updates = {
                'apps_results': [result.dict() for result in conversation.apps_results],
                'suggested_summarization_apps': conversation.suggested_summarization_apps,
            }
            conversations_db.update_conversation(uid, conversation.id, app_updates)
            if explicit_reprocess:
                if explicit_selection_failures:
                    # A typed provider failure can replay the request. Leave the
                    # derived effects for the attempt that actually gets a summary.
                    return
                if insights_gained > 0:
                    record_usage(uid, insights_gained=insights_gained)
            # Deferred finalization and smart-merge survivor refresh each own their indexing checkpoint.
            if not defer_derived_effects and smart_merge_refresh is None and not is_server_minimum(conversation):
                submit_when_permanent(save_structured_vector, uid, conversation)
            effects_transcript = (
                derived_effects_transcript_digest(conversation.transcript_segments) if is_reprocess else None
            )
            # A user trying another template on an unchanged transcript asked for a
            # different summary, not for new memories, a task rewrite or goal
            # progress: those already stand for this exact transcript.
            template_only = (
                user_reprocess
                and bool(app_id)
                and derived_effects_transcript_sha256 is not None
                and derived_effects_transcript_sha256 == effects_transcript
            )
            # A selected template that failed must never rewrite the user's tasks
            # or count goal progress again; the user will retry the template.
            app_failed = bool(explicit_selection_failures)
            if template_only:
                logger.info(
                    'template-only reprocess: keeping derived effects uid=%s conversation=%s', uid, conversation.id
                )
            memories_ran = False
            owed = not template_only
            if owed and defer_memory_extraction and memory_deferred_observer is not None:
                memory_deferred_observer()  # the caller runs memory extraction as its own stage and owes it now
            if owed and not defer_memory_extraction:
                # Canonical source replacement is universal and intentionally
                # fail-closed. Do not hide a retryable apply/store failure in an
                # unobserved future while reporting finalization as successful.
                yield
                try:
                    # A durable background caller may let inline memory extraction try Flex first.
                    with memory_flex() if memory_flex is not None else nullcontext():
                        _extract_memories(uid, conversation, **live_kwargs)
                except ConversationEffectFenced as error:
                    if not effect_kwargs:
                        return  # Deleted while its memories were being made; none was stored.
                    raise SyncConversationPersistenceFenced(str(error)) from error
                memories_ran = True
            if template_only or app_failed:
                pass
            elif is_reprocess:
                # Same fail-closed idea as memory source replacement: a transient
                # destructive-op fence must be observable on the sync reprocess
                # path instead of disappearing into postprocess_executor.
                _save_action_items(uid, conversation, people, trigger, automatic_retry=automatic_retry)
                if memories_ran and effects_transcript is not None:
                    # Both sources were re-derived from this transcript: a later
                    # template-only reprocess can keep them.
                    conversations_db.update_conversation(
                        uid, conversation.id, {DERIVED_EFFECTS_TRANSCRIPT_FIELD: effects_transcript}
                    )
            elif finalization_fence is not None:
                if payload.get(finalization_tasks.PENDING_JOB):
                    _save_action_items(uid, conversation, people, trigger, finalization_job_id=finalization_fence[0])
            else:
                submit_when_permanent(_save_action_items, uid, conversation, people, trigger)
            if not (template_only or app_failed):
                submit_when_permanent(update_goal_progress, uid, conversation, **live_kwargs)
            # Daily backend-owned AI profile refresh: no-op unless stale, bounded per process.
            ai_profile_refresh.schedule_refresh(uid, **effect_kwargs)
        yield
        # Recovery preserves admitted audio ids instead of rebuilding old chunks.
        capture_audio = not is_recovery_trigger(trigger) and not v3_policy.flag(conversation, 'v3_derived')
        if not is_reprocess and conversation.private_cloud_sync_enabled and capture_audio:
            try:
                files_payload = (
                    warm(uid, conversation.id, 'completion')
                    if read_mode() == 'serve'
                    else conversations_db.rebuild_playback_list(uid, conversation.id, caller='process_conversation')
                )
                if files_payload:
                    conversation.audio_files = [AudioFile.model_validate(file) for file in files_payload]
                    precache_conversation_audio(uid, conversation.id, files_payload)
                    if is_audio_merge_dispatch_enabled():
                        enqueue_conversation_artifact_build(
                            uid,
                            conversation.id,
                            compute_audio_files_fingerprint(files_payload),
                            caller='process_conversation',
                        )
            except Exception as e:
                logger.error(f"Error creating audio files: {e}")

        # Update folder conversation count after conversation is saved
        if assigned_folder_id:
            folders_db.update_folder_conversation_count(uid, assigned_folder_id)

        if not is_reprocess:

            @no_provider_call  # the user's webhook: never holds the summary permit's drain (SCA-3508)
            def _run_webhook():
                asyncio.run(conversation_created_webhook(uid, conversation))

            submit_when_permanent(_run_webhook)

            @no_provider_call
            def _wake_agents():
                announce_conversation_ready(uid, conversation)

            if not v3_policy.flag(conversation, 'v3_derived'):  # v3/created.py does it, once its notes are settled.
                submit_when_permanent(_wake_agents)

    if defer_derived_effects:
        if derived_effects_observer is not None:
            derived_effects_observer(inline_steps(derived_effects_steps))
        return conversation
    yield from derived_effects_steps()
    yield
    if explicit_selection_failures:
        # Same contract the structured-summary boundary already enforces: a failed
        # processing step is a real error, never a 200 whose payload quietly
        # substitutes first-party notes for the selected app's summary (SCA-359).
        failure = explicit_selection_failures[0]
        raise conversation_processing_http_exception(
            failure.__cause__ or failure,
            route='conversation_processing/app_result',
            empty_app_result=failure.empty_result,
            conversation_id=conversation.id,
        ) from failure
    complete_explicit(uid, conversation, trigger)
    logger.info(f'process_conversation completed conversation.id= {conversation.id}')
    return conversation


@wraps(_process_conversation_steps)
def _scoped_processing_steps(uid, language_code, conversation, *args, **kwargs):
    with funded_processing.processing_usage_scope(uid), spelling_context(), scoped_conversation(
        uid, conversation
    ), idle_dispatch_scope(uid, conversation), generation_disclosure.processing_pass():
        try:
            return (yield from _process_conversation_steps(uid, language_code, conversation, *args, **kwargs))
        except SummaryCapReached:
            if not v3_service.models.active() or v3_service.models.foreground():
                raise
            # The summary lease owner settles failed results under its revision fence.
            return conversation.model_copy(update={'status': ConversationStatus.failed})


@v3_service.recording_short_path
@_preserve_capture_on_budget_denial
@wraps(_process_conversation_steps, assigned=('__module__', '__doc__', '__annotations__'))
def process_conversation(*args, **kwargs):
    return run_inline(_scoped_processing_steps(*args, **kwargs))


def retrieve_in_progress_conversation(uid: str) -> Optional[Dict[str, Any]]:
    conversation_id = redis_db.get_in_progress_conversation_id(uid)
    existing: Optional[Dict[str, Any]] = None

    if conversation_id:
        existing = conversations_db.get_conversation(
            uid, conversation_id, read_site=FirestoreReadSite.PROCESS_CONVERSATION_RETRIEVE_IN_PROGRESS
        )
        if existing and existing['status'] != 'in_progress':
            existing = None

    if not existing:
        existing = conversations_db.get_in_progress_conversation(uid)
    # A delete writes its marker before the row says so. Speech added there would go with it.
    if existing and (deleted_ids(uid, (existing['id'],)) or not generation_disclosure.can_resume(uid, existing)):
        return None
    return existing

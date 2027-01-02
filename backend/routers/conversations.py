"""HTTP surface for /v1/conversations: CRUD, merge, visibility, search, photos
and per-conversation action items.

Routes stay policy-only -- auth, request shaping, generated-compute admission --
while encryption, visibility and revision fencing live in database/conversations;
a second copy of those codecs here would bypass the at-rest protection.
"""

from utils.generated_compute import require_generated_compute, generated_compute_allowed, generated_compute_scope
import asyncio
import base64
import contextvars
import json
import os
import re
import time
from concurrent.futures import Future, wait
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from threading import Lock

from cachetools import TTLCache
from google.api_core.exceptions import GoogleAPICallError, RetryError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, BackgroundTasks, Header
from typing import Annotated, Any, Callable, Dict, List, Literal, Optional, cast
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import database.conversation_scan as conversation_scan_db
import database.conversations as conversations_db
import database.hidden_noise_counts as hidden_noise_counts_db
import database._client as db_client_module
import database.action_items as action_items_db
import database.redis_db as redis_db
from database import processing_attention as attention_db
from database import recording_writes
from database.account_deletion_marker import account_deletion_blocks_user_work
import database.users as users_db
from utils.unsourced_reminders import cancel_unsourced_reminders, unsourced
from utils.agent_capabilities.errors import TRANSCRIPT_EDIT_HTTP_ERRORS
from database import conversation_tombstones, home_visibility_index, speaker_assignment_access
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversation_disclosure import disclose
from database.conversation_merge_policy import source_has_merge_receipt
from database.conversation_markers import deleted_ids
from database.conversations_v3_fence import ProcessingPersistenceFenced
from database.legal_holds import (
    DestructiveGateTakeover,
    DestructiveOperationInProgress,
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
    assert_account_deletion_permitted,
    destructive_operation_gate,
)
from utils.other.account_gate_http import account_gate_busy_http_exception
from utils.review_projection import retry_user_segment_vectors
from database.firestore_read_metrics import FirestoreReadSite
from database.transcript_pointer import MultipartTranscriptUnreadable
from database.firestore_transaction_retry import is_transaction_retry_failure
from utils.client_device import delete_was_tapped
from utils.conversations import end_checkpoint, speaker_budget
from config import historical_tier
from config.firestore_read_levers import lever_enabled
from config.refactor_modes import default_on
from config import reliability_experiments
from config import play_billing as play_billing_config
from utils.conversations import historical_projection, home_step, transcribing_hold, transcript_preview, wider_delete
from utils.conversations.list_filters import aware_datetime, reject_oversized_filter
from database.vector_db import (
    delete_action_item_vector,
    delete_action_item_vectors_batch,
    delete_vector,
    delete_transcript_chunk_vectors,
)
import database.vector_db as vector_db
from config.playback_index import read_mode as playback_index_read_mode
from utils.sync.playback_index_demand import derive_on_open
from utils.other.storage import (
    delete_privacy_conversation_audio,
    delete_owner_prompt_embedding_cache,
    get_app_thumbnail_url,
)
from utils.screen_frames.store import delete_conversation_screen_frames
from utils.log_sanitizer import sanitize
from models.calendar_context import CalendarMeetingContext
from utils.free_tier_processing_policy import client_summaries_at_cap_enabled
from models.client_processing import PROJECTION_FAMILY_FIELDS, ClientProcessing
from models.finalization_owner import python_owns_finalization
from models.conversation import (
    ProcessConversationRequest,
    BulkAssignSegmentsRequest,
    CalendarEventLink,
    Conversation,
    ConversationAnalytics,
    ConversationListRow,
    ConversationFinalizationStatusResponse,
    ConversationMutationResponse,
    CreateConversationResponse,
    DeleteActionItemRequest,
    MergeConversationsRequest,
    MergeConversationsResponse,
    MergeJobStatusResponse,
    SearchRequest,
    SetConversationActionItemsStateRequest,
    SetConversationEventsStateRequest,
    SharedConversationResponse,
    TestPromptRequest,
    TranscriptMatchSnippet,
    UpdateActionItemDescriptionRequest,
    UpdateSegmentTextRequest,
    UpdateSummaryRequest,
    project_shared_conversation,
)
from utils.sync.bridge_pending import hidden_from_default_detail
from utils.client_device import resolve_client_device_from_request
from utils.conversations.factory import deserialize_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.processing_retry import ProcessingNotCompleted
from routers import conversation_retry
from utils.conversations.reprocess_contract import DERIVED_EFFECTS_TRANSCRIPT_FIELD, FIRST_PARTY_SUMMARY_SOURCE
from utils.conversations.analytics import build_conversation_analytics
from utils.conversations.render import (
    present_generated_note_sections,
    present_shared_note,
    redact_conversations_for_list,
    redact_legacy_live_recap_sections,
)
from utils.conversations.onopen_translation import translate_open_page
from utils.conversations.mcp_transcript_search import (
    attach_match_snippets_to_conversations,
    merge_typesense_page_with_transcript_hits,
    search_transcript_conversation_ids,
)
from models.conversation_enums import ConversationStatus, ConversationVisibility
from utils.conversations import media_disclosure, search_disclosure
from utils.conversations.outgoing import ask_again_if_unread
from utils.conversations.retry_unreadable import retry_if_unreadable
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from models.conversation_photo import ConversationPhoto
from models.geolocation import Geolocation
from models.app import App
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, WrapValidator
from pydantic_core import PydanticOmit
from models.transcript_segment import TranscriptSegment
from models.other import Person
from models.shared import StatusResponse

from utils.conversations.projection_payload import (
    client_processing_mutation,
    projection_provenance_for_log as _projection_provenance_for_log,
)
from utils.conversations.process_conversation import (
    AppUsageAttribution,
    DerivedEffectsDisposition,
    process_conversation,
    retrieve_in_progress_conversation,
)
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.v3 import Conflict as V3Conflict, models as v3_models
from utils.conversations import share_email
from utils.conversations.meeting_receipt import record_finalized_meeting_receipt
from utils.integration_telemetry import emit_posthog_event
from utils.executors import (
    conversation_list_executor,
    db_executor,
    llm_executor,
    postprocess_executor,
    run_blocking,
    start_background_task,
    submit_with_context,
)
from utils.memory.memory_service import MemoryService
from utils.home_feed.windows_retention import OMI_WINDOWS_RETENTION_GUARD_TOTAL, is_legacy_retention_sweep
from utils.metrics import OMI_CONVERSATION_LIST_PAGES_TOTAL, record_lazy_desktop_deferral
from utils.memory.retraction_scope import retraction_can_be_skipped
from utils.memory.canonical_memory_adapter import ConversationReplacementConflictError
from utils import byok
from utils.cloud_tasks import is_listen_finalization_dispatch_enabled
from utils.conversations.deletion_batch_purge import (
    accepts_conversation_deletes,
    deferred_batch_purges,
    settle_interrupted_delete,
)
from utils.conversations.search import (
    ConversationSearchUnavailableError,
    clamp_conversation_search_pagination,
    parse_search_date_range,
    conversation_matches_date_range,
    conversation_matches_speaker,
    browse_conversations_by_speaker,
    parse_exact_conversation_reference,
    search_conversations,
)
from utils.llm.conversation_processing import SummaryProviderError, generate_summary_with_prompt, stream_app_result
from utils.llm.output_language import capture_output_language
from utils.llm.gateway_error_contract import (
    BYOK_INVALID_KEY_ERROR_DETAIL,
    BYOK_QUOTA_ERROR_DETAIL,
    BYOK_RATE_LIMIT_ERROR_DETAIL,
    reprocess_not_completed_http_exception,
    reprocess_request_budget_http_exception,
)
from utils.speaker_assignment_teaching import commit_manual_assignment
from utils.ignored_voice_markers import record_exclusion_markers, retire_exclusion_markers
from utils.speaker_learning_jobs import schedule_reprocessed_learning
from utils.speech_profile_deletion import has_voice_samples_taught_from
from utils.observability.speaker_edits import observe_edit
from utils.observability.speaker_identification import speaker_assignment as _speaker_assignment
from utils.other import endpoints as auth
from utils.other.request_deadline import (
    REPROCESS_REQUEST_BUDGET_SECONDS,
    RequestDeadlineExceeded,
    reset_request_deadline,
    set_request_deadline,
)
from utils.other.storage import conversation_recording_exists
from utils.app_integrations import trigger_external_integrations
from utils.request_validation import NonNegativeOffset, PositiveLimit
from utils.journey_metrics_contract import resolve_client_kind
from utils.other import object_lake
from utils.product_metrics import extract_app_build, record_product_event
from utils.product_telemetry import emit_product_event
from services.conversation_frame_evidence import delete_conversation_and_frame_evidence
from utils.other.list_budget import (
    CONVERSATION_SEARCH_READ_BUDGET_SECONDS,
    ListReadBudget,
    ListReadBudgetExhausted,
    OMI_LIST_TRUNCATED_HEADER,
    OMI_LIST_TRUNCATED_VALUE,
    REQUEST_STARTED_MONOTONIC_STATE_KEY,
    finish_list_budget,
    indexed_list_reads_enabled,
    list_read_budget_for_request,
    resolve_list_read_max_documents,
    resolve_list_read_budget_seconds,
)
from utils.other.raise_site import raise_site_of, serialized_detail_bytes, tag_raise_site
from utils.conversations.calendar_linking import (
    get_overlapping_calendar_event,
    remove_conversation_link_from_calendar_event,
    write_conversation_link_to_calendar_event,
)
from utils.conversations.calendar_utils import extract_attendees, parse_event_times
from utils.retrieval.tools.calendar_tools import get_google_calendar_event
from utils.retrieval.tools.google_utils import refresh_google_token
from utils.conversations.location import resolve_geolocation
from utils.conversations.transcript_hash import transcript_sha256_for_binding
from utils.observability import transcript_omissions
from utils.observability.fallback import record_fallback
from utils.conversations import history_gate, paid_lock_recovery
from utils.conversations import enrichment_owed_log
import logging

logger = logging.getLogger(__name__)

CONVERSATION_SEARCH_FINISH_SECONDS = 0.1
CONVERSATION_SEARCH_503_EVENT = 'conversation_search_503'
CONVERSATION_SEARCH_503_RAISE_SITE = 'conversation_search_typesense_unavailable'
CONVERSATION_SEARCH_BUDGET_RAISE_SITE = 'conversation_search_request_budget_exhausted'

from config.llm_spend import background_outline_flex_enabled, pinecone_enabled, v3_summary_first_open_gating_enabled
from config.conversations_v3 import (
    conversations_v3_enabled,
    live_recap_enabled,
    released_audio_purge_paused,
    v3_intake_held_out,
)
from config.app_channel import APP_CHANNEL_HEADER, app_channel
from utils.conversations import beta_client_marker
from models.conversation import ConversationsLiveResponse
from utils.conversations.v3 import audio as v3_audio, client_capability as v3_client_capability, summary as v3_summary
from utils.conversations.v3 import live as v3_live, manual_cuts as v3_manual_cuts, policy as v3_policy
from utils.conversations.v3 import end_requests as v3_end_requests
from utils.conversations.v3 import end_title as v3_end_title
from utils.conversations.v3 import metrics as v3_metrics, summary_wake as v3_summary_wake
from utils.conversations.v3 import end_answer as v3_end_answer
from utils.conversations.v3 import end_record as v3_end_record
from utils.conversations.v3 import capture_device as v3_capture_device
from utils.conversations.v3 import pending_audio as v3_pending_audio
from utils.conversations.v3 import first_open as v3_first_open, unopened as v3_unopened
from utils.conversations.v3 import service as v3_service
from utils.conversations.v3 import sync_repeats as v3_sync_repeats
from utils.conversations.v3 import triggers as v3_triggers
from utils.conversations.v3.finish import finish_live_window
from database import conversations_v3_live, conversations_v3_processing, early_name_budget
from utils.conversations import list_page_headers, list_telemetry

router = APIRouter()


@router.get('/v1/conversations/live', response_model=ConversationsLiveResponse, response_model_exclude_unset=True)
def get_live_conversation(
    uid: str = Depends(auth.get_current_user_uid), channel: Optional[str] = Header(None, alias=APP_CHANNEL_HEADER)
):
    if app_channel(channel) == 'beta':
        beta_client_marker.note_client_seen(uid)
    # Only v3-capable builds call this route, on any channel: that call is what stage all admits.
    v3_client_capability.note_capable(uid)
    return _live_response(uid)


@router.get(
    '/v1/conversations/live/preview', response_model=ConversationsLiveResponse, response_model_exclude_unset=True
)
def get_live_preview(uid: str = Depends(auth.get_current_user_uid_readonly)):
    if not early_name_budget.allow_poll():
        return {'v3': False, 'conversation': None}
    return _live_response(uid)


def _live_response(uid):
    enabled = conversations_v3_enabled(uid)
    if not enabled:
        return {'v3': False, 'conversation': None}
    now = datetime.now(timezone.utc)
    row, complete = conversations_v3_live.live_window_lookup(
        uid, now=now, max_idle=v3_live.MAX_IDLE, pick=v3_live.active
    )
    if row is None and v3_intake_held_out(uid):
        # Holdout (SCA-2918): an existing active window is still served; only a complete lookup proves
        # there is none, and then the owner's new captures are legacy. A capped one keeps v3.
        if complete:
            return {'v3': False, 'conversation': None}
        record_fallback(
            component='feature_flags',
            from_mode='v3_holdout',
            to_mode='v3_live',
            reason='lookup_cap',
            outcome='degraded',
        )
    compact = (
        {
            key: row[key]
            for key in ('id', 'structured', 'started_at', 'created_at', 'status', 'tile_state')
            if key in row
        }
        if row
        else None
    )
    if compact is not None:
        compact['finished_at'] = row.get('finished_at')
        if row.get('is_locked'):
            compact['is_locked'] = True
        elif isinstance(row.get('v3_recording_ids'), list):
            # Identifiers only, from the authenticated owner's existing live-window read.
            compact['v3_recording_ids'] = [
                rid for rid in row['v3_recording_ids'][-8:] if isinstance(rid, str) and rid and '/' not in rid
            ]
        if not row.get('is_locked') and reliability_experiments.any_enabled(
            uid, 'end_button_by_device', 'instant_live_text', 'vendor_recognizer_on_opened_app'
        ):
            # Experiments end_button_by_device, instant_live_text and vendor_recognizer_on_opened_app: the
            # app install behind the latest speech, for the owner's phone. With all off the field is not served.
            device = v3_capture_device.served(row)
            if device:
                compact[v3_capture_device.FIELD] = device
    if compact and 'structured' in compact:
        compact['structured'] = {
            key: compact['structured'][key] for key in ('title', 'emoji') if key in compact['structured']
        }
        if overview := conversations_v3_live.early_overview(uid, row):
            compact['structured']['overview'] = overview
    return {'v3': True, 'conversation': compact}


class _PaidLockRecoveryUnavailable(HTTPException):
    def __init__(self):
        super().__init__(status_code=503, detail="Saved conversation access could not be restored. Please retry.")


def _heal_locked_conversations_if_eligible(uid: str, conversations: List[Dict[str, Any]]) -> None:
    try:
        paid_lock_recovery.heal_conversations(uid, conversations)
    except paid_lock_recovery.RecoveryUnavailable as error:
        raise _PaidLockRecoveryUnavailable() from error


def _get_valid_conversation_by_id(
    uid: str,
    conversation_id: str,
    *,
    follow_sync_bridge: bool = False,
    summary_wait: bool = False,
    allow_recording: bool = False,
    allow_hidden_history: bool = False,
) -> dict:
    conversation = conversations_db.get_conversation(
        uid, conversation_id, read_site=FirestoreReadSite.CONVERSATIONS_VALID_BY_ID
    )
    conversation = _validate_conversation_access(
        uid,
        conversation_id,
        conversation,
        follow_sync_bridge=follow_sync_bridge,
        allow_recording=allow_recording,
        allow_hidden_history=allow_hidden_history,
    )
    if follow_sync_bridge:
        card = read_card(uid, conversation['id'], conversation, detail=not summary_wait).view
        if card is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if card is not conversation:
            _assert_detail_visible(conversation, None)
            return card
    return conversation


def _validate_conversation_access(
    uid: str,
    conversation_id: str,
    conversation: dict | None,
    *,
    follow_sync_bridge: bool,
    allow_recording: bool = False,
    allow_hidden_history: bool = False,
) -> dict:
    if conversation is None or is_pre_pairing_quarantined(conversation):
        raise HTTPException(status_code=404, detail="Conversation not found")

    if conversations_db.is_soft_deleted(conversation):
        if not follow_sync_bridge or not conversation.get('sync_merged_into'):
            raise HTTPException(status_code=404, detail="Conversation not found")
        conversation = conversations_db.get_sync_redirected_conversation(
            uid, conversation_id, read_site=FirestoreReadSite.CONVERSATIONS_VALID_BY_ID
        )
        if not conversation or conversations_db.is_soft_deleted(conversation):
            raise HTTPException(status_code=404, detail="Conversation not found")

    # Finalization can return a source on a retry, including after losing the admission race.
    if conversation.get('recording') and not allow_recording:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not follow_sync_bridge:
        _require_shareable_conversation(uid, conversation_id)
    with retry_if_unreadable('conversation_visibility'):
        visible = (
            media_disclosure.is_visible(uid, conversation.get('id'), conversation, strict=True)
            if follow_sync_bridge
            else media_disclosure.is_visible(uid, conversation.get('id', conversation_id), conversation, marked=False)
        )
    if not visible:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # A reduced transcript is output-only and cannot authorize a new projection.
    with retry_if_unreadable('recording_claims'):
        if allow_recording and disclose(uid, conversation, capture=True, strict=True).row is not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")
    _heal_locked_conversations_if_eligible(uid, [conversation])
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")
    # Finalization (allow_recording) is work on the stored row, not a read of the owner's history.
    if not allow_recording and not allow_hidden_history:
        history_gate.require_readable(uid, conversation)

    return conversation


def read_card(
    uid: str, cid: str, row: dict, *, owner: bool = True, detail: bool = False, for_notes: bool = False
) -> media_disclosure.CardRead:
    """An unreadable card returns a retryable 503. Only detail, the public link and owner notes opt in."""
    with retry_if_unreadable('card_sources'):
        return media_disclosure.read_card(uid, cid, row, owner=owner, allow_claimed_sources=detail, for_notes=for_notes)


def cut_view(card: media_disclosure.CardRead) -> dict | None:
    """What the owner still sees of a card they deleted a piece of, else None. 404 where a detail read is one."""
    if card.view is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return card.view if card.cut else None


def _speaker_assignment_kind(assignment: str) -> str:
    return 'person' if assignment.startswith('person:') else assignment


def _emit_speaker_identity_confirmed(
    *,
    uid: str,
    conversation_id: str,
    scope: str,
    before: List[str],
    after: List[str],
) -> None:
    if not after:
        return
    assignment_kinds = [_speaker_assignment_kind(value) for value in after]
    properties = {
        'conversation_id': conversation_id,
        'confirmation': 'accepted' if before == after else 'corrected',
        'assignment': assignment_kinds[0] if len(set(assignment_kinds)) == 1 else 'mixed',
        'scope': scope,
        'affected_segment_count': len(after),
    }
    if len(set(after)) == 1 and assignment_kinds[0] == 'person':
        properties['assignment_id'] = after[0]
    emit_product_event(
        uid=uid,
        event='Speaker Identity Confirmed',
        properties=properties,
    )


def _assert_detail_request(conversation: dict, source: str | None, include_discarded: bool | None) -> None:
    if source is not None:
        if source != 'omi':
            raise HTTPException(
                status_code=400, detail="Only source=omi is supported for provenance-constrained detail reads"
            )
        if conversation.get('source') != 'omi':
            raise HTTPException(status_code=404, detail="Conversation not found")
    _assert_detail_visible(conversation, include_discarded)


def _assert_detail_visible(conversation: dict, include_discarded: bool | None) -> None:
    # Omitted keeps the historical detail default (show a stored discard).
    # Noise and pending live bridges require explicit archive opt-in.
    show_discarded = True if include_discarded is None else include_discarded
    if hidden_from_default_detail(conversation) and include_discarded is not True:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not conversations_db.is_visible_conversation(conversation, include_discarded=show_discarded, presentation=True):
        raise HTTPException(status_code=404, detail="Conversation not found")


def _enrich_deferred_conversation(uid: str, conversation: dict, *, include_discarded: bool | None = None) -> dict:
    """First open of a lazily-deferred desktop conversation. The LLM enrichment (summary, action
    items, memories, embeddings, app results) takes ~10s, so we run it in the BACKGROUND and return
    the conversation immediately: the client gets an instant open (transcript already present) and
    polls until `status` flips to `completed`. The `deferred` flag is cleared atomically with the
    admission-lease renewal so the stale-processing sweep cannot terminalize the row between clear
    and first heartbeat. On enrichment failure the flag is re-armed and status reset to completed
    so the next open retries cleanly instead of spinning."""
    conversation_id = conversation.get('id')
    admitted_at = datetime.now(timezone.utc)

    def _current_detail() -> dict:
        current = _get_valid_conversation_by_id(uid, conversation_id, follow_sync_bridge=True)
        _assert_detail_visible(current, include_discarded)
        return current

    try:
        from database.conversation_idle_policy import idle_open_available

        idle_first = idle_open_available(conversation, conversation_id)
        if idle_first:
            from database.conversation_finalization_jobs import reacquire_deferred_processing

            reacquired = reacquire_deferred_processing(
                uid, conversation_id, admitted_at=admitted_at, idle_first_open=True
            )
        else:
            reacquired = lifecycle_service.reacquire_deferred_processing(uid, conversation_id, admitted_at)
    except Exception as e:
        logger.error(f"lazy enrich reacquire failed uid={uid} conv={conversation_id}: {e}")
        # A reacquire that RAISED is a broken dependency, not a lost fence.
        # `deferred=True` doubles as the concurrency fence and clients poll
        # during enrichment, so a merged label would bury this in benign polls.
        record_lazy_desktop_deferral(event='enrich_reacquire_error')
        return conversation
    if not reacquired:
        # Another opener can already be enriching this row. Read its state
        # before replying so a stale completed snapshot cannot stop polling.
        record_lazy_desktop_deferral(event='enrich_lost_ownership')
        return _current_detail()

    submission_accepted: Future[bool] = Future()

    def _run_enrichment():
        if not submission_accepted.result():
            return
        # Counted here, not before the submit: a rejected submit (shut-down
        # pool during a deploy) would otherwise leave a start with no terminal.
        record_lazy_desktop_deferral(event='enrich_started')
        persisted = []
        try:
            conv_obj = deserialize_conversation(conversation)
            conv_obj.deferred = False
            conv_obj.status = ConversationStatus.processing
            with lifecycle_service.processing_admission_guard(uid, conversation_id, rollback_on_failure=False):
                enriched = process_conversation(
                    uid,
                    conv_obj.language or 'en',
                    conv_obj,
                    app_usage_attribution=AppUsageAttribution.NON_USER_REPROCESS,
                    trigger=ProcessingTrigger.FIRST_OPEN,
                    **(
                        {'idle_first_open_at': admitted_at, 'persistence_observer': persisted.append}
                        if idle_first
                        else {}
                    ),
                )
            if idle_first and not any(persisted):
                raise RuntimeError('idle first-open enrichment was not persisted')
            # The enrichment itself succeeded here; count it now so a receipt
            # publish failure below is not misattributed to enrichment and does
            # not skew the stored-vs-enrich_complete reconciliation.
            record_lazy_desktop_deferral(event='enrich_complete')
            # Deferred desktop meetings must publish their exact Chat receipt
            # at the same terminal transition as ordinary finalization. The
            # initial lazy row deliberately skipped this adapter, so doing it
            # here closes the gap without waking Chat for processing rows.
            if enriched is not None:
                try:
                    record_finalized_meeting_receipt(uid, enriched)
                except Exception:
                    logger.exception('lazy enrich receipt publish failed uid=%s conv=%s', uid, conversation_id)
            logger.info(f"lazy enrich complete uid={uid} conv={conversation_id}")
        except Exception as e:
            logger.error(f"lazy enrich failed uid={uid} conv={conversation_id}: {e}")
            record_lazy_desktop_deferral(event='enrich_failed')
            if idle_first and any(persisted):
                return
            try:
                recovered = lifecycle_service.recover_deferred_processing_failure(
                    uid, conversation_id, **({'expected_idle_open_at': admitted_at} if idle_first else {})
                )
                if not recovered:
                    logger.warning(
                        'lazy enrich recovery lost ownership uid=%s conv=%s',
                        uid,
                        conversation_id,
                    )
            except Exception:
                logger.exception(
                    'lazy enrich recovery failed uid=%s conv=%s',
                    uid,
                    conversation_id,
                )

    recovery_lock = Lock()
    recovery_attempted = False

    def _recover_unstarted_enrichment(reason: str) -> None:
        nonlocal recovery_attempted
        with recovery_lock:
            if recovery_attempted:
                return
            recovery_attempted = True
            try:
                lifecycle_service.recover_deferred_processing_failure(
                    uid,
                    conversation_id,
                    **({'expected_idle_open_at': admitted_at} if idle_first else {'expected_admitted_at': admitted_at}),
                )
            except Exception as error:
                logger.error(
                    'unstarted lazy enrich recovery failed reason=%s error_type=%s', reason, type(error).__name__
                )

    def _on_enrichment_done(work: Future[None]) -> None:
        if work.cancelled():
            _recover_unstarted_enrichment('cancelled')

    try:
        work = submit_with_context(postprocess_executor, _run_enrichment)
    except Exception as error:
        # A pool can enqueue a callback and then fail to start a worker. The
        # rejected callback must never enrich after this claim is released.
        submission_accepted.set_result(False)
        logger.error('lazy enrich submission failed error_type=%s', type(error).__name__)
        _recover_unstarted_enrichment('rejected')
        return _current_detail()
    work.add_done_callback(_on_enrichment_done)
    if work.cancelled():
        submission_accepted.set_result(False)
        # Cancellation becomes visible before the executor runs its callbacks.
        _recover_unstarted_enrichment('cancelled')
        return _current_detail()
    # The claim may have reopened a completed/deferred row. Return the admitted
    # processing state so the client follows it through enrichment or retry.
    conversation['status'] = 'processing'
    conversation['deferred'] = False
    submission_accepted.set_result(True)
    return conversation


def _log_client_projection_rejected(reason: str, raw: Any) -> None:
    """Content-free reject log. Provenance may be missing or malformed."""
    try:
        model_id, runtime, device_class = _projection_provenance_for_log(raw)
        logger.warning(
            'client_processing rejected reason=%s model_id=%s runtime=%s device_class=%s',
            reason,
            model_id,
            runtime,
            device_class,
        )
    except Exception:
        logger.warning('client_processing rejected reason=%s', reason)


def _accepted_client_projection(raw: Any, segments: Any) -> Optional[ClientProcessing]:
    """Bind a client projection to the persisted transcript, or drop it.

    Schema failures and hash mismatch are not request errors: the conversation
    still finalizes under the funded processing policy. Warnings are content-free
    (reason plus provenance only — never transcript or body).
    """
    if raw is None or not client_summaries_at_cap_enabled():
        return None
    try:
        projection = ClientProcessing.model_validate(raw)
    except (TypeError, ValidationError, ValueError):
        _log_client_projection_rejected('schema_invalid', raw)
        return None
    # Stored rows only: every caller here binds against a persisted transcript.
    # `transcript_sha256_for_binding` returns None for a legacy row whose stored
    # identity is not canonical -- for those, a matching digest would not imply
    # matching rendered attribution, so the projection is dropped, not trusted.
    expected = transcript_sha256_for_binding(segments or [])
    if expected is None:
        _log_client_projection_rejected('stored_transcript_not_canonical', raw)
        return None
    if expected != projection.transcript_sha256:
        _log_client_projection_rejected('hash_mismatch', raw)
        return None
    return projection


def _drop_display_projection(conversation: Conversation) -> None:
    """Clear the in-memory projection after a transcript mutation invalidated storage.

    Consults ``PROJECTION_FAMILY_FIELDS`` rather than naming the field, so a
    sibling projection classified there is dropped here too without a code change.
    """
    for field in PROJECTION_FAMILY_FIELDS:
        setattr(conversation, field, None)


# Must match database.conversations.CLIENT_PROCESSING_BIND_REPORT_KEY.
# Local copy: this router is loaded under a stubbed database.conversations.
_CLIENT_PROCESSING_BIND_REPORT_KEY = '_client_processing_bind_report'


def _projection_bind_report() -> dict[str, bool]:
    return {'submitted_projection_bound': False}


def _carry_projection_bind_report(extra_updates: dict[str, Any]) -> dict[str, Any]:
    """Attach an out-parameter the transactional bind fills. Never persisted."""
    report = _projection_bind_report()
    extra_updates[_CLIENT_PROCESSING_BIND_REPORT_KEY] = report
    return report


def _echo_submitted_projection_if_bound(
    conversation: Conversation,
    client_projection: Optional[ClientProcessing],
    bind_report: dict[str, bool],
) -> Optional[ClientProcessing]:
    """Attach the submitted projection only when THIS transaction stored it.

    The bind report is the transaction's answer. A later request's projection
    on the document is not this request's, and a rejected candidate must not
    appear in the response.
    """
    if client_projection is not None and bind_report.get('submitted_projection_bound') is True:
        conversation.client_processing = client_projection
        return client_projection
    return None


def _bind_late_client_projection(uid: str, conversation: Conversation, raw: Any) -> Conversation:
    """Idempotency hit: bind a late projection to the stored transcript.

    Updates only ``client_processing``. Never touches ``structured``, never
    re-enters processing, never reprocesses. Invalid, mismatched, or missing
    projection: return the existing conversation unchanged (still not a 422).
    The write re-checks the digest against the transactional snapshot so a
    T2 segment update cannot resurrect a T1 projection.
    """
    if raw is None:
        return conversation
    bound = _accepted_client_projection(raw, getattr(conversation, 'transcript_segments', None))
    if bound is None:
        return conversation
    # Route-level hash is a fast drop. The write re-checks the stored
    # transcript inside the same transaction so a T2 segment update that
    # landed after this snapshot cannot resurrect a T1 projection.
    payload = client_processing_mutation(bound)
    if conversations_db.bind_client_processing(uid, conversation.id, payload):
        conversation.client_processing = bound
    return conversation


def _omit_invalid_row(site: transcript_omissions.Site):
    # Validate inside the existing response model after the storage window and cursor are fixed.
    # PydanticOmit drops just this list item without a refill or a second validation pass.
    def validate_row(row, validate):
        try:
            return validate(row)
        except ValidationError as error:
            transcript_omissions.record_invalid_row(site, error)
            raise PydanticOmit from None

    return WrapValidator(validate_row)


_home_row = _omit_invalid_row('home')
_compact_page = TypeAdapter(List[Annotated[ConversationListRow, _home_row]])


class ConversationSearchItem(Conversation):
    """Search hit: base conversation fields plus optional transcript match evidence."""

    match_snippets: List[TranscriptMatchSnippet] = []


class SearchConversationsResponse(BaseModel):
    items: List[Annotated[ConversationSearchItem, _omit_invalid_row('search')]]
    total_pages: int
    current_page: int
    per_page: int


class ConversationStatusResponse(BaseModel):
    status: str


class ConversationsCountResponse(BaseModel):
    count: int
    sources: List[str] | None = None


class HiddenNoiseDayCount(BaseModel):
    date: str
    count: int


class HiddenNoiseCountsResponse(BaseModel):
    tz: str
    start_date: datetime
    end_date: datetime
    days: List[HiddenNoiseDayCount]
    total: int
    truncated: bool


class ConversationRecordingResponse(BaseModel):
    has_recording: bool


class ConversationSuggestedAppsResponse(BaseModel):
    suggested_apps: List[App]
    conversation_id: str


class ConversationTestPromptResponse(BaseModel):
    summary: str


@router.post(
    "/v1/conversations",
    name="process_in_progress_conversation",
    response_model=CreateConversationResponse,
    responses={
        404: {'description': 'No in-progress conversation was found'},
        500: {
            'description': 'Conversation processing failed',
            'content': {
                'application/json': {
                    'schema': {
                        'type': 'object',
                        'required': ['detail'],
                        'properties': {'detail': {'type': 'string'}},
                    }
                }
            },
        },
        503: {
            'description': 'Transient provider failure; the in-progress conversation is recoverable and may be retried',
            'content': {
                'application/json': {
                    'schema': {
                        'type': 'object',
                        'required': ['detail'],
                        'properties': {
                            'detail': {
                                'type': 'object',
                                'required': ['code', 'message'],
                                'properties': {
                                    'code': {'type': 'string', 'enum': ['conversation_processing_retryable']},
                                    'message': {'type': 'string'},
                                },
                            }
                        },
                    }
                }
            },
        },
    },
    tags=['conversations'],
)
async def end_conversation_with_checkpoint(
    request: ProcessConversationRequest = None,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "conversations:create")),
    ended_at: Optional[str] = Header(None, alias=v3_manual_cuts.ENDED_AT_HEADER, include_in_schema=False),
    end_id: Optional[str] = Header(None, alias='X-Omi-End-Id', include_in_schema=False),
    lane: Optional[str] = Header(None, alias='X-Omi-End-Lane', include_in_schema=False),
    barrier: Optional[str] = Header(None, alias='X-Omi-End-Barrier', include_in_schema=False),
    response: Response = None,  # type: ignore[assignment]
    tapped_at: Optional[str] = Header(None, alias=v3_end_requests.TAPPED_AT_HEADER, include_in_schema=False),
):
    arrived_at = datetime.now(timezone.utc)  # before any wait below: the End request series start here
    checkpoint = None
    checkpoint_id = end_checkpoint.identifier(end_id)
    if checkpoint_id:
        logger.info(
            'event=end_checkpoint_request lane=%s barrier=%s',
            lane if lane in ('live', 'batch', 'pending', 'none') else 'unknown',
            barrier if barrier in ('pendant_marker', 'estimate', 'immediate') else 'unknown',
        )
    if checkpoint_id and lane in ('live', 'batch'):
        checkpoint = await end_checkpoint.wait(uid, checkpoint_id, lane)
    elif checkpoint_id and lane == 'pending':
        checkpoint = end_checkpoint.receipt('missing', None, None, 0)
    return await run_in_threadpool(
        process_in_progress_conversation, request, uid, ended_at, response, checkpoint, arrived_at, tapped_at
    )


def process_in_progress_conversation(
    request: Optional[ProcessConversationRequest] = None,
    uid: str = '',
    ended_at: Optional[str] = None,
    response: Response = None,  # type: ignore[assignment]
    checkpoint: Optional[dict] = None,
    arrived_at: Optional[datetime] = None,
    tapped_at: Optional[str] = None,
):
    # Every account, no experiment: when this End request arrived and the tap instant the app sent with it,
    # stored for the End series (utils/conversations/v3/end_requests.py): one bounded database write before
    # the rest of the End. Best effort; nothing below reads either.
    v3_end_requests.note(uid, arrived_at, v3_end_requests.tap(uid, tapped_at, arrived_at))
    # Experiment end_open_conversation: End also cuts the owner's v3 conversation, at the End time the app
    # sent in this header (else now), and wakes the builder at once, so it closes whatever the listening
    # session's recording below is doing. Off: the header is ignored and nothing is written.
    # Experiment live_words_cascade: the request may also carry the live words the phone was showing for the
    # conversation being ended (live_tail); they are kept with the cut for that conversation's summary and
    # nowhere else. A request without them stores its End exactly as before.
    live_tail = getattr(request, 'live_tail', None)
    end_time = v3_manual_cuts.parse_ended_at(ended_at)
    if checkpoint:
        end_time = v3_manual_cuts.cut_instant(end_time, datetime.now(timezone.utc))
    if live_tail is None:
        cut_id = v3_manual_cuts.record_end(uid, ended_at=end_time)
    else:
        cut_id = v3_manual_cuts.record_end(uid, ended_at=end_time, live_tail=live_tail)
    owner = (checkpoint or {}).get('conversation_id')
    # The cut above is stored; the app sends the same End again on a 503.
    with retry_if_unreadable('conversation_visibility'):
        conversation = (
            _get_valid_conversation_by_id(uid, owner, allow_recording=True)
            if owner
            else retrieve_in_progress_conversation(uid)
        )
    # Experiment end_open_conversation: with the End's live words go the recording attributes a conversation is
    # built with, so the builder can write the ended conversation before any stored text lands
    # (utils/conversations/v3/end_record.py). Off, or with no live words, nothing is written.
    v3_end_record.note_recording(uid, cut_id, conversation, live_tail)
    named = request.live_conversation_id if request else None
    if (
        conversation
        and named
        and named != conversation.get('id')
        and not conversation.get('recording')
        and conversations_v3_enabled(uid)
        and v3_intake_held_out(uid)
    ):
        # Held-out owner only (SCA-2918): a legacy row in progress beside an older v3 window. A Finish naming
        # the window closes exactly that window; the legacy row keeps recording. A miss runs the legacy Finish.
        # No experiment wake here: record_end stores no cut for a held-out owner, and the window cut
        # wakes its builder itself (finish._acknowledge enqueues the pending recording).
        finished = finish_live_window(uid, named, named_only=True)
        if finished is not None:
            if checkpoint:
                end_checkpoint.record_finalize(uid, conversation['id'], checkpoint, end_time)
            return finished
    if not conversation:
        response = finish_live_window(
            uid,
            request.live_conversation_id if request else None,
            allow_recording_fallback=request is None or request.finish_only_body,
        )
        # The baseline path wakes the builder itself when it cut the window (answered as writing); a second
        # wake at the same instant only collides with it. Every other answer leaves the wake to the experiment.
        if response is None or getattr(response.conversation, 'tile_state', None) != 'writing':
            v3_manual_cuts.wake(uid, cut_id)
        if response is not None:
            if checkpoint:
                end_checkpoint.record_finalize(uid, response.conversation.id, checkpoint, end_time)
            return v3_end_title.answer(uid, cut_id, response, live_tail, end_time)
        raise HTTPException(status_code=404, detail="Conversation in progress not found")
    if checkpoint:
        end_checkpoint.record_finalize(uid, conversation['id'], checkpoint, end_time)
    v3_manual_cuts.wake(uid, cut_id)

    if is_listen_finalization_dispatch_enabled() and not byok.has_byok_keys():
        # Resolve Redis exactly once, then use the same transactional outbox as
        # exact-ID finalization. A disconnected HTTP caller must not own the
        # only processing attempt. BYOK retains its request-scoped credentials.
        finalized = finalize_conversation(conversation['id'], request=request, uid=uid)
        # Experiment end_open_conversation: the listening session's own recording had nothing to process
        # (upload mode), but the cut above is stored. Answer with the conversation it ended, or mark the End
        # accepted when none has landed yet, instead of "this recording is still in progress". With no
        # stored cut (off, not on v3, or the store failed) this returns the baseline answer untouched.
        answered = v3_end_answer.answer(
            uid, cut_id, finalized, request.live_conversation_id if request else None, response=response
        )
        return v3_end_title.answer(uid, cut_id, answered, live_tail, v3_manual_cuts.parse_ended_at(ended_at))

    conversation = deserialize_conversation(conversation)

    client_projection = _accepted_client_projection(
        request.client_processing if request is not None else None,
        getattr(conversation, 'transcript_segments', None),
    )

    # Geolocation
    if conversation.geolocation:
        conversation.geolocation = resolve_geolocation(conversation.geolocation)
    else:
        geolocation = redis_db.get_cached_user_geolocation(uid)
        if geolocation:
            record_fallback(
                component='conversation_finalization',
                from_mode='conversation_snapshot',
                to_mode='redis_user_cache',
                reason='other',
                outcome='degraded',
                log=logger,
            )
            cached_geo = Geolocation.deserialize_safe(geolocation)
            if cached_geo:
                conversation.geolocation = resolve_geolocation(cached_geo)
            else:
                logger.warning('Skipping malformed cached user geolocation for uid=%s', uid)

    # Bind projection plus status in the admission CAS; failures retain in_progress.
    # Losing requests only late-bind to the latest digest, never structured output.
    extra_updates = client_processing_mutation(client_projection) if client_projection is not None else {}
    bind_report = _carry_projection_bind_report(extra_updates)
    bind_report['source_updated_at'] = conversation.updated_at
    admitted = lifecycle_service.admit_processing(uid, conversation.id, extra_updates=extra_updates)
    if not admitted:
        latest = _get_valid_conversation_by_id(uid, conversation.id, allow_recording=True)
        latest_conversation = deserialize_conversation(latest)
        # Losing the compare-and-swap still 200s, but must not silently drop a
        # valid projection. Hash-bind against the conversation actually stored
        # and write client_processing alone — never structured, never reprocess.
        latest_conversation = _bind_late_client_projection(
            uid,
            latest_conversation,
            request.client_processing if request is not None else None,
        )
        return CreateConversationResponse(conversation=latest_conversation, messages=[])

    # The admission CAS reports whether the submitted projection bound.
    # A follow-up read would race a later request's write and could strand
    # this row on processing if it raised before the guard.
    client_projection = _echo_submitted_projection_if_bound(conversation, client_projection, bind_report)

    current_in_progress_id = redis_db.get_in_progress_conversation_id(uid)
    if current_in_progress_id == conversation.id:
        redis_db.remove_in_progress_conversation_id(uid)

    conversation.status = ConversationStatus.processing
    persisted = False
    derived_effects_disposition = DerivedEffectsDisposition.RUN

    def record_persistence(current: bool) -> None:
        nonlocal persisted
        persisted = current

    def record_derived_effects_disposition(current: DerivedEffectsDisposition) -> None:
        nonlocal derived_effects_disposition
        derived_effects_disposition = current

    conversation_id = conversation.id
    geolocation = conversation.geolocation

    def read_claimed_source() -> tuple[Conversation, bool]:
        latest = _get_valid_conversation_by_id(uid, conversation_id, allow_recording=True)
        row = deserialize_conversation(latest)
        owned = (
            row.status == ConversationStatus.processing and not row.discarded and not latest.get('finalization_job_id')
        )
        return row, owned

    # An inline request (including BYOK) has no durable job. Keep any re-read
    # inside the rollback guard so a failure leaves Finish retryable.
    with lifecycle_service.processing_admission_guard(uid, conversation_id), speaker_budget.path('end'):
        if bind_report.get('source_changed'):
            conversation, owned = read_claimed_source()
            if not owned:
                return CreateConversationResponse(conversation=conversation, messages=[])
            client_projection = None  # The current row already carries any still-bound projection.
        for attempt in range(2):
            conversation.geolocation = geolocation
            if request and request.calendar_meeting_context:
                conversation.external_data = {
                    **(conversation.external_data or {}),
                    'calendar_meeting_context': request.calendar_meeting_context.model_dump(),
                }
            revision = conversation.sync_content_revision or 0
            derived_effects_disposition = DerivedEffectsDisposition.RUN
            conversation = process_conversation(
                uid,
                conversation.language,
                conversation,
                persistence_observer=record_persistence,
                derived_effects_disposition_observer=record_derived_effects_disposition,
                client_projection=client_projection,
                trigger=ProcessingTrigger.CLIENT_FINALIZE,
            )
            if persisted:
                break
            conversation, owned = read_claimed_source()
            if not owned or (conversation.sync_content_revision or 0) <= revision:
                return CreateConversationResponse(conversation=conversation, messages=[])
            if attempt:
                raise HTTPException(status_code=503, detail='Transcript is still arriving. Please retry Finish.')
            client_projection = None
    # A terminal free-tier minimum persists successfully but must not fan out
    # apps/webhooks — the same decision the durable finalizer already honours
    # via derived_effects_disposition_observer (section 1.7). The conversation
    # itself still returns to the client; this suppresses derived effects only.
    if derived_effects_disposition == DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS:
        return CreateConversationResponse(conversation=conversation, messages=[])
    messages = asyncio.run(trigger_external_integrations(uid, conversation))

    return CreateConversationResponse(conversation=conversation, messages=messages)


@router.post(
    '/v1/conversations/{conversation_id}/finalize', response_model=CreateConversationResponse, tags=['conversations']
)
def finalize_conversation(
    conversation_id: str,
    request: ProcessConversationRequest = None,
    http_request: Request = None,  # type: ignore[assignment]
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "conversations:create")),
):
    """Finalize exactly one backend conversation.

    Unlike POST /v1/conversations, this does not operate on the user's Redis
    "current in-progress" pointer, so desktop retry/rotation cannot accidentally
    finalize a newer recording.
    """
    if http_request is not None:
        # A client's own finalize request (the End route's inner call passes no request and noted already).
        v3_end_requests.note(uid)
    conversation = _get_valid_conversation_by_id(uid, conversation_id, allow_recording=True)
    conversation = deserialize_conversation(conversation)

    if conversation.status != ConversationStatus.in_progress:
        # Section 1.7 (c): a later projection overwrites projection fields only.
        # A slow device finishing local inference after the first finalize is
        # the normal case — hash-bind against the stored transcript and persist
        # client_processing alone. Never rewrite structured, never re-enter
        # processing, never reprocess. Mismatch / invalid: drop, still 200.
        conversation = _bind_late_client_projection(
            uid,
            conversation,
            request.client_processing if request is not None else None,
        )
        return CreateConversationResponse(conversation=conversation, messages=[])

    extra_updates = {}
    if request and request.calendar_meeting_context:
        if not conversation.external_data:
            conversation.external_data = {}
        conversation.external_data['calendar_meeting_context'] = request.calendar_meeting_context.model_dump()
        extra_updates['external_data'] = conversation.external_data

    # Persist an accepted projection on the conversation document so the
    # Cloud Tasks worker's stored-projection has_projection path can see it.
    # Drop-never-422: a bad payload must not reject the finished recording.
    # Do not attach yet: the outbox transaction re-checks the digest and may
    # drop a T1-validated candidate after a T2 race.
    client_projection = _accepted_client_projection(
        request.client_processing if request is not None else None,
        getattr(conversation, 'transcript_segments', None),
    )
    bind_report = _projection_bind_report()
    if client_projection is not None:
        extra_updates.update(client_processing_mutation(client_projection))
        bind_report = _carry_projection_bind_report(extra_updates)

    # The durable Cloud Tasks worker cannot inherit this request's BYOK
    # context: the task payload is the opaque {job_id, dispatch_generation}
    # schema, so the worker runs without the X-BYOK-* keys the middleware
    # validated for this request. Admitting a BYOK request here would silently
    # process the conversation with platform credentials. Reject before any
    # mutation so BYOK clients fail fast instead of being processed as Omi keys.
    if byok.has_byok_keys():
        raise HTTPException(
            status_code=409,
            detail='BYOK finalization is not supported on this route; use the live listen session',
        )

    try:
        finalization = lifecycle_service.request_finalization(
            uid,
            conversation.id,
            has_byok_keys=False,
            trigger=ProcessingTrigger.CLIENT_FINALIZE,
            extra_updates=extra_updates or None,
            require_cloud_tasks=True,
            client_kind=resolve_client_kind(x_app_platform=conversation.client_platform, user_agent=None),
            app_build=extract_app_build(http_request),
        )
    except lifecycle_service.FinalizationDispatchUnavailable as error:
        record_product_event(
            'conversation_finalized',
            request=http_request,
            outcome='error',
        )
        raise HTTPException(status_code=503, detail='Conversation finalization is temporarily unavailable') from error

    if finalization['route'] == 'noop':
        latest = _get_valid_conversation_by_id(uid, conversation_id, allow_recording=True)
        return CreateConversationResponse(conversation=deserialize_conversation(latest), messages=[])

    # Requiring Cloud Tasks keeps REST finalization off the pusher-only route.
    # The only accepted outcomes are an enqueued task or an outbox row retained
    # for reconciler retry after an uncertain task-create acknowledgement.
    if finalization['route'] not in {'cloud_tasks', 'queued'}:
        record_product_event(
            'conversation_finalized',
            request=http_request,
            outcome='error',
        )
        raise HTTPException(status_code=503, detail='Conversation finalization is temporarily unavailable')

    conversation.status = ConversationStatus.processing

    current_in_progress_id = redis_db.get_in_progress_conversation_id(uid)
    if current_in_progress_id == conversation_id:
        redis_db.remove_in_progress_conversation_id(uid)

    # The outbox transaction reports whether the submitted projection bound.
    # A follow-up read would attribute a later request's projection to this one.
    _echo_submitted_projection_if_bound(conversation, client_projection, bind_report)

    # The Cloud Tasks worker owns expensive processing, memory extraction, and
    # integration fanout under the persisted job lease. Returning this snapshot
    # is intentionally prompt; clients may poll the status projection below.
    return CreateConversationResponse(conversation=conversation, messages=[])


@router.get(
    '/v1/conversations/{conversation_id}/finalization',
    response_model=ConversationFinalizationStatusResponse,
    tags=['conversations'],
)
def get_conversation_finalization_status(
    conversation_id: str,
    uid: str = Depends(auth.get_current_user_uid),
):
    _get_valid_conversation_by_id(uid, conversation_id, allow_recording=True)
    status = lifecycle_service.get_finalization_status(uid, conversation_id)
    if status is None:
        raise HTTPException(status_code=404, detail='Conversation finalization job not found')
    return status


_REPROCESS_RATE_POLICY = 'conversations:reprocess'


def _reserve_reprocess_slot(uid: str = Depends(auth.get_current_user_uid)) -> int | None:
    return auth.reserve_rate_limit_inline(uid, _REPROCESS_RATE_POLICY)


def _release_reprocess_slot(uid: str, expires_at_ms: int | None) -> None:
    from redis.exceptions import RedisError

    if isinstance(expires_at_ms, int):
        try:
            redis_db.release_rate_limit(uid, _REPROCESS_RATE_POLICY, expires_at_ms=expires_at_ms)
        except RedisError:
            logger.warning('Rate limit release failed policy=%s', _REPROCESS_RATE_POLICY)


def _release_retryable_reprocess_slot(uid: str, expires_at_ms: int, error: BaseException) -> None:
    from utils.llm.gateway_error_contract import is_retryable_processing_http_exception

    if is_retryable_processing_http_exception(error):
        _release_reprocess_slot(uid, expires_at_ms)


@router.post(
    '/v1/conversations/{conversation_id}/reprocess',
    response_model=Conversation,
    responses={
        400: {'description': 'The selected app cannot summarize conversations, or app_id was combined with source=omi'},
        403: {'description': 'The selected app is not available to this user'},
        404: {'description': 'The conversation or selected app does not exist'},
        409: {
            'description': 'The selected app is disabled or not enabled by this user, or the conversation '
            'is already being processed (detail code conversation_processing_in_progress)'
        },
        500: {
            'description': 'Conversation processing failed',
            'content': {
                'application/json': {
                    'schema': {
                        'type': 'object',
                        'required': ['detail'],
                        'properties': {'detail': {'type': 'string'}},
                    }
                }
            },
        },
        502: {
            'description': 'The selected app produced no summary (detail code app_result_failed with failure_class '
            'empty_context or empty_model_output)'
        },
        503: {
            'description': 'Transient provider failure or a refused processing write (stale source, lost lease, '
            'or another writer); the conversation is recoverable and may be retried',
            'content': {
                'application/json': {
                    'schema': {
                        'type': 'object',
                        'required': ['detail'],
                        'properties': {
                            'detail': {
                                'type': 'object',
                                'required': ['code', 'message'],
                                'properties': {
                                    'code': {'type': 'string', 'enum': ['conversation_processing_retryable']},
                                    'message': {'type': 'string'},
                                },
                            }
                        },
                    }
                }
            },
        },
    },
    tags=['conversations'],
)
def reprocess_conversation(
    conversation_id: str,
    language_code: Optional[str] = None,
    app_id: Optional[str] = None,
    source: Optional[Literal['omi']] = None,
    uid: str = Depends(auth.get_current_user_uid),
    response: Response = None,  # type: ignore[assignment]
    background_tasks: BackgroundTasks = None,
    rate_limit_expiry: int | None = Depends(_reserve_reprocess_slot),
):
    """
    Whenever a user wants to reprocess a conversation, or wants to force process a discarded one
    :param conversation_id: The ID of the conversation to reprocess
    :param language_code: Optional language code to use for processing
    :param app_id: Optional app ID to use for processing (if provided, only this app will be triggered)
    :param source: ``omi`` asks for Omi's own notes only: neither the preferred app nor a suggested
        app runs. Omitted keeps the legacy meaning (Omi notes plus the user's preferred app).
    :return: The updated conversation after reprocessing.
    """
    prepared = _prepare_reprocess(
        conversation_id, language_code, app_id, source, uid, response, background_tasks, rate_limit_expiry
    )
    return prepared() if callable(prepared) else prepared


@router.post(
    '/v1/conversations/{conversation_id}/reprocess/stream',
    response_model=Conversation,
    responses={200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}}},
    tags=['conversations'],
)
async def reprocess_conversation_stream(
    conversation_id: str,
    language_code: Optional[str] = None,
    app_id: Optional[str] = None,
    source: Optional[Literal['omi']] = None,
    uid: str = Depends(auth.get_current_user_uid),
    response: Response = None,  # type: ignore[assignment]
    background_tasks: BackgroundTasks = None,
    rate_limit_expiry: int | None = Depends(_reserve_reprocess_slot),
):
    """Validate and claim before SSE headers. A pending transcript can still return ordinary JSON."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def emit(kind, text):
        loop.call_soon_threadsafe(queue.put_nowait, v3_summary.text_frame(kind, text))

    def generate():
        try:
            prepared = _prepare_reprocess(
                conversation_id, language_code, app_id, source, uid, response, background_tasks, rate_limit_expiry
            )
        except HTTPException as exc:
            return exc
        if not callable(prepared):
            return prepared

        emit('stage', 'reading')
        try:
            result = prepared(emit)
            emit('stage', 'finalizing')
            conversation = Conversation.model_validate(result).model_dump(mode='json', by_alias=True)
            payload = json.dumps({'conversation': conversation}).encode()
            return 'done: ' + base64.b64encode(payload).decode() + '\n\n'
        except HTTPException as exc:
            error = {'status_code': exc.status_code, 'detail': exc.detail}
        except Exception as exc:
            logger.warning('event=reprocess_stream_failed exception_type=%s', type(exc).__name__)
            error = {'status_code': 500, 'detail': 'Internal Server Error'}
        return 'error: ' + json.dumps(error) + '\n\n'

    # Keep claim and execution in one request-pool worker. Even a disconnect during
    # claim cannot strand a writer between two awaits. Only a claimed run emits reading.
    worker = start_background_task(run_in_threadpool(generate), name='reprocess-stream')
    worker.add_done_callback(lambda _: queue.put_nowait(None))
    first = await queue.get()
    if first is None:
        early = await worker
        if isinstance(early, HTTPException):
            raise early
        return early

    async def frames():
        try:
            yield first
            writing = False
            while True:
                try:
                    frame = await asyncio.wait_for(queue.get(), timeout=1)
                except asyncio.TimeoutError:
                    yield ': heartbeat\n\n'
                    continue
                if frame is None:
                    break
                if not writing and not frame.startswith('stage:'):
                    writing = True
                    yield 'stage: writing\n\n'
                yield frame
            yield await asyncio.shield(worker)
        except asyncio.CancelledError:
            await asyncio.shield(worker)
            raise

    return StreamingResponse(frames(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache'})


def _prepare_reprocess(
    conversation_id, language_code, app_id, source, uid, response, background_tasks, rate_limit_expiry
):
    """Return the pending transcript projection or a single claimed run shared by both transports."""
    first_party_only = source == FIRST_PARTY_SUMMARY_SOURCE
    if first_party_only and app_id:
        raise HTTPException(status_code=400, detail='app_id and source=omi are mutually exclusive')
    try:
        conversation = _get_valid_conversation_by_id(uid, conversation_id)
    except HTTPException as error:
        if error.status_code == 503:
            _release_reprocess_slot(uid, rate_limit_expiry)
        raise
    # Reprocess force-processes a *discarded* conversation to revive it, but a
    # soft-deleted tombstone is invisible to the user and must not be reprocessed:
    # process_conversation would regenerate structured data, action items, memories
    # and embeddings from content the user deleted, resurrecting it. Same
    # tombstone-eligibility contract as sync (#10119) and merge (#10262). Checked
    # on the raw doc because the Conversation model does not carry `deleted`.
    if conversations_db.is_soft_deleted(conversation):
        raise HTTPException(status_code=404, detail="Conversation not found")
    retry = conversation_retry.retry_recording(
        uid, conversation_id, conversation, lambda: _release_reprocess_slot(uid, rate_limit_expiry)
    )
    if retry is not None:
        return retry
    if not python_owns_finalization(conversation):
        raise HTTPException(status_code=409, detail='Conversation finalization is in progress')
    if app_id and historical_tier.is_historical(conversation):
        raise HTTPException(status_code=400, detail='Historical conversations can only be reprocessed with Omi notes')
    pending = conversation_retry.pending_transcript(conversation)
    if pending is not None:
        return pending
    try:
        card = read_card(uid, conversation_id, conversation, for_notes=True)
        cut = cut_view(card)
    except HTTPException:
        _release_reprocess_slot(uid, rate_limit_expiry)
        raise
    if cut is not None:
        # A new summary would stay hidden like the old one (project_card), so make none. Reprocess is also
        # how a discarded conversation comes back, and that needs no model.
        if conversation.get('discarded'):
            try:
                cut['discarded'] = not lifecycle_service.restore_discarded(uid, conversation_id)
            except lifecycle_service.RestoredRecordingRegistrationUnavailable as error:
                _release_reprocess_slot(uid, rate_limit_expiry)
                raise _restore_retry_http_exception() from error
        _release_reprocess_slot(uid, rate_limit_expiry)
        return cut
    from database import processing_attention as attention_db

    explicit_app = _validate_reprocess_app_selection(uid, app_id) if app_id else None
    historical_slots = historical_projection.admit_reprocess(uid, conversation_id, conversation)
    input_generation = attention_db.generation(conversation)
    preserve_title = bool(
        conversation.get('title_locked')
        or conversation.get('user_title')
        or (conversation.get('v3_unlocked') and (conversation.get('structured') or {}).get('title'))
    )
    was_discarded = bool(conversation.get('discarded'))
    user_kept = was_discarded or bool(conversation.get('sync_relevance_user_kept'))
    # A hidden conversation's derived effects are not trusted to be current.
    effects_transcript = None if was_discarded else conversation.get(DERIVED_EFFECTS_TRANSCRIPT_FIELD)
    before_persist = media_disclosure.refuse_deleted_text(uid, conversation_id, conversation, admitted=card)
    conversation = deserialize_conversation(conversation)
    if not language_code:
        language_code = conversation.language or 'en'

    # Reprocess is a new user intent once the prior writer finishes. Share the
    # active writer across app selections to avoid racing summary writes.
    try:
        operation, owned = attention_db.claim(
            uid, conversation_id, expected_generation=input_generation, restart_succeeded=True
        )
    except attention_db.ClaimRejected as error:
        historical_projection.release(historical_slots)
        raise HTTPException(status_code=404, detail='Conversation not found') from error
    if not owned or not attention_db.owns_live_claim(uid, operation):
        historical_projection.release(historical_slots)
        # Echoing the stale row as 200 made clients report "updated" with no new
        # summary; another writer still owns this conversation. Every released
        # client treats a non-200 reprocess answer as failure.
        raise HTTPException(status_code=409, detail=REPROCESS_IN_PROGRESS_ERROR_DETAIL)

    def run(emit=None):
        # The mobile client abandons this request at 180 s (reprocessRequestTimeout in
        # app/lib/backend/http/api/conversations.dart); bound the synchronous pipeline
        # below that so the typed retryable answer reaches the caller instead of a
        # closed socket. The notes loop and the step guards derive their own timeouts
        # from this one absolute deadline.
        started = time.monotonic()
        deadline_token = set_request_deadline(REPROCESS_REQUEST_BUDGET_SECONDS)
        try:
            with ExitStack() as stack:
                if emit:
                    if app_id:
                        stack.enter_context(stream_app_result(lambda text: emit('chunk', text)))
                    else:
                        stack.enter_context(
                            v3_models.notes_mode(
                                uid,
                                foreground=True,
                                emit=lambda text: emit('data', text),
                                emit_title=None if preserve_title else lambda text: emit('title', text),
                            )
                        )
                token = recording_writes.admission.set((uid, conversation_id))
                stack.callback(recording_writes.admission.reset, token)
                result = execute_reprocess(
                    uid,
                    conversation_id,
                    conversation,
                    language_code,
                    app_id,
                    explicit_app,
                    was_discarded,
                    background_tasks,
                    response,
                    first_party_only=first_party_only,
                    user_kept=user_kept,
                    derived_effects_transcript_sha256=(
                        effects_transcript if isinstance(effects_transcript, str) else None
                    ),
                    before_persist=before_persist,
                )
        except lifecycle_service.RestoredRecordingRegistrationUnavailable as error:
            attention_db.finish(uid, operation, 'failed')
            raise _restore_retry_http_exception() from error
        except Exception as error:
            attention_db.finish(uid, operation, 'failed')
            if isinstance(error, recording_writes.SourceChanged):
                raise HTTPException(status_code=404, detail='Conversation not found') from error
            retry_response = error
            if isinstance(error, (ProcessingNotCompleted, ProcessingPersistenceFenced)):
                retry_response = reprocess_not_completed_http_exception(error)
            elif isinstance(error, V3Conflict) and str(error) == 'account_deletion':
                retry_response = HTTPException(status_code=403, detail='account_deletion_in_progress')
            elif isinstance(error, RequestDeadlineExceeded):
                retry_response = reprocess_request_budget_http_exception(elapsed_seconds=time.monotonic() - started)
            if isinstance(rate_limit_expiry, int):
                _release_retryable_reprocess_slot(uid, rate_limit_expiry, retry_response)
            if retry_response is not error:
                raise retry_response from error
            raise
        finally:
            reset_request_deadline(deadline_token)
        attention_db.finish(uid, operation, 'succeeded' if _reprocess_succeeded(result, app_id) else 'failed')
        return result

    return run


REPROCESS_IN_PROGRESS_ERROR_DETAIL = {
    'code': 'conversation_processing_in_progress',
    'message': 'Conversation is already being processed',
}


def _restore_retry_http_exception() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={'code': 'recording_restore_retry_required', 'message': 'Recording restore needs a retry'},
        headers={'Retry-After': '1'},
    )


def _reprocess_succeeded(result: Any, app_id: Optional[str]) -> bool:
    """Attention outcome for one user reprocess.

    An explicit app selection succeeds on that app's non-empty result: it is the
    summary the user asked for, and an empty notes overview must not mark it
    failed. Otherwise the regenerated Omi notes overview decides.
    """
    if app_id:
        return any(
            getattr(item, 'app_id', None) == app_id and (getattr(item, 'content', None) or '').strip()
            for item in getattr(result, 'apps_results', None) or []
        )
    return bool(getattr(getattr(result, 'structured', None), 'overview', None))


def execute_reprocess(
    uid,
    conversation_id,
    conversation,
    language_code,
    app_id,
    explicit_app,
    was_discarded,
    background_tasks,
    response,
    *,
    first_party_only: bool = False,
    automatic_retry: bool = False,
    user_kept: bool = False,
    derived_effects_transcript_sha256: Optional[str] = None,
    before_persist: Optional[Callable[[Any], None]] = None,
):
    receipt_applied: list = []
    after_restore = []

    processed_conversation = process_conversation(
        uid,
        language_code,
        conversation,
        trigger=ProcessingTrigger.USER_REPROCESS,
        user_kept=was_discarded or user_kept,
        restores_discarded=was_discarded,
        **({'when_permanent': after_restore.append} if was_discarded else {}),
        app_id=app_id,
        explicit_app=explicit_app,
        app_usage_attribution=(
            AppUsageAttribution.EXPLICIT_SELECTION if explicit_app else AppUsageAttribution.NON_USER_REPROCESS
        ),
        speaker_receipt_observer=receipt_applied.append,
        first_party_only=first_party_only,
        automatic_retry=automatic_retry,
        derived_effects_transcript_sha256=derived_effects_transcript_sha256,
        before_persist=before_persist,
    )

    # Reprocessing a hidden conversation is an explicit recovery. Processing kept it
    # hidden; restore registers its recording obligation, then commits visibility.
    # A failure before this point leaves the row hidden with no visible state.
    if (was_discarded or user_kept) and not processed_conversation.discarded:
        restored = lifecycle_service.restore_discarded(uid, conversation_id)
        processed_conversation.discarded = not restored
        if restored and processed_conversation.sync_relevance == 'review':
            processed_conversation.sync_relevance = 'keep'
        if restored:
            for start in after_restore:
                start()
    if historical_tier.is_historical(processed_conversation):
        from utils.conversations import historical_summary

        # Old builds' "Summarize" CTA lands here: the marker kept the run summary-only.
        historical_summary.after_summary(uid, processed_conversation)
        return processed_conversation

    return schedule_reprocessed_learning(
        uid,
        processed_conversation,
        background_tasks,
        response=response,
        receipt_applied=bool(receipt_applied and receipt_applied[-1]),
    )


def _validate_reprocess_app_selection(uid: str, app_id: str) -> App:
    """Resolve one explicit selection before reprocessing mutates the conversation."""

    # Imported here, not at module scope, for the same reason line ~1510 already does: the
    # apps chain pulls the memory/social graph at import time, and the sanctioned isolation
    # seam (backend/docs/test_isolation.md) loads this router bare to test pure request
    # validation. A module-level import would make those suites stub a graph they never call.
    from database.apps import get_app_by_id_db
    from utils.apps import get_available_app_model_by_id, is_app_creator_deletion_blocked, is_user_app_enabled
    from utils.default_summary_template import DEFAULT_SUMMARY_APP_ID, default_summary_app

    if app_id == DEFAULT_SUMMARY_APP_ID:
        return default_summary_app()

    raw_app = get_app_by_id_db(app_id)
    if raw_app is None or is_app_creator_deletion_blocked(raw_app):
        raise HTTPException(status_code=404, detail='App not found')

    app = get_available_app_model_by_id(app_id, uid)
    if app is None:
        raise HTTPException(status_code=403, detail='App is not available to this user')
    if not app.works_with_memories():
        raise HTTPException(status_code=400, detail='App does not support conversation summarization')
    if app.disabled:
        raise HTTPException(status_code=409, detail='App is currently unavailable')
    if not is_user_app_enabled(uid, app_id):
        raise HTTPException(status_code=409, detail='App must be enabled before it can summarize a conversation')
    return app


LEGACY_SEGMENT_INDEX_PREFIX = '#index:'


# Finish Firestore and row preparation by 24 seconds, then allow up to two
# seconds for membership, admissions, and redaction before returning the prefix.
_LIST_PAGE_READ_SECONDS = 24.0
_LIST_PAGE_FINISH_SECONDS = 2.0


def _log_abandoned_list_page_failure(future: Future) -> None:
    if future.cancelled():
        return
    error = future.exception()
    if isinstance(error, ConversationMarkersUnavailable) and error.budget_or_timeout:
        # The wall deadline already handled this abandoned read.
        return
    if error is not None and not isinstance(error, ListReadBudgetExhausted):
        logger.error(
            'conversation_list_abandoned_work_failed',
            exc_info=(type(error), error, error.__traceback__),
        )


def _pending_audio_served(uid: str, request: Optional[Request]) -> bool:
    """The phone app on a v3 Home, for the list and the read by id alike."""
    return (
        request is not None
        and v3_pending_audio.serves(uid, request.headers.get('X-App-Platform'))
        and conversations_v3_enabled(uid)
        and not v3_intake_held_out(uid)
    )


def _reads_truncation(request: Optional[Request]) -> bool:
    """Whether this client tells an interrupted page from an empty account."""
    return request is None or resolve_client_device_from_request(request).platform in {'ios', 'android'}


def _list_unavailable() -> HTTPException:
    # Released Windows apps send a 503 up to six times and wait this long between sends.
    return HTTPException(
        status_code=503, detail='Conversation list temporarily unavailable', headers={'Retry-After': '10'}
    )


def _within_list_page_deadline(fn, deadline, *, executor):
    if time.monotonic() >= deadline:
        raise ListReadBudgetExhausted('deadline')
    context = contextvars.copy_context()
    future = executor.submit(context.run, fn)
    timed_out = False
    try:
        done, _ = wait((future,), timeout=max(0.0, deadline - time.monotonic()))
        if not done or time.monotonic() >= deadline:
            timed_out = True
            raise ListReadBudgetExhausted('deadline')
        return future.result()
    finally:
        # Queued work can be cancelled. A running sync call observes the
        # budget when it returns; list reads live in their own pool so they
        # cannot starve the DB worker that finalizes the returned prefix.
        future.cancel()
        if timed_out and not future.cancelled():
            future.add_done_callback(_log_abandoned_list_page_failure)


@router.get(
    '/v1/conversations',
    response_model=List[Annotated[Conversation, _home_row]],
    tags=['conversations'],
    description=(
        "Clients sending X-Omi-Home-List-Transcript: 1 may receive compact Home rows with "
        "home_list_transcript_evidence and no transcript_segments. "
        "Omitted transcript_segments means the transcript is unknown or unloaded. "
        "Pages up to 50 rows can return a partial newest-first array with X-Omi-List-Truncated: true. "
        "For larger pages, send X-Omi-List-Resume: 1 to accept a verified prefix with "
        "X-Omi-List-Truncated: true and X-Omi-Has-More: true. Advance by X-Omi-Conversation-Page-Size "
        "even for an empty prefix and use X-Omi-Next-Cursor when present. "
        "On 429, wait for Retry-After and retry the same offset or cursor."
    ),
)
def get_conversations(
    request: Request = None,  # type: ignore[assignment]
    response: Response = None,  # type: ignore[assignment]
    limit: PositiveLimit = 100,
    offset: NonNegativeOffset = 0,
    statuses: Optional[str] = "processing,completed",
    include_discarded: bool = False,
    sources: Optional[str] = Query(
        None,
        description="Comma-separated source filter (e.g. friend,omi); combine with statuses only for one source.",
    ),
    start_date: Optional[datetime] = Query(None, description="Filter by start date (inclusive)"),
    end_date: Optional[datetime] = Query(None, description="Filter by end date (inclusive)"),
    folder_id: Optional[str] = Query(None, description="Filter by folder ID"),
    starred: Optional[bool] = Query(None, description="Filter by starred status"),
    cursor: Optional[str] = Query(
        None,
        description=(
            "Opaque page cursor from a previous response's X-Omi-Next-Cursor header; when accepted it "
            "replaces offset. An unknown or stale cursor falls back to offset."
        ),
    ),
    uid: str = Depends(auth.get_current_user_uid),
):
    if start_date is not None and end_date is not None and aware_datetime(start_date) > aware_datetime(end_date):
        raise HTTPException(status_code=400, detail="start_date must be earlier than or equal to end_date")
    # force convos statuses to processing, completed on the empty filter
    if len(statuses) == 0:
        statuses = "processing,completed"
    source_list = [source.strip() for source in sources.split(',') if source.strip()] if sources else []
    if len(source_list) > 1 and len([status.strip() for status in statuses.split(',') if status.strip()]) > 1:
        # Firestore permits one disjunctive `in` predicate. The archive's
        # supported `sources=omi&statuses=processing,completed` path uses an
        # equality source filter; reject only the unsupported two-`in` shape.
        raise HTTPException(
            status_code=400,
            detail='multiple sources cannot be combined with multiple statuses',
        )

    status_filter = statuses.split(",") if len(statuses) > 0 else []
    reject_oversized_filter(status_filter, "statuses")
    reject_oversized_filter(source_list, "sources")

    # Old Windows cleanup treats redacted or pending transcripts as empty and deletes them.
    # Retire this guard once those builds can no longer issue automatic cloud deletes.
    if limit == 200 and offset == 0 and is_legacy_retention_sweep(request):
        response.headers[OMI_LIST_TRUNCATED_HEADER] = OMI_LIST_TRUNCATED_VALUE
        OMI_WINDOWS_RETENTION_GUARD_TOTAL.inc()
        return []

    from utils.home_feed import list_transcript

    # Request-scoped budget: the server-side offset is charged before the
    # query and the page stream runs under the derived per-RPC timeout, so a
    # deep page cannot consume the whole HTTP_GET_TIMEOUT (#11831).
    wall_budget = os.getenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true').strip().lower() not in {
        '0',
        'false',
        'off',
        'no',
    }
    budget_options = (
        {'seconds': min(_LIST_PAGE_READ_SECONDS, resolve_list_read_budget_seconds())} if wall_budget else {}
    )
    budget = list_read_budget_for_request(request, route='conversations', **budget_options)
    wall_budget = wall_budget and budget is not None
    # Only an explicit opt-in promises to advance by storage rows and honor
    # Has-More even on a short page. Compact transcripts alone say nothing about paging.
    resume_large = limit > 50 and request is not None and request.headers.get('X-Omi-List-Resume') == '1'
    if budget is not None:
        budget.large_conversation_page = limit > 50
        budget.require_full_conversation_page = limit > 50 and not resume_large
        budget.standard_conversation_page = limit == 50
    read_deadline = time.monotonic() + min(_LIST_PAGE_READ_SECONDS, budget.remaining_seconds) if wall_budget else None
    finish_deadline = read_deadline + _LIST_PAGE_FINISH_SECONDS if read_deadline is not None else None
    day_cursor_opt_in = request is not None and request.headers.get('X-Omi-Day-Cursor') == '1'
    day_cursor_enabled = day_cursor_opt_in and lever_enabled('conversation_day_list_cursor', uid)
    if day_cursor_opt_in and not day_cursor_enabled:
        cursor = None
    page: Dict[str, Any] = {}
    reveal = include_discarded or sources or folder_id or starred is not None or statuses != 'processing,completed'
    default_home = not (reveal or start_date or end_date)
    accepts_compact = bool(request and request.headers.get(list_transcript.HEADER) == list_transcript.VERSION)
    # A v3 Home is built from derived rows. Intake holdouts stay on legacy Home,
    # which also shows their v3-derived cards and legacy pieces held for notes.
    read_started = time.monotonic()
    prepared = []
    read_mode = 'legacy'
    requested_mode = request.headers.get(list_page_headers.HOME_MODE_HEADER) if request is not None else None

    home_cutoff_at = None
    audit_cutoff_at = None

    @transcript_omissions.reader('home')
    def read_page():
        nonlocal read_mode, home_cutoff_at, audit_cutoff_at
        v3_home = default_home and conversations_v3_enabled(uid) and not v3_intake_held_out(uid)
        show_held = default_home and not v3_home
        continuation = bool(offset) or cursor is not None
        page_offset, page_cursor = offset, cursor
        negotiated = v3_home and requested_mode in {'auto', 'indexed'}
        if negotiated and (continuation and (requested_mode == 'auto' or cursor is None)):
            # An offset or cursor is only meaningful against the candidate set that issued it. An
            # `auto` continuation or a cursorless `indexed` one cannot say which, so restart at
            # page one and answer legacy, exactly as when the index is rolled back.
            page_offset, page_cursor = 0, None
        elif negotiated and home_visibility_index.enabled(uid):
            home_cutoff_at = home_visibility_index.cutoff(uid)
            if home_cutoff_at is None and requested_mode == 'indexed':
                page_offset, page_cursor = 0, None
        elif negotiated and requested_mode == 'indexed':
            # The index was rolled back for this owner: its continuation restarts at page one.
            page_offset, page_cursor = 0, None
        read_options = {'metadata_only': True, 'on_prepared': record_prepared} if wall_budget else {}
        if wall_budget and accepts_compact:
            read_options['rewind_prepared'] = rewind_prepared
        options = dict(
            include_discarded=include_discarded,
            statuses=status_filter,
            sources=source_list,
            start_date=start_date,
            end_date=end_date,
            folder_id=folder_id,
            starred=starred,
            budget=budget,
            list_fields_only=accepts_compact,
            presentation=True,
            include_recordings=status_filter == ['in_progress'],
            capture_only=status_filter == ['in_progress'],
            # A date range alone is Home's own drill-in.
            hide_home=not reveal,
            show_held=show_held,
        )
        if home_cutoff_at is not None:
            read_mode = 'indexed'
            index_read = dict(limit=limit, cutoff_at=home_cutoff_at, cursor_page=page, **options, **read_options)
            try:
                raw = conversations_db.get_home_hybrid_conversations(uid, cursor=page_cursor, **index_read)
            except conversations_db.HomeCursorInvalid:
                # Expired, tampered, or issued under another cutoff: answer page one, still indexed. The app
                # adds its rows and takes its cursor. Told `legacy`, released apps go on sending the refused one.
                raw = conversations_db.get_home_hybrid_conversations(uid, cursor=None, **index_read)
            return raw, page.copy(), show_held
        read_mode = 'legacy'
        if v3_home and home_visibility_index.audit_enabled(uid):
            audit_cutoff_at = home_visibility_index.cutoff(uid)
        raw = conversations_db.get_conversations_without_photos(
            uid,
            limit,
            page_offset,
            cursor=page_cursor,
            cursor_page=page,
            list_route='conversations',
            **options,
            **read_options,
        )
        return raw, page.copy(), show_held

    def record_prepared(row, checkpoint):
        prepared.append((row, checkpoint))

    def rewind_prepared(count):
        del prepared[-count:]

    def large_page_retry(reason='budget') -> HTTPException:
        # The released 100-row indexer backs off and retries this exact page
        # once on 429. A short success would let it prune unseen conversations.
        budget.observe('truncated')
        logger.info(
            'conversation_list_retry limit=%d cursor=%s docs=%d reason=%s',
            limit,
            cursor is not None,
            budget.docs_scanned,
            reason,
        )
        return HTTPException(
            status_code=429, detail='Conversation list read budget exhausted', headers={'Retry-After': '2'}
        )

    trace = list_telemetry.HomeReads(budget) if default_home and not cursor and not offset else None

    def record_unavailable(reason):
        if trace is not None:
            list_telemetry.record_slow_home_owner(
                uid,
                home=True,
                paging='first',
                total_ms=int((time.monotonic() - read_started) * 1000),
                budget=budget,
                hidden=page.get('hidden_rows'),
                trace=trace,
                status=503,
                limit=limit,
                reason=reason,
            )

    def unavailable(reason):
        record_unavailable(reason)
        return _list_unavailable()

    run_read = trace.worker(read_page, 'read') if trace is not None else read_page

    marker_timeout = False
    wall_marker_deadline = False
    try:
        raw, page_result, show_held = (
            _within_list_page_deadline(run_read, read_deadline, executor=conversation_list_executor)
            if wall_budget
            else run_read()
        )
        scanned = prepared.copy()
        # The production reader publishes every accepted row. An empty scan
        # may still advance over hidden rows, represented by page_result.
        rows = [row for row, _ in scanned if row is not None] if scanned else raw
    except (ConversationMarkersUnavailable, ListReadBudgetExhausted) as error:
        if trace is not None and isinstance(error, ListReadBudgetExhausted):
            trace.stop_waiting('read')
        # The worker can still be running. Only on_prepared checkpoints have
        # passed visibility and preparation, including during a lean refill.
        scanned = [(row, checkpoint) for row, checkpoint in prepared.copy() if row is not None]
        if limit > 50 and (
            isinstance(error, ListReadBudgetExhausted) or (error.budget_or_timeout and not (resume_large and scanned))
        ):
            raise large_page_retry() from error
        if isinstance(error, ConversationMarkersUnavailable):
            if not scanned or not error.budget_or_timeout:
                logger.info('conversation_list_marker_unavailable limit=%d error=%s', limit, type(error).__name__)
                raise unavailable('markers') from error
            budget.mark_partial()
            marker_timeout = True
        elif budget.visibility_pending and not scanned:
            raise unavailable('visibility_pending') from error
        else:
            budget.mark_exhausted(error.reason)
            # The outer wall timer can win the race with a late marker query.
            # Only the checkpoints published before that interruption are safe.
            wall_marker_deadline = (
                wall_budget
                and error.reason == 'deadline'
                and budget.used_deadline_queries
                and not offset
                and cursor is None
            )
        record_fallback(
            component='firestore_read',
            from_mode='complete_page',
            to_mode='truncated_prefix',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        rows = [row for row, _ in scanned]
        # A wall deadline can expire before the reader publishes its first
        # checkpoint. Keep the caller at the same offset and report that the
        # incomplete scan may have more rows, so pagination can retry it.
        page_result = dict(scanned[-1][1], has_more=True) if scanned else {'storage_rows': 0, 'has_more': True}
        show_held = default_home and read_mode == 'legacy'

    if limit > 50 and (budget.truncated or (len(rows) < limit and page_result.get('has_more'))):
        # A hidden run can stop the collector without exhausting the read budget.
        # Its storage advance includes the hidden rows. A marker interruption,
        # instead, resumes at the last prepared checkpoint above.
        if (
            not resume_large
            or budget.exhaustion_reason is not None
            or not page_result.get('storage_rows')
            or not page_result.get('has_more')
            or (read_mode == 'indexed' and not page_result.get('next_cursor'))
        ):
            raise large_page_retry('budget' if budget.truncated else 'short_page')
        budget.mark_partial()
    read_done = time.monotonic()
    if home_cutoff_at is not None:
        home_visibility_index.record_page(
            'indexed', page_result.get('home_branch') or 'recent', page_result.get('storage_rows')
        )
    elif default_home and requested_mode in {'auto', 'indexed', 'legacy'}:
        home_visibility_index.record_page('legacy', 'legacy', page_result.get('storage_rows'))
    if audit_cutoff_at is not None:
        home_visibility_index.audit(rows, audit_cutoff_at)
    checkpoints = {id(row): checkpoint for row, checkpoint in scanned if row is not None}
    finished = []
    compact_marker_prefix = (
        (marker_timeout or wall_marker_deadline)
        and bool(rows)
        and limit == 50
        and default_home
        and accepts_compact
        and indexed_list_reads_enabled()
        and list_transcript.owner_certified(uid)
    )
    finish_budget = budget
    if compact_marker_prefix and wall_marker_deadline and finish_deadline is not None:
        # The timed-out reader may still hold its expired budget. Give disclosure
        # only the remaining documents and the existing absolute finish window.
        finish_budget = ListReadBudget(
            deadline_monotonic=finish_deadline,
            clock=time.monotonic,
            max_documents=budget.remaining_documents,
            strict_documents=True,
        )

    def check_finish_deadline():
        if finish_deadline is not None and time.monotonic() >= finish_deadline:
            raise ListReadBudgetExhausted('deadline')

    def finish_page():
        check_finish_deadline()
        if not budget.truncated and (not wall_budget or budget.remaining_seconds > _LIST_PAGE_FINISH_SECONDS):
            try:
                _heal_locked_conversations_if_eligible(uid, rows)
            except _PaidLockRecoveryUnavailable:
                if os.getenv('CONVERSATIONS_LIST_LOCK_HEAL', 'on').strip().lower() == 'off':
                    raise
                record_fallback(
                    component='conversation_finalization',
                    from_mode='paid_lock_recovery',
                    to_mode='deferred_heal',
                    reason='dependency_unavailable',
                    outcome='degraded',
                    log=logger,
                )
        check_finish_deadline()
        admissions = transcribing_hold.read_admissions(uid, rows, budget=finish_budget)
        history = history_gate.HistoryGate(uid)
        # Take deletion evidence at disclosure time, never from an earlier account snapshot.
        prefetched = {}
        needs_sources, needs_evidence = (
            media_disclosure.disclosure_probes_needed(rows)
            if rows
            and budget is not None
            and not budget.truncated
            and budget.remaining_seconds > 2.0
            and budget.remaining_documents >= 132
            and not include_discarded
            and status_filter != ['in_progress']
            else (False, False)
        )
        if needs_sources or needs_evidence:
            assert budget is not None
            prefetched = media_disclosure.copies.page_probes(uid, rows, budget, needs_sources)
            prefetched.prefetch(
                db_executor, media_disclosure.copies.probe, media_disclosure.has_markers, budget, needs_sources
            )
        views = media_disclosure.page_views(
            uid,
            rows,
            finish_budget,
            lambda ids: conversations_db.get_conversations_by_id_without_photos(
                uid, ids, include_discarded, read_budget=finish_budget
            ),
            capture=status_filter == ['in_progress'],
            prefetched=prefetched,
        )
        for stored in rows:
            check_finish_deadline()
            row = views.get(stored.get('id'), stored)
            if row is None:
                continue
            projected = history.row(
                historical_projection.project(
                    transcribing_hold.project(
                        home_step.project(v3_sync_repeats.as_served(row), show_held=show_held),
                        home_list=True,
                        admission=admissions.get(row.get('id')),
                    )
                )
            )
            if wall_budget:
                redact_conversations_for_list([projected])
                check_finish_deadline()
            finished.append((projected, checkpoints.get(id(stored))))
        if not wall_budget:
            redact_conversations_for_list([row for row, _ in finished])

    run_finish = trace.worker(finish_page, 'finish') if trace is not None else finish_page
    try:
        if wall_budget:
            _within_list_page_deadline(run_finish, finish_deadline, executor=db_executor)
        else:
            run_finish()
        conversations = [row for row, _ in finished]
    except _PaidLockRecoveryUnavailable:
        record_unavailable('lock_recovery')
        raise
    except ConversationMarkersUnavailable as error:
        raise unavailable('markers') from error
    except ListReadBudgetExhausted as error:
        if trace is not None:
            trace.stop_waiting('finish')
        if limit > 50:
            raise large_page_retry() from error
        budget.mark_exhausted(error.reason)
        record_fallback(
            component='conversation_finalization',
            from_mode='complete_page',
            to_mode='truncated_prefix',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        prefix = finished.copy()
        conversations = [row for row, _ in prefix]
        page_result = (prefix[-1][1] if prefix else None) or {
            'storage_rows': 0,
            'has_more': bool(scanned) or bool(page_result.get('has_more')),
        }
    finally:
        if finish_budget is not budget:
            budget.docs_scanned += finish_budget.docs_scanned

    # Finishing can itself exhaust the budget. Keep the same-page retry in
    # that case even if the reader supplied a resumable prefix.
    if limit > 50 and budget.exhaustion_reason is not None:
        raise large_page_retry()
    if budget is not None and budget.truncated and budget.used_deadline_queries:
        # A finish timeout can shorten the verified prefix again. Only rows
        # appended after redaction, with their own checkpoints, may leave here.
        if not compact_marker_prefix or not conversations:
            raise unavailable('deadline_queries')
        if wall_marker_deadline:
            logger.warning('conversation_list_wall_marker_prefix rows=%d', len(conversations))
    # Clients unaware of truncation take an interrupted empty page for an empty account.
    if (
        budget is not None
        and budget.truncated
        and not conversations
        and not (resume_large or _reads_truncation(request))
    ):
        raise unavailable('empty_truncated')

    if default_home and not offset and cursor is None and not budget.truncated and _pending_audio_served(uid, request):
        # Audio on the server that is not a conversation yet (v3/pending_audio.py). The row is
        # not a storage row, so the page headers (offset advance, cursor, has-more) are computed without it.
        try:
            pending_card = v3_pending_audio.card(uid)
        except v3_pending_audio.CardReadError:
            record_fallback(
                component='other',
                from_mode='waiting_audio_card',
                to_mode='none',
                reason='other',
                outcome='degraded',
            )
        else:
            if pending_card is not None:
                conversations = [pending_card, *conversations]
    if response is not None:
        if requested_mode in {'auto', 'legacy', 'indexed'}:
            response.headers[list_page_headers.HOME_MODE_HEADER] = read_mode
        list_page_headers.apply(response, page_result)
        if day_cursor_enabled:
            response.headers['X-Omi-Day-Cursor'] = '1'

    preserve_unknown = accepts_compact and indexed_list_reads_enabled()
    for row in conversations:
        if row.get('is_locked'):
            row.pop('home_list_transcript_evidence', None)
        elif preserve_unknown and 'transcript_segments' not in row:
            # A legacy row without stored segments supplies no owner-speech evidence.
            row['omit_unloaded_transcript'] = True
    if budget.truncated and response is not None:
        response.headers[OMI_LIST_TRUNCATED_HEADER] = OMI_LIST_TRUNCATED_VALUE
    budget.observe('truncated' if budget.truncated else 'complete')
    paging = 'cursor_requested' if cursor is not None else 'offset' if offset else 'first'
    OMI_CONVERSATION_LIST_PAGES_TOTAL.labels(paging, str(include_discarded).lower()).inc()
    # Read meter: what one list page cost. Counts and timings only, never the owner or the query.
    total_ms = int((time.monotonic() - read_started) * 1000)
    meter_page = 'cursor' if cursor else ('offset' if offset else 'first')
    logger.info(
        'conversation_list_read home=%s indexed_home=%s home_branch=%s paged=%s limit=%d docs=%s storage_rows=%s '
        'hidden=%s rows=%d truncated=%s read_ms=%d total_ms=%d compact_rows=%d',
        default_home,
        read_mode == 'indexed',
        page_result.get('home_branch') or '-',
        meter_page,
        limit,
        getattr(budget, 'docs_scanned', None),
        page_result.get('storage_rows'),
        page_result.get('hidden_rows'),
        len(conversations),
        budget.truncated,
        (read_done - read_started) * 1000,
        total_ms,
        sum('home_list_transcript_evidence' in row for row in conversations),
    )
    list_telemetry.record_slow_home_owner(
        uid,
        home=default_home,
        paging=meter_page,
        total_ms=total_ms,
        budget=budget,
        hidden=page_result.get('hidden_rows'),
        trace=trace,
        limit=limit,
    )
    if preserve_unknown:
        # The generated SDK's default list response remains Conversation.
        # The negotiated wire adds only optional Home fields and can omit speech.
        return JSONResponse(
            [row.model_dump(mode='json') for row in _compact_page.validate_python(conversations)],
            headers=response.headers if response is not None else None,
        )
    return conversations


@router.get('/v1/conversations/hidden-noise-counts', tags=['conversations'], response_model=HiddenNoiseCountsResponse)
def get_hidden_noise_counts(
    start_date: datetime = Query(..., description='Inclusive start instant; naive timestamps use UTC'),
    end_date: datetime = Query(..., description='Inclusive end instant; maximum window is 31 days'),
    tz: str = Query('UTC', description='IANA timezone for local created_at day buckets'),
    uid: str = Depends(auth.get_current_user_uid),
):
    """Count hidden noise/media without gating on MEDIA_NOISE_MODE for this uid.

    Zero-count days are omitted. A 1000-row scan cap sets truncated=true when
    hit; days and total then represent lower bounds. Locked rows are eligible;
    deletion/merge tombstones never count; Dream duplicates count because the
    include_discarded reveal list shows them. No hidden rows
    returns empty days and total=0, even when the media/noise mode is disabled.
    """
    start_date = aware_datetime(start_date).astimezone(timezone.utc)
    end_date = aware_datetime(end_date).astimezone(timezone.utc)
    if start_date > end_date or end_date - start_date > timedelta(days=31):
        raise HTTPException(status_code=400, detail='start_date and end_date must define a window of at most 31 days')
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(status_code=400, detail='tz must be a valid IANA timezone')
    # Sync routes run in FastAPI's threadpool, as does the adjacent Home list.
    counts = hidden_noise_counts_db.count_hidden_noise_by_day(uid, start_date, end_date, zone)
    return {'tz': tz, 'start_date': start_date, 'end_date': end_date, **counts}


_count_cache = TTLCache(maxsize=1024, ttl=30)
_count_inflight: dict[tuple, Future[int]] = {}
_count_lock = Lock()


def _read_conversations_count(read, uid: str, **filters) -> int:
    if os.getenv('CONVERSATION_COUNT_COALESCE_ENABLED', 'on').strip().lower() in {'off', 'false', '0'}:
        return read(uid, **filters)

    # Key the exact database arguments, including derived visibility switches.
    # Only the integer is shared. The response echoes each caller's source order.
    key = (uid, frozenset((k, frozenset(v) if isinstance(v, list) else v) for k, v in filters.items()))
    with _count_lock:
        cached = _count_cache.get(key)
        if cached is not None:
            return cached
        flight = _count_inflight.get(key)
        leader = flight is None
        if flight is None:
            flight = _count_inflight[key] = Future()

    if not leader:
        return flight.result()
    try:
        count = read(uid, **filters)
        with _count_lock:
            _count_cache[key] = count
        flight.set_result(count)
        return count
    except BaseException as exc:
        flight.set_exception(exc)
        raise
    finally:
        with _count_lock:
            del _count_inflight[key]


@router.get('/v1/conversations/count', tags=['conversations'], response_model=ConversationsCountResponse)
def get_conversations_count(
    statuses: Optional[str] = Query(None, description="Comma-separated status filter (e.g. processing,completed)"),
    include_discarded: bool = Query(False),
    start_date: Optional[datetime] = Query(None, description="Filter by start date (inclusive)"),
    end_date: Optional[datetime] = Query(None, description="Filter by end date (inclusive)"),
    folder_id: Optional[str] = Query(None, description="Filter by folder ID"),
    starred: Optional[bool] = Query(None, description="Filter by starred status"),
    sources: Optional[str] = Query(
        None,
        description="Comma-separated source filter (e.g. friend,omi); combine with statuses only for one source.",
    ),
    uid: str = Depends(auth.get_current_user_uid),
):
    if start_date is not None and end_date is not None and aware_datetime(start_date) > aware_datetime(end_date):
        raise HTTPException(status_code=400, detail="start_date must be earlier than or equal to end_date")
    status_list = [s.strip() for s in statuses.split(',') if s.strip()] if statuses else []
    source_list = [s.strip() for s in sources.split(',') if s.strip()] if sources else []
    reject_oversized_filter(status_list, "statuses")
    reject_oversized_filter(source_list, "sources")
    if len(source_list) > 1 and len(status_list) > 1:
        raise HTTPException(status_code=400, detail='multiple sources cannot be combined with multiple statuses')
    count = _read_conversations_count(
        conversations_db.get_conversations_count,
        uid,
        include_discarded=include_discarded,
        statuses=status_list,
        start_date=start_date,
        end_date=end_date,
        folder_id=folder_id,
        starred=starred,
        sources=source_list,
        include_recordings=status_list == ['in_progress'],
        hide_home=not (
            include_discarded
            or source_list
            or start_date
            or end_date
            or folder_id
            or starred is not None
            or status_list
        ),
    )
    if source_list:
        # Echo the filter so clients can tell this backend applied it (older
        # backends ignore the unknown param and return the unfiltered total).
        return {'count': count, 'sources': source_list}
    return {'count': count}


async def _reconcile_detail_open(uid, conversation_id, *, promote_llm=True, retry_outline=False):
    outcome = await v3_service.reconcile(uid, on_open=True, promote_llm=promote_llm, conversation_id=conversation_id)
    if outcome == 'busy' and retry_outline:
        await run_blocking(
            db_executor, v3_triggers.enqueue, uid, source='outline_open', outline_open_id=conversation_id
        )
    return outcome


async def _recover_detail_outline(uid: str, conversation_id: str) -> None:
    try:
        await run_blocking(
            db_executor, require_generated_compute, uid, 'conversation_v3_outline', provider='openai', allow_byok=False
        )
        await _reconcile_detail_open(uid, conversation_id, retry_outline=True)
    except Exception as exc:
        logger.warning('event=v3_on_open_reconcile outcome=stored exception_type=%s', type(exc).__name__)


@router.get(
    "/v1/conversations/{conversation_id}",
    response_model=Conversation,
    tags=['conversations'],
    description=(
        "Detail responses include transcript fields when available. Locked or redacted conversations "
        "may include an empty transcript_segments array even though transcript data exists. "
        "A 503 transcript_unavailable may include read-only conversation details without transcript fields."
    ),
)
def get_conversation_by_id(
    conversation_id: str,
    source: Optional[str] = Query(None, description="Optional provenance constraint for a detail read"),
    include_discarded: Optional[bool] = Query(None),
    uid: str = Depends(auth.get_current_user_uid),
    include_translations: bool = Query(False),
    translation_cursor: Optional[str] = Query(None),
    response: Response = None,
    request: Request = None,
    background_tasks: BackgroundTasks = None,
):
    if source is None and conversation_id == v3_pending_audio.card_id(uid) and _pending_audio_served(uid, request):
        # The unstored Home row for waiting audio, read back by the app that listed it.
        try:
            pending_card = v3_pending_audio.card(uid, read_budget=v3_pending_audio.DETAIL_READ_BUDGET_SECONDS)
        except v3_pending_audio.CardReadError as error:
            # A 404 tells the phone to discard its cached processing row.
            raise HTTPException(503, "Pending audio temporarily unavailable", headers={"Retry-After": "2"}) from error
        if pending_card is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return pending_card
    try:
        conversation = _get_valid_conversation_by_id(uid, conversation_id, follow_sync_bridge=True)
    except MultipartTranscriptUnreadable:
        # Pointer decoding precedes access checks. Prepare the owner's metadata through the
        # normal read path, without the unreadable pointer. Never enrich or persist this row.
        raw = conversations_db.get_conversation_raw_snapshot(uid, conversation_id)
        if raw and (raw.get('id') != conversation_id or raw.get('sync_merged_into')):
            # The failed read could belong to the bridge target. Never invalidate a cached donor.
            raise
        if not raw or conversations_db.is_soft_deleted(raw):
            raise HTTPException(status_code=404, detail="Conversation not found") from None
        raw.pop('transcript_segments', None)
        raw.pop('transcript_segments_compressed', None)
        prepared = conversations_db.prepare_conversation_for_read(raw, uid)
        visible = _validate_conversation_access(uid, conversation_id, prepared, follow_sync_bridge=True)
        _assert_detail_request(visible, source, include_discarded)
        if (
            request is None
            or request.headers.get('X-Omi-Transcript-Preview') != '1'
            or not media_disclosure.preview_allowed(uid, conversation_id, visible)
        ):
            # Older clients may log error bodies. A cut card cannot disclose the original note.
            raise HTTPException(status_code=503, detail='transcript_unavailable') from None
        projected = _present_detail(uid, conversation_id, visible)
        try:
            model = Conversation.model_validate(projected)
        except ValidationError:
            raise HTTPException(status_code=503, detail='transcript_unavailable') from None
        return transcript_preview.summary_only(model)
    _assert_detail_request(conversation, source, include_discarded)
    if isinstance(conversation, media_disclosure.IntervalView):
        return conversation
    polling = request is not None and request.query_params.get('status_poll') == '1'
    explicit_open = request is not None and request.headers.get('X-Omi-Recording-Detail') == '1'
    if not polling and conversation.get('id') and playback_index_read_mode() != 'off':
        derive_on_open(uid, conversation['id'], conversation, 'detail', polling=polling)
        if playback_index_read_mode() == 'serve' and not conversation.get('audio_files'):
            refreshed = conversations_db.get_conversation_raw_snapshot(
                uid, conversation['id'], field_paths=['audio_files', 'deleted']
            )
            if refreshed and not refreshed.get('deleted') and refreshed.get('audio_files'):
                conversation = {**conversation, 'audio_files': refreshed['audio_files']}
    may_enrich = not polling and (explicit_open or not conversation.get('idle_backlog'))
    if explicit_open and not polling:
        v3_first_open.note(uid, conversation)
    if conversation.get('v3_unopened') and not polling and v3_unopened.opened_by(request):
        if background_tasks is not None:
            background_tasks.add_task(v3_unopened.promote, uid, conversation)
        else:
            v3_unopened.promote(uid, conversation)
        # The V3 detail widget starts its foreground stream on writing, even for completed cards.
        conversation = {**conversation, 'tile_state': 'writing'}
    if may_enrich and conversation.get('deferred') and not conversation.get('processing_deferred'):
        enrichment_owed_log.note(explicit_open)
        conversation = _enrich_deferred_conversation(uid, conversation, include_discarded=include_discarded)
        if source is not None and conversation.get('source') != source:
            raise HTTPException(status_code=404, detail="Conversation not found")
    if (
        background_tasks is not None
        and explicit_open
        and not polling
        and v3_policy.outline_recovery_target(conversation)
        and background_outline_flex_enabled()
    ):
        # A failed tile can open without starting the summary stream. Serve the
        # stored detail while the builder retries the outline under its lease.
        background_tasks.add_task(_recover_detail_outline, uid, conversation['id'])
    if include_translations is True:
        try:
            conversation, translation_status, next_cursor = translate_open_page(uid, conversation, translation_cursor)
        except ValueError as error:
            raise HTTPException(status_code=400, detail='Invalid translation cursor') from error
        except Exception as error:
            logger.error('On-open translation unavailable type=%s', type(error).__name__)
            translation_status, next_cursor = 'unavailable', None
        if response is not None:
            response.headers['X-Translation-Status'] = translation_status
            if next_cursor is not None:
                response.headers['X-Translation-Cursor'] = next_cursor
    return _present_detail(uid, conversation_id, conversation)


def _present_detail(uid: str, conversation_id: str, conversation: dict) -> dict:
    preview = None
    if conversation.get('id') == conversation_id and live_recap_enabled(uid):
        preview = conversations_v3_processing.read_live_summary(uid, conversation)
    else:
        redact_legacy_live_recap_sections(conversation)
    conversation.pop('live_summary', None)
    conversation.pop(v3_policy.LIVE_SUMMARY_FIELD, None)
    conversation.pop(v3_policy.EARLY_NAME, None)
    if preview:
        conversation['live_summary'] = preview
    admission = transcribing_hold.read_admissions(uid, [conversation]).get(conversation.get('id'))
    return present_generated_note_sections(
        historical_projection.project(
            transcribing_hold.project(v3_sync_repeats.as_served(conversation), admission=admission)
        )
    )


def _mutation_view(uid: str, conversation_id: str) -> dict:
    row = _get_valid_conversation_by_id(uid, conversation_id)
    card = read_card(uid, conversation_id, row)
    if card.view is None:
        raise HTTPException(status_code=404, detail='Conversation not found')
    with retry_if_unreadable('card_sources'):
        view = search_disclosure.evidence(card.view)
        if isinstance(row.get('user_title'), str):
            view['structured'] = {**(view.get('structured') or {}), 'title': row['user_title']}
            view['user_title'] = row['user_title']
        return view


@router.patch(
    "/v1/conversations/{conversation_id}/title", tags=['conversations'], response_model=ConversationMutationResponse
)
def patch_conversation_title(conversation_id: str, title: str, uid: str = Depends(auth.get_current_user_uid)):
    _get_valid_conversation_by_id(uid, conversation_id)
    with retry_if_unreadable('conversation_visibility'):
        if conversations_db.update_conversation_title(uid, conversation_id, title) is False:
            raise HTTPException(status_code=404, detail='Conversation not found')
    return {
        'status': 'Ok',
        'conversation': v3_sync_repeats.as_served(_mutation_view(uid, conversation_id)),
    }


@router.delete(
    "/v1/conversations/{conversation_id}/calendar-event",
    tags=['conversations'],
    response_model=ConversationStatusResponse,
)
def unlink_calendar_event(
    conversation_id: str, background_tasks: BackgroundTasks, uid: str = Depends(auth.get_current_user_uid)
):
    """
    Unlink a calendar event from a conversation.
    This removes the calendar_event field from the conversation.
    """
    conv = _get_valid_conversation_by_id(uid, conversation_id)
    event_id = (conv.get('calendar_event') or {}).get('event_id')
    conversations_db.update_conversation(uid, conversation_id, {'calendar_event': None})
    if event_id:
        background_tasks.add_task(remove_conversation_link_from_calendar_event, uid, event_id, conversation_id)
    return {'status': 'Ok'}


class LinkCalendarEventRequest(BaseModel):
    event_id: str


def _event_to_calendar_event_link(event: dict) -> Optional[CalendarEventLink]:
    """Convert a raw Google Calendar event to CalendarEventLink model."""
    start_time, end_time = parse_event_times(event)
    if start_time is None or end_time is None:
        return None

    attendee_names, attendee_emails = extract_attendees(event)

    return CalendarEventLink(
        event_id=event.get('id', ''),
        title=event.get('summary', 'Untitled Event'),
        attendees=attendee_names,
        attendee_emails=attendee_emails,
        start_time=start_time,
        end_time=end_time,
        html_link=event.get('htmlLink'),
    )


@router.post(
    "/v1/conversations/{conversation_id}/calendar-event", response_model=CalendarEventLink, tags=['conversations']
)
async def link_calendar_event(
    conversation_id: str,
    request: LinkCalendarEventRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Link a specific Google Calendar event to an existing conversation.
    Fetches the event details and stores the calendar_event on the conversation.
    """
    await run_blocking(db_executor, _get_valid_conversation_by_id, uid, conversation_id)

    # Get Google Calendar access token
    integration = await run_blocking(db_executor, users_db.get_integration, uid, 'google_calendar')
    if not integration or not integration.get('connected'):
        raise HTTPException(status_code=400, detail="Google Calendar not connected")

    access_token = integration.get('access_token')
    if not access_token:
        raise HTTPException(status_code=400, detail="No access token found")

    # Fetch the event from Google Calendar
    try:
        event = await get_google_calendar_event(access_token, request.event_id)
    except Exception as e:
        error_msg = str(e)
        # Try to refresh token if authentication failed
        if "error 401" in error_msg.lower() or "authentication failed" in error_msg.lower():
            new_token = await refresh_google_token(uid, integration)
            if new_token:
                try:
                    event = await get_google_calendar_event(new_token, request.event_id)
                except Exception as retry_error:
                    raise HTTPException(status_code=500, detail=f"Failed after token refresh: {str(retry_error)}")
            else:
                raise HTTPException(status_code=401, detail="Google Calendar authentication expired. Please reconnect.")
        else:
            raise HTTPException(status_code=500, detail=f"Failed to fetch calendar event: {error_msg}")

    # Convert to CalendarEventLink
    calendar_event = _event_to_calendar_event_link(event)
    if calendar_event is None:
        raise HTTPException(status_code=400, detail="Could not parse calendar event times")

    # Persist to Firestore
    await run_blocking(
        db_executor,
        conversations_db.update_conversation,
        uid,
        conversation_id,
        {'calendar_event': calendar_event.model_dump(mode='json')},
    )

    # Automatically write the conversation link into the calendar event description
    await write_conversation_link_to_calendar_event(uid, calendar_event.event_id, conversation_id)

    return calendar_event


@router.post(
    "/v1/conversations/{conversation_id}/calendar-event/auto-link",
    response_model=CalendarEventLink,
    tags=['conversations'],
)
async def auto_link_calendar_event(conversation_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """
    Auto-link a conversation to the best overlapping Google Calendar event.
    Uses the conversation's started_at/finished_at to find a matching event.
    Returns 404 if no overlapping event is found.
    """
    conversation = await run_blocking(db_executor, _get_valid_conversation_by_id, uid, conversation_id)

    # Get conversation times
    started_at = conversation.get('started_at')
    finished_at = conversation.get('finished_at')

    # Fall back to created_at if times are not available
    if not started_at:
        started_at = conversation.get('created_at')
    if not finished_at:
        finished_at = started_at

    if not started_at:
        raise HTTPException(status_code=400, detail="Conversation has no timestamp information")

    # Parse datetimes if they're strings. A stored timestamp that is not valid ISO (legacy or imported
    # data) would otherwise raise ValueError and surface as a 500; return a clear 400 instead, matching the
    # missing-timestamp case handled just above.
    try:
        if isinstance(started_at, str):
            started_at = datetime.fromisoformat(started_at.replace('Z', '+00:00'))
        if isinstance(finished_at, str):
            finished_at = datetime.fromisoformat(finished_at.replace('Z', '+00:00'))
    except ValueError:
        raise HTTPException(status_code=400, detail="Conversation has invalid timestamp information")

    # Ensure timezone-aware
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    if finished_at.tzinfo is None:
        finished_at = finished_at.replace(tzinfo=timezone.utc)

    # Find overlapping calendar event
    calendar_event = await get_overlapping_calendar_event(uid, started_at, finished_at)

    if calendar_event is None:
        raise HTTPException(status_code=404, detail="No overlapping calendar event found")

    # Persist to Firestore
    await run_blocking(
        db_executor,
        conversations_db.update_conversation,
        uid,
        conversation_id,
        {'calendar_event': calendar_event.model_dump(mode='json')},
    )

    # Automatically write the conversation link into the calendar event description
    await write_conversation_link_to_calendar_event(uid, calendar_event.event_id, conversation_id)

    return calendar_event


@router.post(
    "/v1/conversations/{conversation_id}/capture-group/separate",
    response_model=StatusResponse,
    tags=['conversations'],
    description=(
        "Separate this conversation from the capture group (one event recorded by several devices) it belongs to. "
        "The decision is sticky: this capture is never regrouped with the members it left. Idempotent."
    ),
)
def separate_conversation_from_capture_group(conversation_id: str, uid: str = Depends(auth.get_current_user_uid)):
    _get_valid_conversation_by_id(uid, conversation_id)
    changed = conversations_db.leave_capture_group(uid, conversation_id, sticky=True)
    return StatusResponse(status='ok' if changed else 'unchanged')


@router.patch(
    "/v1/conversations/{conversation_id}/summary", tags=['conversations'], response_model=ConversationStatusResponse
)
def patch_conversation_summary(
    conversation_id: str, data: UpdateSummaryRequest, uid: str = Depends(auth.get_current_user_uid)
):
    _get_valid_conversation_by_id(uid, conversation_id)
    result = conversations_db.update_conversation_summary(uid, conversation_id, data.app_id, data.content)
    if result == 'not_found':
        raise HTTPException(status_code=404, detail="Conversation not found")
    if result == 'app_result_not_found':
        raise HTTPException(status_code=404, detail="App summary not found for this conversation")
    if result == 'app_result_ambiguous':
        raise HTTPException(
            status_code=409, detail="Multiple summaries share this app ID; edit cannot be targeted safely"
        )
    return {'status': 'Ok'}


@router.patch(
    "/v1/conversations/{conversation_id}/segments/text",
    tags=['conversations'],
    response_model=ConversationStatusResponse,
)
def patch_conversation_segment_text(
    conversation_id: str,
    data: UpdateSegmentTextRequest,
    background_tasks: BackgroundTasks,
    uid: str = Depends(auth.get_current_user_uid),
):
    _get_valid_conversation_by_id(uid, conversation_id)
    result = conversations_db.update_conversation_segment_text(uid, conversation_id, data.segment_id, data.text)
    if result == 'account_gate_busy':
        raise account_gate_busy_http_exception()
    if result == 'vectors_pending':
        background_tasks.add_task(retry_user_segment_vectors, uid, conversation_id)
    elif result != 'ok':
        status, detail = TRANSCRIPT_EDIT_HTTP_ERRORS.get(result, (500, 'Transcript edit failed'))
        raise HTTPException(status_code=status, detail=detail)
    return {'status': 'Ok'}


def _require_intact_media(uid: str, conversation_id: str) -> None:
    # Alternate transcripts and photos have no reliable mapping to the retained lines.
    row = _get_valid_conversation_by_id(uid, conversation_id)
    card = read_card(uid, conversation_id, row)
    if card.view is not row or card.cut or card.holds_deleted or card.releasing:
        raise HTTPException(status_code=404, detail="Conversation not found")


@router.get(
    "/v1/conversations/{conversation_id}/photos", response_model=List[ConversationPhoto], tags=['conversations']
)
def get_conversation_photos(
    conversation_id: str, uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "frame_requests:read"))
):
    _require_intact_media(uid, conversation_id)
    return conversations_db.get_conversation_photos(uid, conversation_id)


@router.get(
    "/v1/conversations/{conversation_id}/transcripts",
    response_model=dict[str, List[TranscriptSegment]],
    tags=['conversations'],
)
def get_conversation_transcripts_by_models(conversation_id: str, uid: str = Depends(auth.get_current_user_uid)):
    _require_intact_media(uid, conversation_id)
    return conversations_db.get_conversation_transcripts_by_model(uid, conversation_id)


_DELETE_REVISION = re.compile(
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])'
)


def _parse_delete_revision(values: list[str]) -> datetime:
    # fromisoformat alone silently truncates excess fractional digits and normalizes invalid offsets.
    if len(values) == 1 and _DELETE_REVISION.fullmatch(values[0]):
        try:
            return datetime.fromisoformat(values[0]).astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    raise HTTPException(status_code=400, detail='invalid_conversation_revision')


@router.delete("/v1/conversations/{conversation_id}", status_code=204, tags=['conversations'])
def delete_conversation(
    conversation_id: str,
    background_tasks: BackgroundTasks,
    # TODO(Q8-gated): ratified default is cascade=true — NOT flipped; needs explicit owner sign-off
    # before changing production behavior for all users. See test_ws_j_delete_privacy.py +
    # backend/docs/memory/domain_model.md §Delete/privacy matrix.
    cascade: bool = Query(False),
    http_request: Request = None,  # type: ignore[assignment]
    uid: str = Depends(auth.get_current_user_uid),
):
    # Only the authenticated owner's collection and marker confer delete authority.
    headers = http_request.headers if http_request is not None else Headers()
    conditional = 'X-Omi-Expected-Updated-At' in headers
    try:
        deleted = not conditional and conversation_tombstones.is_deleted(uid, conversation_id)
        fields = ['id', 'status', 'sync_merged_into', 'transcript_corrections_moved_to']
        if deleted and cascade:
            fields.append('deleted')
        observed_row = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=fields)
        if conditional:
            # A concurrent DELETE may have removed the row since a previous negative marker read.
            deleted = conversation_tombstones.is_deleted(uid, conversation_id, live_only=True)
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=503, detail='Conversation storage deletion is busy, please retry') from error

    if observed_row is None and not deleted and conditional:
        raise HTTPException(status_code=412, detail='conversation_revision_changed')
    values = headers.getlist('X-Omi-Expected-Updated-At')
    condition = None
    voice_samples_too = cascade and delete_was_tapped(http_request)
    everything = conversation_tombstones.DeleteScope.EVERYTHING
    asked_again = wider = False
    if values:
        condition = conversation_tombstones.DeleteCondition(_parse_delete_revision(values), cascade, voice_samples_too)
    else:
        try:
            if observed_row is not None:
                taken_over = source_has_merge_receipt(observed_row)
            else:  # nobody deleted it, so most likely a merge removed the row
                taken_over = not deleted and has_voice_samples_taught_from(uid, conversation_id)
            if taken_over:
                voice_samples_too = None  # the voices live on in the merged conversation
            # An app removed it by itself and left the voice samples. Now a person asks.
            gone = deleted and observed_row is None
            if gone and voice_samples_too:
                asked_again = conversation_tombstones.left_voice_samples(uid, conversation_id)
            wider = deleted and cascade and wider_delete.adds(uid, conversation_id, everything)
            asked_again = asked_again or (wider and observed_row is None)
            if gone and not asked_again and not _legal_hold_defers_delete(uid):
                conversations_db.delete_pipeline_ledger_row(uid, conversation_id)
        except Exception as error:
            raise HTTPException(503, 'Conversation storage deletion is busy, please retry') from error
        if observed_row and observed_row.get('sync_merged_into'):
            return Response(status_code=204, headers={'X-Omi-Delete-Outcome': 'already_deleted'})

    try:
        if deleted and condition is not None:
            conversation_tombstones.check_delete_replay(uid, conversation_id, condition)
        elif deleted and not asked_again:
            if observed_row is None or (
                cascade
                and not wider
                and observed_row.get('deleted')
                and wider_delete.scheduled(uid, conversation_id, everything, voice_samples_too)
            ):
                raise conversation_tombstones.DeleteAlreadyAccepted
        response = _delete_observed_conversation(
            uid,
            conversation_id,
            background_tasks,
            cascade,
            http_request,
            voice_samples_too,
            expected_exists=observed_row is not None,
            seen_open=(observed_row or {}).get('status') == 'in_progress',
            asked_again=asked_again,
            condition=condition,
        )
        # A missing row can be acknowledged for any ID. Only evict an observed owner's share.
        if observed_row is not None:
            redis_db.clear_conversation_share_keys(conversation_id, uid=uid)
        if wider:
            wider_delete.accept_sources(uid, conversation_id, everything)
        return response
    except conversation_tombstones.DeleteAlreadyAccepted:
        if observed_row is not None:
            redis_db.clear_conversation_share_keys(conversation_id, uid=uid)
        if cascade and observed_row is None:
            wider_delete.finish_history(uid, conversation_id, everything)
        return Response(status_code=204, headers={'X-Omi-Delete-Outcome': 'already_deleted'})
    except conversation_tombstones.RecordingInUse:
        # As for a merged source: the words and audio belong to conversations that are still here.
        logger.info('event=conversation_delete outcome=recording_in_use')
        return Response(status_code=204, headers={'X-Omi-Delete-Outcome': 'already_deleted'})
    except conversation_tombstones.SourcesUndecided as error:
        raise HTTPException(status_code=503, detail='Conversation storage deletion is busy, please retry') from error
    except conversation_tombstones.ConversationRevisionChanged as error:
        raise HTTPException(status_code=412, detail='conversation_revision_changed') from error
    except conversation_tombstones.ConversationDeleteTargetChanged as error:
        raise HTTPException(409, 'Conversation changed during deletion; refresh and retry') from error
    except (LegalHoldActive, LegalHoldAuthorityUnavailable) as error:
        if not wider:
            raise
        raise HTTPException(status_code=503, detail='Conversation storage deletion is busy, please retry') from error
    except (GoogleAPICallError, RetryError, conversation_tombstones.ConversationRevisionUnavailable) as error:
        if (condition is None and not wider) or is_transaction_retry_failure(error):
            raise
        raise HTTPException(status_code=503, detail='Conversation storage deletion is busy, please retry') from error


def _delete_observed_conversation(
    uid: str,
    conversation_id: str,
    background_tasks: BackgroundTasks,
    cascade: bool,
    http_request: Request,
    voice_samples_too: bool | None,
    *,
    expected_exists: bool,
    seen_open: bool,
    asked_again: bool,
    condition: conversation_tombstones.DeleteCondition | None,
) -> Response:
    released_during_delete = False
    if _legal_hold_defers_delete(uid):
        held_response = _accept_held_conversation_delete(
            uid,
            conversation_id,
            cascade,
            http_request,
            voice_samples_too,
            expected_exists=expected_exists,
            seen_open=seen_open,
            condition=condition,
        )
        if held_response is not None:
            return held_response
        released_during_delete = True
    db_client = getattr(db_client_module, 'db', None)
    memory_service = MemoryService(db_client=db_client) if cascade else None
    # Acquire before recording delete intent, so a delete that can neither run nor be
    # accepted leaves no tombstone on a still-live conversation. Nested memory
    # retraction reuses this exact gate and token. Where the obligation runner is
    # dispatched, a same-account delete holding the gate is not waited for: this
    # delete is accepted (hidden + durably owed) and erased in order by the runner.
    accepting = cascade and accepts_conversation_deletes()
    gate = (
        destructive_operation_gate(
            uid,
            kind='explicit_memory_deletion',
            firestore_client=db_client,
            wait_seconds=0.0 if accepting else CONVERSATION_DELETE_GATE_WAIT_SECONDS,
            # A contended acquisition accepts at once rather than backing off inside the SDK.
            max_attempts=1 if accepting else None,
            peer_kinds=frozenset({'audio_conversation_deletion'}),
        )
        if cascade
        else nullcontext()
    )
    try:
        # Without a row a failed delete would look finished to a retry, so the runner owes that one.
        if accepting and (asked_again or _same_account_delete_running(uid, db_client)):
            # Lock-free: no transaction on the gate the holder must release.
            return _accept_conversation_delete(
                uid,
                conversation_id,
                http_request,
                voice_samples_too,
                expected_exists=expected_exists,
                seen_open=seen_open,
                condition=condition,
            )
        unfinished = (conversation_tombstones.RecordingCutOwed, conversation_tombstones.SourcesUndecided)
        with suppress(*unfinished) if accepting else nullcontext(), ExitStack() as held:
            try:
                held.enter_context(gate)
            except Exception as error:
                if not accepting or not _gate_busy_with_same_account_delete(error, uid, db_client):
                    raise
                return _accept_conversation_delete(
                    uid,
                    conversation_id,
                    http_request,
                    voice_samples_too,
                    expected_exists=expected_exists,
                    seen_open=seen_open,
                    condition=condition,
                )
            held.enter_context(deferred_batch_purges(uid))
            _delete_conversation_under_gate(
                conversation_id,
                background_tasks,
                cascade,
                http_request,
                uid,
                memory_service,
                db_client,
                expected_exists=expected_exists,
                seen_open=seen_open,
                voice_samples_too=voice_samples_too,
                condition=condition,
            )
            if released_during_delete:
                # Only now is it physically gone: until here the marker keeps it on release follow-up.
                conversation_tombstones.clear_legal_hold_deferral(uid, conversation_id)
            return Response(status_code=204, headers={'X-Omi-Delete-Outcome': 'tombstoned'})
        # A retry would fail the same way until the recording has room, or the merge is over. The runner comes back.
        return _accept_conversation_delete(
            uid,
            conversation_id,
            http_request,
            voice_samples_too,
            expected_exists=expected_exists,
            seen_open=seen_open,
            condition=condition,
            continuing=True,
        )
    except conversation_tombstones.SourcesUndecided as error:
        raise HTTPException(status_code=503, detail='Conversation storage deletion is busy, please retry') from error


# Same-account deletes queue behind each other; stays under the released app's 30 s read timeout.
# Only where accepted deletes cannot be dispatched (dev, local); elsewhere a busy gate accepts.
CONVERSATION_DELETE_GATE_WAIT_SECONDS = 20.0
# The obligation runner's erasure waits this long behind same-account erasures (lease is 300 s);
# the reconciler sends at most MAX_ERASURES_PER_ACCOUNT per pass, which fit inside it.
ACCEPTED_ERASURE_GATE_WAIT_SECONDS = 45.0
# A response-time audio purge normally settles within seconds; only an unsettled one reaches the runner.
AUDIO_PURGE_REDRIVE_SECONDS = 600


def _same_account_delete_running(uid: str, db_client) -> bool:
    from database.legal_holds import same_kind_gate_running

    try:
        return (
            same_kind_gate_running(
                uid,
                kind='explicit_memory_deletion',
                firestore_client=db_client,
                peer_kinds=frozenset({'audio_conversation_deletion'}),
            )
            is True
        )
    except Exception:  # noqa: BLE001 - unreadable: the gate acquisition decides
        return False


def _gate_busy_with_same_account_delete(error: BaseException, uid: str, db_client) -> bool:
    from database.legal_holds import gate_busy_with_peer

    try:
        return (
            gate_busy_with_peer(
                error,
                uid,
                kind='explicit_memory_deletion',
                firestore_client=db_client,
                peer_kinds=frozenset({'audio_conversation_deletion'}),
            )
            is True
        )
    except Exception:  # noqa: BLE001 - an unreadable gate keeps the retryable 409
        return False


def _legal_hold_defers_delete(uid: str) -> bool:
    """True when the account is under an active legal hold and deferral is on.

    P7 Decision 4: a hold blocks physical disposal, never product access. With
    deferral on, a held user's delete is hidden and physically retained until
    release; with ``LEGAL_HOLD_DEFER_SINGLE_DELETE=false``, the account gate
    rejects held deletes with ``account_gate_busy`` (409) instead. An unreadable
    hold authority raises, and the caller maps it to ``account_gate_busy`` like
    every other fenced delete.
    """
    if os.getenv('LEGAL_HOLD_DEFER_SINGLE_DELETE', 'true').strip().lower() in ('0', 'false', 'off', 'no'):
        return False
    try:
        assert_account_deletion_permitted(uid)
    except LegalHoldActive:
        return True
    except LegalHoldAuthorityUnavailable as error:
        raise account_gate_busy_http_exception() from error
    return False


def _accept_held_conversation_delete(
    uid: str,
    conversation_id: str,
    cascade: bool,
    http_request: Request,
    voice_samples_too: Optional[bool],
    *,
    expected_exists: bool = False,
    seen_open: bool = False,
    condition: conversation_tombstones.DeleteCondition | None = None,
) -> Response | None:
    """Hide and retain a held account's conversation and the voices taught from it; erasure waits for release.

    A cascade delete still owes its erasure: the runner finishes it ``held`` and
    re-checks hourly, then erases after release. A non-cascade delete arms no
    erasure (the runner only cascades); the tombstone marks it for release review.
    The hold lives on another Firestore client, so it cannot join the tombstone
    transaction: a non-cascade accept re-reads it after commit. A release that
    landed in between may have scanned before the tombstone existed, so the
    request returns ``None`` and the caller deletes normally.
    """
    conversation_tombstones.accept_deletion(
        uid,
        conversation_id,
        legal_hold_deferred=True,
        arm_erasure=cascade,
        expected_exists=expected_exists,
        seen_open=seen_open,
        voice_samples_too=voice_samples_too,
        condition=condition,
    )
    from utils.conversations.merge_conversations import hide_held_voice_samples

    try:
        hide_held_voice_samples(uid, conversation_id)
    except Exception as error:
        raise HTTPException(status_code=503, detail='Conversation storage deletion is busy, please retry') from error
    if not cascade and not _legal_hold_defers_delete(uid):
        logger.info('event=conversation_delete outcome=held_released_during_delete')
        return None
    logger.info('event=conversation_delete outcome=held_deferred cascade=%s', cascade)
    record_product_event('conversation_deleted', request=http_request)
    # 204, no body: released mobile clients gate delete success on exactly 204.
    return Response(status_code=204, headers={'X-Omi-Delete-Outcome': 'held_deferred'})


def _accept_conversation_delete(
    uid: str,
    conversation_id: str,
    http_request: Request,
    voice_samples_too: Optional[bool],
    *,
    expected_exists: bool = False,
    seen_open: bool = False,
    condition: conversation_tombstones.DeleteCondition | None = None,
    continuing: bool = False,
) -> Response:
    # Hide + tombstone + owe the cascade in one commit; the obligation runner erases it.
    try:
        conversation_tombstones.accept_deletion(
            uid,
            conversation_id,
            expected_exists=expected_exists,
            seen_open=seen_open,
            voice_samples_too=voice_samples_too,
            condition=condition,
        )
    except conversation_tombstones.DeleteAlreadyAccepted:
        # A full recording can leave the request's own tombstone and durable job in place.
        if not continuing:
            raise
    # Mode change, not a failure: the user's delete is done; derived-data erasure is deferred.
    record_fallback(
        component='other',
        from_mode='synchronous_erasure',
        to_mode='accepted_deferred_erasure',
        reason='other',
        outcome='degraded',
        log=logger,
    )
    record_product_event('conversation_deleted', request=http_request)
    # 204, no body: released mobile clients gate delete success on exactly 204.
    return Response(status_code=204, headers={'X-Omi-Delete-Outcome': 'accepted_deferred'})


class _DeferredCleanup:
    """``BackgroundTasks`` stand-in for the runner: deferred cleanup runs after the gate is released."""

    def __init__(self):
        self.calls: list = []

    def add_task(self, func, *args, **kwargs) -> None:
        self.calls.append((func, args, kwargs))


def erase_accepted_conversation(uid: str, conversation_id: str, audio_source_ids: List[str]) -> None:
    """Retry the accepted cascade under the account gate, including donor audio recorded at acceptance."""
    db_client = getattr(db_client_module, 'db', None)
    memory_service = MemoryService(db_client=db_client)
    cleanup = _DeferredCleanup()
    gate = destructive_operation_gate(
        uid,
        kind='explicit_memory_deletion',
        firestore_client=db_client,
        wait_seconds=ACCEPTED_ERASURE_GATE_WAIT_SECONDS,
    )
    with gate, deferred_batch_purges(uid):
        _delete_conversation_under_gate(
            conversation_id,
            cleanup,
            True,
            None,
            uid,
            memory_service,
            db_client,
            record_event=False,
            repeated=True,
        )
    for func, args, kwargs in cleanup.calls:
        if func is delete_privacy_conversation_audio:
            known = list(kwargs.get('source_ids') or [])
            kwargs = {
                **kwargs,
                'source_ids': known + [source for source in audio_source_ids if source not in known],
                'owner_delete': True,
                'keep_shared_originals': released_audio_purge_paused(),
            }
        func(*args, **kwargs)


def _sources_of_an_earlier_delete(uid: str, conversation_id: str) -> List[str]:
    """What went with the conversation when an earlier delete covered less. Its row no longer names them."""
    from database import merged_sources

    return merged_sources.claim(uid, conversation_id, merged_sources.erased_with(uid, conversation_id))


def _delete_privacy_audio_after_response(
    uid: str, conversation_id: str, *, source_ids: List[str], owed_revision: str | None = None
) -> None:
    from database.account_deletion_operational_holds import StoragePrefixPurgeBlocked, StoragePrefixPurgeError
    from database.firestore_transaction_retry import FirestoreContentionExhausted
    from database.conversation_tombstones import SourcesUndecided
    from google.api_core.exceptions import Aborted, InvalidArgument
    from utils.other.firestore_contention import is_contention

    try:
        delete_privacy_conversation_audio(
            uid,
            conversation_id,
            source_ids=source_ids,
            owner_delete=True,
            keep_shared_originals=released_audio_purge_paused(),
        )
    except LegalHoldActive:
        # Keep the merge donors after the primary row is gone. The runner can
        # resume even if the hold releases before this write reaches support's scan.
        conversation_tombstones.defer_audio_erasure(uid, conversation_id, source_ids=source_ids)
        logger.info('event=conversation_audio_purge outcome=held_deferred')
        return
    except StoragePrefixPurgeError as error:
        # A purge owed before the 204 stays owed: the erasure runner retries it.
        logger.error(
            'event=conversation_audio_purge uid=%s conversation_id=%s outcome=%s reason=%s',
            uid,
            conversation_id,
            'blocked' if isinstance(error, StoragePrefixPurgeBlocked) else 'failed',
            sanitize(error),
        )
        return
    except (
        DestructiveOperationInProgress,
        DestructiveGateTakeover,
        LegalHoldAuthorityUnavailable,
        FirestoreContentionExhausted,
        Aborted,
        InvalidArgument,
        ValueError,
        SourcesUndecided,
    ) as error:
        if isinstance(error, (InvalidArgument, ValueError)) and not is_contention(error):
            raise
        # The 204 is already sent. Leave the runner's revision intact or arm a retry.
        if owed_revision is None:
            conversation_tombstones.defer_audio_erasure(uid, conversation_id, source_ids=source_ids)
        logger.info('event=conversation_audio_purge outcome=gate_busy')
        return
    if wider_delete.history_complete(uid, conversation_id) and owed_revision is not None:
        conversation_tombstones.settle_audio_purge(uid, conversation_id, revision=owed_revision, source_ids=source_ids)


def _delete_conversation_under_gate(
    conversation_id,
    background_tasks,
    cascade,
    http_request,
    uid,
    memory_service,
    db_client,
    *,
    record_event=True,
    expected_exists=False,
    seen_open=False,
    condition=None,
    voice_samples_too=False,
    audio_source_ids=(),
    repeated=False,
    finish_inactive=False,
):
    logger.info('event=conversation_delete cascade=%s', cascade)

    if cascade:
        # Commit intent before retraction or cleanup; failures must never undo this guard.
        cascade_sources = conversation_tombstones.record_deletion(
            uid,
            conversation_id,
            expected_exists=expected_exists,
            seen_open=seen_open,
            voice_samples_too=voice_samples_too,
            condition=condition,
            owes=conversation_tombstones.DeleteScope.EVERYTHING,
        )
        if repeated:
            cascade_sources = cascade_sources.union(_sources_of_an_earlier_delete(uid, conversation_id))
        # Prompt vectors are derived evidence; purge immediately after intent.
        delete_owner_prompt_embedding_cache(uid, conversation_id)

        # Delete associated memories and action items first so partial failure cannot orphan derived data.
        # Retraction is fenced with canonical intake; skip only when there is provably nothing to retract.
        # Any real memory still raises instead of being orphaned by conversation deletion.
        # Preserve the post-intent retraction check: an earlier emptiness hint
        # could miss a canonical commit that won immediately before the gate.
        if not retraction_can_be_skipped(
            uid, conversation_id, memory_service=memory_service, db_client=db_client, cascade_sources=cascade_sources
        ):
            try:
                memory_service.retract_conversation_memories(uid, conversation_id, cascade_sources=cascade_sources)
            except ConversationReplacementConflictError as error:
                logger.exception('event=conversation_delete outcome=retraction_conflict')
                # Concurrent same-account memory writes kept winning the
                # account-global control CAS. Primary content has not been deleted yet, so
                # fail closed with a retryable answer instead of an opaque 500;
                # the retraction is idempotent, a retried delete is safe (#11726).
                raise HTTPException(
                    status_code=503,
                    detail='Conversation memory retraction is busy, please retry',
                ) from error
            except (
                DestructiveGateTakeover,
                DestructiveOperationInProgress,
                LegalHoldAuthorityUnavailable,
            ) as error:
                raise account_gate_busy_http_exception() from error

        from utils.notifications import sync_action_item_reminder

        armed = action_items_db.get_action_items_by_conversation(uid, conversation_id)
        # The tombstone hides these tasks even if vector cleanup needs another attempt.
        for item in armed:
            if item.get('due_at') and not item.get('completed'):
                sync_action_item_reminder(
                    user_id=uid, action_item_id=item['id'], description='', completed=True, due_at=None
                )
        if armed:
            try:
                delete_action_item_vectors_batch(uid, [item['id'] for item in armed])
            except Exception as error:
                raise HTTPException(503, 'Task vector deletion is busy, please retry') from error
        action_items_db.delete_action_items_for_conversation(uid, conversation_id)
        # Snapshot retained bridge donors before shared metadata cleanup removes them.
        # A previous lake-purge attempt may already have removed the transcript blob.
        source_ids = []
        if os.getenv('BUCKET_CANONICAL_AUDIO'):
            from database import merged_sources

            try:
                raw = conversations_db.get_conversation_raw_snapshot(
                    uid, conversation_id, field_paths=list(merged_sources.NAMES)
                )
            except Exception as error:
                raise HTTPException(503, 'Conversation storage deletion is busy, please retry') from error
            source_ids = merged_sources.named_by(raw or {})
        purge_kwargs: dict = {'source_ids': source_ids}
        if record_event and accepts_conversation_deletes():
            # Owe the purge before the 204, so a lost worker or a failed purge still leaves the runner a job.
            try:
                purge_kwargs['owed_revision'] = conversation_tombstones.owe_audio_purge(
                    uid, conversation_id, source_ids=source_ids, due_in_seconds=AUDIO_PURGE_REDRIVE_SECONDS
                )
            except Exception as error:
                raise HTTPException(503, 'Conversation storage deletion is busy, please retry') from error
        purge_audio = _delete_privacy_audio_after_response if record_event else delete_privacy_conversation_audio
        background_tasks.add_task(purge_audio, uid, conversation_id, **purge_kwargs)

        # Screen frames (meeting-note screenshots) are primary conversation
        # content, so purge them synchronously before deleting the parent doc:
        # Firestore does not cascade subcollection deletes, and the GCS objects
        # have no other cleanup path once the parent doc is gone.
        delete_conversation_screen_frames(uid, conversation_id)
    else:
        # Acquire before intent so contention leaves no tombstone. Keep exclusion through
        # prompt, audio and frames, delegating only the replayable GCS prefix deletes.
        # Release before retained sync-donor cleanup needs a different gate kind.
        # The obligation it owes keeps the tasks and memories, as this request does.
        with destructive_operation_gate(
            uid,
            kind='audio_conversation_deletion',
            delegate_audio_prefixes=True,
            firestore_client=db_client,
            wait_seconds=CONVERSATION_DELETE_GATE_WAIT_SECONDS,
            peer_kinds=frozenset({'explicit_memory_deletion'}),
        ):
            cascade_sources = conversation_tombstones.record_deletion(
                uid,
                conversation_id,
                expected_exists=expected_exists,
                seen_open=seen_open,
                voice_samples_too=voice_samples_too,
                condition=condition,
                owes=conversation_tombstones.DeleteScope('with_memories' if finish_inactive else 'conversation'),
            )
            if repeated:
                cascade_sources = cascade_sources.union(_sources_of_an_earlier_delete(uid, conversation_id))
            delete_owner_prompt_embedding_cache(uid, conversation_id)
            source_ids = []
            if os.getenv('BUCKET_CANONICAL_AUDIO'):
                from database import merged_sources

                try:
                    raw = conversations_db.get_conversation_raw_snapshot(
                        uid, conversation_id, field_paths=list(merged_sources.NAMES)
                    )
                except Exception as error:
                    raise HTTPException(503, 'Conversation storage deletion is busy, please retry') from error
                source_ids = list(dict.fromkeys([*merged_sources.named_by(raw or {}), *audio_source_ids]))
            from database.account_deletion_operational_holds import (
                StoragePrefixPurgeBlocked,
                StoragePrefixPurgeError,
            )

            try:
                delete_privacy_conversation_audio(
                    uid,
                    conversation_id,
                    source_ids=source_ids,
                    owner_delete=True,
                    keep_shared_originals=released_audio_purge_paused(),
                )
            except StoragePrefixPurgeError as error:
                logger.error(
                    'event=conversation_audio_purge uid=%s conversation_id=%s outcome=%s reason=%s',
                    uid,
                    conversation_id,
                    'blocked' if isinstance(error, StoragePrefixPurgeBlocked) else 'failed',
                    sanitize(error),
                )
                raise HTTPException(503, 'Conversation storage deletion is busy, please retry') from error
            delete_conversation_screen_frames(uid, conversation_id)

    cancel_unsourced_reminders(uid, conversation_id)
    # Without the erasure runner, a retry short-circuits once the tombstoned row is gone.
    delete_vector(uid, conversation_id)
    delete_transcript_chunk_vectors(uid, conversation_id, raise_on_failure=True)
    try:
        if finish_inactive:
            # As on the developer route, finish history under the memory gate after the audio gate.
            with destructive_operation_gate(
                uid,
                kind='explicit_memory_deletion',
                firestore_client=db_client,
                wait_seconds=ACCEPTED_ERASURE_GATE_WAIT_SECONDS,
                peer_kinds=frozenset({'audio_conversation_deletion'}),
            ):
                memory_service.retract_inactive_conversation_memories(uid, conversation_id, cascade_sources)
                delete_conversation_and_frame_evidence(uid, conversation_id)
                wider_delete.run_history(uid, conversation_id, conversation_tombstones.DeleteScope.WITH_MEMORIES)
        else:
            delete_conversation_and_frame_evidence(uid, conversation_id)
            if cascade and not record_event:
                wider_delete.run_history(uid, conversation_id, conversation_tombstones.DeleteScope.EVERYTHING)
    except object_lake.LakeFetchError as error:
        raise HTTPException(503, 'Conversation storage deletion is busy, please retry') from error

    if record_event and not cascade:
        settle_interrupted_delete(uid, conversation_id, conversation_tombstones.DeleteScope.CONVERSATION)

    if record_event:
        record_product_event('conversation_deleted', request=http_request)
    # 204, no body: released mobile clients gate delete success on exactly 204.


def erase_interrupted_delete(
    uid: str, conversation_id: str, audio_source_ids: List[str], *, retract_memories: bool = False
) -> None:
    """Retry a delete that keeps tasks. Retract memories only when the original request included them."""
    db_client = getattr(db_client_module, 'db', None)
    with deferred_batch_purges(uid):
        memory_service = None
        if retract_memories:
            memory_service = MemoryService(db_client=db_client)
            with destructive_operation_gate(
                uid,
                kind='explicit_memory_deletion',
                firestore_client=db_client,
                wait_seconds=ACCEPTED_ERASURE_GATE_WAIT_SECONDS,
            ):
                if not retraction_can_be_skipped(
                    uid, conversation_id, memory_service=memory_service, db_client=db_client
                ):
                    memory_service.retract_conversation_memories(uid, conversation_id)
        _delete_conversation_under_gate(
            conversation_id,
            _DeferredCleanup(),
            False,
            None,
            uid,
            memory_service,
            db_client,
            record_event=False,
            audio_source_ids=audio_source_ids,
            repeated=retract_memories,
            finish_inactive=retract_memories,
        )


@router.get(
    "/v1/conversations/{conversation_id}/recording",
    response_model=ConversationRecordingResponse,
    tags=['conversations'],
)
def conversation_has_audio_recording(conversation_id: str, uid: str = Depends(auth.get_current_user_uid)):
    _get_valid_conversation_by_id(uid, conversation_id, allow_recording=True)
    return {'has_recording': conversation_recording_exists(uid, conversation_id)}


@router.patch(
    "/v1/conversations/{conversation_id}/events", response_model=ConversationStatusResponse, tags=['conversations']
)
def set_conversation_events_state(
    conversation_id: str, data: SetConversationEventsStateRequest, uid: str = Depends(auth.get_current_user_uid)
):
    if len(data.events_idx) != len(data.values):
        raise HTTPException(status_code=422, detail="events_idx and values must have the same length")
    conversation = _get_valid_conversation_by_id(uid, conversation_id)
    conversation = deserialize_conversation(conversation)
    events = conversation.structured.events
    for i, event_idx in enumerate(data.events_idx):
        if not (0 <= event_idx < len(events)):
            continue
        events[event_idx].created = data.values[i]

    conversations_db.update_conversation_events(uid, conversation_id, [event.model_dump() for event in events])
    return {"status": "Ok"}


@router.patch(
    "/v1/conversations/{conversation_id}/action-items",
    response_model=ConversationStatusResponse,
    tags=['conversations'],
)
def set_action_item_status(
    data: SetConversationActionItemsStateRequest, conversation_id: str, uid=Depends(auth.get_current_user_uid)
):
    conversation = _get_valid_conversation_by_id(uid, conversation_id)
    conversation = deserialize_conversation(conversation)
    action_items = conversation.structured.action_items
    for i, action_item_idx in enumerate(data.items_idx):
        if not (0 <= action_item_idx < len(action_items)):
            continue

        action_item = action_items[action_item_idx]
        new_completed_status = data.values[i]

        # Set completed status
        action_item.completed = new_completed_status

        # Handle created_at backwards compatibility
        if action_item.created_at is None:
            action_item.created_at = conversation.created_at

        # Set completed_at timestamp
        if new_completed_status:
            # Mark as completed - set completed_at to current time
            action_item.completed_at = datetime.now(timezone.utc)
        else:
            # Mark as incomplete - clear completed_at
            action_item.completed_at = None

    conversations_db.update_conversation_action_items(
        uid, conversation_id, [action_item.model_dump() for action_item in action_items]
    )

    # Mirror status updates to the standalone action_items collection
    try:
        from utils.notifications import sync_action_item_reminder

        existing_items = action_items_db.get_action_items_by_conversation(uid, conversation_id)
        # Map descriptions to items for quick lookup
        description_to_items = {}
        for ai in existing_items:
            desc = ai.get('description')
            if not desc:
                continue
            description_to_items.setdefault(desc, []).append(ai)

        for i, action_item_idx in enumerate(data.items_idx):
            if not (0 <= action_item_idx < len(action_items)):
                continue
            action_item = action_items[action_item_idx]
            new_completed_status = data.values[i]

            # A row with a durable target_task_id links exactly one standalone
            # task; mirroring by description would flip every sibling that
            # shares the wording. Rows without the link keep the legacy
            # description-wide mirror for released clients.
            linked_task_ids = [action_item.target_task_id] if action_item.target_task_id else None
            if linked_task_ids is None:
                linked_task_ids = [ai['id'] for ai in description_to_items.get(action_item.description, [])]
            id_to_item = {ai['id']: ai for ai in existing_items}
            for ai_id in linked_task_ids:
                ai = id_to_item.get(ai_id) or action_items_db.get_action_item(uid, ai_id)
                if ai is None:
                    continue
                if not action_items_db.mark_action_item_completed(uid, ai_id, bool(new_completed_status)):
                    continue
                updated_item = action_items_db.get_action_item(uid, ai_id)
                if not updated_item:
                    continue
                sync_action_item_reminder(
                    user_id=uid,
                    action_item_id=ai_id,
                    description=updated_item.get('description', ''),
                    completed=bool(updated_item.get('completed')),
                    due_at=updated_item.get('due_at'),
                    status=updated_item.get('status'),
                    deleted=bool(updated_item.get('deleted')) or unsourced(uid, updated_item),
                )
    except Exception as e:
        # Don't break conversation route if mirrored update fails
        logger.error(f'Failed to mirror action item status update: {e}')
    return {"status": "Ok"}


@router.patch(
    "/v1/conversations/{conversation_id}/action-items/{action_item_idx}",
    response_model=ConversationStatusResponse,
    tags=['conversations'],
)
def update_action_item_description(
    conversation_id: str, data: UpdateActionItemDescriptionRequest, uid=Depends(auth.get_current_user_uid)
):
    conversation = _get_valid_conversation_by_id(uid, conversation_id)
    conversation = deserialize_conversation(conversation)
    action_items = conversation.structured.action_items

    found_item = False
    for item in action_items:
        if item.description == data.old_description:
            item.description = data.description
            found_item = True
            break

    if not found_item:
        raise HTTPException(status_code=404, detail=f"Action item with description '{data.old_description}' not found")

    conversations_db.update_conversation_action_items(
        uid, conversation_id, [action_item.model_dump() for action_item in action_items]
    )

    # Mirror description update in the standalone action_items collection
    try:
        existing_items = action_items_db.get_action_items_by_conversation(uid, conversation_id)
        for ai in existing_items:
            if ai.get('description') == data.old_description:
                action_items_db.update_action_item(uid, ai['id'], {'description': data.description})
    except Exception as e:
        logger.error(f'Failed to mirror action item description update: {e}')
    return {"status": "Ok"}


@router.delete(
    "/v1/conversations/{conversation_id}/action-items",
    response_model=ConversationStatusResponse,
    tags=['conversations'],
)
def delete_action_item(data: DeleteActionItemRequest, conversation_id: str, uid=Depends(auth.get_current_user_uid)):
    conversation = _get_valid_conversation_by_id(uid, conversation_id)
    conversation = deserialize_conversation(conversation)
    action_items = conversation.structured.action_items
    updated_action_items = [item for item in action_items if not (item.description == data.description)]
    # Keep both copies recoverable if search cleanup fails.
    existing_items = action_items_db.get_action_items_by_conversation(uid, conversation_id)
    matching = [ai for ai in existing_items if ai.get('description') == data.description]
    for ai in matching:
        delete_action_item_vector(uid, ai['id'])
    conversations_db.update_conversation_action_items(
        uid, conversation_id, [action_item.model_dump() for action_item in updated_action_items]
    )

    from utils.notifications import sync_action_item_reminder

    for ai in matching:
        action_items_db.delete_action_item(uid, ai['id'])
        if ai.get('due_at') and not ai.get('completed'):
            try:
                sync_action_item_reminder(
                    user_id=uid, action_item_id=ai['id'], description='', completed=True, due_at=None
                )
            except Exception as e:
                logger.error(f'Failed to cancel deleted action item reminder: {e}')
    return {"status": "Ok"}


def _assign_manual_speaker(
    conversation_id,
    assign_type,
    value,
    uid,
    background_tasks,
    *,
    segment_ids=None,
    speaker_id=None,
    segment_index=None,
    use_for_speech_training=True,
    time_range=None,
    live_capture=False,
):
    if assign_type not in {'is_user', 'person_id', 'not_a_person'}:
        raise HTTPException(status_code=400, detail='Invalid assign type')
    value = None if value == 'null' else value
    is_user = assign_type == 'is_user' and str(value).lower() in {'true', '1'}
    person_id = value if assign_type == 'person_id' else None
    excluded = assign_type == 'not_a_person'
    try:
        raw, resolved, removed, before = commit_manual_assignment(
            uid,
            conversation_id,
            person_id=person_id,
            is_user=is_user,
            segment_ids=segment_ids,
            speaker_id=speaker_id,
            segment_index=segment_index,
            use_for_speech_training=False if excluded else use_for_speech_training,
            rejection=(
                {'kind': 'not_a_person', 'person_id': None}
                if excluded
                else {'kind': 'not_me', 'person_id': None} if assign_type == 'is_user' and not is_user else None
            ),
            background_tasks=background_tasks,
            **({"time_range": time_range} if time_range is not None else {}),
            live_capture=live_capture,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(status_code=402, detail='A paid plan is required to access this conversation.') from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    conversation = deserialize_conversation(speaker_assignment_access.response_row(raw))
    resolved_conversation_id = raw.get('id') or conversation_id
    if excluded:
        # Live-sheet exclusions write the same ignored-voice marker the reject
        # route and tag-prompt answers write, so the voice shows under
        # Settings > Ignored Voices and can be restored from there.
        record_exclusion_markers(uid, resolved_conversation_id, raw, resolved, speaker_id=speaker_id)
    else:
        # Every other committed decision must reconcile the ignored-voice
        # marker, not only person/user positives: the supported
        # assign_type=is_user&value=false path commits a whole-voice not_me
        # rejection that supersedes an earlier media exclusion (person_id and
        # is_user are both false there, which the old `elif` skipped). The
        # shared helper distinguishes rejection kinds itself — range-only
        # (segment_only) entries keep the marker restorable and a
        # still-winning not_a_person keeps it — so route every non-exclusion
        # assignment through it.
        retire_exclusion_markers(uid, resolved_conversation_id, raw, resolved, speaker_id=speaker_id)
    _drop_display_projection(conversation)
    _emit_speaker_identity_confirmed(
        uid=uid,
        conversation_id=resolved_conversation_id,
        scope='speaker' if speaker_id is not None else 'segment' if segment_index is not None else 'bulk',
        before=[_speaker_assignment(TranscriptSegment(**{'is_user': False, **s})) for s in before],
        after=[_speaker_assignment(s) for s in conversation.transcript_segments if s.id in resolved],
    )
    return conversation


@router.patch(
    '/v1/conversations/{conversation_id}/segments/{segment_idx}/assign',
    response_model=Conversation,
    tags=['conversations'],
    dependencies=[Depends(observe_edit)],
)
def set_assignee_conversation_segment(
    conversation_id: str,
    segment_idx: int,
    assign_type: str,
    value: Optional[str] = None,
    use_for_speech_training: bool = True,
    uid: str = Depends(auth.get_current_user_uid),
    background_tasks: BackgroundTasks = None,
):
    return _assign_manual_speaker(
        conversation_id,
        assign_type,
        value,
        uid,
        background_tasks,
        segment_index=segment_idx,
        use_for_speech_training=use_for_speech_training,
    )


@router.patch(
    '/v1/conversations/{conversation_id}/assign-speaker/{speaker_id}',
    operation_id='set_assignee_conversation_segment_v1_conversations__conversation_id__assign_speaker__speaker_id__patch',
    response_model=Conversation,
    tags=['conversations'],
    dependencies=[Depends(observe_edit)],
)
def set_assignee_conversation_speaker(
    conversation_id: str,
    speaker_id: int,
    assign_type: str,
    value: Optional[str] = None,
    data: Optional[BulkAssignSegmentsRequest] = None,
    use_for_speech_training: bool = True,
    uid: str = Depends(auth.get_current_user_uid),
    background_tasks: BackgroundTasks = None,
    start: Annotated[
        Optional[float], Query(description="Range start in conversation-offset seconds (inclusive)")
    ] = None,
    end: Annotated[Optional[float], Query(description="Range end in conversation-offset seconds (exclusive)")] = None,
):
    if (start is None) != (end is None):
        raise HTTPException(status_code=422, detail="Supply both start and end for a speaker assignment range")
    return _assign_manual_speaker(
        conversation_id,
        assign_type,
        value,
        uid,
        background_tasks,
        speaker_id=speaker_id,
        segment_ids=data.segment_ids if data else None,
        use_for_speech_training=use_for_speech_training,
        time_range=(start, end) if start is not None else None,
        live_capture=True,
    )


@router.patch(
    '/v1/conversations/{conversation_id}/segments/assign-bulk',
    response_model=Conversation,
    tags=['conversations'],
    dependencies=[Depends(observe_edit)],
)
def assign_segments_bulk(
    conversation_id: str,
    data: BulkAssignSegmentsRequest,
    background_tasks: BackgroundTasks,
    uid: str = Depends(auth.get_current_user_uid),
):
    return _assign_manual_speaker(
        conversation_id,
        data.assign_type,
        data.value,
        uid,
        background_tasks,
        segment_ids=data.segment_ids,
        live_capture=True,
    )


# *********************************************
# *********** SHARING conversations ***********
# *********************************************


@router.patch(
    '/v1/conversations/{conversation_id}/visibility',
    tags=['conversations'],
    response_model=ConversationStatusResponse,
)
def set_conversation_visibility(
    conversation_id: str, value: ConversationVisibility, uid: str = Depends(auth.get_current_user_uid)
):
    logger.info(f'update_conversation_visibility {conversation_id} {value} {uid}')
    # Taking a link down must stay possible for a note the free plan no longer shows.
    _get_valid_conversation_by_id(uid, conversation_id, allow_hidden_history=value == ConversationVisibility.private)
    conversations_db.set_conversation_visibility(uid, conversation_id, value)
    if value == ConversationVisibility.private:
        redis_db.remove_conversation_to_uid(conversation_id)
        redis_db.remove_public_conversation(conversation_id)
    else:
        redis_db.store_conversation_to_uid(conversation_id, uid)
        redis_db.add_public_conversation(conversation_id)

    return {"status": "Ok"}


class ShareRecipient(BaseModel):
    name: Optional[str] = None
    email: str


class ShareRecipientsResponse(BaseModel):
    recipients: List[ShareRecipient]


class SendShareEmailRequest(BaseModel):
    recipient_emails: List[str] = Field(min_length=1, max_length=share_email.MAX_RECIPIENTS)


class SendShareEmailResponse(BaseModel):
    sent_to: List[str]


def _get_conversation_to_share(uid: str, conversation_id: str, *, allow_hidden_history: bool = False) -> dict:
    """The conversation as other people may read it: every share path loads it here.

    Stored note text can still hold transcript ids in parentheses. They are taken out for a shared
    page, its Markdown and JSON copies and the summary email.
    """
    raw = _get_valid_conversation_by_id(uid, conversation_id, allow_hidden_history=allow_hidden_history)
    return conversations_db.SnapshotRow.projected(raw, present_shared_note(raw))


def _require_shareable_conversation(uid: str, conversation_id: str) -> None:
    with retry_if_unreadable('conversation_visibility'):
        if deleted_ids(uid, [conversation_id]):
            raise HTTPException(status_code=404, detail='Conversation not found')


def _is_shared(conversation: dict) -> bool:
    return conversation.get('visibility') in (ConversationVisibility.shared, ConversationVisibility.public)


def _get_conversation_to_email(uid: str, conversation_id: str) -> dict:
    """The conversation as its shared page shows it. 404 when that leaves nothing for the mail to say."""
    with retry_if_unreadable('conversation'), ask_again_if_unread():
        stored = _get_conversation_to_share(uid, conversation_id)
        _require_shareable_conversation(uid, conversation_id)
        shown = read_card(uid, conversation_id, stored, owner=False).view
    if not shown or shown is not stored and not share_email.has_summary(shown):
        raise HTTPException(status_code=404, detail='Conversation not found')
    return shown


@router.get(
    '/v1/conversations/{conversation_id}/share-recipients',
    tags=['conversations'],
    response_model=ShareRecipientsResponse,
)
def get_conversation_share_recipients(conversation_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """Who the meeting summary could be sent to: calendar-detected participants minus the owner."""
    conversation = _get_valid_conversation_by_id(uid, conversation_id)
    _require_shareable_conversation(uid, conversation_id)
    recipients = share_email.get_share_recipients(uid, conversation)
    return {'recipients': recipients}


@router.post(
    '/v1/conversations/{conversation_id}/share-email',
    tags=['conversations'],
    response_model=SendShareEmailResponse,
)
def send_conversation_share_email(
    conversation_id: str, request: SendShareEmailRequest, uid: str = Depends(auth.get_current_user_uid)
):
    """Send the meeting summary to the addresses the owner chose.

    The card lets the owner type a recipient, so the address is theirs to pick
    rather than something we detected; detection only prefills the field. What
    keeps this from being an open relay is unchanged: the sender must own the
    conversation, the mail carries only that conversation's own summary and
    share link with the owner as reply-to, the request schema caps how many
    addresses one send may carry, and a per-owner daily quota bounds the total.
    Sending
    makes the conversation link-visible first (same contract as copying the
    share link) so the emailed link resolves.
    """
    conversation = _get_conversation_to_email(uid, conversation_id)
    requested = share_email.normalized_recipient_emails(request.recipient_emails)
    if not requested:
        raise HTTPException(status_code=400, detail='A valid recipient email is required')

    # Idempotency under concurrency: a Firestore transaction atomically claims
    # the not-yet-emailed recipients, so simultaneous duplicate requests can
    # never both dispatch to the same address. A repeat of an address that was
    # definitively sent returns success without a duplicate email; an address
    # some other request is dispatching *right now* is not reported as sent,
    # because that dispatch may still fail and release its claim.
    to_dispatch, already_sent, in_flight_elsewhere = conversations_db.reserve_share_email_recipients(
        uid, conversation_id, requested
    )
    if not to_dispatch:
        if in_flight_elsewhere:
            raise HTTPException(
                status_code=409,
                detail='That summary is already being sent to this recipient — check back in a moment',
            )
        return {'sent_to': already_sent}

    if not share_email.consume_daily_send_quota(uid, len(to_dispatch)):
        conversations_db.release_share_email_recipients(uid, conversation_id, to_dispatch)
        raise HTTPException(status_code=429, detail='Daily share-email limit reached')

    # Publish before dispatching (the emailed link must never race a private
    # conversation), and roll the publish back if the send fails so a failed
    # send cannot leave a never-shared conversation link-visible. A
    # previously-shared conversation stays shared either way.
    was_shared = _is_shared(conversation)

    publish_token: Dict[str, Any] = {}

    def _publish():
        # An already link-visible conversation keeps its existing visibility
        # (never downgrade `public` to `shared`); only a still-private one is
        # flipped, atomically: the write is preconditioned on the same read
        # that observed 'private', so a concurrent share/public change voids
        # this publish instead of being overwritten. The CAS token comes from
        # the publish write's own result; when nothing was published there is
        # no token and rollback is a no-op.
        if not was_shared:
            published, update_time = conversations_db.publish_conversation_visibility_if_private(uid, conversation_id)
            if published:
                publish_token['update_time'] = update_time
        redis_db.store_conversation_to_uid(conversation_id, uid)
        redis_db.add_public_conversation(conversation_id)

    def _unpublish():
        if was_shared:
            return
        reverted = conversations_db.set_conversation_visibility_if_unchanged(
            uid, conversation_id, ConversationVisibility.private, publish_token.get('update_time')
        )
        if not reverted:
            # Ownership could not be proven (someone else wrote the doc while
            # the provider call was in flight) — their share stands.
            return
        redis_db.remove_conversation_to_uid(conversation_id)
        redis_db.remove_public_conversation(conversation_id)

    def _send():
        # The claim taken above only says "dispatching"; the sent ledger is
        # written once the provider accepted, and it is what makes a later
        # repeat a no-op. Recording it is the last step, so no failure after a
        # successful dispatch can trigger the visibility rollback (a delivered
        # email keeps a live link).
        shown = _get_conversation_to_email(uid, conversation_id)
        if not _is_shared(shown):
            raise HTTPException(status_code=409, detail='This conversation is no longer shared')
        share_email.send_summary_email(uid=uid, conversation=shown, recipient_emails=to_dispatch)
        # Viral-loop telemetry: summary shares feed the admin K-factor. Emitted
        # only after the provider accepted, so the count is delivered shares.
        emit_posthog_event(
            uid,
            'Conversation Summary Shared',
            {'conversation_id': conversation_id, 'recipient_count': len(to_dispatch), 'channel': 'email'},
        )
        try:
            conversations_db.confirm_share_email_recipients(uid, conversation_id, to_dispatch)
        except Exception:
            # Delivery already happened; a lost ledger write can only cost a
            # duplicate on a later retry, which is strictly better than
            # reporting a failure for mail the recipient holds.
            logger.exception('share email: failed to record delivered recipients')
        return {'sent_to': sorted(set(already_sent) | set(to_dispatch))}

    def _release_reservation_and_quota():
        try:
            conversations_db.release_share_email_recipients(uid, conversation_id, to_dispatch)
        except Exception:
            logger.exception('share email: failed to release recipient reservation')
        share_email.refund_daily_send_quota(uid, len(to_dispatch))

    try:
        return share_email.publish_then_send(publish=_publish, unpublish=_unpublish, send=_send)
    except share_email.AmbiguousDeliveryError as e:
        # Delivery may have happened, so the claim is promoted to the sent
        # ledger rather than left in flight or released: a retry must not risk
        # a duplicate in the recipient's inbox, and a claim nobody ever
        # resolves would block the address until its TTL expires. Quota stands
        # and the link stays published. The caller still gets 504 — we do not
        # know that it arrived, and only the ledger pretends otherwise.
        logger.warning('share email: ambiguous delivery: %s', e)
        try:
            conversations_db.confirm_share_email_recipients(uid, conversation_id, to_dispatch)
        except Exception:
            logger.exception('share email: failed to record ambiguous dispatch')
        raise HTTPException(
            status_code=504,
            detail="Email delivery timed out or is pending confirmation. Please check back shortly.",
        )
    except ValueError as e:
        logger.warning('share email: invalid recipient or configuration: %s', e)
        _release_reservation_and_quota()
        raise HTTPException(status_code=503, detail="Invalid email recipient or configuration.")
    except RuntimeError as e:
        logger.warning('share email: delivery service temporarily unavailable: %s', e)
        _release_reservation_and_quota()
        raise HTTPException(status_code=502, detail="Email delivery service temporarily unavailable.")
    except HTTPException:
        _release_reservation_and_quota()
        raise
    except Exception:
        # Any other pre-delivery failure (e.g. Redis raising inside the publish
        # path) is definitive: nothing was dispatched, so the reservation and
        # quota must not stay consumed or retries would falsely no-op.
        logger.exception('share email: definitive failure before delivery')
        _release_reservation_and_quota()
        raise HTTPException(status_code=502, detail='share email failed before delivery')


@router.patch(
    '/v1/conversations/{conversation_id}/starred', tags=['conversations'], response_model=ConversationMutationResponse
)
def set_conversation_starred(conversation_id: str, starred: bool, uid: str = Depends(auth.get_current_user_uid)):
    logger.info(f'update_conversation_starred {conversation_id} {starred} {uid}')
    _get_valid_conversation_by_id(uid, conversation_id)
    with retry_if_unreadable('conversation_visibility'):
        if conversations_db.set_conversation_starred(uid, conversation_id, starred) is False:
            raise HTTPException(status_code=404, detail='Conversation not found')
    return {
        "status": "Ok",
        "conversation": transcribing_hold.project(v3_sync_repeats.as_served(_mutation_view(uid, conversation_id))),
    }


@router.get(
    "/v1/conversations/{conversation_id}/shared", tags=['conversations'], response_model=SharedConversationResponse
)
def get_shared_conversation_by_id(conversation_id: str, response: Response):
    uid = redis_db.get_conversation_uid(conversation_id)
    if not uid:
        raise HTTPException(status_code=404, detail="Conversation is private")

    # A deletion marker revokes the link even while the card still exists.
    with retry_if_unreadable('conversation_visibility', (Exception,)):
        revoked = account_deletion_blocks_user_work(uid) or conversation_tombstones.is_deleted(uid, conversation_id)
    if revoked:
        raise HTTPException(status_code=404, detail="Conversation is private")

    try:
        with retry_if_unreadable('conversation', (Exception,)):
            # The free-history rule is for the owner's own reads; a link they gave out keeps working.
            conversation = _get_conversation_to_share(uid, conversation_id, allow_hidden_history=True)
            conversation = read_card(uid, conversation_id, conversation, owner=False, detail=True).view
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation is private")
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="Conversation is private") from exc
        raise
    visibility = conversation.get('visibility', ConversationVisibility.private)
    if not visibility or visibility == ConversationVisibility.private:
        raise HTTPException(status_code=404, detail="Conversation is private")
    conversation = deserialize_conversation(transcribing_hold.project(v3_sync_repeats.as_served(conversation)))

    # Fetch people data for speaker names
    person_ids = conversation.get_person_ids()
    people = []
    if person_ids:
        people_data = users_db.get_people_by_ids(uid, person_ids)
        people = Person.deserialize_many_safe(people_data)

    # The public projection allowlists fields so new stored keys stay private.
    response.headers['Cache-Control'] = 'no-store, private'
    response.headers['Vary'] = 'Authorization'
    return project_shared_conversation(conversation, people)


class ConversationTopicRequest(BaseModel):
    model_config = {"extra": "forbid"}

    transcript: str = Field(..., min_length=1, max_length=100_000)
    conversation_language: Optional[str] = Field(default=None, max_length=32)


class ConversationTopicResponse(BaseModel):
    model_config = {"extra": "forbid"}

    emoji: str = ""
    title: str = ""


@router.post('/v1/conversations/topic', response_model=ConversationTopicResponse, tags=['conversations'])
async def generate_conversation_topic_endpoint(
    body: ConversationTopicRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "conversations:topic")),
):
    """Return-only emoji + short title through the managed conv_structure feature.

    Does not write Firestore. Desktop clients call this for the fast provisional title
    on a just-saved conversation instead of inventing one via Anthropic Haiku chat
    completions; full backend processing still overwrites it later.
    """
    # Deferred with the LLM helper: this router is covered by module-isolation tests that
    # build a minimal dependency graph, and utils.subscription pulls database.user_usage
    # in at import time.
    from utils.llm import conversation_topic as conversation_topic_llm

    try:
        topic = await run_blocking(
            llm_executor,
            lambda: conversation_topic_llm.generate_conversation_topic(
                uid, body.transcript, conversation_language=body.conversation_language
            ),
        )
    except conversation_topic_llm.ConversationTopicByokInvalidKeyError:
        raise HTTPException(status_code=429, detail=BYOK_INVALID_KEY_ERROR_DETAIL) from None
    except conversation_topic_llm.ConversationTopicByokRateLimitError:
        raise HTTPException(status_code=429, detail=BYOK_RATE_LIMIT_ERROR_DETAIL) from None
    except conversation_topic_llm.ConversationTopicByokQuotaError:
        raise HTTPException(status_code=429, detail=BYOK_QUOTA_ERROR_DETAIL) from None
    if topic is None:
        raise HTTPException(status_code=502, detail="conversation_topic_failed")
    return ConversationTopicResponse(emoji=topic.emoji or "", title=topic.title or "")


class _SearchRead:
    """Request-local timings. Candidate branches run in parallel, so their times overlap."""

    def __init__(self):
        self.stage = 'speaker_lookup'
        self.has_candidates = False
        self.timings_ms: dict[str, float] = {}

    def mark_candidate(self) -> None:
        self.has_candidates = True

    @contextmanager
    def time_step(self, name: str):
        started = time.monotonic()
        try:
            yield
        finally:
            self.timings_ms[name] = round((time.monotonic() - started) * 1000, 2)

    def fields(self, budget: ListReadBudget):
        stage = 'marker_verification' if budget.visibility_pending else self.stage
        return {'stage': stage, 'timings_ms': self.timings_ms}


async def _search_exact_conversation_reference(
    exact_conversation_id: str,
    search_request: SearchRequest,
    uid: str,
    start_timestamp: Optional[int],
    end_timestamp: Optional[int],
    *,
    read_budget: ListReadBudget | None = None,
    candidates_only: bool = False,
    read: _SearchRead | None = None,
) -> Dict[str, Any]:
    exact_page, exact_per_page = clamp_conversation_search_pagination(search_request.page, search_request.per_page)
    conversations = await _hydrate_search_hits(
        uid, [exact_conversation_id], search_request, read_budget, candidates_only, read or _SearchRead()
    )
    conversations = [
        conversation
        for conversation in conversations
        if conversation_matches_speaker(conversation, search_request.speaker_id)
        and conversation_matches_date_range(conversation, start_timestamp, end_timestamp)
    ]
    if exact_page != 1:
        conversations = []
    if not candidates_only:
        conversations = [transcribing_hold.project(v3_sync_repeats.as_served(row)) for row in conversations]
        redact_conversations_for_list(conversations)
    return {
        'items': conversations[:exact_per_page],
        'total_pages': 1,
        'current_page': exact_page,
        'per_page': exact_per_page,
    }


async def _browse_speaker_conversations(
    search_request: SearchRequest,
    uid: str,
    start_timestamp: Optional[int],
    end_timestamp: Optional[int],
    request: Request | None,
    response: Response | None,
    budget: ListReadBudget | None = None,
    *,
    read: _SearchRead,
) -> Dict[str, Any]:
    # Browsing one speaker's conversations: Typesense cannot filter by speaker, so walk Firestore
    # (a post-filter over Typesense's first page only ever found the latest 20 conversations).
    browse_page, browse_per_page = clamp_conversation_search_pagination(search_request.page, search_request.per_page)
    include_discarded = bool(search_request.include_discarded)
    start_dt = datetime.fromtimestamp(start_timestamp, tz=timezone.utc) if start_timestamp is not None else None
    end_dt = datetime.fromtimestamp(end_timestamp, tz=timezone.utc) if end_timestamp is not None else None
    if budget is None:
        budget = await run_blocking(
            db_executor, conversation_scan_db.conversation_scan_budget, request, route='speaker-browse'
        )
    # Admit recoverable matches before the helper drops locked rows, but persist
    # only this response page, not skipped pages or the scan's lookahead.
    recovery = paid_lock_recovery.PaidLockRecovery(uid)

    # End the iterator cleanly so even a partially filled islice keeps its
    # verified rows. The scan only yields a batch after its marker check.
    scan_error = None

    def verified_rows():
        nonlocal scan_error
        try:
            yield from conversation_scan_db.speaker_browse_scan(
                uid,
                include_discarded=include_discarded,
                start_date=start_dt,
                end_date=end_dt,
                budget=budget,
                matches=lambda row: conversation_matches_speaker(row, search_request.speaker_id),
                can_recover_locked=recovery.can_recover,
            )
        except (ConversationMarkersUnavailable, ListReadBudgetExhausted, TimeoutError) as error:
            if isinstance(error, ConversationMarkersUnavailable):
                if not error.budget_or_timeout:
                    raise
                read.stage = 'marker_verification'
            scan_error = error
            budget.mark_partial()

    try:
        browse_results = await run_blocking(
            db_executor,
            lambda: browse_conversations_by_speaker(
                verified_rows(),
                search_request.speaker_id,
                page=browse_page,
                per_page=browse_per_page,
                include_discarded=include_discarded,
                budget=budget,
                can_recover_locked=recovery.can_recover,
                # A verified match on a skipped page still counts for the endpoint's timeout handling.
                on_first_match=read.mark_candidate,
            ),
        )
        if not browse_results['items'] and scan_error is not None:
            raise scan_error
        browse_results['items'] = await _recover_search_hits(browse_results['items'], budget, read, recovery.heal)
        if budget.truncated and not browse_results['items']:
            browse_results['total_pages'] = browse_page
    except paid_lock_recovery.RecoveryUnavailable as error:
        raise tag_raise_site(_PaidLockRecoveryUnavailable(), 'conversation_search_recovery_unavailable') from error
    browse_results['items'] = [transcribing_hold.project(row) for row in browse_results['items']]
    redact_conversations_for_list(browse_results['items'])
    return browse_results


@router.post("/v1/conversations/search", response_model=SearchConversationsResponse, tags=['conversations'])
async def search_conversations_endpoint(
    search_request: SearchRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "conversations:search")),
    request: Request = None,  # type: ignore[assignment]
    response: Response = None,  # type: ignore[assignment]
):
    request_state = getattr(request, 'state', None)
    started = getattr(request_state, REQUEST_STARTED_MONOTONIC_STATE_KEY, time.monotonic())
    speaker_browse = bool(search_request.speaker_id and not (search_request.query or '').strip())
    max_documents = None
    if speaker_browse:
        max_documents = min(
            conversation_scan_db.CONVERSATION_SCAN_MAX_DOCUMENTS,
            resolve_list_read_max_documents(owner_uid=uid),
        )
    budget = list_read_budget_for_request(
        request,
        route='conversation-search',
        seconds=CONVERSATION_SEARCH_READ_BUDGET_SECONDS,
        max_documents=max_documents,
    )
    read = _SearchRead()
    # Allow a completed speaker scan to publish its verified prefix within the 6s contract.
    timeout_seconds = budget.remaining_seconds + (CONVERSATION_SEARCH_FINISH_SECONDS if speaker_browse else 0)
    try:
        async with asyncio.timeout(timeout_seconds):
            page = await _search_conversation_page(
                search_request, uid, request, response, request_budget=budget, read=read
            )
    except (TimeoutError, ListReadBudgetExhausted, ConversationMarkersUnavailable) as exc:
        marker_error = isinstance(exc, ConversationMarkersUnavailable)
        if marker_error:
            read.stage = 'marker_verification'
        # A speaker scan can spend its whole budget before the first match.
        # Its verified prefix is then empty, just like a cleanly truncated scan.
        if read.stage == 'speaker_browse' or (read.has_candidates and (not marker_error or exc.budget_or_timeout)):
            # The worker may still be verifying markers. Neither index hits nor
            # raw snapshots from an interrupted batch are safe to return.
            current, per_page = clamp_conversation_search_pagination(search_request.page, search_request.per_page)
            page = {'items': [], 'total_pages': current, 'current_page': current, 'per_page': per_page}
            budget.mark_partial()
        else:
            error = tag_raise_site(
                HTTPException(status_code=503, detail='Search temporarily unavailable', headers={'Retry-After': '2'}),
                'conversation_search_markers_unavailable' if marker_error else CONVERSATION_SEARCH_BUDGET_RAISE_SITE,
            )
            _log_conversation_search_503(error, started, read.fields(budget))
            raise error from exc
    except HTTPException as exc:
        if exc.status_code == 503:
            _log_conversation_search_503(exc, started, read.fields(budget))
        raise

    if budget.truncated:
        record_fallback(
            component='other' if read.stage == 'transcript' else 'firestore_read',
            from_mode='complete_page',
            to_mode='truncated_prefix',
            reason='dependency_unavailable',
            outcome='degraded',
            log=logger,
        )
    finish_list_budget(response, budget)
    fields = {
        'event': 'conversation_search_read',
        'elapsed_ms': round((time.monotonic() - started) * 1000, 2),
        'truncated': budget.truncated,
        'has_candidates': read.has_candidates,
        **read.fields(budget),
    }
    logger.info('conversation_search_read %s', json.dumps(fields, sort_keys=True), extra=fields)
    return page


def _log_conversation_search_503(error: HTTPException, started: float, read_fields: dict) -> None:
    fields = {
        **read_fields,
        'event': CONVERSATION_SEARCH_503_EVENT,
        'route': '/v1/conversations/search',
        'http_status': 503,
        'raise_site': raise_site_of(error),
        'body_bytes': serialized_detail_bytes(error.detail),
        'elapsed_ms': round((time.monotonic() - started) * 1000, 2),
    }
    logger.warning(
        '%s %s',
        CONVERSATION_SEARCH_503_EVENT,
        json.dumps(fields, sort_keys=True),
        extra=fields,
    )


async def _hydrate_search_hits(
    uid: str,
    conversation_ids: list[str],
    search_request: SearchRequest,
    budget: ListReadBudget | None,
    candidates_only: bool,
    read: _SearchRead,
) -> list[dict[str, Any]]:
    if not conversation_ids:
        return []
    read.has_candidates = True
    read.stage = 'hydration'
    read_options = {'read_budget': budget} if budget is not None else {}
    with read.time_step('hydration'):
        if budget is not None:
            budget.check()
        conversations = await run_blocking(
            db_executor,
            lambda: conversations_db.get_conversations_by_id_without_photos(
                uid, conversation_ids, include_discarded=bool(search_request.include_discarded), **read_options
            ),
        )
    if not candidates_only:
        conversations = await _recover_search_hits(
            conversations, budget, read, lambda rows: _heal_locked_conversations_if_eligible(uid, rows)
        )
    unreadable: set[str] = set()
    project = search_disclosure.recovery_candidates if candidates_only else search_disclosure.cards
    cards = await run_blocking(db_executor, project, uid, conversations, budget=budget, unreadable=unreadable)
    if unreadable and budget is not None:
        budget.mark_partial()
    return cards


async def _recover_search_hits(
    conversations: list[dict[str, Any]],
    budget: ListReadBudget | None,
    read: _SearchRead,
    heal: Callable[[list[dict[str, Any]]], None],
) -> list[dict[str, Any]]:
    locked = [row for row in conversations if row.get('is_locked')]
    if not locked:
        return conversations
    # A cancelled executor wait cannot stop an in-flight write. Keep the
    # already verified rows separate from every row the worker can mutate.
    unlocked = [row for row in conversations if not row.get('is_locked')]
    read.stage = 'lock_healing'
    with read.time_step('lock_healing'):
        try:
            # Leave time for filtering, snippets and response projection.
            if budget is not None:
                budget.check()
            remaining = budget.remaining_seconds - CONVERSATION_SEARCH_FINISH_SECONDS if budget is not None else None
            if remaining is not None and remaining <= 0:
                raise ListReadBudgetExhausted('deadline')
            async with asyncio.timeout(remaining):
                await run_blocking(db_executor, heal, locked)
        except _PaidLockRecoveryUnavailable as error:
            raise tag_raise_site(error, 'conversation_search_recovery_unavailable')
        except (TimeoutError, ListReadBudgetExhausted):
            if budget is None:
                raise
            budget.mark_partial()
            return unlocked
    return [conversation for conversation in conversations if not conversation.get('is_locked')]


async def search_task_conversation_candidates(
    search_request: SearchRequest, uid: str, *, budget: ListReadBudget
) -> Dict[str, Any]:
    """Internal task discovery, with raw pagination and no access writes."""
    return await _search_conversation_page(search_request, uid, None, None, candidate_budget=budget)


async def _search_conversation_page(
    search_request: SearchRequest,
    uid: str,
    request: Request | None,
    response: Response | None,
    *,
    candidate_budget: ListReadBudget | None = None,
    request_budget: ListReadBudget | None = None,
    read: _SearchRead | None = None,
) -> Dict[str, Any]:
    read = read or _SearchRead()
    candidates_only = candidate_budget is not None
    read_budget = candidate_budget or request_budget
    if search_request.speaker_id and search_request.speaker_id != 'user':
        person = await run_blocking(
            db_executor, users_db.get_person, uid, search_request.speaker_id, budget=read_budget
        )
        if person is None:
            raise HTTPException(status_code=404, detail="Speaker not found")

    try:
        start_timestamp, end_timestamp = parse_search_date_range(search_request.start_date, search_request.end_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    # Every path below filters the hydrated rows by this start, so hidden notes neither show nor use up a page.
    start_timestamp = await run_blocking(db_executor, history_gate.HistoryGate(uid).floor_timestamp, start_timestamp)

    exact_conversation_id = parse_exact_conversation_reference(search_request.query)
    if exact_conversation_id:
        return await _search_exact_conversation_reference(
            exact_conversation_id,
            search_request,
            uid,
            start_timestamp,
            end_timestamp,
            read_budget=read_budget,
            candidates_only=candidates_only,
            read=read,
        )

    if not candidates_only and search_request.speaker_id and not (search_request.query or '').strip():
        read.stage = 'speaker_browse'
        return await _browse_speaker_conversations(
            search_request, uid, start_timestamp, end_timestamp, request, response, budget=read_budget, read=read
        )

    effective_page, effective_per_page = clamp_conversation_search_pagination(
        search_request.page, search_request.per_page
    )

    def _typesense_page() -> Dict[str, Any]:
        # These owner-scoped candidates stay server-side until authoritative
        # hydration/recovery below. Only locked rows need an entitlement read.
        search_results = search_conversations(
            query=search_request.query,
            page=effective_page,
            per_page=effective_per_page,
            uid=uid,
            include_discarded=search_request.include_discarded,
            start_date=start_timestamp,
            end_date=end_timestamp,
            speaker_id=search_request.speaker_id,
            include_locked=True,
            read_budget=read_budget,
        )
        return search_results

    # Spoken-word hits (optional transcript-chunk index) are merged on page 1 only so
    # Typesense pagination stays stable. Snippets still attach for every hydrated hit.
    # Over-fetch candidates on page 1 so lock/speaker/date filters can still fill per_page.
    # Page 2 starts at the next Typesense page, so the per_page cut below keeps every hit of this one.
    merge_chunks = effective_page == 1 and bool((search_request.query or '').strip())
    merge_cap = min(effective_per_page * 2, 250) if merge_chunks else effective_per_page

    async def keyword_hits():
        with read.time_step('typesense'):
            results = await run_blocking(db_executor, _typesense_page)
        read.has_candidates = bool(results.get('items'))
        if search_transcript and 'transcript' not in read.timings_ms:
            read.stage = 'transcript'
        return results

    async def transcript_hits():
        with read.time_step('transcript'):
            return await search_transcript_conversation_ids(
                uid,
                search_request.query,
                limit=merge_cap,
                starts_at=start_timestamp,
                ends_at=end_timestamp,
                search_transcript_chunks=vector_db.search_transcript_chunks,
                embed_query=vector_db.embeddings.aembed_query,
                budget=read_budget,
            )

    search_transcript = merge_chunks and vector_db.index is not None and pinecone_enabled()
    read.stage = 'typesense'
    typesense_unavailable = False
    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(keyword_hits())]
            if search_transcript:
                tasks.append(tg.create_task(transcript_hits()))
    except* ConversationSearchUnavailableError:
        typesense_unavailable = True
    if typesense_unavailable:
        raise tag_raise_site(
            HTTPException(status_code=503, detail='Search temporarily unavailable'),
            CONVERSATION_SEARCH_503_RAISE_SITE,
        )
    search_results = tasks[0].result()
    transcript_ids: List[str] = tasks[1].result() if len(tasks) > 1 else []
    typesense_ids = [item.get('id') for item in search_results.get('items', []) if item.get('id')]
    effective_page = search_results.get('current_page', 1)
    effective_per_page = search_results.get('per_page', 10)
    conversation_ids = merge_typesense_page_with_transcript_hits(
        typesense_ids,
        transcript_ids,
        page=effective_page,
        per_page=merge_cap,
    )
    conversations = await _hydrate_search_hits(
        uid, conversation_ids, search_request, read_budget, candidates_only, read
    )
    # Preserve merge order (transcript-first on page 1); Firestore fetch may reshuffle.
    by_id = {c.get('id'): c for c in conversations if c.get('id')}
    conversations = [by_id[cid] for cid in conversation_ids if cid in by_id]
    # Speaker filtering happens here, not in Typesense: the index has no transcript_segments field, so
    # asking Typesense for one 400'd and 500'd the request. The hydrated Firestore documents do carry
    # transcript_segments, so match against those.
    # Date filter also re-applies here: transcript-chunk hits can arrive with one-sided chunk
    # metadata gaps; keep them consistent with Typesense + exact-reference paths.
    conversations = [
        conversation
        for conversation in conversations
        if conversation_matches_speaker(conversation, search_request.speaker_id)
        and conversation_matches_date_range(conversation, start_timestamp, end_timestamp)
    ]
    conversations = [c for i, c in enumerate(conversations) if i < effective_per_page or c.get('id') in typesense_ids]
    if not candidates_only:  # task candidates still go to the lock repair, a write
        conversations = [v3_sync_repeats.as_served(row) for row in conversations]
    # Attach grep-style transcript snippets (start/end for seek-to-moment) before list redaction
    # clears segments on locked rows.
    if (search_request.query or '').strip():
        conversations = attach_match_snippets_to_conversations(conversations, search_request.query)
    if candidates_only:
        return {**search_results, 'items': conversations}
    conversations = [transcribing_hold.project(row) for row in conversations]
    redact_conversations_for_list(conversations)
    search_results['items'] = conversations
    # Recompute total_pages from the effective (clamped) pagination the search actually ran with, not the
    # raw request: search_request.page/per_page are optional and unbounded, so a null/0/huge value here
    # would 500 (None + 1 / len(...) >= None). search_conversations returns clamped current_page/per_page.
    # Internal locked candidates must not leak through pagination metadata.
    unlocked_keyword_hits = sum(1 for cid in typesense_ids if cid in by_id and not by_id[cid].get('is_locked'))
    has_more = len(conversations) >= effective_per_page or unlocked_keyword_hits >= effective_per_page
    search_results['total_pages'] = effective_page + 1 if has_more else effective_page
    return search_results


@router.get(
    "/v1/conversations/{conversation_id}/suggested-apps",
    response_model=ConversationSuggestedAppsResponse,
    tags=['conversations'],
)
async def get_conversation_suggested_apps(
    conversation_id: str,
    uid: str = Depends(auth.get_current_user_uid),
    http_request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
):
    conversation_data = await run_blocking(db_executor, _get_valid_conversation_by_id, uid, conversation_id)
    conversation = deserialize_conversation(conversation_data)

    # Each app costs several independent Firestore/Redis round-trips (reviews,
    # installs, enablement, paid status); hydrate the apps concurrently on the
    # db pool instead of serially, preserving the suggestion order. The cap
    # keeps one request from occupying a large share of the shared pool.
    slots = asyncio.Semaphore(_SUGGESTED_APP_HYDRATION_CONCURRENCY)

    async def hydrate(app_id: str) -> Optional[App]:
        async with slots:
            return await run_blocking(db_executor, _hydrate_suggested_app, app_id, uid)

    hydrated = await asyncio.gather(*(hydrate(app_id) for app_id in conversation.suggested_summarization_apps))
    suggested_apps = [app for app in hydrated if app is not None]
    # A Google Play build gets no Stripe payment link (config.play_billing.hide_payment_links).
    if http_request and play_billing_config.hide_payment_links(http_request.headers, uid):
        for app in suggested_apps:
            if app.payment_link:
                app.payment_link = None

    return {"suggested_apps": [app.model_dump() for app in suggested_apps], "conversation_id": conversation_id}


_SUGGESTED_APP_HYDRATION_CONCURRENCY = 3


def _hydrate_suggested_app(app_id: str, uid: str) -> Optional[App]:
    """One suggested app as GET /v1/apps/{app_id} shows it to this user, or None when unavailable."""
    # Function-scope for the same isolation reason as _validate_reprocess_app_selection.
    from utils.apps import app_for_viewer, get_available_app_by_id_with_reviews, get_is_user_paid_app

    app = app_for_viewer(get_available_app_by_id_with_reviews(app_id, uid), uid)
    if not app:
        return None
    # Add user-specific data
    app.is_user_paid = get_is_user_paid_app(app.id, uid)

    # Add payment link with user reference
    if app.payment_link:
        app.payment_link = f'{app.payment_link}?client_reference_id=uid_{uid}'

    # Generate thumbnail URLs if thumbnails exist
    if app.thumbnails:
        app.thumbnail_urls = [get_app_thumbnail_url(thumbnail_id) for thumbnail_id in app.thumbnails]
    return app


@router.get(
    "/v1/conversations/{conversation_id}/analytics", response_model=ConversationAnalytics, tags=['conversations']
)
def get_conversation_analytics(conversation_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """Per-speaker analytics for a conversation (issue #4481).

    Returns each speaker's talk time, word count, and words per minute, plus the
    conversation totals. Speakers are the account owner ("You"), identified people
    (resolved to their name), and any remaining diarization speakers.
    """
    conversation_data = _get_valid_conversation_by_id(uid, conversation_id, follow_sync_bridge=True)
    # The card check follows the stored identity. A marker on the requested document also revokes access.
    if conversation_data.get('id') != conversation_id:
        _require_shareable_conversation(uid, conversation_id)
    conversation = deserialize_conversation(conversation_data)
    person_ids = conversation.get_person_ids()
    people = users_db.get_people_by_ids(uid, person_ids) if person_ids else []
    names = {p['id']: p.get('name', '') for p in people}
    return build_conversation_analytics(conversation, names)


@router.post(
    "/v1/conversations/{conversation_id}/test-prompt",
    response_model=ConversationTestPromptResponse,
    tags=['conversations'],
)
def test_prompt(
    conversation_id: str,
    request: TestPromptRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "test:prompt")),
):
    conversation_data = _get_valid_conversation_by_id(uid, conversation_id)
    cut = cut_view(read_card(uid, conversation_id, conversation_data))
    if cut is not None:
        conversation_data = {**conversation_data, 'transcript_segments': cut['transcript_segments']}
    conversation = deserialize_conversation(conversation_data)

    full_transcript = "\n".join([seg.text for seg in conversation.transcript_segments if seg.text])

    if not full_transcript:
        raise HTTPException(status_code=400, detail="Conversation has no text content to summarize.")

    require_generated_compute(uid, 'daily_summary')
    try:
        with generated_compute_scope(uid):
            summary = generate_summary_with_prompt(
                full_transcript, request.prompt, language_code=capture_output_language(conversation.language)
            )
    except SummaryProviderError as exc:
        # The provider failed on its own account, so this is an upstream failure and not a fault
        # of the request: report it as one instead of as a 500 the client cannot act on.
        logger.warning("test-prompt summary failed upstream: conversation_id=%s", conversation_id)
        raise HTTPException(
            status_code=504 if exc.timed_out else 502,
            detail='summary_provider_timeout' if exc.timed_out else 'summary_provider_unavailable',
        ) from exc

    return {"summary": summary}


# *********************************************
# *********** MERGING conversations ***********
# *********************************************


async def _require_manual_merge_enabled(_uid: str = Depends(auth.get_current_user_uid)) -> None:
    # Authenticate first, then refuse new requests before charging the merge quota.
    if not default_on('MANUAL_CONVERSATION_MERGE_ENABLED'):
        raise HTTPException(status_code=409, detail='manual_merge_unavailable')


@router.post(
    '/v1/conversations/merge',
    response_model=MergeConversationsResponse,
    tags=['conversations'],
    dependencies=[Depends(_require_manual_merge_enabled)],
)
def merge_conversations(
    request: MergeConversationsRequest,
    background_tasks: BackgroundTasks,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "conversations:merge")),
):
    """Admit completed sources, merge into a new ID asynchronously, then notify the client."""
    from utils.conversations.merge_conversations import validate_merge_compatibility

    if not 2 <= len(request.conversation_ids) <= 100:
        raise HTTPException(status_code=400, detail="Merge requires 2 to 100 conversations")
    if len(request.conversation_ids) != len(set(request.conversation_ids)):
        raise HTTPException(status_code=400, detail="Cannot merge duplicate conversations.")

    conversations = []
    for conv_id in request.conversation_ids:
        conv = _get_valid_conversation_by_id(uid, conv_id)
        if conv is None:
            raise HTTPException(status_code=404, detail=f"Conversation {conv_id} not found")
        conversations.append(conv)

    is_valid, error_message, warning_message = validate_merge_compatibility(conversations)
    if not is_valid:
        raise HTTPException(status_code=400, detail=error_message)

    if any(
        row.get('id') != cid or not media_disclosure.mergeable(uid, row)
        for cid, row in zip(request.conversation_ids, conversations)
    ):
        raise HTTPException(status_code=409, detail='Conversation unavailable for merge')

    # Every manual merge needs durable admission/recovery. The broader lifecycle
    # canary still controls capture/finalization; it cannot disable this safety
    # contract or send a subset of users through non-recoverable source cleanup.
    job = lifecycle_service.merge_jobs.admit(uid, request.conversation_ids, request.reprocess)
    if job is None:
        raise HTTPException(status_code=409, detail='Conversation changed during merge admission')
    background_tasks.add_task(lifecycle_service.merge_jobs.run, job['job_id'], job['dispatch_generation'])
    return MergeConversationsResponse(
        job_id=job['job_id'],
        status='merging',
        message='Merge started',
        warning=warning_message,
        conversation_ids=request.conversation_ids,
        merged_conversation_id=job['merge_target_id'],
    )


@router.get('/v1/conversations/merge/{job_id}', response_model=MergeJobStatusResponse, tags=['conversations'])
def get_merge_job_status(job_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """Poll a manual merge independently of the visibility of its sources or target."""
    status = lifecycle_service.merge_jobs.get_status(uid, job_id)
    if status is None:
        raise HTTPException(status_code=404, detail='Merge job not found')
    return status


@router.post(
    '/v1/conversations/{conversation_id}/summary/open',
    response_model=Conversation,
    tags=['conversations'],
    description=(
        "Generate the one summary of a historical conversation (`summary_on_open: true`) when its owner opens it. "
        "Summary only: no memories, tasks, apps or notifications. `X-Omi-Summary-Outcome` is `existing` (no model "
        "call) or `generated`. Typed refusals: 404, 409 (`conversation_locked`, `conversation_discarded`, "
        "`not_historical`, `byok_keys_required`, `conversation_processing_in_progress`), 402, 429 with Retry-After, "
        "502 `summary_unavailable`, 503 `historical_summary_disabled` or retryable `historical_summary_retry`."
    ),
)
def open_historical_summary(
    conversation_id: str,
    response: Response = None,  # type: ignore[assignment]
    uid: str = Depends(auth.get_current_user_uid),
):
    from utils.conversations import historical_summary

    body, outcome = historical_summary.open_summary(uid, conversation_id)
    if response is not None:
        response.headers[historical_summary.OUTCOME_HEADER] = outcome
    return body


@router.get(
    '/v1/conversations/{conversation_id}/summary/stream',
    tags=['conversations'],
    response_class=StreamingResponse,
    responses={
        200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}},
        409: {
            'description': 'Another summary writer holds the lease; poll conversation detail.',
            'content': {
                'application/json': {
                    'schema': {
                        'type': 'object',
                        'properties': {'detail': {'type': 'string', 'const': 'summary_in_progress'}},
                        'required': ['detail'],
                    }
                }
            },
        },
    },
)
async def conversation_summary_stream(
    conversation_id: str,
    uid: str = Depends(auth.get_current_user_uid),
    request: Request = cast(Request, None),
):
    def reject_live_target(conversation):
        if v3_policy.live_summary_target(conversation) and not conversation.get('v3_unlocked'):
            detail = 'use_live_recap_stream' if live_recap_enabled(uid) else 'live_recap_unavailable'
            raise HTTPException(404, detail)

    conversation = await run_blocking(db_executor, _get_valid_conversation_by_id, uid, conversation_id)
    reject_live_target(conversation)
    await run_blocking(db_executor, require_generated_compute, uid, 'conversation_v3_summary_open')
    detail_intent = request.headers.get('X-Omi-Recording-Detail') if request is not None else None
    gated = conversation.get('v3_unopened') is True
    if gated and detail_intent is None and v3_unopened.opened_by(request):
        detail_intent = '1'
    if gated and request is not None and getattr(request, 'query_params', {}).get('status_poll') == '1':
        detail_intent = '0'
    if detail_intent == '1':
        v3_first_open.note(uid, conversation)
    first_open_gating = v3_summary_first_open_gating_enabled()
    promote_llm = detail_intent == '1' and (gated or first_open_gating or background_outline_flex_enabled())
    allow_generation = detail_intent == '1' if gated else not first_open_gating or detail_intent != '0'
    if allow_generation and v3_policy.needs_open_reconcile(conversation, promote_llm=promote_llm):
        retry_outline = promote_llm and not first_open_gating and v3_policy.outline_recovery_target(conversation)
        reconcile_pending = True
        try:
            work = start_background_task(
                _reconcile_detail_open(uid, conversation_id, promote_llm=promote_llm, retry_outline=retry_outline),
                name='v3-reconcile-open',
                bounded_provider_failure=True,
            )
            reconcile_pending = await asyncio.wait_for(asyncio.shield(work), timeout=8) == 'busy'
        except Exception as exc:
            logger.warning('event=v3_on_open_reconcile outcome=stored exception_type=%s', type(exc).__name__)
        conversation = await run_blocking(db_executor, _get_valid_conversation_by_id, uid, conversation_id)
        reject_live_target(conversation)
        if (
            reconcile_pending
            and promote_llm
            and not first_open_gating
            and conversation.get('v3_process_failure_reason') == 'outline'
        ):
            # The builder may still be recovering the outline after the wait above. A notes write
            # on the fallback could clear the failure marker before the builder publishes.
            allow_generation = False
    token = await v3_summary.prepare(uid, conversation, promote_llm=promote_llm) if allow_generation else None
    if gated and promote_llm:
        # Claim the foreground writer first. The queued task reuses its notes and handles memories.
        promoted = False
        try:
            promoted = await run_blocking(db_executor, v3_unopened.promote, uid, conversation)
        finally:
            if token and not promoted:
                await run_blocking(db_executor, v3_summary.leases.release, uid, 'summary-' + conversation['id'], token)
        if not promoted:
            raise HTTPException(409, 'summary_promotion_failed')
    return StreamingResponse(
        v3_summary.stream(uid, conversation, token=token, allow_generation=allow_generation),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache'},
    )


@router.get(
    '/v1/conversations/{conversation_id}/summary/wait',
    response_model=Conversation,
    include_in_schema=False,
)
async def wait_for_conversation_summary(
    conversation_id: str,
    request: Request,
    response: Response,
    until: Literal['outline', 'summary'] = Query('summary'),
    uid: str = Depends(auth.get_current_user_uid),
):
    """Hold the request until the ended conversation reaches `until`, then answer as the detail read does.

    `until=outline` returns once the builder has committed it with its outline (title, emoji, one-liner,
    summary still to come); `until=summary` (the default) once the summary is stored. `X-Omi-Summary-Wait`
    says where the row stands: `ready` (done or failed), `outline` (committed, summary to come) or
    `timeout` (the wait ran out first). The body is always the conversation as it stands, so the caller
    needs no second read.
    """
    # Experiment fast_end_feedback. For an account it is off for, the path answers as an unknown route does.
    await reliability_experiments.warm(uid)
    if not v3_summary_wake.enabled(uid):
        v3_metrics.observe_summary_wait(until, 'off')
        raise HTTPException(status_code=404, detail='Not Found')

    def read_visible():
        row = _get_valid_conversation_by_id(uid, conversation_id, follow_sync_bridge=True, summary_wait=True)
        _assert_detail_visible(row, None)
        return row

    async def read():
        return await run_blocking(db_executor, read_visible)

    async def disconnected():
        return await request.is_disconnected()

    _, state = await v3_summary_wake.wait(uid, conversation_id, read, disconnected, until=until)
    response.headers['X-Omi-Summary-Wait'] = state
    detail = await run_blocking(
        db_executor, lambda: get_conversation_by_id(conversation_id, None, None, uid, False, None, None, None)
    )
    # A summary wait can expire with an outline on the row. The header still describes the row.
    v3_metrics.observe_summary_wait(until, 'timeout' if until == 'summary' and state == 'outline' else state)
    return detail


@router.get(
    '/v1/conversations/{conversation_id}/summary/live-catchup/stream',
    tags=['conversations'],
    response_class=StreamingResponse,
    responses={200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}}},
)
async def conversation_live_catchup_stream(
    conversation_id: str, uid: str = Depends(auth.get_current_user_uid), request: Request = cast(Request, None)
):
    from utils.conversations.v3.recap_telemetry import observe

    if not live_recap_enabled(uid):
        raise HTTPException(404, 'live_recap_unavailable')
    observation = observe(uid, request.headers if request is not None else Headers())
    observation.record('request_received')
    try:
        row = await run_blocking(db_executor, _get_valid_conversation_by_id, uid, conversation_id)
        if row.get('id') != conversation_id or not v3_policy.live_summary_target(row):
            raise HTTPException(status_code=404, detail='Live conversation not available')
        if not live_recap_enabled(uid):
            raise HTTPException(404, 'live_recap_unavailable')
        await run_blocking(db_executor, require_generated_compute, uid, 'conversation_v3_summary_open')
    except HTTPException:
        observation.record('admission_refused')
        raise
    token = await v3_summary.prepare(uid, row, live=True, observation=observation)
    return StreamingResponse(
        v3_summary.stream(uid, row, token=token, live=True, observation=observation),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache'},
    )

"""User-account HTTP surface: profile, onboarding, webhooks,
tokens, subscriptions, and the account-deletion wipe runner.

The OIDC-posted wipe endpoint is the sole wipe executor in production (startup
rejects inline or incomplete dispatch), so destructive-lifecycle invariants
concentrate here even though most routes are plain users/{uid} CRUD.
"""

from __future__ import annotations

from utils.conversations.retry_unreadable import retry_if_unreadable
from utils.conversations.layer import read_live_product
import re
import uuid
from typing import Annotated, List, Dict, Any, Union, Optional
import functools
import asyncio

import pytz
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from database import (
    conversations as conversations_db,
    memories as memories_db,
    chat as chat_db,
    notifications as notification_db,
    daily_summaries as daily_summaries_db,
    llm_usage as llm_usage_db,
    recurring_voice_privacy,
    rpc_deadline,
    users as users_db,
)
import database.device_pairing_state as device_pairing_state_db
from utils.other.firestore_transient import is_firestore_transient
from omi_logging import trace_context
from database._client import get_customer_firestore_client
from database.firestore_read_origin import read_origin
from database.go_queue_erase import ERASE_LEASE_SECONDS
from services.users.go_queue_erase import go_queue_erase_required
from database.sync_jobs import release_job_run_lock, try_acquire_job_run_lock
from services.users.data_export import iter_user_data_export, iter_user_data_export_streaming
from services.users.data_export_response import DataExportStreamingResponse
from services.users.account_deletion import run_deletion_wipe_with_lease
from routers.account_deletion import router as account_deletion_router
from database.app_review_config import should_hide_subscription_ui
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from database.webhook_health import record_dev_webhook_success
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversations import get_in_progress_conversation, get_conversation
from database.redis_db import (
    set_user_webhook_url_only_db,
    disable_user_webhook_db,
    enable_user_webhook_db,
    set_user_preferred_app,
    set_user_data_protection_level,
    get_generic_cache,
    release_generic_cache,
    set_generic_cache,
)

from utils.storefront_copy import format_money
from database.users import (
    claim_deletion_wipe_for_task,
    resolve_deletion_wipe_job_id,
    set_user_transcription_preferences,
)
from utils import ai_profile_refresh, billing_recovery, local_currency, screen_vector_entitlements
from utils import auto_monthly
from utils.observability.fallback import record_fallback
from utils.observability.reasons import RetryReason
from utils.workers.retry import retry_response
from utils.other.account_gate_http import account_gate_busy_http_exception
from config import play_billing as play_billing_config
from config import prepaid_code_redeem as prepaid_code_config
from config import shopify_prepaid_grant as shopify_grant_config
from utils import shopify_prepaid_grants, subscription_mutation
import database.play_subscriptions as play_subscriptions_db
from config.daily_summary_depth import DailySummaryDepth
from utils.sync.held_audio_summary import attach_subscription_batch_held_audio, attach_subscription_held_audio
from config.stt_cap_dispatch import any_execution_admission_enabled as funded_processing_enabled
from utils.generated_compute import require_generated_compute, generated_compute_configured
from models.users import PlayBillingConfig, ProcessingBacklog
from config.stt_provider_policy import supports_live_multilingual_mode
from utils.user_language import normalize_user_language
from utils.marketplace_reviewers import is_marketplace_reviewer
from database.users import *
from utils.conversations import deletion_batch_purge
from utils.conversations.factory import deserialize_conversation, deserialize_conversations
from utils.conversations.outgoing import ask_again_if_unread
from typing import Optional
from datetime import datetime, time, timedelta

from models.users import (
    AIUserProfileResponse,
    TranscriptionAllowanceSnapshot,
    ChatUsageQuota,
    ChatQuotaUnit,
    WebhookType,
    webhook_url_from_setting,
    UserSubscriptionResponse,
    Subscription,
    SubscriptionPlan,
    SubscriptionStatus,
    PlanLimits,
    PlanType,
    PricingOption,
    PhoneCallQuota,
)
from utils.phone_calls import get_quota_snapshot as get_phone_call_quota_snapshot
from utils.default_summary_template import DEFAULT_SUMMARY_APP_ID, default_summary_app
from utils.apps import get_available_app_by_id
from database import cloud_admission_grace
from database.fsr_read_cache import fresh_cache_reads, observe_funding_snapshot
from utils.served_cancel_flag import with_served_cancel_flag
from utils.subscription import (
    DESKTOP_CHAT_BYOK_PROVIDER,
    resolve_transcription_allowance,
    request_has_llm_byok_key,
    request_has_byok_provider,
    enforce_chat_quota,
    get_chat_quota_snapshot,
    get_basic_plan_limits,
    get_default_basic_subscription,
    get_paid_plan_definitions,
    get_plan_display_name,
    get_plan_limits,
    plan_uses_overage,
    free_plan_has_monthly_minutes,
    free_plan_uploads_use_cloud,
    get_plan_features,
    pairing_cloud_window_ends_at,
    get_monthly_usage_for_subscription,
    neo_grandfather_until,
    reconcile_basic_plan_with_stripe,
    filter_plans_for_user,
    should_show_new_plans,
    adapt_plans_for_legacy_client,
    wire_plan_for_client,
    legacy_plan_features,
)
from utils import stripe as stripe_utils
from utils.cloud_tasks import (
    AccountDeletionTaskAuthentication,
    account_deletion_queue_path,
    get_account_deletion_tasks_max_attempts,
    verify_account_deletion_cloud_tasks_oidc,
    verify_cloud_tasks_oidc,
    verify_conversation_batch_purge_cloud_tasks_oidc,
)
from database import (
    batch_pipeline_conversation_purge_scans,
    conversation_batch_purge_jobs,
    speaker_evidence_verification as evidence_verification,
)
from database.speaker_auto_enroll import NewerPrivacyChoiceSaved
from database.speaker_evidence_verification import observe_sweep
from utils.executors import db_executor, erasure_executor, llm_executor, run_blocking
from utils.hidden_paywall_signups import start_hidden_signup_check
from utils.http_client import UnsafeWebhookURLError, safe_request_target
from utils.log_sanitizer import sanitize
from utils.llm.followup import followup_question_prompt
from utils.notifications import send_notification, send_training_data_submitted_notification
from utils.llm.external_integrations import generate_comprehensive_daily_summary
from utils.other.notifications import (
    DAILY_SUMMARY_DECLINE_LOCKED,
    bound_daily_summary_conversations,
    generate_daily_summary_on_demand,
    local_day_bounds_utc,
    local_day_start,
)
from models.notification_message import NotificationMessage
from models.daily_summary import DailySummaryResponse
from utils.daily_summary_validation import (
    DailySummaryUnavailable,
    require_daily_summary,
)
from utils.other.daily_recap import delivery_allowed as daily_summary_delivery_allowed
from utils.memory.learned_today import memories_learned_payload, memory_review_card_block
from utils.other import endpoints as auth
from utils.other import recap_window
from utils.billing_reads import billing_read_budget, read_billing_db, read_billing_stripe, run_billing_read, stripe_read
from utils.other.storage import (
    delete_all_conversation_recordings,
)
from utils.byok import (
    get_byok_key,
    invalidate_byok_state_cache,
    peppered_fingerprint,
)
import logging

logger = logging.getLogger(__name__)

router = APIRouter()
router.include_router(account_deletion_router)


class MigrationRequest(BaseModel):
    type: str
    id: str
    target_level: str


class MigrationTargetRequest(BaseModel):
    target_level: str


class BatchMigrationRequest(BaseModel):
    requests: List[MigrationRequest]


class MigrationStatusResponse(BaseModel):
    status: str
    message: Optional[str] = None


class MigrationRequestsResponse(BaseModel):
    needs_migration: List[Dict[str, Any]] = Field(default_factory=list)


class UserStatusResponse(BaseModel):
    status: str
    message: Optional[str] = None


class UserDataExportResponse(BaseModel):
    profile: Dict[str, Any] = Field(default_factory=dict)
    conversations: List[Dict[str, Any]] = Field(default_factory=list)
    conversation_photo_manifest: List[Dict[str, Any]] = Field(default_factory=list)
    frame_requests: List[Dict[str, Any]] = Field(default_factory=list)
    frame_vision_receipts: List[Dict[str, Any]] = Field(default_factory=list)
    conversation_keyframe_jobs: List[Dict[str, Any]] = Field(default_factory=list)
    memories: List[Dict[str, Any]] = Field(default_factory=list)
    memory_review_data: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)
    memory_ledger_data: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)
    jit_data: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)
    people: List[Dict[str, Any]] = Field(default_factory=list)
    action_items: List[Dict[str, Any]] = Field(default_factory=list)
    task_data: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)
    chat_messages: List[Dict[str, Any]] = Field(default_factory=list)
    export_complete: Optional[bool] = None


class OnboardingStateResponse(BaseModel):
    completed: bool = False
    acquisition_source: str = ''
    device_onboarding_completed: bool = False


class UserLanguageUpdateResponse(UserStatusResponse):
    single_language_mode: bool


class DailySummaryTestResponse(UserStatusResponse):
    summary_id: str
    conversations_count: int


# response_model omitted: include_in_schema=False Cloud Tasks handler; JSONResponse
# status codes drive queue retry/ack behavior.
@router.post('/v1/users/account-deletion-wipes/run', include_in_schema=False)
async def run_account_deletion_wipe(
    request: Request,
    task_authentication: AccountDeletionTaskAuthentication = Depends(verify_account_deletion_cloud_tasks_oidc),
):
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError('payload must be a JSON object')
        if 'job_id' not in payload:
            raise ValueError('job_id must be a non-empty string')
        wipe_job_id = payload['job_id']
        if not isinstance(wipe_job_id, str) or not wipe_job_id:
            raise ValueError('job_id must be a non-empty string')
        resolution_fn = resolve_deletion_wipe_job_id
        resolution_arg = wipe_job_id
    except Exception as e:
        logger.error(f'account_deletion handler: invalid payload, dropping task: {sanitize(str(e))}')
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'invalid_payload'})

    try:
        resolution = await run_blocking(db_executor, resolution_fn, resolution_arg)
    except Exception as e:
        logger.error(f'account_deletion handler: job resolution failed, will retry: {sanitize(str(e))}')
        return JSONResponse(status_code=500, content={'status': 'retry'})

    resolution_outcome = resolution.get('outcome') if isinstance(resolution, dict) else None
    uid = resolution.get('uid') if isinstance(resolution, dict) else None
    if resolution_outcome != 'resolved' or not isinstance(uid, str) or not uid:
        logger.warning('account_deletion handler: dropping task resolution=%s', resolution_outcome)
        return JSONResponse(
            status_code=200, content={'status': 'dropped', 'reason': resolution_outcome or 'invalid_job'}
        )

    receipt = None
    if verification_token := payload.get(evidence_verification.TASK_FIELD):
        defer, receipt = await run_blocking(
            db_executor,
            evidence_verification.admit_task,
            uid,
            wipe_job_id,
            verification_token,
            account_deletion_queue_path(),
            request.headers.get('x-cloudtasks-queuename', ''),
            request.headers.get('x-cloudtasks-taskname', ''),
            task_authentication.retry_count,
        )
        if defer:
            return retry_response(RetryReason.CALLBACK_PENDING)

    lock_key = f'account-deletion:{uid}'
    needs_erase = resolution.get('erase_armed') is True or go_queue_erase_required()
    lease = (ERASE_LEASE_SECONDS,) if needs_erase else ()
    lock_token = await run_blocking(db_executor, try_acquire_job_run_lock, lock_key, *lease)
    if not lock_token:
        logger.warning(f'account_deletion handler: run-lock held for {uid}, deferring')
        return JSONResponse(status_code=409, content={'status': 'locked'})

    release_lock = True
    try:
        claim_status = (
            await run_blocking(db_executor, claim_deletion_wipe_for_task, uid, expected_job_id=wipe_job_id)
            if needs_erase
            else await run_blocking(db_executor, claim_deletion_wipe_for_task, uid)
        )
        if claim_status == 'completed':
            return JSONResponse(status_code=200, content={'status': 'acked', 'job_status': 'completed'})
        if claim_status == 'running':
            return JSONResponse(status_code=409, content={'status': 'running'})
        if claim_status == 'erase_required':
            return JSONResponse(status_code=409, content={'status': 'retry'})
        if claim_status != 'claimed':
            logger.warning(f'account_deletion handler: non-actionable task for {uid}, claim_status={claim_status}')
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': claim_status})

        max_attempts = get_account_deletion_tasks_max_attempts()
        terminal = task_authentication.retry_count >= max_attempts - 1
        erase_args = (wipe_job_id,) if needs_erase else ()
        with observe_sweep(receipt):
            outcome = await run_deletion_wipe_with_lease(
                uid, task_authentication.retry_count, terminal, lock_token, *erase_args
            )
        if outcome:
            if receipt is not None:
                await run_blocking(db_executor, evidence_verification.complete_task, receipt)
            return JSONResponse(status_code=200, content={'status': 'done' if outcome is True else outcome})

        if terminal:
            logger.error(
                f'account_deletion handler: final attempt {task_authentication.retry_count + 1} failed for {uid}'
            )
            return JSONResponse(status_code=200, content={'status': 'failed_final'})

        logger.warning(
            f'account_deletion handler: attempt {task_authentication.retry_count + 1} failed for {uid}, will retry'
        )
        return JSONResponse(status_code=500, content={'status': 'retry'})
    except asyncio.CancelledError:
        release_lock = False
        logger.warning(f'account_deletion handler cancelled for {uid}; preserving run-lock until TTL')
        raise
    finally:
        if release_lock:
            await run_blocking(db_executor, release_job_run_lock, lock_key, lock_token)


# Rides the conversation-erasure queue with the account-deletion invoker identity; dispatched by the purge reconciler.
# Path must equal utils.cloud_tasks.CONVERSATION_BATCH_PURGE_PATH (pinned by its test).
@router.post('/v1/conversations/deletion-batch-purges/run', include_in_schema=False)
async def run_conversation_batch_purge(
    request: Request,
    retry_count: int = Depends(verify_conversation_batch_purge_cloud_tasks_oidc),
):
    try:
        payload = await request.json()
        job_id = payload.get('job_id') if isinstance(payload, dict) else None
        generation = payload.get('generation') if isinstance(payload, dict) else None
        kind = payload.get('kind', 'batch_purge') if isinstance(payload, dict) else None
        if not isinstance(job_id, str) or not job_id or not isinstance(generation, int) or generation < 1:
            raise ValueError('job_id and a positive generation are required')
        if kind not in {'batch_purge', 'erasure', 'partial_erasure', 'session_audio'}:
            raise ValueError('unknown obligation kind')
    except Exception as e:
        logger.error(f'conversation_batch_purge handler: invalid payload, dropping task: {sanitize(str(e))}')
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'invalid_payload'})

    if kind == 'erasure':
        # An accepted delete's cascade erasure; the eraser is the delete route's own cascade.
        from routers.conversations import erase_accepted_conversation
        from utils.conversations.merge_conversations import hide_held_voice_samples

        run = functools.partial(
            conversation_batch_purge_jobs.run_erasure_job,
            erase=erase_accepted_conversation,
            hide=hide_held_voice_samples,
        )
    elif kind == 'partial_erasure':
        # A delete whose request did not finish and that keeps the tasks.
        from routers.conversations import erase_interrupted_delete

        run = functools.partial(
            conversation_batch_purge_jobs.run_erasure_job,
            erase=erase_interrupted_delete,
            collection=conversation_batch_purge_jobs.PARTIAL_ERASURE_COLLECTION,
        )
    elif kind == 'session_audio':
        run = deletion_batch_purge.run_session_audio
    elif job_id.startswith(conversation_batch_purge_jobs.SOURCE_PREFIX):
        run = deletion_batch_purge.run_source
    else:
        run = batch_pipeline_conversation_purge_scans.run_job
    try:
        outcome = await run_blocking(erasure_executor, run, job_id, generation)
    except Exception as e:
        if is_firestore_transient(e):
            return retry_response(RetryReason.DEPENDENCY_WARMING)
        # The obligation stays durable; the queue retries and the reconciler redrives.
        logger.warning(
            f'conversation_batch_purge handler: attempt {retry_count + 1} failed kind={kind} job={job_id} '
            f'generation={generation}: {type(e).__name__}: {sanitize(str(e))}'
        )
        return JSONResponse(status_code=500, content={'status': 'retry'})
    logger.info('conversation_batch_purge handler: job=%s generation=%d outcome=%s', job_id, generation, outcome)
    if kind == 'erasure' and outcome == 'expired_transaction':
        raise account_gate_busy_http_exception()
    return JSONResponse(status_code=200, content={'status': 'done', 'outcome': outcome})


# ***********************************************
# ************* DEVELOPER WEBHOOKS **************
# ***********************************************


class SetUserWebhookUrlRequest(BaseModel):
    url: str


@router.put('/v1/users/developer/webhook/{wtype}', tags=['v1'], response_model=UserStatusResponse)
def update_user_webhook_endpoint(
    wtype: WebhookType, data: SetUserWebhookUrlRequest, uid: str = Depends(auth.get_current_user_uid)
):
    """Update the URL without implicitly enabling delivery; the explicit switch owns that state."""
    url = data.url
    # Reject a non-public target at configuration time, so an internal/loopback/metadata address
    # is a 400 here rather than an SSRF from the backend's network position at delivery time.
    target = webhook_url_from_setting(wtype, url)
    if target:
        try:
            safe_request_target(target)
        except (UnsafeWebhookURLError, ValueError):
            # UnsafeWebhookURLError: non-public/unresolvable target. ValueError: the shared URL
            # validator raises it for a malformed URL (e.g. an invalid IPv6 literal) — both are a
            # bad configuration, so answer 400 rather than letting it escape as a 500.
            raise HTTPException(status_code=400, detail='Webhook URL must be a valid public http(s) address')
    set_user_webhook_url_only_db(uid, wtype, url)
    if not target:
        disable_user_webhook_db(uid, wtype)
    return {'status': 'ok'}


@router.post('/v1/users/developer/webhook/{wtype}/enable', tags=['v1'], response_model=UserStatusResponse)
def enable_user_webhook_endpoint(wtype: WebhookType, uid: str = Depends(auth.get_current_user_uid)):
    enable_user_webhook_db(uid, wtype)
    record_dev_webhook_success(uid, wtype.value)
    return {'status': 'ok'}


# *************************************************
# ************* RECORDING PERMISSION **************
# *************************************************


@router.delete('/v1/users/store-recording-permission', tags=['v1'], response_model=UserStatusResponse)
def delete_permission_and_recordings(uid: str = Depends(auth.get_current_user_uid)):
    set_user_store_recording_permission(uid, False)
    delete_all_conversation_recordings(uid)
    return {'status': 'ok'}


# *************************************************
# ************* ONBOARDING STATE ******************
# *************************************************


@router.get('/v1/users/onboarding', tags=['v1'], response_model=OnboardingStateResponse)
def get_onboarding_state(uid: str = Depends(auth.get_current_user_uid)):
    """Get the user's onboarding state (completed status, acquisition source, etc.)."""
    state = get_user_onboarding_state(uid)
    # The client-visible state remains backward compatible, while the backend
    # issues a separate short-lived admission consumed by the listen runtime.
    # A client cannot create this marker by setting the websocket flag.
    ensure_backend_onboarding_admission(uid)
    return {
        'completed': state.get('completed', False),
        'acquisition_source': state.get('acquisition_source', ''),
        'device_onboarding_completed': state.get('device_onboarding_completed', False),
    }


# *************************************************
# ************* PRIVATE CLOUD SYNC ****************
# *************************************************


@router.post('/v1/users/private-cloud-sync', tags=['v1'], response_model=UserStatusResponse)
def set_private_cloud_sync(request: Request, value: bool, uid: str = Depends(auth.get_current_user_uid)):
    started = getattr(request.state, 'omi_request_started_monotonic', rpc_deadline.now())
    outer_deadline = getattr(request.state, 'omi_request_deadline_monotonic', float('inf'))
    # Leave room for rollback and response serialization below the HTTP cutoff.
    deadline = min(started + 20, outer_deadline - 2)
    trace = trace_context(dict(request.scope.get('headers', ())))
    try:
        set_user_private_cloud_sync_enabled(uid, value, request_deadline=deadline, trace_id=trace[0] if trace else '-')
    except NewerPrivacyChoiceSaved:
        # Not a 503: a client repeats that, and the repeat would undo the later choice.
        raise HTTPException(status_code=409, detail={'code': 'privacy_choice_superseded'}) from None
    except Exception as error:
        retryable = (rpc_deadline.RpcDeadlineExceeded, DeadlineExceeded, ServiceUnavailable)
        # The SDK's rollback can mask a begin or commit deadline with its own error.
        if not isinstance(error, retryable) and not isinstance(error.__context__, retryable):
            raise
        raise HTTPException(
            status_code=503,
            detail={'code': 'privacy_write_unavailable', 'retryable': True},
            headers={'Retry-After': '1'},
        ) from None
    return {'status': 'ok'}


@router.post('/v1/users/recurring-voice-privacy/sweep', include_in_schema=False)
@read_origin('job:recurring_voice_privacy_scrub')
def resume_recurring_voice_privacy(_retry_count: int = Depends(verify_cloud_tasks_oidc)):
    try:
        return recurring_voice_privacy.resume_pending_scrubs()
    except (rpc_deadline.RpcDeadlineExceeded, DeadlineExceeded, ServiceUnavailable):
        raise HTTPException(status_code=503, detail='Privacy sweep temporarily unavailable') from None


# ****************************************
# ************* PEOPLE CRUD **************
# ****************************************


# **********************************************************
# ************* RANDOM JOAN SPECIFIC FEATURES **************
# **********************************************************


class FollowupQuestionResponse(BaseModel):
    """Response for the Joan follow-up question endpoint (a generated prompt)."""

    result: str = Field(description='Generated follow-up question prompt text.')


@router.delete('/v1/joan/{memory_id}/followup-question', tags=['v1'], response_model=FollowupQuestionResponse)
def delete_followup_question_endpoint(memory_id: str, uid: str = Depends(auth.get_current_user_uid)):
    if memory_id == '0':
        memory = get_in_progress_conversation(uid)
        if not memory:
            raise HTTPException(status_code=400, detail='No memory in progres')
    else:
        with retry_if_unreadable('conversation_visibility'):
            memory = read_live_product(get_conversation, uid, memory_id)
    if not memory or memory.get('deleted', False) or memory.get('recording') or is_pre_pairing_quarantined(memory):
        raise HTTPException(status_code=404, detail='Conversation not found')
    if memory.get('is_locked', False):
        raise HTTPException(status_code=402, detail='A paid plan is required to access this conversation.')
    memory = deserialize_conversation(memory)
    return {'result': followup_question_prompt(uid, memory.transcript_segments)}


# **************************************
# ************* Analytics **************
# **************************************


# Language


class SetUserLanguageRequest(BaseModel):
    language: str


@router.patch('/v1/users/language', tags=['v1'], response_model=UserLanguageUpdateResponse)
def set_user_language(data: SetUserLanguageRequest, uid: str = Depends(auth.get_current_user_uid)):
    """Set the user's preferred language (e.g., 'en', 'vi', etc.)."""
    language = normalize_user_language(data.language)
    if not language:
        raise HTTPException(status_code=400, detail="A supported language code is required")
    single_language_mode = not supports_live_multilingual_mode(language) or (
        language != 'multi' and bool(get_user_transcription_preferences(uid).get('single_language_mode'))
    )
    set_user_language_preference(uid, language)
    set_user_transcription_preferences(uid, single_language_mode=single_language_mode)
    return {'status': 'ok', 'single_language_mode': single_language_mode}


# *************************************************
# ********** Transcription Preferences ************
# *************************************************


# **************************************
# ********* Data Protection ************
# **************************************


@router.post('/v1/users/migration/requests', tags=['v1'], response_model=MigrationStatusResponse)
def handle_migration_requests(
    request: Union[MigrationRequest, MigrationTargetRequest], uid: str = Depends(auth.get_current_user_uid)
):
    """
    Handles data migration requests.
    - If 'id' and 'type' are present, it migrates a single object.
    - Otherwise, it initiates the data migration process for a 'target_level'.
    """
    if request.target_level != 'enhanced':
        raise HTTPException(status_code=400, detail="Invalid target_level. Only migration to 'enhanced' is supported.")
    if isinstance(request, MigrationRequest):
        # This is for migrating a single object
        if request.type == 'conversation':
            try:
                conversations_db.migrate_conversations_level_batch(uid, [request.id], request.target_level)
                return {'status': 'ok'}
            except Exception as e:
                logger.error(f"Failed to migrate conversation {request.id}: {sanitize(str(e))}", exc_info=True)
                raise HTTPException(status_code=500, detail=f"Failed to migrate conversation {request.id}")
        elif request.type == 'memory':
            try:
                memories_db.migrate_memories_level_batch(uid, [request.id], request.target_level)
                return {'status': 'ok'}
            except Exception as e:
                logger.error(f"Failed to migrate memory {request.id}: {sanitize(str(e))}", exc_info=True)
                raise HTTPException(status_code=500, detail=f"Failed to migrate memory {request.id}")
        elif request.type == 'chat':
            try:
                chat_db.migrate_chats_level_batch(uid, [request.id], request.target_level)
                return {'status': 'ok'}
            except Exception as e:
                logger.error(f"Failed to migrate chat message {request.id}: {sanitize(str(e))}", exc_info=True)
                raise HTTPException(status_code=500, detail=f"Failed to migrate chat message {request.id}")
        else:
            raise HTTPException(status_code=400, detail=f"Unknown object type for migration: {request.type}")
    elif isinstance(request, MigrationTargetRequest):
        # This is for starting the migration process
        set_migration_status(uid, request.target_level)
        return {'status': 'ok', 'message': 'Migration status set.'}


@router.get('/v1/users/migration/requests', tags=['v1'], response_model=MigrationRequestsResponse)
def get_migration_requests(target_level: str, uid: str = Depends(auth.get_current_user_uid)):
    """Checks which documents need to be migrated to the target level."""
    if target_level != 'enhanced':
        raise HTTPException(status_code=400, detail="Invalid target_level. Only migration to 'enhanced' is supported.")

    conversations_to_migrate = conversations_db.get_conversations_to_migrate(uid, target_level)
    memories_to_migrate = memories_db.get_memories_to_migrate(uid, target_level)
    chats_to_migrate = chat_db.get_chats_to_migrate(uid, target_level)
    needs_migration = conversations_to_migrate + memories_to_migrate + chats_to_migrate
    return {"needs_migration": needs_migration}


@router.post('/v1/users/migration/batch-requests', tags=['v1'], response_model=MigrationStatusResponse)
def handle_batch_migration_requests(
    batch_request: BatchMigrationRequest, uid: str = Depends(auth.get_current_user_uid)
):
    """Migrates a batch of data objects to the target protection level."""
    if any(req.target_level != 'enhanced' for req in batch_request.requests):
        raise HTTPException(status_code=400, detail="Invalid target_level. Only migration to 'enhanced' is supported.")
    errors = []

    # Group requests by type and target_level
    grouped_requests: Dict[tuple[str, str], List[str]] = {}
    for req in batch_request.requests:
        key = (req.type, req.target_level)
        if key not in grouped_requests:
            grouped_requests[key] = []
        grouped_requests[key].append(req.id)

    for (req_type, target_level), ids in grouped_requests.items():
        try:
            if req_type == 'conversation':
                conversations_db.migrate_conversations_level_batch(uid, ids, target_level)
            elif req_type == 'memory':
                memories_db.migrate_memories_level_batch(uid, ids, target_level)
            elif req_type == 'chat':
                chat_db.migrate_chats_level_batch(uid, ids, target_level)
            else:
                errors.append(f"Unknown object type for migration: {req_type}")
        except Exception as e:
            logger.error(f"Failed to migrate batch of type {req_type}: {sanitize(str(e))}", exc_info=True)
            errors.append(f"Failed to migrate batch of type {req_type}")

    if errors:
        raise HTTPException(status_code=500, detail={"message": "Some objects failed to migrate.", "errors": errors})

    return {'status': 'ok'}


@router.post(
    '/v1/users/migration/requests/data-protection-level/finalize',
    tags=['v1'],
    response_model=MigrationStatusResponse,
)
def finalize_migration_request(request: MigrationTargetRequest, uid: str = Depends(auth.get_current_user_uid)):
    """Finalizes the migration by setting the user's global protection level."""
    if request.target_level != 'enhanced':
        raise HTTPException(status_code=400, detail="Invalid target_level. Only migration to 'enhanced' is supported.")

    try:
        finalize_migration(uid, request.target_level)
    except users_db.MigrationSuperseded as error:
        raise HTTPException(status_code=409, detail='Migration is no longer current.') from error
    set_user_data_protection_level(uid, request.target_level)
    return {'status': 'ok'}


@router.put('/v1/users/preferences/app', tags=['v1'], response_model=UserStatusResponse)
def set_preferred_app_for_user(
    app_id: str = Query(..., description="The ID of the app to set as preferred"),
    uid: str = Depends(auth.get_current_user_uid),
):
    """Sets the user's preferred app for future processing."""

    app_id_to_set = app_id

    selected_app = (
        default_summary_app()
        if app_id_to_set == DEFAULT_SUMMARY_APP_ID
        else get_available_app_by_id(app_id_to_set, uid)
    )
    if not selected_app:
        raise HTTPException(status_code=410, detail=f"App with ID '{app_id_to_set}' not found or not accessible.")

    try:
        set_user_preferred_app(uid, app_id_to_set)
    except Exception as e:
        logger.error(f"Failed to set preferred app in Redis for user {uid}: {e}")
        raise HTTPException(status_code=500, detail="Failed to store app preference.")

    return {"status": "ok", "message": f"App {app_id_to_set} set as preferred app for user {uid}."}


# **************************************
# *********** Training Data ************
# **************************************


@router.post('/v1/users/training-data-opt-in', tags=['v1'], response_model=UserStatusResponse)
def set_training_data_opt_in_status(enable_cloud_sync: bool = False, uid: str = Depends(auth.get_current_user_uid)):
    """Opt-in for training data program. User's request will be reviewed.

    Private cloud sync is only turned on when the client passes enable_cloud_sync=true after the user agreed to it.
    """
    set_user_training_data_opt_in(uid, 'pending_review')

    if enable_cloud_sync and not get_user_private_cloud_sync_enabled(uid):
        set_user_private_cloud_sync_enabled(uid, True)

    # Send notification to user
    send_training_data_submitted_notification(uid)

    return {'status': 'ok', 'message': 'Your request has been submitted for review. We will let you know soon.'}


# **************************************
# ************* Usage ******************
# **************************************


_SHA256_HEX_RE = re.compile(r'^[a-f0-9]{64}$')
_BYOK_ALLOWED_PROVIDERS = {'openai', 'anthropic', 'gemini', 'openrouter', 'deepgram'}


class BYOKActivateRequest(BaseModel):
    fingerprints: Dict[str, str]


class BYOKActiveResponse(BaseModel):
    active: bool


@router.post('/v1/users/me/byok-active', tags=['v1'], response_model=BYOKActiveResponse)
def activate_byok_endpoint(data: BYOKActivateRequest, uid: str = Depends(auth.get_current_user_uid_no_byok_validation)):
    """Flip the user onto the BYOK free plan.

    The client sends SHA-256 fingerprints of the 4 provider keys so we can
    detect rotation without ever seeing the keys. The live keys themselves
    travel on every request as headers; they are never persisted.
    """
    providers = set(data.fingerprints.keys())
    if not providers - {'deepgram'}:
        raise HTTPException(
            status_code=400,
            detail='At least one LLM provider fingerprint is required',
        )
    for provider, fp in data.fingerprints.items():
        if provider not in _BYOK_ALLOWED_PROVIDERS:
            raise HTTPException(status_code=400, detail=f"Unknown provider: {provider}")
        if not _SHA256_HEX_RE.match(fp):
            raise HTTPException(
                status_code=400, detail=f"Invalid fingerprint for {provider}: expected lowercase hex SHA-256 (64 chars)"
            )
    users_db.set_byok_active(uid, {p: peppered_fingerprint(fp) for p, fp in data.fingerprints.items()})
    invalidate_byok_state_cache(uid)
    return {"active": True}


@router.delete('/v1/users/me/byok-active', tags=['v1'], response_model=BYOKActiveResponse)
def deactivate_byok_endpoint(uid: str = Depends(auth.get_current_user_uid_no_byok_validation)):
    """Drop the user off the BYOK free plan (keys were cleared client-side)."""
    users_db.clear_byok_active(uid)
    invalidate_byok_state_cache(uid)
    return {"active": False}


def _byok_unlimited_subscription(transcription_seconds: Optional[int] = None) -> Subscription:
    """Preserve BYOK feature access while Omi-funded transcription stays metered."""
    return Subscription(
        plan=PlanType.unlimited,
        status=SubscriptionStatus.active,
        features=["byok"],
        limits=PlanLimits(transcription_seconds=transcription_seconds),
    )


async def _apply_local_currency_offer(
    response: UserSubscriptionResponse, uid: str, platform: Optional[str], region: Optional[str]
) -> None:
    """A buyer with no paid plan sees price strings in their currency (utils.local_currency)."""
    if response.subscription.plan != PlanType.basic:
        return
    prices = [price for plan in response.available_plans for price in plan.prices]
    try:
        offer = await local_currency.billing_buyer_offer(
            platform, region, lambda: users_db.get_stripe_customer_id(uid), [price.id for price in prices]
        )
    except Exception as e:  # noqa: BLE001 - the strings stay as today
        logger.warning(f"Local currency price lookup failed: {type(e).__name__}")
        return
    if not offer.currency or not offer.amounts or not offer.rows:
        return
    for price in prices:
        interval = offer.rows[price.id]['recurring']['interval']
        price.price_string = f"{local_currency.display_money(offer.amounts[price.id], offer.currency)}/{interval}"


@router.get('/v1/users/me/subscription', tags=['v1'], response_model=UserSubscriptionResponse)
async def get_user_subscription_endpoint(
    request: Request,
    # Keep reachable even when BYOK fingerprints drift — broken-BYOK users
    # must still see their plan so they can recover.
    uid: str = Depends(auth.get_current_user_uid_no_byok_validation),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_app_version: Optional[str] = Header(None, alias='X-App-Version'),
    x_app_build: Optional[str] = Header(None, alias='X-App-Build'),
):
    """Gets the user's subscription plan and usage, plus the one transcription-allowance answer."""
    budget = billing_read_budget(request, 'user_subscription')
    response, already_read = await run_billing_read(
        budget, lambda: _get_user_subscription(request, uid, x_app_platform, x_app_version, x_app_build)
    )
    if not response.show_subscription_ui:
        start_hidden_signup_check(uid, x_app_platform, x_app_version)
    response.cloud_screen_vectors = await run_billing_read(
        budget,
        lambda: _subscription_screen_vectors(uid, already_read),
        on_exhaustion=lambda: None,
        fallback_mode='unknown',
    )
    await attach_subscription_batch_held_audio(response, uid, already_read, budget)
    if response.subscription.plan != PlanType.basic or not response.available_plans:
        return response

    async def localized():
        result = response.model_copy(deep=True)
        await _apply_local_currency_offer(
            result, uid, x_app_platform, request.headers.get(local_currency.REGION_HEADER)
        )
        return result

    return await run_billing_read(budget, localized, on_exhaustion=lambda: response)


async def _get_user_subscription(
    request: Request,
    uid: str,
    x_app_platform: Optional[str] = None,
    x_app_version: Optional[str] = None,
    x_app_build: Optional[str] = None,
) -> tuple[UserSubscriptionResponse, dict[str, Any]]:
    already_read: dict[str, Any] = {}
    # Both released mobile and desktop clients use this route to unlock after checkout.
    # They send no payment-refresh marker, so every entitlement refresh must be fresh.
    with fresh_cache_reads(uid, 'subscription_cache'):
        response = await _user_subscription_response(
            uid, x_app_platform, x_app_version, already_read, request.headers.get('X-Omi-Plan-Identity')
        )
        if await _auto_claim_shopify_grant(uid, response):
            already_read.clear()
            response = await _user_subscription_response(
                uid, x_app_platform, x_app_version, already_read, request.headers.get('X-Omi-Plan-Identity')
            )
    await read_billing_db(_attach_subscription_allowance, response, uid, x_app_platform, x_app_build, already_read)
    return response, already_read


async def _auto_claim_shopify_grant(uid: str, response: UserSubscriptionResponse) -> bool:
    """Claim a Shopify prepaid month bought with this user's verified email. Off: no read at all.

    Fails open: any error logs a warning and the normal subscription response is returned."""
    mode = shopify_grant_config.mode()
    if mode == 'off':
        return False
    try:
        if response.subscription.plan != PlanType.basic and not (
            shopify_grant_config.is_live(mode)
            and getattr(response.subscription, 'stripe_subscription_id', None)
            and await read_billing_db(subscription_mutation.trial_overlap_enabled, uid)
        ):
            return False
        return await shopify_prepaid_grants.auto_claim_for_user(uid)
    except Exception as error:  # noqa: BLE001 - never break the subscription route
        logger.warning('shopify grant auto-claim failed uid=%s: %s', uid, type(error).__name__)
        return False


def _attach_subscription_allowance(
    response: UserSubscriptionResponse,
    uid: str,
    x_app_platform: Optional[str],
    x_app_build: Optional[str],
    already_read: dict[str, Any],
) -> None:
    if funded_processing_enabled(uid):
        from utils import funded_processing

        funded = funded_processing.allowance(
            uid, **{key: value for key, value in already_read.items() if key in {'subscription', 'usage'}}
        )
        allowance = (
            resolve_transcription_allowance(
                uid,
                source=x_app_platform,
                **{
                    key: value for key, value in already_read.items() if key in {'subscription', 'usage', 'byok_active'}
                },
            )
            if already_read.get('byok_active')
            else funded
        )
    else:
        allowance = resolve_transcription_allowance(
            uid,
            source=x_app_platform,
            **{key: value for key, value in already_read.items() if key in {'subscription', 'usage', 'byok_active'}},
        )
        funded = allowance
    user_row = already_read.get('user_row')
    first_paired_at = cloud_admission_grace.first_paired_seconds(user_row.to_dict()) if user_row else None
    window_ends_at = pairing_cloud_window_ends_at(uid, already_read.get('subscription'), first_paired_at)
    response.transcription_allowance = TranscriptionAllowanceSnapshot(
        **allowance.as_dict(),
        monthly_cloud_minutes=free_plan_has_monthly_minutes(uid, response.subscription.plan),
        uploads_use_cloud_minutes=free_plan_uploads_use_cloud(
            uid, response.subscription.plan, allowance, window_ends_at
        ),
        pairing_cloud_window_ends_at=window_ends_at,
    )
    # A closed result with no resolved total is not an unlimited allowance.
    # Keep the already-built finite snapshot instead of emitting the wire's
    # 0 == unlimited sentinel. Known totals (including exhaustion) still win.
    if allowance.remaining_seconds is None or (allowance.limit_seconds is not None and allowance.limit_seconds > 0):
        response.transcription_seconds_limit = allowance.limit_seconds or 0
        response.subscription.limits.transcription_seconds = allowance.limit_seconds
    already_read['allowance'] = allowance
    attach_subscription_held_audio(response, uid, funded, already_read.get('subscription'))
    if funded_processing_enabled(uid):
        from utils import processing_backlog

        held = response.held_audio
        audio = {'count': held.count, 'seconds': held.seconds} if held else {'count': 0, 'seconds': 0}
        response.processing_backlog = processing_backlog.snapshot(uid, allowance=funded, audio=audio)
    if uses_play := play_billing_config.client_uses_play(x_app_platform, x_app_build, uid):
        response.play_billing = PlayBillingConfig.model_validate(play_billing_config.client_config_payload(uid))
        try:
            play_subscriptions_db.remember_account_once(response.play_billing.obfuscated_account_id, uid)
        except Exception:  # noqa: BLE001 - the map only helps bind notification-only tokens
            logger.warning('play_billing account map write failed')
    _apply_prepaid_code_switch(response, uid, uses_play=uses_play)


async def _subscription_screen_vectors(uid: str, already_read: dict[str, Any]) -> Optional[bool]:
    # Resolve from the real subscription, never the synthetic BYOK response plan.
    try:
        if 'subscription' not in already_read:
            already_read['subscription'] = await read_billing_db(
                users_db.get_user_valid_subscription, uid, provision=False
            )
        if already_read.get('screen_vector_authority_unavailable'):
            raise screen_vector_entitlements.ScreenVectorAuthorityUnavailable('Billed identity unavailable')
        subscription = already_read.get('subscription')
        already_fresh = already_read.get('screen_vector_identity_fresh', False)
        resolve = screen_vector_entitlements.resolve_subscription
        snapshot = (
            await read_billing_stripe(resolve, uid, subscription, already_fresh=already_fresh)
            if not already_fresh and screen_vector_entitlements.needs_billed_identity(subscription)
            else resolve(uid, subscription, already_fresh=already_fresh)
        )
        return snapshot['capabilities']['cloud_screen_vectors']
    except Exception:
        # This additive display field must not break the existing recovery endpoint.
        # Unknown authority grants neither a capability nor a false Free-plan denial.
        record_fallback(
            component='firestore_read',
            from_mode='subscription_capability',
            to_mode='unknown',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return None


def _apply_prepaid_code_switch(response: UserSubscriptionResponse, uid: str, *, uses_play: bool = False) -> None:
    """Only the ability to redeem follows the switch (a Play build always can). A stored prepaid plan keeps
    its `prepaid` marker either way, so a redeemed reader never sees Resubscribe when the switch changes."""
    if uses_play or prepaid_code_config.enabled_for(uid):
        response.prepaid_code_redeem = True


@router.post('/v1/users/processing-backlog/process', response_model=ProcessingBacklog, tags=['v1'])
def process_waiting_recordings(
    uid: str = Depends(auth.get_current_user_uid),
    idempotency_key: str = Header(..., alias='Idempotency-Key', min_length=8, max_length=128),
):
    from utils import processing_backlog

    if not processing_backlog.manual_choice_in_scope(uid):
        raise HTTPException(status_code=404, detail='Not found')
    processing_backlog.choose(uid, request_key=idempotency_key)
    snapshot = processing_backlog.snapshot(uid)
    if snapshot is not None and snapshot.state == 'capped':
        raise HTTPException(status_code=402, detail={'error': 'cloud_admission_refused', 'trigger': 'usage_budget'})
    return snapshot


def _read_subscription_usage(uid: str, already_read: dict[str, Any]) -> Any:
    from utils.funded_processing import monthly_usage

    read = monthly_usage if funded_processing_enabled(uid) else get_monthly_usage_for_subscription
    usage = read(uid)
    already_read['usage'] = dict(usage) if isinstance(usage, dict) else usage
    return usage


def _never_subscribed(uid: str) -> bool:
    """No Stripe customer and no Play subscription ever: the only readers a trial may be promised to.

    Fails closed: when a lookup is unavailable the client must not promise a trial checkout refuses.
    """
    try:
        return not users_db.get_stripe_customer_id(uid) and not play_subscriptions_db.is_play_customer(uid)
    except Exception:  # noqa: BLE001 - eligibility is a promotion hint, never worth a 500
        return False


def _with_stripe_trial_dates(subscription: Subscription, snapshot: dict[str, Any]) -> Subscription:
    if (
        subscription.plan == PlanType.basic
        or snapshot.get('status') != 'trialing'
        or prepaid_code_config.is_prepaid_subscription(snapshot)
    ):
        return subscription
    start, end = snapshot.get('trial_start'), snapshot.get('trial_end')
    if type(start) is not int or type(end) is not int or not 0 < start < end:
        return subscription
    return subscription.model_copy(update={'trial_start': start, 'trial_end': end})


async def _subscription_price(price_id: str) -> dict[str, Any]:
    key = f'stripe_price:{price_id}'
    price_data = await read_billing_db(get_generic_cache, key)
    if not price_data:
        price = await read_billing_stripe(
            stripe_read, stripe_utils.stripe.Price.retrieve, 'prices', 'retrieve', price_id
        )
        price_data = price.to_dict_recursive()
        await read_billing_db(set_generic_cache, key, price_data, ttl=3600 * 24)
    return price_data


async def _user_subscription_response(
    uid: str,
    x_app_platform: Optional[str],
    x_app_version: Optional[str],
    already_read: dict[str, Any],
    plan_identity_version: Optional[str],
) -> UserSubscriptionResponse:
    """Read subscription/usage once, reusing those reads for the allowance."""
    # BYOK free plan: unlimited chat/insights only for a validated LLM-capability
    # key (same predicate as enforce_chat_quota). Deepgram-only does not unlock this.
    # Synthetic paid-tier quota for BYOK / marketplace-reviewer overrides so
    # these users aren't surprised by a disabled phone-call feature.
    unlimited_phone_quota = PhoneCallQuota(has_access=True, is_paid=True)

    with observe_funding_snapshot(uid) as snapshots:
        byok_active = await read_billing_db(users_db.is_byok_active, uid)
    already_read['byok_active'] = byok_active
    if snapshots and not byok_active:
        # The same user row, so the pairing window costs no extra read.
        already_read['user_row'] = snapshots[0]
    if byok_active and request_has_llm_byok_key():
        # Preserve synthetic Neo feature access; the outer resolver supplies the STT budget.
        if get_byok_key('deepgram'):
            return UserSubscriptionResponse(
                subscription=_byok_unlimited_subscription(),
                transcription_seconds_used=0,
                transcription_seconds_limit=0,
                words_transcribed_used=0,
                words_transcribed_limit=0,
                insights_gained_used=0,
                insights_gained_limit=0,
                available_plans=[],
                show_subscription_ui=False,
                phone_call_quota=unlimited_phone_quota,
            )
        usage = await read_billing_db(_read_subscription_usage, uid, already_read)
        basic_limits = get_basic_plan_limits()
        return UserSubscriptionResponse(
            subscription=_byok_unlimited_subscription(basic_limits.transcription_seconds),
            transcription_seconds_used=usage.get('transcription_seconds', 0),
            transcription_seconds_limit=basic_limits.transcription_seconds or 0,
            words_transcribed_used=usage.get('words_transcribed', 0),
            words_transcribed_limit=0,
            insights_gained_used=0,
            insights_gained_limit=0,
            available_plans=[],
            show_subscription_ui=False,
            phone_call_quota=unlimited_phone_quota,
        )

    if is_marketplace_reviewer(uid):
        unlimited_sub = Subscription(
            plan=PlanType.unlimited,
            status=SubscriptionStatus.active,
            limits=PlanLimits(),
        )
        return UserSubscriptionResponse(
            subscription=unlimited_sub,
            transcription_seconds_used=0,
            transcription_seconds_limit=0,
            words_transcribed_used=0,
            words_transcribed_limit=0,
            insights_gained_used=0,
            insights_gained_limit=0,
            available_plans=[],
            show_subscription_ui=False,
            phone_call_quota=unlimited_phone_quota,
        )
    # First, reconcile any "basic but actually unlimited" inconsistencies against Stripe once.
    is_mobile = x_app_platform in ('ios', 'android')
    raw_subscription = await read_billing_db(get_user_subscription, uid)
    stripe_snapshot = {} if is_mobile else None
    await reconcile_basic_plan_with_stripe(uid, raw_subscription, stripe_snapshot=stripe_snapshot)

    # Then re-evaluate using our normal "valid subscription" semantics.
    subscription = await read_billing_db(get_user_valid_subscription, uid)
    # A copy: this object is remapped below for legacy clients (operator -> unlimited,
    # wire_plan_for_client), and the allowance must be resolved for the plan that is
    # actually subscribed, not the one the client is shown.
    already_read['subscription'] = subscription.model_copy() if subscription else None
    if not subscription:
        # Return default basic plan if no valid subscription
        subscription = get_default_basic_subscription()

    # Explicit subscription refresh bypasses the bounded frame cache. Reuse its
    # real identity for capability and allowance before either client plan remap.
    billed_snapshot = {} if is_mobile else None
    try:
        refreshed = already_read['subscription']
        if screen_vector_entitlements.needs_billed_identity(refreshed, force_refresh=True):
            refreshed = await read_billing_stripe(
                screen_vector_entitlements.refresh_subscription,
                uid,
                refreshed,
                force_refresh=True,
                stripe_snapshot=billed_snapshot,
            )
        already_read['subscription'] = refreshed
        already_read['screen_vector_identity_fresh'] = True
        if refreshed is not None:
            subscription.current_price_id = refreshed.current_price_id
    except Exception:
        # Keep the existing subscription/allowance response, but not a guessed capability.
        already_read['screen_vector_authority_unavailable'] = True

    if billed_snapshot:
        subscription = _with_stripe_trial_dates(subscription, billed_snapshot)
    # Grace keeps a current paid plan, so Basic reconciliation skipped its Stripe read.
    recovery_snapshot = stripe_snapshot if subscription.plan == PlanType.basic else billed_snapshot

    # Populate dynamic fields for the response
    subscription.limits = get_plan_limits(subscription.plan)
    monthly_cloud_minutes = free_plan_has_monthly_minutes(uid, subscription.plan)
    subscription.features = get_plan_features(
        subscription.plan, simplified=is_mobile, monthly_cloud_minutes=monthly_cloud_minutes
    )

    new_plans_enabled = should_show_new_plans(x_app_platform, x_app_version)

    # Backward-compat: old clients without the `operator` enum value would crash
    # on deserialization. Only send the real plan type to clients that understand it.
    if not new_plans_enabled and subscription.plan == PlanType.operator:
        subscription.plan = PlanType.unlimited

    # Usage counters are still displayed on released clients.
    usage = await read_billing_db(_read_subscription_usage, uid, already_read)

    # Calculate usage metrics
    transcription_seconds_used = usage.get('transcription_seconds', 0)
    words_transcribed_used = usage.get('words_transcribed', 0)
    insights_gained_used = usage.get('insights_gained', 0)

    # Released clients require integer limits and read zero as unlimited.
    transcription_seconds_limit = subscription.limits.transcription_seconds or 0

    # Version-adapt identities, then filter retired plans from the purchase catalog.
    all_definitions = get_paid_plan_definitions()
    if not new_plans_enabled:
        all_definitions = adapt_plans_for_legacy_client(all_definitions)
    available_plans: List[SubscriptionPlan] = []
    definitions_for_user = filter_plans_for_user(all_definitions, subscription.plan, platform=x_app_platform)
    for definition in definitions_for_user:
        plan_prices: List[PricingOption] = []
        monthly_price_id = definition["monthly_price_id"]
        annual_price_id = definition["annual_price_id"]

        if monthly_price_id:
            try:
                price_data = await _subscription_price(monthly_price_id)

                plan_prices.append(
                    PricingOption(
                        id=price_data['id'],
                        title="Monthly",
                        price_string=f"{format_money(price_data['unit_amount'], price_data['currency'])}/{price_data['recurring']['interval']}",
                        description="Billed monthly. Cancel anytime.",
                    )
                )
            except Exception as e:
                logger.error(
                    f"Error retrieving monthly price from Stripe for {definition['plan_id']} "
                    f"(price_id={monthly_price_id}): {sanitize(str(e))}"
                )

        if annual_price_id:
            try:
                price_data = await _subscription_price(annual_price_id)

                plan_prices.append(
                    PricingOption(
                        id=price_data['id'],
                        title="Annual",
                        price_string=f"{format_money(price_data['unit_amount'], price_data['currency'])}/{price_data['recurring']['interval']}",
                        description=definition["annual_description"],
                    )
                )
            except Exception as e:
                logger.error(
                    f"Error retrieving annual price from Stripe for {definition['plan_id']} "
                    f"(price_id={annual_price_id}): {sanitize(str(e))}"
                )

        if plan_prices:
            features = (
                get_plan_features(definition["plan_type"], simplified=is_mobile)
                if new_plans_enabled
                else legacy_plan_features(definition["plan_type"])
            )
            available_plans.append(
                SubscriptionPlan(
                    id=definition["plan_id"],
                    title=definition["title"],
                    subtitle=definition.get("subtitle"),
                    description=definition.get("description"),
                    eyebrow=definition.get("eyebrow"),
                    features=features,
                    prices=plan_prices,
                    legacy=bool(definition.get("legacy")),
                )
            )

    show_subscription_ui = not await read_billing_db(should_hide_subscription_ui, uid, x_app_platform, x_app_version)
    # Read from the true plan, before the client remap below.
    trial_eligible = subscription.plan == PlanType.basic and await read_billing_db(_never_subscribed, uid)

    # Phone-call feature access + monthly free-tier usage snapshot.
    phone_quota_snapshot = await read_billing_db(get_phone_call_quota_snapshot, uid)
    phone_call_quota = PhoneCallQuota(**phone_quota_snapshot.to_client_dict())

    # Chat quota — reuse the shared snapshot helper
    chat_snapshot = await read_billing_db(get_chat_quota_snapshot, uid, platform=x_app_platform)
    chat_percent = 0.0
    if chat_snapshot['limit'] is not None and chat_snapshot['limit'] > 0:
        chat_percent = min(100.0, round(100.0 * chat_snapshot['used'] / chat_snapshot['limit'], 2))

    # Grandfather is read from the true plan before the label is remapped for
    # clients whose enum predates `plus`/`unlimited_v2` (see wire_plan_for_client).
    desktop_grandfather_until = neo_grandfather_until(subscription)
    subscription = with_served_cancel_flag(subscription)
    subscription.plan = wire_plan_for_client(subscription.plan, x_app_platform, x_app_version, plan_identity_version)

    return UserSubscriptionResponse(
        subscription=subscription,
        transcription_seconds_used=transcription_seconds_used,
        transcription_seconds_limit=transcription_seconds_limit,
        words_transcribed_used=words_transcribed_used,
        words_transcribed_limit=0,
        insights_gained_used=insights_gained_used,
        insights_gained_limit=0,
        available_plans=available_plans,
        show_subscription_ui=show_subscription_ui,
        trial_eligible=trial_eligible,
        chat_quota_used=round(chat_snapshot['used'], 4),
        chat_quota_unit=chat_snapshot['unit'],
        chat_quota_percent=chat_percent,
        chat_quota_allowed=chat_snapshot['allowed'],
        chat_quota_reset_at=chat_snapshot['reset_at'],
        phone_call_quota=phone_call_quota,
        desktop_grandfather_until=desktop_grandfather_until,
        payment_issue=(
            await read_billing_stripe(billing_recovery.payment_issue_for, uid, subscription, recovery_snapshot)
            if is_mobile
            and show_subscription_ui
            and billing_recovery.needs_payment_issue_lookup(subscription, recovery_snapshot)
            else None
        ),
        # Test yearly-decline-step-down: the one confirmation after an automatic move to monthly. Read
        # while the store holds the rule, active or not, so a charged account is told after a kill switch.
        monthly_move=(
            await run_blocking(db_executor, auto_monthly.monthly_move, uid)
            if is_mobile and show_subscription_ui
            else None
        ),
    )


@router.get('/v1/users/me/usage-quota', tags=['users'], response_model=ChatUsageQuota)
def get_user_chat_usage_quota(
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    """Current-month chat usage for the user, plus their plan's cap.

    Used by the desktop app. Mobile uses the subscription endpoint instead.
    """
    # Match enforce_desktop_chat_quota: only the provider actually used by
    # desktop chat can exempt it. Other enrolled keys still use managed chat.
    customer_client = get_customer_firestore_client()
    if users_db.is_byok_active(uid, firestore_client=customer_client) and request_has_byok_provider(
        DESKTOP_CHAT_BYOK_PROVIDER
    ):
        return ChatUsageQuota(
            plan='Free (BYOK)',
            plan_type=PlanType.unlimited.value,
            unit=ChatQuotaUnit.questions,
            used=0.0,
            limit=None,
            percent=0.0,
            allowed=True,
            reset_at=None,
            is_overage_plan=False,
        )

    # This is the desktop-only quota display (see docstring), so it must read the
    # same customer Firestore project that enforce_desktop_chat_quota() enforces
    # against — otherwise a named dev/named bundle shows the dev project's plan
    # here while /v2/chat/completions gates on the customer project's, and the
    # two disagree for the same uid (#11199).
    snapshot = get_chat_quota_snapshot(
        uid,
        platform=x_app_platform,
        firestore_client=customer_client,
        provision=False,
        required_llm_provider=DESKTOP_CHAT_BYOK_PROVIDER,
    )
    plan = snapshot['plan']

    if snapshot['limit'] is not None and snapshot['limit'] > 0:
        percent = min(100.0, round(100.0 * snapshot['used'] / snapshot['limit'], 2))
    else:
        percent = 0.0

    return ChatUsageQuota(
        plan=get_plan_display_name(plan),
        plan_type=plan.value,
        unit=ChatQuotaUnit(snapshot['unit']),
        used=round(snapshot['used'], 4),
        limit=snapshot['limit'],
        percent=percent,
        allowed=snapshot['allowed'],
        reset_at=snapshot['reset_at'],
        is_overage_plan=snapshot.get('is_overage_plan', plan_uses_overage(plan)),
        chat_at_cap=snapshot.get('chat_at_cap'),
        uses_shared_budget=snapshot.get('uses_shared_budget', False),
    )


# **************************************
# ****** Daily Summary Settings ********
# **************************************


class DailySummarySettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    hour: Optional[int] = None  # Local hour (0-23), e.g., 22 for 10 PM, 8 for 8 AM
    depth: Optional[DailySummaryDepth] = None


class DailySummarySettingsUpdateResponse(UserStatusResponse):
    # An echo lets a new desktop client detect an older backend that silently
    # ignores the additive PATCH field instead of falsely claiming it was saved.
    depth: Optional[DailySummaryDepth] = None


@router.patch('/v1/users/daily-summary-settings', tags=['v1'], response_model=DailySummarySettingsUpdateResponse)
def update_daily_summary_settings(data: DailySummarySettingsUpdate, uid: str = Depends(auth.get_current_user_uid)):
    """
    Update user's daily summary notification settings.

    Parameters:
        - enabled: Enable/disable daily summary notifications
        - hour: Preferred hour in local timezone (0-23).
                Examples: 22 (10 PM), 8 (8 AM), 18 (6 PM)
        - depth: brief, normal, or deep for newly generated recaps

    Note: Hour is stored as local time. The system determines when to send
    based on the user's timezone and will send the summary at the correct local time
    """
    if data.hour is not None and not (0 <= data.hour <= 23):
        raise HTTPException(status_code=400, detail="Hour must be between 0 and 23")

    if data.enabled is not None:
        notification_db.set_daily_summary_enabled(uid, data.enabled)

    if data.hour is not None:
        try:
            notification_db.set_daily_summary_hour_local(uid, data.hour)
        except ValueError as e:
            logger.error(f"Failed to set daily summary hour: {sanitize(str(e))}", exc_info=True)
            raise HTTPException(status_code=400, detail="Invalid hour. Must be between 0 and 23.")

    if data.depth is not None:
        notification_db.set_daily_summary_depth(uid, data.depth)

    return {'status': 'ok', 'depth': data.depth}


def _memories_learned_payload(uid, conversations, start_date_utc, end_date_utc):
    """Select the day's review items for a summary about to be generated.

    Thin adapter over the shared selection so this route and the scheduled job
    cannot drift into two different definitions of "learned today".
    """
    return memories_learned_payload(
        uid,
        conversations,
        window_start=start_date_utc,
        window_end=end_date_utc,
    )


class TestDailySummaryRequest(BaseModel):
    date: Optional[str] = None  # YYYY-MM-DD format, defaults to today


@router.post('/v1/users/daily-summary-settings/test', tags=['v1'], response_model=DailySummaryTestResponse)
def test_daily_summary(
    request: TestDailySummaryRequest = None,
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    """
    Test endpoint to manually trigger daily summary for the authenticated user.
    This bypasses the time check and sends a summary immediately.
    Optionally accepts a date parameter (YYYY-MM-DD) to generate summary for a specific date.
    """
    # User-initiated LLM generation — same free-tier gate as chat (402 past cap).
    require_generated_compute(uid, 'daily_summary')
    enforce_chat_quota(uid, platform=x_app_platform)
    time_zone_name = notification_db.get_user_time_zone(uid)
    tokens = notification_db.get_all_tokens(uid)

    if not tokens:
        raise HTTPException(status_code=400, detail='No notification tokens found for user')

    # Parse date or use today
    target_date = None
    if request and request.date:
        try:
            target_date = datetime.strptime(request.date, '%Y-%m-%d').date()
        except ValueError:
            raise HTTPException(status_code=400, detail='Invalid date format. Use YYYY-MM-DD')

    # Calculate date boundaries
    if time_zone_name:
        try:
            user_tz = pytz.timezone(time_zone_name)
            if target_date:
                date_str = target_date.strftime('%Y-%m-%d')
                start_of_day = local_day_start(target_date, user_tz)
                end_of_day = user_tz.localize(datetime.combine(target_date, time.max))
            else:
                # Use local day boundaries (midnight-to-midnight)
                now_in_user_tz = datetime.now(user_tz)

                # Determine which calendar day to summarize
                if now_in_user_tz.hour < 12:
                    display_date = now_in_user_tz.date() - timedelta(days=1)
                else:
                    display_date = now_in_user_tz.date()
                date_str = display_date.strftime('%Y-%m-%d')
                start_of_day = local_day_start(display_date, user_tz)
                end_of_day = user_tz.localize(datetime.combine(display_date, time.max))

            start_date_utc = start_of_day.astimezone(pytz.utc)
            end_date_utc = end_of_day.astimezone(pytz.utc)
        except Exception as e:
            logger.error(
                f"Failed to resolve user timezone for daily summary (uid={uid}): {sanitize(str(e))}", exc_info=True
            )
            raise HTTPException(status_code=500, detail='Failed to resolve user timezone.')
    else:
        now_utc = datetime.now(pytz.utc)
        if target_date:
            date_str = target_date.strftime('%Y-%m-%d')
            start_date_utc = datetime.combine(target_date, time.min).replace(tzinfo=pytz.utc)
            end_date_utc = datetime.combine(target_date, time.max).replace(tzinfo=pytz.utc)
        else:
            # Use UTC day boundaries
            if now_utc.hour < 12:
                display_date = now_utc.date() - timedelta(days=1)
            else:
                display_date = now_utc.date()
            date_str = display_date.strftime('%Y-%m-%d')
            start_date_utc = datetime.combine(display_date, time.min).replace(tzinfo=pytz.utc)
            end_date_utc = datetime.combine(display_date, time.max).replace(tzinfo=pytz.utc)

    # Get conversations for the date, excluding locked conversations
    conversations_data = conversations_db.get_conversations(
        uid, limit=recap_window.MAX_ROWS, start_date=start_date_utc, end_date=end_date_utc, date_field='started_at'
    )
    conversations_data = [c for c in recap_window.as_shown(uid, conversations_data or []) if recap_window.may_read(c)]

    if not conversations_data:
        raise HTTPException(status_code=400, detail=f'No conversations found for {date_str}')

    conversations = deserialize_conversations(conversations_data)
    conversations = bound_daily_summary_conversations(uid, date_str, conversations)

    # Generate summary (pass date range for fetching actual action items)
    summary_data = generate_comprehensive_daily_summary(
        uid,
        conversations,
        date_str,
        start_date_utc,
        end_date_utc,
        memories_learned=_memories_learned_payload(uid, conversations, start_date_utc, end_date_utc),
    )

    # Validate before storing or sending anything, as in the shared scheduled/on-demand producer.
    try:
        require_daily_summary(summary_data, uid=uid, operation='test_generation_candidate')
    except DailySummaryUnavailable:
        raise HTTPException(status_code=502, detail='Daily recap generation returned invalid data') from None
    # Store in database
    summary_data['coverage_basis'] = recap_window.COVERAGE_BASIS
    summary_id = daily_summaries_db.create_daily_summary(uid, summary_data)

    # Send notification
    daily_summary_title = f"{summary_data.get('day_emoji', '📅')} {summary_data.get('headline', 'Your Daily Summary')}"
    summary_body = summary_data.get('overview', 'Tap to see your daily summary')
    if len(summary_body) > 150:
        summary_body = summary_body[:147] + "..."

    # Native review card for the memories this day produced. The message text is
    # unchanged, so a client that does not know the block renders exactly what it
    # rendered before; the block is omitted entirely when nothing qualifies.
    review_block = memory_review_card_block(
        summary_id,
        date=date_str,
        memories_learned=summary_data.get('memories_learned') or [],
    )

    ai_message = NotificationMessage(
        text=summary_body,
        from_integration='false',
        type='day_summary',
        notification_type='daily_summary',
        navigate_to=f"/daily-summary/{summary_id}",
        content_blocks=[review_block] if review_block else None,
    )

    send_notification(
        uid, daily_summary_title, summary_body, NotificationMessage.get_message_as_dict(ai_message), tokens=tokens
    )

    return {
        'status': 'ok',
        'message': f'Daily summary generated for {date_str}',
        'summary_id': summary_id,
        'conversations_count': len(conversations),
    }


# Daily Summaries API


class CreateDailySummaryRequest(BaseModel):
    date: str  # YYYY-MM-DD


@router.post('/v1/users/daily-summaries', tags=['v1'], response_model=DailySummaryResponse)
def create_user_daily_summary(
    request: CreateDailySummaryRequest,
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    """
    Generate (or return) a daily summary for a local calendar date.

    No FCM token is required and no push is sent — the caller is looking at the
    screen. A record already stored for that date is returned without spending
    LLM tokens.
    """
    try:
        target_date = datetime.strptime(request.date, '%Y-%m-%d').date()
    except ValueError:
        raise HTTPException(status_code=422, detail='Invalid date format. Use YYYY-MM-DD')

    time_zone_name = notification_db.get_user_time_zone(uid)
    if time_zone_name:
        try:
            today = datetime.now(pytz.timezone(time_zone_name)).date()
        except Exception as e:
            logger.error(
                f"Failed to resolve user timezone for daily summary recap (uid={uid}): {sanitize(str(e))}",
                exc_info=True,
            )
            raise HTTPException(status_code=500, detail='Failed to resolve user timezone.')
    else:
        today = datetime.now(pytz.utc).date()
    if target_date > today:
        raise HTTPException(status_code=422, detail='Date cannot be in the future')

    date_str = target_date.strftime('%Y-%m-%d')
    existing = daily_summaries_db.get_daily_summary_by_date(uid, date_str)
    if existing and daily_summary_delivery_allowed(uid, existing):
        try:
            return require_daily_summary(existing, uid=uid, operation='create_existing').model_dump(exclude_unset=True)
        except DailySummaryUnavailable:
            raise HTTPException(status_code=503, detail='Stored daily recap data is temporarily unavailable') from None

    enforce_chat_quota(uid, platform=x_app_platform)
    require_generated_compute(uid, 'daily_summary')
    cooldown_key = f'daily_summary_create:{uid}:{date_str}'
    if get_generic_cache(cooldown_key):
        raise HTTPException(
            status_code=429,
            detail='Please wait a few seconds before regenerating this recap again.',
        )

    start_date_utc, end_date_utc = local_day_bounds_utc(target_date, time_zone_name)
    try:
        record, declined = generate_daily_summary_on_demand(
            uid, date_str, start_date_utc, end_date_utc, current=target_date == today  # like the scheduled recap
        )
    except DailySummaryUnavailable:
        raise HTTPException(status_code=502, detail='Daily recap generation returned invalid data') from None
    if record:
        try:
            validated = require_daily_summary(record, uid=uid, operation='create_result')
        except DailySummaryUnavailable:
            raise HTTPException(status_code=502, detail='Daily recap generation returned invalid data') from None
        # The cooldown exists to rate-limit LLM spend, so it is armed by a generation that
        # happened. Arming it before the call charged the user for attempts that cost nothing
        # and left them 429'd for 30s after a 400 they could have fixed by recording something.
        set_generic_cache(cooldown_key, {'at': datetime.utcnow().isoformat()}, ttl=_REGENERATE_COOLDOWN_SECONDS)
        return validated.model_dump(exclude_unset=True)

    if declined == DAILY_SUMMARY_DECLINE_LOCKED:
        # Another writer — almost always the cron for the same day — is mid-generation. That is a
        # retry, not an answer; reporting it as "nothing to summarize" told the user their day was
        # empty at the exact moment it was being summarized.
        raise HTTPException(status_code=409, detail='This recap is already being generated. Try again in a moment.')
    raise HTTPException(status_code=400, detail=f'Nothing to summarize for {date_str}')


# Cooldown between user-initiated regenerations of the same summary. Cheap
# guard against double-taps wasting LLM tokens — not a security boundary.
_REGENERATE_COOLDOWN_SECONDS = 30


@router.post('/v1/users/daily-summaries/{summary_id}/regenerate', tags=['v1'], response_model=DailySummaryResponse)
def regenerate_daily_summary(
    summary_id: str,
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    """
    Re-run summary generation for the date of an existing daily summary and
    overwrite the same doc in place. No push notification — the user is
    already looking at the page.
    """
    # User-initiated LLM generation — same free-tier gate as chat (402 past cap).
    enforce_chat_quota(uid, platform=x_app_platform)
    summary = daily_summaries_db.get_daily_summary(uid, summary_id)
    if not summary:
        raise HTTPException(status_code=404, detail='Daily summary not found')

    date_str = summary.get('date')
    if not date_str:
        raise HTTPException(status_code=400, detail='Daily summary is missing its date')
    try:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        raise HTTPException(status_code=400, detail='Daily summary has an invalid date')

    require_generated_compute(uid, 'daily_summary')
    cooldown_key = f'daily_summary_regen:{uid}:{summary_id}'
    if get_generic_cache(cooldown_key):
        raise HTTPException(
            status_code=429,
            detail='Please wait a few seconds before regenerating this recap again.',
        )
    # Set the cooldown BEFORE the LLM call, not after. The check-then-set
    # window was wide enough that two concurrent requests could both pass
    # the guard and double-bill the LLM. This isn't atomic SETNX, but the
    # eager set closes the practical race for accidental double-taps.
    attempt = {'at': datetime.utcnow().isoformat(), 'attempt': uuid.uuid4().hex}
    set_generic_cache(cooldown_key, attempt, ttl=_REGENERATE_COOLDOWN_SECONDS)

    # Resolve the user's local day boundaries the same way the scheduled job
    # does, so the regenerated payload uses the identical conversation set.
    time_zone_name = notification_db.get_user_time_zone(uid)
    if time_zone_name:
        try:
            user_tz = pytz.timezone(time_zone_name)
            start_of_day = local_day_start(target_date, user_tz)
            end_of_day = user_tz.localize(datetime.combine(target_date, time.max))
            start_date_utc = start_of_day.astimezone(pytz.utc)
            end_date_utc = end_of_day.astimezone(pytz.utc)
        except Exception as e:
            logger.error(
                f"Failed to resolve user timezone for day conversations (uid={uid}): {sanitize(str(e))}", exc_info=True
            )
            raise HTTPException(status_code=500, detail='Failed to resolve user timezone.')
    else:
        start_date_utc = datetime.combine(target_date, time.min).replace(tzinfo=pytz.utc)
        end_date_utc = datetime.combine(target_date, time.max).replace(tzinfo=pytz.utc)

    kept = recap_window.stored_fields(summary)
    try:
        with ask_again_if_unread():
            conversations_data = recap_window.recorded_rows(uid, summary)
            if conversations_data is None:
                conversations_data = conversations_db.get_conversations(
                    uid,
                    limit=recap_window.MAX_ROWS,
                    start_date=start_date_utc,
                    end_date=end_date_utc,
                    date_field='started_at',
                    complete=True,
                )
                conversations_data = recap_window.as_shown(uid, conversations_data or [])
            else:
                start_date_utc, end_date_utc = recap_window.stored_range(summary) or (start_date_utc, end_date_utc)
    except ConversationMarkersUnavailable:
        release_generic_cache(cooldown_key, attempt)  # nothing was generated, so a retry need not wait
        raise
    if conversations_data:
        conversations_data = [c for c in conversations_data if recap_window.may_read(c)]
    if not conversations_data:
        release_generic_cache(cooldown_key, attempt)  # nothing was generated, so a retry need not wait
        raise HTTPException(status_code=400, detail=f'No conversations found for {date_str}')

    conversations = deserialize_conversations(conversations_data)
    conversations = bound_daily_summary_conversations(uid, date_str, conversations)

    try:
        summary_data = generate_comprehensive_daily_summary(
            uid,
            conversations,
            date_str,
            start_date_utc,
            end_date_utc,
            memories_learned=_memories_learned_payload(uid, conversations, start_date_utc, end_date_utc),
        )
    except ConversationMarkersUnavailable:
        release_generic_cache(cooldown_key, attempt)  # its tasks could not be read, and nothing was generated yet
        raise
    # Preserve fields readers care about that the generator silently resets:
    # - visibility: sharing state shouldn't toggle off on regenerate
    # - created_at: generator stamps a fresh utcnow(), but UI sorts/displays
    #   summaries by when they were first created, not last regenerated
    if 'visibility' in summary:
        summary_data['visibility'] = summary['visibility']
    if 'created_at' in summary:
        summary_data['created_at'] = summary['created_at']
    summary_data['regenerated_at'] = datetime.utcnow().isoformat()
    summary_data.update(kept)

    try:
        validated = require_daily_summary({**summary_data, 'id': summary_id}, uid=uid, operation='regenerate_result')
    except DailySummaryUnavailable:
        raise HTTPException(status_code=502, detail='Daily recap generation returned invalid data') from None
    daily_summaries_db.update_daily_summary(uid, summary_id, summary_data)

    refreshed = daily_summaries_db.get_daily_summary(uid, summary_id)
    if not refreshed:
        return validated.model_dump(exclude_unset=True)
    try:
        return require_daily_summary(refreshed, uid=uid, operation='regenerate_readback').model_dump(exclude_unset=True)
    except DailySummaryUnavailable:
        raise HTTPException(status_code=503, detail='Daily recap data is temporarily unavailable') from None


# LLM Usage Tracking Endpoints


class LlmUsageRecordResponse(BaseModel):
    status: str


# response_model omitted: this streams a chunked JSON document via StreamingResponse (not a single JSON object);
# the responses= override documents the streamed shape in OpenAPI without enforcing response_model validation.
@router.get('/v1/users/export', tags=['v1'], responses={200: {'model': UserDataExportResponse}})
def export_all_user_data(
    stream: Annotated[
        bool,
        Query(
            description=(
                'Stream the export lazily instead of spooling it server-side before headers. '
                'When true, clients MUST verify the body ends with the "export_complete": true '
                'completion suffix; a truncated body is a failed export even after HTTP 200. '
                'If conversation visibility cannot be verified, retry the entire export. '
                'Streaming returns export_complete=false with a retryable error, and eager export returns HTTP 503.'
            )
        ),
    ] = False,
    uid: str = Depends(auth.get_current_user_uid),
):
    """Export all user data for GDPR/CCPA compliance."""
    headers = {
        'Content-Disposition': 'attachment; filename="omi-export.json"',
        'Cache-Control': 'private, no-store',
    }
    if stream:
        headers['X-Accel-Buffering'] = 'no'
    # Eager construction validates the full export before committing HTTP 200.
    try:
        return DataExportStreamingResponse(
            uid,
            iterator_factory=iter_user_data_export_streaming if stream else iter_user_data_export,
            media_type='application/json',
            headers=headers,
        )
    except ConversationMarkersUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={'code': 'conversation_markers_unavailable', 'retryable': True},
            headers={'Retry-After': '5', 'Cache-Control': 'private, no-store'},
        ) from exc


ASSISTANT_ANALYSIS_PROMPT_MAX_LENGTH = 10000


# ============================================================================
# AI User Profile
# ============================================================================


_AI_PROFILE_REFRESH_STATUS = {
    'ai_profile_refresh_unavailable': 503,
    'ai_profile_refresh_in_progress': 409,
    'ai_profile_insufficient_data': 422,
    'ai_profile_synthesis_failed': 502,
    'ai_profile_synthesis_insufficient_credits': 503,
}


@router.post('/v1/users/ai-profile/refresh', tags=['users'], response_model=AIUserProfileResponse)
async def refresh_ai_profile(
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "users:ai_profile_refresh", fail_closed=True)),
):
    """Regenerate the profile now from the owner's backend data (Generate Now / Regenerate)."""
    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'memories')
    try:
        return await run_blocking(llm_executor, ai_profile_refresh.refresh_now, uid)
    except ai_profile_refresh.RefreshError as error:
        raise HTTPException(status_code=_AI_PROFILE_REFRESH_STATUS.get(error.code, 502), detail=error.code)


class SynthesizeAIUserProfileRequest(BaseModel):
    model_config = {"extra": "forbid"}

    memories: List[str] = Field(default_factory=list, max_length=500)
    tasks: List[str] = Field(default_factory=list, max_length=500)
    goals: List[str] = Field(default_factory=list, max_length=500)
    conversations: List[str] = Field(default_factory=list, max_length=500)
    messages: List[str] = Field(default_factory=list, max_length=500)
    past_profiles: List[str] = Field(default_factory=list, max_length=5)


class SynthesizeAIUserProfileResponse(BaseModel):
    model_config = {"extra": "forbid"}

    profile_text: str
    data_sources_used: List[str]
    item_count: int


@router.post(
    '/v1/users/ai-profile/synthesize',
    tags=['users'],
    response_model=SynthesizeAIUserProfileResponse,
)
async def synthesize_ai_profile(
    body: SynthesizeAIUserProfileRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "users:ai_profile_synthesize")),
):
    """Return-only two-stage AI user profile synthesis through the managed memories feature.

    Deprecated: kept only for released desktop builds that still generate locally; current
    clients use the backend-owned profile (GET/PATCH/DELETE and POST /refresh). Remove once
    the minimum supported macOS and Windows builds no longer call it.

    Does not write Firestore. Desktop clients send their formatted source lines plus up to
    five past profiles (oldest first) instead of carrying the prompts and calling Anthropic
    Haiku themselves, then persist through PATCH /v1/users/ai-profile.
    """
    from utils.llm import ai_user_profile as ai_user_profile_llm

    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'memories')
    try:
        synthesis = await run_blocking(
            llm_executor,
            lambda: ai_user_profile_llm.synthesize_ai_user_profile(
                uid,
                ai_user_profile_llm.ProfileSources(
                    memories=body.memories,
                    tasks=body.tasks,
                    goals=body.goals,
                    conversations=body.conversations,
                    messages=body.messages,
                ),
                past_profiles=body.past_profiles,
            ),
        )
    except ai_user_profile_llm.ProfileSynthesisInsufficientCredits as error:
        raise HTTPException(status_code=503, detail="ai_profile_synthesis_insufficient_credits") from error
    if synthesis is None:
        raise HTTPException(status_code=502, detail="ai_profile_synthesis_failed")
    return SynthesizeAIUserProfileResponse(
        profile_text=synthesis.profile_text,
        data_sources_used=list(synthesis.data_sources_used),
        item_count=synthesis.item_count,
    )


# ============================================================================
# Bucket-based LLM Usage (extends existing /v1/users/me/llm-usage endpoints above)
# ============================================================================


class RecordLlmUsageBucketRequest(BaseModel):
    input_tokens: int = Field(0, ge=0)
    output_tokens: int = Field(0, ge=0)
    cache_read_tokens: int = Field(0, ge=0)
    cache_write_tokens: int = Field(0, ge=0)
    total_tokens: int = Field(0, ge=0)
    cost_usd: float | None = Field(None, ge=0.0)
    account: str = Field('omi', max_length=100)


@router.post('/v1/users/me/llm-usage', tags=['users'], response_model=LlmUsageRecordResponse)
def record_llm_usage_bucket(
    request: RecordLlmUsageBucketRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    llm_usage_db.record_llm_usage_bucket(
        uid,
        input_tokens=request.input_tokens,
        output_tokens=request.output_tokens,
        cache_read_tokens=request.cache_read_tokens,
        cache_write_tokens=request.cache_write_tokens,
        total_tokens=request.total_tokens,
        cost_usd=request.cost_usd,
        account=request.account,
    )
    return {'status': 'ok'}


class SurfaceStateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=64, pattern=r'^[a-zA-Z0-9-]+$')
    surface_open: bool
    foreground: bool
    transcript_visible: bool


@router.post(
    '/v1/users/client-state', tags=['users'], response_model=UserStatusResponse, response_model_exclude_none=True
)
async def report_surface_state(
    body: SurfaceStateRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'users:surface_state', fail_closed=True)),
):
    """Explicit expiring human-surface intent; no user-document lookup."""
    from utils.conversations.demand_processing import observe_surface

    await run_blocking(db_executor, observe_surface, uid, body.session_id, body.model_dump())
    return {'status': 'ok'}


class DevicePairingStateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    device_key: str = Field(..., min_length=1, max_length=256)
    firmware_version: Optional[str] = Field(default=None, max_length=64)
    mark_paired: bool = False

    @field_validator('device_key')
    @classmethod
    def _validate_device_key(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError('device_key must not be blank')
        return stripped


class DevicePairingStateResponse(BaseModel):
    previously_paired: bool
    first_paired_at: Optional[str] = None
    first_device_paired_at: Optional[str] = None
    account_created_at: Optional[str] = None
    is_first_time_buyer: Optional[bool] = None
    first_pairing_seen_at: Optional[str] = None


@router.post(
    '/v1/users/devices/pairing-state',
    tags=['users'],
    response_model=DevicePairingStateResponse,
)
async def device_pairing_state(
    body: DevicePairingStateRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    """Read or idempotently record server-side pairing state for a pendant device."""
    return await run_blocking(
        db_executor,
        device_pairing_state_db.get_or_update_device_pairing_state,
        uid,
        body.device_key,
        firmware_version=body.firmware_version,
        mark_paired=body.mark_paired,
    )

"""User-account HTTP surface: profile, onboarding, people/contacts, webhooks,
tokens, geolocation, and the account-deletion wipe runner.

The OIDC-posted wipe endpoint is the sole wipe executor in production (startup
rejects inline or incomplete dispatch), so destructive-lifecycle invariants
concentrate here even though most routes are plain users/{uid} CRUD.
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated, List, Dict, Any, Literal, Union, Optional
import functools
import hashlib
import os
import asyncio

import pytz
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from google.api_core.exceptions import Aborted, NotFound
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from database import (
    conversations as conversations_db,
    memories as memories_db,
    chat as chat_db,
    user_usage as user_usage_db,
    notifications as notification_db,
    daily_summaries as daily_summaries_db,
    llm_usage as llm_usage_db,
    people as people_db,
    recurring_voice_privacy,
    rpc_deadline,
    users as users_db,
)
import database.device_pairing_state as device_pairing_state_db
from database.pendant_journal_erasure import revoke_journal_recordings
from database.account_deletion_marker import account_deletion_blocks_user_work
from omi_logging import trace_context
from database._client import get_customer_firestore_client
from database.firestore_read_origin import read_origin
from database.go_queue_erase import ERASE_LEASE_SECONDS
from database.legal_holds import DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable
from services.users.go_queue_erase import go_queue_erase_required
from database.sync_jobs import release_job_run_lock, try_acquire_job_run_lock
from services.users.data_export import iter_user_data_export, iter_user_data_export_streaming
from services.users.data_export_response import DataExportStreamingResponse
from database.account_deletion_policy import ACCOUNT_DELETION_HOLD_BLOCKED_STATUS
from services.users.account_deletion import run_deletion_wipe_with_lease
from routers.account_deletion import router as account_deletion_router
from database.app_review_config import should_hide_subscription_ui
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from database.webhook_health import record_dev_webhook_success
from database.conversation_scan import conversation_scan_budget, people_stats_scan
from database.conversations import get_in_progress_conversation, get_conversation
from database.redis_db import (
    cache_user_geolocation,
    get_cached_user_geolocation,
    set_user_webhook_db,
    set_user_webhook_url_only_db,
    get_user_webhook_db,
    disable_user_webhook_db,
    enable_user_webhook_db,
    user_webhook_status_db,
    set_user_preferred_app,
    clear_user_preferred_app,
    set_user_data_protection_level,
    get_generic_cache,
    set_generic_cache,
    get_daily_summary_uid,
    store_daily_summary_to_uid,
    remove_daily_summary_to_uid,
)

from utils.storefront_copy import format_money
from utils.chat_rating_triage import extract_rating_triage_fields, normalize_rating_reason
from database.users import (
    claim_deletion_wipe_for_task,
    get_user_transcription_preferences,
    resolve_deletion_wipe_job_id,
    set_user_transcription_preferences,
)
from utils import ai_profile_refresh, billing_recovery, local_currency, screen_vector_entitlements
from utils import auto_monthly
from utils.observability.fallback import record_fallback
from utils.observability.reasons import RetryReason
from utils.workers.retry import retry_response
from config import play_billing as play_billing_config
from config import prepaid_code_redeem as prepaid_code_config
from config import shopify_prepaid_grant as shopify_grant_config
from utils import shopify_prepaid_grants
import database.play_subscriptions as play_subscriptions_db
from config.daily_summary_depth import DEFAULT_DAILY_SUMMARY_DEPTH, DailySummaryDepth
from utils.sync.held_audio_summary import attach_subscription_batch_held_audio, attach_subscription_held_audio
from config.stt_cap_dispatch import any_execution_admission_enabled as funded_processing_enabled
from utils.generated_compute import require_generated_compute, generated_compute_configured
from models.users import PlayBillingConfig, ProcessingBacklog
from config.stt_provider_policy import supports_live_multilingual_mode
from models.users import AvailableLanguage, AvailableLanguagesResponse
from utils.user_language import PRIMARY_LANGUAGE_OPTIONS, normalize_user_language
from utils.feedback import record_chat_message_feedback
from utils.product_metrics import sanitize_app_build
from utils.marketplace_reviewers import is_marketplace_reviewer
from database.users import *
from models.conversation import Conversation
from models.geolocation import Geolocation, GeolocationInput, validated_geolocation_or_none
from utils.conversations.factory import deserialize_conversation, deserialize_conversations
from models.other import Person, CreatePerson
from typing import Optional
from models.user_usage import UserUsageResponse, UsagePeriod
from datetime import datetime, time, timedelta

from models.users import (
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
    TrialMetadata,
    LocationContextConsentResponse,
    LocationContextConsentUpdate,
)
from utils.phone_calls import get_quota_snapshot as get_phone_call_quota_snapshot
from utils.default_summary_template import DEFAULT_SUMMARY_APP_ID, default_summary_app
from utils.apps import get_available_app_by_id
from database.fsr_read_cache import fresh_cache_reads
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
    get_plan_features,
    get_monthly_usage_for_subscription,
    neo_grandfather_until,
    reconcile_basic_plan_with_stripe,
    filter_plans_for_user,
    should_show_new_plans,
    adapt_plans_for_legacy_client,
    wire_plan_for_client,
    legacy_plan_features,
    get_trial_metadata,
)
from database import user_usage as user_usage_db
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
from database.speaker_evidence_verification import observe_sweep
from utils.executors import db_executor, erasure_executor, llm_executor, run_blocking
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
)
from models.notification_message import NotificationMessage
from models.daily_summary import DailySummariesResponse, DailySummaryResponse
from utils.daily_summary_search import DAILY_SUMMARY_SEARCH_WINDOW, filter_daily_summaries
from utils.daily_summary_validation import (
    DailySummaryUnavailable,
    read_daily_summary_page,
    require_daily_summary,
    validate_daily_summaries,
)
from utils.other.daily_recap import delivery_allowed as daily_summary_delivery_allowed
from utils.memory.learned_today import memories_learned_payload, memory_review_card_block
from utils.memory.recap_review import refresh_recap_learning_refs
from utils.other import endpoints as auth
from utils.other import recap_window
from utils.other.account_gate_http import account_gate_busy_http_exception
from utils.other.list_budget import finish_list_budget
from utils.billing_reads import billing_read_budget, read_billing_db, read_billing_stripe, run_billing_read, stripe_read
from utils.other.storage import (
    delete_all_conversation_recordings,
    get_speech_sample_signed_urls,
    delete_user_person_speech_samples,
    delete_user_person_speech_sample,
)
from utils.people_stats import apply_people_stats, collect_people_stats
from utils.webhooks import button_event_webhook, webhook_first_time_setup
from utils.byok import (
    get_byok_key,
    has_byok_keys,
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


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(extra='allow')

    uid: str
    email: Optional[str] = None
    name: Optional[str] = None
    time_zone: Optional[str] = None
    created_at: Optional[datetime] = None
    motivation: Optional[str] = None
    use_case: Optional[str] = None
    job: Optional[str] = None
    company: Optional[str] = None
    data_protection_level: Optional[str] = None
    migration_status: Optional[Dict[str, Any]] = None


class UserWebhooksStatusResponse(BaseModel):
    audio_bytes: bool
    memory_created: bool
    realtime_transcript: bool
    day_summary: bool
    button_event: bool = False


class UserWebhookUrlResponse(BaseModel):
    url: Optional[str] = None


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


class StoreRecordingPermissionResponse(BaseModel):
    store_recording_permission: bool


class PrivateCloudSyncResponse(BaseModel):
    private_cloud_sync_enabled: bool


class OnboardingStateResponse(BaseModel):
    completed: bool = False
    acquisition_source: str = ''
    device_onboarding_completed: bool = False


class UserLanguageResponse(BaseModel):
    language: Optional[str] = None


class UserLanguageUpdateResponse(UserStatusResponse):
    single_language_mode: bool


class MemorySummaryRatingResponse(BaseModel):
    has_rating: bool
    rating: Optional[int] = None


class TrainingDataOptInResponse(BaseModel):
    opted_in: bool
    status: Optional[str] = None


def _location_context_consent_response(consent) -> LocationContextConsentResponse:
    return LocationContextConsentResponse(
        enabled=bool(consent and consent.is_active()),
        expires_at=consent.expires_at if consent and consent.is_active() else None,
    )


class DailySummaryTestResponse(UserStatusResponse):
    summary_id: str
    conversations_count: int


class PendantStopFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    reason: Literal[
        'uncomfortable_to_wear',
        'forgot_or_no_habit',
        'charging_is_a_hassle',
        'not_useful_enough',
        'device_problem',
        'other',
        'note_only',
    ]
    details: Annotated[str, Field(min_length=1, max_length=4000)]
    days_without_connection: Annotated[int, Field(strict=True, ge=3, le=100_000_000)]


@router.post('/v1/users/pendant-stop-feedback', tags=['v1'], status_code=204)
def submit_pendant_stop_feedback(
    data: PendantStopFeedbackRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'memories:modify')),
):
    """Store the optional note on the authenticated user's existing profile."""
    try:
        users_db.set_user_pendant_stop_feedback(uid, data.reason, data.details, data.days_without_connection)
    except NotFound as exc:
        raise HTTPException(status_code=404, detail='User profile not found') from exc


@router.get('/v1/users/profile', tags=['v1'], response_model=UserProfileResponse)
def get_user_profile_endpoint(uid: str = Depends(auth.get_current_user_uid)):
    """Gets the full user profile, including data protection and migration status."""
    profile = get_user_profile(uid)
    if not profile:
        raise HTTPException(status_code=410, detail="User not found")
    profile.setdefault('uid', uid)
    return profile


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
        if outcome == ACCOUNT_DELETION_HOLD_BLOCKED_STATUS:
            if receipt is not None:
                await run_blocking(db_executor, evidence_verification.complete_task, receipt)
            return JSONResponse(status_code=200, content={'status': outcome})
        if outcome:
            if receipt is not None:
                await run_blocking(db_executor, evidence_verification.complete_task, receipt)
            return JSONResponse(status_code=200, content={'status': 'done'})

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
        if kind not in {'batch_purge', 'erasure'}:
            raise ValueError('unknown obligation kind')
    except Exception as e:
        logger.error(f'conversation_batch_purge handler: invalid payload, dropping task: {sanitize(str(e))}')
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'invalid_payload'})

    if kind == 'erasure':
        # An accepted delete's cascade erasure; the eraser is the delete route's own cascade.
        from routers.conversations import erase_accepted_conversation

        run = functools.partial(conversation_batch_purge_jobs.run_erasure_job, erase=erase_accepted_conversation)
    else:
        run = batch_pipeline_conversation_purge_scans.run_job
    try:
        outcome = await run_blocking(erasure_executor, run, job_id, generation)
    except Exception as e:
        # The obligation stays durable; the queue retries and the reconciler redrives.
        logger.warning(
            f'conversation_batch_purge handler: attempt {retry_count + 1} failed kind={kind} job={job_id} '
            f'generation={generation}: {type(e).__name__}: {sanitize(str(e))}'
        )
        return JSONResponse(status_code=500, content={'status': 'retry'})
    logger.info('conversation_batch_purge handler: job=%s generation=%d outcome=%s', job_id, generation, outcome)
    return JSONResponse(status_code=200, content={'status': 'done', 'outcome': outcome})


@router.patch('/v1/users/geolocation', tags=['v1'], response_model=UserStatusResponse)
def set_user_geolocation(geolocation: GeolocationInput, uid: str = Depends(auth.get_current_user_uid)):
    validated_geolocation = validated_geolocation_or_none(geolocation)
    if validated_geolocation is None:
        # Preserve the released endpoint's success-shaped input contract while
        # ensuring out-of-range coordinates cannot enter the cache or any provider path.
        return {'status': 'ok', 'message': 'Location ignored because its coordinates are invalid.'}

    last_location_data = get_cached_user_geolocation(uid)
    if last_location_data:
        try:
            last_location = Geolocation(**last_location_data)

            last_lat = round(last_location.latitude, 4)
            last_lon = round(last_location.longitude, 4)
            new_lat = round(validated_geolocation.latitude, 4)
            new_lon = round(validated_geolocation.longitude, 4)

            # Only update if location has changed up to 4 decimal places
            if last_lat == new_lat and last_lon == new_lon:
                return {'status': 'ok', 'message': 'Location not changed significantly.'}

            cache_user_geolocation(uid, validated_geolocation.model_dump())
        except Exception as e:
            logger.error(f"Error processing geolocation update, caching new location anyway. Error: {e}")
            cache_user_geolocation(uid, validated_geolocation.model_dump())
    else:
        # No previous location, so cache the new one
        cache_user_geolocation(uid, validated_geolocation.model_dump())

    return {'status': 'ok'}


# ***********************************************
# ************* DEVELOPER WEBHOOKS **************
# ***********************************************


class SetUserWebhookUrlRequest(BaseModel):
    url: str


@router.post('/v1/users/developer/webhook/{wtype}', tags=['v1'], response_model=UserStatusResponse)
def set_user_webhook_endpoint(
    wtype: WebhookType, data: SetUserWebhookUrlRequest, uid: str = Depends(auth.get_current_user_uid)
):
    return _write_user_webhook(wtype, data, uid, enable_on_save=True)


@router.put('/v1/users/developer/webhook/{wtype}', tags=['v1'], response_model=UserStatusResponse)
def update_user_webhook_endpoint(
    wtype: WebhookType, data: SetUserWebhookUrlRequest, uid: str = Depends(auth.get_current_user_uid)
):
    """Update the URL without implicitly enabling delivery; the explicit switch owns that state."""
    return _write_user_webhook(wtype, data, uid, enable_on_save=False)


def _write_user_webhook(wtype, data, uid, *, enable_on_save):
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
    if enable_on_save:
        set_user_webhook_db(uid, wtype, url)
    else:
        set_user_webhook_url_only_db(uid, wtype, url)
    if not webhook_url_from_setting(wtype, url):
        disable_user_webhook_db(uid, wtype)
    elif enable_on_save:
        enable_user_webhook_db(uid, wtype)
        record_dev_webhook_success(uid, wtype)
    return {'status': 'ok'}


@router.get('/v1/users/developer/webhook/{wtype}', tags=['v1'], response_model=UserWebhookUrlResponse)
def get_user_webhook_endpoint(wtype: WebhookType, uid: str = Depends(auth.get_current_user_uid)):
    return {'url': get_user_webhook_db(uid, wtype)}


@router.post('/v1/users/developer/webhook/{wtype}/disable', tags=['v1'], response_model=UserStatusResponse)
def disable_user_webhook_endpoint(wtype: WebhookType, uid: str = Depends(auth.get_current_user_uid)):
    disable_user_webhook_db(uid, wtype)
    return {'status': 'ok'}


@router.post('/v1/users/developer/webhook/{wtype}/enable', tags=['v1'], response_model=UserStatusResponse)
def enable_user_webhook_endpoint(wtype: WebhookType, uid: str = Depends(auth.get_current_user_uid)):
    enable_user_webhook_db(uid, wtype)
    record_dev_webhook_success(uid, wtype.value)
    return {'status': 'ok'}


class ButtonEventRequest(BaseModel):
    button_event: Literal['single_tap', 'double_tap', 'long_tap']
    device_id: str = Field(min_length=1, max_length=128)
    event_id: uuid.UUID = Field(description='Stable id for the physical gesture across retries')
    timestamp: AwareDatetime
    session_id: Optional[str] = Field(default=None, min_length=1, max_length=128)


@router.post('/v1/users/developer/button-event', tags=['v1'], response_model=UserStatusResponse)
async def post_developer_button_event(body: ButtonEventRequest, uid: str = Depends(auth.get_current_user_uid)):
    """App → backend forward of an opt-in hardware button gesture (#11719)."""
    await button_event_webhook(
        uid,
        button_event=body.button_event,
        device_id=body.device_id,
        event_id=str(body.event_id),
        timestamp=body.timestamp.isoformat(),
        session_id=body.session_id,
    )
    return {'status': 'ok'}


@router.get('/v1/users/developer/webhooks/status', tags=['v1'], response_model=UserWebhooksStatusResponse)
def get_user_webhooks_status(uid: str = Depends(auth.get_current_user_uid)):
    # This only happens the first time because the user_webhook_status_db function will return None for existing users
    audio_bytes = user_webhook_status_db(uid, WebhookType.audio_bytes)
    if audio_bytes is None:
        audio_bytes = webhook_first_time_setup(uid, WebhookType.audio_bytes)
    memory_created = user_webhook_status_db(uid, WebhookType.memory_created)
    if memory_created is None:
        memory_created = webhook_first_time_setup(uid, WebhookType.memory_created)
    realtime_transcript = user_webhook_status_db(uid, WebhookType.realtime_transcript)
    if realtime_transcript is None:
        realtime_transcript = webhook_first_time_setup(uid, WebhookType.realtime_transcript)
    day_summary = user_webhook_status_db(uid, WebhookType.day_summary)
    if day_summary is None:
        day_summary = webhook_first_time_setup(uid, WebhookType.day_summary)
    button_event = user_webhook_status_db(uid, WebhookType.button_event)
    if button_event is None:
        button_event = webhook_first_time_setup(uid, WebhookType.button_event)
    return {
        'audio_bytes': audio_bytes,
        'memory_created': memory_created,
        'realtime_transcript': realtime_transcript,
        'day_summary': day_summary,
        'button_event': button_event,
    }


# *************************************************
# ************* RECORDING PERMISSION **************
# *************************************************


@router.post('/v1/users/store-recording-permission', tags=['v1'], response_model=UserStatusResponse)
def store_recording_permission(value: bool, uid: str = Depends(auth.get_current_user_uid)):
    set_user_store_recording_permission(uid, value)
    return {'status': 'ok'}


@router.get('/v1/users/store-recording-permission', tags=['v1'], response_model=StoreRecordingPermissionResponse)
def get_store_recording_permission(uid: str = Depends(auth.get_current_user_uid)):
    return {'store_recording_permission': get_user_store_recording_permission(uid)}


@router.delete('/v1/users/store-recording-permission', tags=['v1'], response_model=UserStatusResponse)
def delete_permission_and_recordings(uid: str = Depends(auth.get_current_user_uid)):
    revoke_journal_recordings(uid, delete_recordings=delete_all_conversation_recordings)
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


class OnboardingStateUpdate(BaseModel):
    completed: Optional[bool] = None
    acquisition_source: Optional[str] = None
    device_onboarding_completed: Optional[bool] = None


@router.patch('/v1/users/onboarding', tags=['v1'], response_model=UserStatusResponse)
def update_onboarding_state(data: OnboardingStateUpdate, uid: str = Depends(auth.get_current_user_uid)):
    """Update the user's onboarding state."""
    updates = {}
    if data.completed is not None:
        updates['completed'] = data.completed
    if data.acquisition_source is not None:
        updates['acquisition_source'] = data.acquisition_source
    if data.device_onboarding_completed is not None:
        updates['device_onboarding_completed'] = data.device_onboarding_completed
    set_user_onboarding_state(uid, updates)
    return {'status': 'ok'}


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


@router.get('/v1/users/private-cloud-sync', tags=['v1'], response_model=PrivateCloudSyncResponse)
def get_private_cloud_sync(uid: str = Depends(auth.get_current_user_uid)):
    return {'private_cloud_sync_enabled': get_user_private_cloud_sync_enabled(uid)}


# ****************************************
# ************* PEOPLE CRUD **************
# ****************************************


# Person photo deferred — see models.other.Person (no photo field / storage yet).
@router.post('/v1/users/people', tags=['v1'], response_model=Person)
def get_or_create_person(data: CreatePerson, uid: str = Depends(auth.get_current_user_uid)):
    """Create a new person or return existing one with same name (idempotent by name).

    This enables backward compatibility: old apps can call this API and get the
    same person that backend already created, preventing duplicates.
    """
    # Check if person with same name already exists
    existing_person = get_person_by_name(uid, data.name)
    if existing_person:
        return existing_person

    # Create new person unless a concurrent or retried request with this name just did
    person_data = {
        'id': str(uuid.uuid4()),
        'name': data.name,
        'created_at': datetime.now(timezone.utc),
        'updated_at': datetime.now(timezone.utc),
    }
    return people_db.get_or_create_person_by_name(uid, person_data).model_dump(exclude_unset=True)


@router.get('/v1/users/people/{person_id}', tags=['v1'], response_model=Person)
def get_single_person(
    person_id: str, include_speech_samples: bool = False, uid: str = Depends(auth.get_current_user_uid)
):
    person = get_person(uid, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    # A malformed/legacy doc (e.g. missing the required name) must read as not-found, not 500:
    # the list endpoint already skips these via Person.deserialize_many_safe (#8264).
    people = Person.deserialize_many_safe([person])
    if not people:
        raise HTTPException(status_code=404, detail="Person not found")
    person = people[0]
    if include_speech_samples:
        # Convert stored GCS paths to signed URLs
        stored_paths = person.speech_samples
        person.speech_samples = get_speech_sample_signed_urls(stored_paths)
    return person


@router.get('/v1/users/people', tags=['v1'], response_model=List[Person])
def get_all_people(
    include_speech_samples: bool = True,
    include_stats: bool = False,
    uid: str = Depends(auth.get_current_user_uid),
    request: Request = None,  # type: ignore[assignment]
    response: Response = None,  # type: ignore[assignment]
):
    logger.info(f'get_all_people {include_speech_samples}')
    budget = conversation_scan_budget(request, route='people-stats') if include_stats else None
    people = Person.deserialize_many_safe(get_people(uid))
    if include_stats and people:
        stats = collect_people_stats(people_stats_scan(uid, budget=budget), uid=uid, budget=budget)
        apply_people_stats(people, stats)
    if budget is not None:
        finish_list_budget(response, budget)
    if include_speech_samples:
        # Convert GCS paths to signed URLs for each person
        for i, person in enumerate(people):
            stored_paths = person.speech_samples
            people[i].speech_samples = get_speech_sample_signed_urls(stored_paths)
    return people


@router.patch('/v1/users/people/{person_id}/name', tags=['v1'], response_model=UserStatusResponse)
def update_person_name(
    person_id: str,
    value: str,  # = Field(min_length=2, max_length=40),
    uid: str = Depends(auth.get_current_user_uid),
):
    if not update_person(uid, person_id, value):
        raise HTTPException(status_code=404, detail="Person not found")
    return {'status': 'ok'}


@router.delete('/v1/users/people/{person_id}', tags=['v1'], status_code=204)
def delete_person_endpoint(person_id: str, uid: str = Depends(auth.get_current_user_uid)):
    try:
        delete_person(uid, person_id)
    except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as error:
        raise account_gate_busy_http_exception() from error
    except Aborted as error:
        raise account_gate_busy_http_exception() from error
    except ValueError as error:
        if re.fullmatch(r"Failed to commit transaction in \d+ attempts\.?", str(error)):
            raise account_gate_busy_http_exception() from error
        raise
    delete_user_person_speech_samples(uid, person_id)


@router.delete(
    '/v1/users/people/{person_id}/speech-samples/{sample_index}',
    tags=['v1'],
    response_model=UserStatusResponse,
)
def delete_person_speech_sample_endpoint(
    person_id: str,
    sample_index: int,
    uid: str = Depends(auth.get_current_user_uid),
):
    """Delete a specific speech sample for a person by index."""
    person = get_person(uid, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")

    speech_samples = person.get('speech_samples', [])
    if sample_index < 0 or sample_index >= len(speech_samples):
        raise HTTPException(status_code=404, detail="Sample not found")

    path_to_delete = speech_samples[sample_index]

    # Extract filename from path for GCS deletion
    filename = path_to_delete.split('/')[-1]

    # Delete from GCS
    delete_user_person_speech_sample(uid, person_id, filename)

    # Remove from Firestore
    from database.users import remove_person_speech_sample

    remove_person_speech_sample(uid, person_id, path_to_delete)

    return {'status': 'ok'}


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
        memory = get_conversation(uid, memory_id)
    if not memory or memory.get('deleted', False) or memory.get('recording') or is_pre_pairing_quarantined(memory):
        raise HTTPException(status_code=404, detail='Conversation not found')
    if memory.get('is_locked', False):
        raise HTTPException(status_code=402, detail='A paid plan is required to access this conversation.')
    memory = deserialize_conversation(memory)
    return {'result': followup_question_prompt(uid, memory.transcript_segments)}


# **************************************
# ************* Analytics **************
# **************************************


@router.post('/v1/users/analytics/memory_summary', tags=['v1'], response_model=UserStatusResponse)
def set_memory_summary_rating(
    memory_id: str,
    value: int,  # 0, 1, -1 (shown)
    uid: str = Depends(auth.get_current_user_uid),
):
    # The conversation-summary rating UI has been unreachable since 2025-04-11
    # (bbfe540bc4 / PR #2178) while field builds kept writing ~1,105 impression
    # rows/day. No-op the server first so every client version stops writing —
    # including into the unified feedback ledger, which would otherwise record
    # a "rating" that no user action produced.
    return {'status': 'ok'}


@router.get(
    '/v1/users/analytics/memory_summary',
    tags=['v1'],
    response_model=MemorySummaryRatingResponse,
)
def get_memory_summary_rating(memory_id: str, uid: str = Depends(auth.get_current_user_uid)):
    rating = get_conversation_summary_rating_score(memory_id)
    if not rating or rating.get('uid') != uid:
        return {'has_rating': False}
    owner_record = conversations_db.get_conversation_raw_snapshot(uid, memory_id, field_paths=['deleted'])
    if owner_record is None or owner_record.get('deleted'):
        return {'has_rating': False}
    return {'has_rating': rating.get('value', -1) != -1, 'rating': rating.get('value', -1)}


@router.post('/v1/users/analytics/chat_message', tags=['v1'], response_model=UserStatusResponse)
def set_chat_message_analytics(
    message_id: str,
    value: int,
    reason: str = None,  # Reason for thumbs down (e.g. 'too_verbose', 'incorrect_or_hallucination')
    x_app_version: Optional[str] = Header(None, alias='X-App-Version'),
    x_app_build: Optional[str] = Header(None, alias='X-App-Build'),
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Submit feedback rating for a chat message.

    Args:
        message_id: ID of the message being rated
        value: Rating value (1 = thumbs up, -1 = thumbs down, 0 = user cleared)
        reason: Optional reason for thumbs down. Enum keys only.
    """
    rating_value = None if value == 0 else value
    snapshot = chat_db.update_message_rating(uid, message_id, rating_value)
    if snapshot is None:
        return {'status': 'ok'}
    triage = extract_rating_triage_fields(snapshot)
    normalized_reason = normalize_rating_reason(reason)
    app_version = (x_app_version or '').strip()[:64] or None
    app_build = sanitize_app_build(x_app_build, x_app_version)
    set_chat_message_rating_score(
        uid,
        message_id,
        value,
        reason=normalized_reason,
        platform='mobile',
        app_version=app_version,
        app_build=app_build if app_build != 'unknown' else None,
        notification_kind=triage.get('notification_kind'),
        app_id=triage.get('app_id'),
    )

    # Unified feedback ledger — the daily thumbs-down report reads from here.
    record_chat_message_feedback(
        uid,
        message_id,
        value,
        reason=normalized_reason,
        platform='mobile',
        app_version=app_version,
        app_build=app_build if app_build != 'unknown' else None,
    )

    # Try to submit feedback to LangSmith if the message has a run_id
    try:
        from utils.observability import submit_langsmith_feedback

        # Look up the message to get langsmith_run_id
        message_result = chat_db.get_message(uid, message_id)
        if message_result:
            message, _ = message_result
            langsmith_run_id = getattr(message, 'langsmith_run_id', None)
            if not langsmith_run_id and isinstance(message, dict):
                langsmith_run_id = message.get('langsmith_run_id')

            if langsmith_run_id:
                # Map value to score: 1 (thumbs up) -> 1.0, -1 (thumbs down) -> 0.0
                score = 1.0 if value == 1 else (0.0 if value == -1 else 0.5)

                # Build comment from reason if provided
                comment = reason if reason else None

                # Submit feedback to LangSmith (non-blocking, errors are logged)
                submit_langsmith_feedback(
                    run_id=langsmith_run_id,
                    score=score,
                    key="chat_message_rating",
                    comment=comment,
                )
    except Exception as e:
        # Don't fail the request if LangSmith feedback fails
        logger.error(f"⚠️  LangSmith feedback submission error (non-fatal): {e}")

    return {'status': 'ok'}


# ***************************************
# ************* Language ****************
# ***************************************


@router.get('/v1/users/available-languages', tags=['v1'], response_model=AvailableLanguagesResponse)
def get_available_languages(uid: str = Depends(auth.get_current_user_uid)):
    """Primary-language options for the picker, in render order."""
    return {'languages': [{'code': code, 'name': name} for code, name in PRIMARY_LANGUAGE_OPTIONS]}


@router.get('/v1/users/language', tags=['v1'], response_model=UserLanguageResponse)
def get_user_language(uid: str = Depends(auth.get_current_user_uid)):
    """Get the user's preferred language."""
    language = get_user_language_preference(uid)
    return {'language': language or None}


class SetUserLanguageRequest(BaseModel):
    language: str


@router.patch('/v1/users/language', tags=['v1'], response_model=UserLanguageUpdateResponse)
def set_user_language(data: SetUserLanguageRequest, uid: str = Depends(auth.get_current_user_uid)):
    """Set the user's preferred language (e.g., 'en', 'vi', etc.)."""
    language = normalize_user_language(data.language)
    if not language:
        raise HTTPException(status_code=400, detail="A supported language code is required")
    set_user_language_preference(uid, language)
    single_language_mode = not supports_live_multilingual_mode(language)
    set_user_transcription_preferences(uid, single_language_mode=single_language_mode)
    return {'status': 'ok', 'single_language_mode': single_language_mode}


# *************************************************
# ********** Transcription Preferences ************
# *************************************************


class TranscriptionPreferencesResponse(BaseModel):
    single_language_mode: bool = False
    vocabulary: List[str] = Field(default_factory=list)
    language: str = ''
    uses_custom_stt: bool = False
    custom_stt_since: Optional[datetime] = None


class TranscriptionPreferencesUpdate(BaseModel):
    single_language_mode: Optional[bool] = None
    vocabulary: Optional[List[str]] = None


@router.get('/v1/users/transcription-preferences', tags=['v1'], response_model=TranscriptionPreferencesResponse)
def get_transcription_preferences_endpoint(uid: str = Depends(auth.get_current_user_uid)):
    """Get user's transcription preferences (single language mode, vocabulary)."""
    prefs = get_user_transcription_preferences(uid)
    return prefs


@router.patch('/v1/users/transcription-preferences', tags=['v1'], response_model=UserStatusResponse)
def update_transcription_preferences_endpoint(
    data: TranscriptionPreferencesUpdate, uid: str = Depends(auth.get_current_user_uid)
):
    """
    Update user's transcription preferences.

    - single_language_mode: If True, uses exact language for higher accuracy but disables translation
    - vocabulary: List of custom keywords/terms (max 100) for better transcription accuracy
    """
    # Refuse a longer list: storing only its first 100 terms and answering ok made the rest look saved.
    if data.vocabulary is not None and len(data.vocabulary) > 100:
        raise HTTPException(status_code=400, detail='Custom vocabulary is limited to 100 terms')
    set_user_transcription_preferences(uid, single_language_mode=data.single_language_mode, vocabulary=data.vocabulary)
    return {'status': 'ok'}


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
        if request.target_level != 'enhanced':
            raise HTTPException(
                status_code=400, detail="Invalid target_level. Only migration to 'enhanced' is supported."
            )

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


@router.delete('/v1/users/preferences/app', tags=['v1'], response_model=UserStatusResponse)
def clear_preferred_app_for_user(uid: str = Depends(auth.get_current_user_uid)):
    """Clears the user's preferred app: future processing uses Omi's own summary. Idempotent."""
    try:
        clear_user_preferred_app(uid)
    except Exception as e:
        logger.error(f"Failed to clear preferred app in Redis for user {uid}: {type(e).__name__}")
        raise HTTPException(status_code=500, detail="Failed to clear app preference.")

    return {"status": "ok", "message": "Preferred app cleared."}


# **************************************
# *********** Training Data ************
# **************************************


@router.get('/v1/users/training-data-opt-in', tags=['v1'], response_model=TrainingDataOptInResponse)
def get_training_data_opt_in_status(uid: str = Depends(auth.get_current_user_uid)):
    """Get the user's training data opt-in status."""
    opt_in_data = get_user_training_data_opt_in(uid)
    if not opt_in_data:
        return {'opted_in': False, 'status': None}
    return {'opted_in': True, 'status': opt_in_data.get('status')}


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


@router.get('/v1/users/location-context-consent', tags=['v1'], response_model=LocationContextConsentResponse)
def get_location_context_consent(uid: str = Depends(auth.get_current_user_uid)):
    """Return the current city-context disclosure and active server-side consent state."""
    return _location_context_consent_response(users_db.get_user_location_context_consent(uid))


@router.put('/v1/users/location-context-consent', tags=['v1'], response_model=LocationContextConsentResponse)
def set_location_context_consent(update: LocationContextConsentUpdate, uid: str = Depends(auth.get_current_user_uid)):
    """Grant, renew, or revoke city-only location context for interactive chat."""
    if update.enabled and not update.disclosure_accepted:
        raise HTTPException(status_code=422, detail='location context requires accepting the provider disclosure')
    consent = users_db.set_user_location_context_consent(uid, enabled=update.enabled)
    return _location_context_consent_response(consent)


# **************************************
# ************* Usage ******************
# **************************************


@router.get('/v1/users/me/usage', tags=['v1'], response_model=UserUsageResponse)
def get_user_usage_stats_endpoint(
    uid: str = Depends(auth.get_current_user_uid),
    period: UsagePeriod = UsagePeriod.TODAY,
    time_zone: str | None = None,
):
    """Gets daily and monthly usage stats for the authenticated user."""

    def valid_zone(value: str | None) -> str | None:
        if not value:
            return None
        try:
            pytz.timezone(value)
        except (pytz.UnknownTimeZoneError, ValueError):
            return None
        return value

    zone = valid_zone(time_zone) or valid_zone(notification_db.get_user_time_zone(uid)) or 'UTC'
    stats = user_usage_db.get_current_user_usage(uid, period.value, tz_name=zone)
    return stats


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
    if shopify_grant_config.mode() == 'off' or response.subscription.plan != PlanType.basic:
        return False
    try:
        claimed = await run_blocking(db_executor, shopify_prepaid_grants.auto_claim_for_user, uid)
    except Exception as error:  # noqa: BLE001 - never break the subscription route
        logger.warning('shopify grant auto-claim failed uid=%s: %s', uid, type(error).__name__)
        return False
    if claimed:
        # Once per grant: refresh credits and unlock free-tier-locked content before answering. after_claim
        # logs and swallows its own errors.
        await run_blocking(db_executor, shopify_prepaid_grants.after_claim, uid)
    return claimed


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
    response.transcription_allowance = TranscriptionAllowanceSnapshot(**allowance.as_dict())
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

    byok_active = await read_billing_db(users_db.is_byok_active, uid)
    already_read['byok_active'] = byok_active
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

    # Populate dynamic fields for the response
    subscription.limits = get_plan_limits(subscription.plan)
    subscription.features = get_plan_features(subscription.plan, simplified=is_mobile)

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
            await read_billing_stripe(billing_recovery.payment_issue_for, uid, subscription, stripe_snapshot)
            if is_mobile
            and show_subscription_ui
            and billing_recovery.needs_payment_issue_lookup(subscription, stripe_snapshot)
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


class PaywallStatusResponse(BaseModel):
    paywalled: bool


@router.get('/v1/users/me/paywall', tags=['users'], response_model=PaywallStatusResponse)
def get_user_paywall_status(
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    platform: Optional[str] = Query(None),
):
    """Released desktop middleware still reads this permanently disabled gate."""
    return PaywallStatusResponse(paywalled=False)


@router.get('/v1/users/me/trial', tags=['users'], response_model=TrialMetadata)
def get_user_trial_status(uid: str = Depends(auth.get_current_user_uid)):
    """Retain the disabled trial's constant metadata for released desktop decoders."""
    return get_trial_metadata(uid)


# **************************************
# ****** Daily Summary Settings ********
# **************************************


class DailySummarySettingsResponse(BaseModel):
    enabled: bool
    hour: int  # Local hour (0-23) in user's timezone
    depth: DailySummaryDepth = DEFAULT_DAILY_SUMMARY_DEPTH


class DailySummarySettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    hour: Optional[int] = None  # Local hour (0-23), e.g., 22 for 10 PM, 8 for 8 AM
    depth: Optional[DailySummaryDepth] = None


class DailySummarySettingsUpdateResponse(UserStatusResponse):
    # An echo lets a new desktop client detect an older backend that silently
    # ignores the additive PATCH field instead of falsely claiming it was saved.
    depth: Optional[DailySummaryDepth] = None


@router.get('/v1/users/daily-summary-settings', tags=['v1'], response_model=DailySummarySettingsResponse)
def get_daily_summary_settings(uid: str = Depends(auth.get_current_user_uid)):
    """
    Get user's daily summary notification settings.

    Returns:
        - enabled: Whether daily summary notifications are enabled (default: True)
        - hour: Preferred hour in user's local timezone (0-23, default: 22 for 10 PM)
        - depth: Recap detail level (brief by default)
    """
    enabled = notification_db.get_daily_summary_enabled(uid)
    local_hour = notification_db.get_daily_summary_hour_local(uid)

    # Default to 22 (10 PM) local time if not set
    if local_hour is None:
        local_hour = notification_db.DEFAULT_DAILY_SUMMARY_HOUR_LOCAL

    return DailySummarySettingsResponse(
        enabled=enabled, hour=local_hour, depth=notification_db.get_daily_summary_depth(uid)
    )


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
                # Use the specified date
                date_str = target_date.strftime('%Y-%m-%d')
                start_of_day = user_tz.localize(datetime.combine(target_date, time.min))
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
                start_of_day = user_tz.localize(datetime.combine(display_date, time.min))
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
        uid, start_date=start_date_utc, end_date=end_date_utc, date_field='started_at'
    )
    if conversations_data:
        conversations_data = [
            c for c in conversations_data if not c.get('is_locked', False) and not is_pre_pairing_quarantined(c)
        ]

    if not conversations_data or len(conversations_data) == 0:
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


DesktopUsageSeconds = Annotated[int, Field(strict=True, ge=0, le=86400)]
DesktopUsageCount = Annotated[int, Field(strict=True, ge=0, le=10000)]

# How long the desktop-usage heartbeat may assume the user document's ``time_zone`` state is
# unchanged before it checks again.
_DESKTOP_TIME_ZONE_RECHECK_SECONDS = 6 * 60 * 60


class DesktopDailyUsageRequest(BaseModel):
    date: str
    timezone: str
    client_device_id: str = Field(min_length=1, max_length=200)
    watching_seconds: DesktopUsageSeconds
    listening_seconds: DesktopUsageSeconds
    proactive_cards_shown: DesktopUsageCount
    proactive_cards_acted: DesktopUsageCount
    ptt_turns: DesktopUsageCount

    @field_validator('date')
    @classmethod
    def validate_date_format(cls, value: str) -> str:
        try:
            parsed = datetime.strptime(value, '%Y-%m-%d').date()
        except ValueError as exc:
            raise ValueError('date must be a real date in YYYY-MM-DD format') from exc
        if parsed.strftime('%Y-%m-%d') != value:
            raise ValueError('date must be a real date in YYYY-MM-DD format')
        return value

    @field_validator('timezone')
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            pytz.timezone(value)
        except pytz.UnknownTimeZoneError as exc:
            raise ValueError('timezone must be a valid IANA timezone') from exc
        return value

    @field_validator('client_device_id')
    @classmethod
    def validate_client_device_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError('client_device_id cannot be blank')
        return value

    @model_validator(mode='after')
    def validate_date_window(self):
        target_date = datetime.strptime(self.date, '%Y-%m-%d').date()
        local_today = datetime.now(pytz.timezone(self.timezone)).date()
        if abs((target_date - local_today).days) > 2:
            raise ValueError('date must be within 2 days of today in the supplied timezone')
        return self


class DesktopDailyUsageResponse(BaseModel):
    ok: bool


@router.post('/v1/users/desktop-usage/daily', tags=['v1'], response_model=DesktopDailyUsageResponse)
def record_desktop_daily_usage(
    data: DesktopDailyUsageRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'users:desktop_usage_daily')),
):
    daily_summaries_db.upsert_desktop_daily_usage(
        uid,
        data.date,
        data.timezone,
        data.client_device_id,
        {
            'watching_seconds': data.watching_seconds,
            'listening_seconds': data.listening_seconds,
            'proactive_cards_shown': data.proactive_cards_shown,
            'proactive_cards_acted': data.proactive_cards_acted,
            'ptt_turns': data.ptt_turns,
        },
    )
    # The daily-summary cron selects owners by the user document's ``time_zone``, and the only
    # other writer of that field is the mobile FCM registration — so a desktop-only owner was
    # never scheduled, and their on-demand recap was bounded to the UTC day. This heartbeat already
    # carries a validated IANA zone; fill the gap once. The Redis flag keeps a five-minute heartbeat
    # from re-reading the user document all day; a zone mobile already wrote is left alone.
    time_zone_known_key = f'desktop_usage_time_zone_known:{uid}'
    if not get_generic_cache(time_zone_known_key):
        notification_db.set_user_time_zone_if_missing(uid, data.timezone)
        set_generic_cache(time_zone_known_key, {'time_zone': data.timezone}, ttl=_DESKTOP_TIME_ZONE_RECHECK_SECONDS)
    return {'ok': True}


class CreateDailySummaryRequest(BaseModel):
    date: str  # YYYY-MM-DD


@router.get('/v1/users/daily-summaries', tags=['v1'], response_model=DailySummariesResponse)
def get_daily_summaries(
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    uid: str = Depends(auth.get_current_user_uid),
    request: Request = None,
):
    """
    Get list of daily summaries for the authenticated user.
    Returns summaries in reverse chronological order.
    """
    try:
        summaries = read_daily_summary_page(uid, limit=limit, offset=offset, request=request)
        return {'summaries': refresh_recap_learning_refs(uid, summaries)}
    except DailySummaryUnavailable:
        raise HTTPException(status_code=503, detail='Daily recap data is temporarily unavailable') from None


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
    enforce_chat_quota(uid, platform=x_app_platform)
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

    require_generated_compute(uid, 'daily_summary')
    cooldown_key = f'daily_summary_create:{uid}:{date_str}'
    if get_generic_cache(cooldown_key):
        raise HTTPException(
            status_code=429,
            detail='Please wait a few seconds before regenerating this recap again.',
        )

    start_date_utc, end_date_utc = local_day_bounds_utc(target_date, time_zone_name)
    since_last = target_date == today and recap_window.since_last_enabled()  # like the scheduled recap
    try:
        record, declined = generate_daily_summary_on_demand(
            uid, date_str, start_date_utc, end_date_utc, since_last=since_last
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


# Declared before `/v1/users/daily-summaries/{summary_id}` so `search` is not captured as an id.
@router.get('/v1/users/daily-summaries/search', tags=['v1'], response_model=DailySummariesResponse)
def search_daily_summaries(
    query: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=50),
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Search the user's recent daily summaries, newest first.

    Case-insensitive substring match: every whitespace-separated term must appear
    in the recap's readable text (headline, overview, highlights, action items,
    questions, decisions, knowledge nuggets, learned memories, place addresses).
    Only the latest 365 summaries are scanned.
    """
    summaries = daily_summaries_db.get_daily_summaries(uid, limit=DAILY_SUMMARY_SEARCH_WINDOW, offset=0)
    try:
        valid = validate_daily_summaries(summaries, uid=uid, operation='search')
    except DailySummaryUnavailable:
        raise HTTPException(status_code=503, detail='Daily recap data is temporarily unavailable') from None
    filtered = filter_daily_summaries([item.model_dump() for item in valid], query, limit)
    matches = [DailySummaryResponse.model_validate(item) for item in filtered]
    return {'summaries': refresh_recap_learning_refs(uid, matches)}


@router.get('/v1/users/daily-summaries/{summary_id}', tags=['v1'], response_model=DailySummaryResponse)
def get_daily_summary(summary_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """
    Get a single daily summary by ID.
    """
    summary = daily_summaries_db.get_daily_summary(uid, summary_id)
    if not summary:
        raise HTTPException(status_code=404, detail='Daily summary not found')
    try:
        validated = require_daily_summary(summary, uid=uid, operation='detail')
        return refresh_recap_learning_refs(uid, [validated])[0]
    except DailySummaryUnavailable:
        raise HTTPException(status_code=503, detail='Daily recap data is temporarily unavailable') from None


@router.patch('/v1/users/daily-summaries/{summary_id}/visibility', tags=['v1'], response_model=UserStatusResponse)
def set_daily_summary_visibility(summary_id: str, value: str, uid: str = Depends(auth.get_current_user_uid)):
    """
    Set the visibility of a daily summary. Use value='shared' to make it shareable.
    """
    if value not in ('shared', 'private'):
        raise HTTPException(status_code=400, detail="Invalid visibility value. Must be 'shared' or 'private'")
    summary = daily_summaries_db.get_daily_summary(uid, summary_id)
    if not summary:
        raise HTTPException(status_code=404, detail='Daily summary not found')
    daily_summaries_db.set_daily_summary_visibility(uid, summary_id, value)
    if value == 'private':
        remove_daily_summary_to_uid(summary_id)
    else:
        store_daily_summary_to_uid(summary_id, uid)
    return {'status': 'Ok'}


@router.delete('/v1/users/daily-summaries/{summary_id}', tags=['v1'], response_model=UserStatusResponse)
def delete_daily_summary(summary_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """
    Delete a daily summary by ID.
    """
    summary = daily_summaries_db.get_daily_summary(uid, summary_id)
    if not summary:
        raise HTTPException(status_code=404, detail='Daily summary not found')

    daily_summaries_db.delete_daily_summary(uid, summary_id)
    return {'status': 'ok'}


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
    set_generic_cache(cooldown_key, {'at': datetime.utcnow().isoformat()}, ttl=_REGENERATE_COOLDOWN_SECONDS)

    # Resolve the user's local day boundaries the same way the scheduled job
    # does, so the regenerated payload uses the identical conversation set.
    time_zone_name = notification_db.get_user_time_zone(uid)
    if time_zone_name:
        try:
            user_tz = pytz.timezone(time_zone_name)
            start_of_day = user_tz.localize(datetime.combine(target_date, time.min))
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

    window_kept = recap_window.stored_window(summary)  # a since-last recap keeps its window
    if window_kept:
        start_date_utc, end_date_utc, conversations_data = recap_window.regenerate_inputs(uid, summary)
    else:
        conversations_data = conversations_db.get_conversations(
            uid, start_date=start_date_utc, end_date=end_date_utc, date_field='started_at'
        )
    if conversations_data:
        conversations_data = [
            c for c in conversations_data if not c.get('is_locked', False) and not is_pre_pairing_quarantined(c)
        ]
    if not conversations_data:
        raise HTTPException(status_code=400, detail=f'No conversations found for {date_str}')

    conversations = deserialize_conversations(conversations_data)
    conversations = bound_daily_summary_conversations(uid, date_str, conversations)

    summary_data = generate_comprehensive_daily_summary(
        uid,
        conversations,
        date_str,
        start_date_utc,
        end_date_utc,
        memories_learned=_memories_learned_payload(uid, conversations, start_date_utc, end_date_utc),
    )
    # Preserve fields readers care about that the generator silently resets:
    # - visibility: sharing state shouldn't toggle off on regenerate
    # - created_at: generator stamps a fresh utcnow(), but UI sorts/displays
    #   summaries by when they were first created, not last regenerated
    if 'visibility' in summary:
        summary_data['visibility'] = summary['visibility']
    if 'created_at' in summary:
        summary_data['created_at'] = summary['created_at']
    summary_data['regenerated_at'] = datetime.utcnow().isoformat()
    if window_kept:
        summary_data.update(window_kept)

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


@router.get('/v1/daily-summaries/{summary_id}/shared', tags=['v1'], response_model=DailySummaryResponse)
def get_shared_daily_summary(summary_id: str):
    """
    Public endpoint to retrieve a daily summary for sharing. No auth required.
    """
    uid = get_daily_summary_uid(summary_id)
    if not uid:
        raise HTTPException(status_code=404, detail='Daily summary not found')

    try:
        if account_deletion_blocks_user_work(uid):
            raise HTTPException(status_code=404, detail='Daily summary not found')
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail='Daily summary unavailable') from exc

    summary = daily_summaries_db.get_daily_summary(uid, summary_id)
    if not summary or summary.get('visibility') != 'shared':
        raise HTTPException(status_code=404, detail='Daily summary not found')

    _PUBLIC_FIELDS = {
        'id',
        'date',
        'headline',
        'overview',
        'day_emoji',
        'stats',
        'highlights',
        'action_items',
        'decisions_made',
        'knowledge_nuggets',
    }
    try:
        return require_daily_summary(
            recap_window.public_projection(summary, _PUBLIC_FIELDS), uid=uid, operation='shared'
        )
    except DailySummaryUnavailable:
        raise HTTPException(status_code=404, detail='Daily summary not found') from None


# ***********************************
# *** Mentor Notification Settings ***
# ***********************************


class MentorNotificationSettingsResponse(BaseModel):
    frequency: int  # 0-5 where 0=disabled, 1=most selective, 5=most proactive


class MentorNotificationSettingsUpdate(BaseModel):
    frequency: int  # 0-5 where 0=disabled, 1=most selective, 5=most proactive


@router.get('/v1/users/mentor-notification-settings', tags=['v1'], response_model=MentorNotificationSettingsResponse)
def get_mentor_notification_settings(uid: str = Depends(auth.get_current_user_uid)):
    """
    Get user's mentor notification frequency preference.

    Returns:
        - frequency: Notification frequency (0-5)
          - 0 = disabled
          - 1 = ultra selective (least frequent)
          - 3 = balanced (default)
          - 5 = very proactive (most frequent)
    """
    frequency = notification_db.get_mentor_notification_frequency(uid)
    return MentorNotificationSettingsResponse(frequency=frequency)


@router.patch('/v1/users/mentor-notification-settings', tags=['v1'], response_model=UserStatusResponse)
def update_mentor_notification_settings(
    data: MentorNotificationSettingsUpdate, uid: str = Depends(auth.get_current_user_uid)
):
    """
    Update user's mentor notification frequency preference.

    Parameters:
        - frequency: Notification frequency (0-5)
          - 0 = disabled
          - 1 = ultra selective (least frequent)
          - 3 = balanced (default)
          - 5 = very proactive (most frequent)
    """
    try:
        notification_db.set_mentor_notification_frequency(uid, data.frequency)
    except ValueError as e:
        logger.error(f"Failed to set mentor notification frequency: {sanitize(str(e))}", exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid frequency. Must be between 0 and 5.")

    return {'status': 'ok'}


# LLM Usage Tracking Endpoints


class LlmUsageFeatureResponse(BaseModel):
    feature: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    call_count: int = 0


class LlmUsageResponse(BaseModel):
    summary: Dict[str, Any] = Field(default_factory=dict)
    top_features: List[LlmUsageFeatureResponse] = Field(default_factory=list)
    period_days: int


class LlmUsageRecordResponse(BaseModel):
    status: str


class LlmTotalCostResponse(BaseModel):
    total_cost_usd: float


@router.get('/v1/users/me/llm-usage', tags=['users'], response_model=LlmUsageResponse)
def get_llm_usage(
    days: int = Query(default=30, ge=1, le=365),
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Get LLM token usage summary for the current user.

    Returns usage breakdown by feature for the specified time period.
    """
    summary = llm_usage_db.get_usage_summary(uid, days=days)
    top_features = llm_usage_db.get_top_features(uid, days=days, limit=5)

    return {
        'summary': summary,
        'top_features': top_features,
        'period_days': days,
    }


@router.get('/v1/users/me/llm-usage/top-features', tags=['users'], response_model=List[LlmUsageFeatureResponse])
def get_llm_top_features(
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=3, ge=1, le=10),
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Get top features by LLM token usage for the current user.

    Returns the top N features sorted by total token consumption.
    """
    return llm_usage_db.get_top_features(uid, days=days, limit=limit)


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
                'completion suffix; a truncated body is a failed export even after HTTP 200.'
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
        return DataExportStreamingResponse(
            uid,
            iterator_factory=iter_user_data_export_streaming,
            media_type='application/json',
            headers=headers,
        )
    # Iterator construction eagerly validates and spools the complete export,
    # including retained image bytes, before HTTP 200 and headers are committed.
    return DataExportStreamingResponse(
        uid,
        iterator_factory=iter_user_data_export,
        media_type='application/json',
        headers=headers,
    )


# ============================================================================
# Notification Settings
# ============================================================================


class UpdateNotificationSettingsRequest(BaseModel):
    enabled: bool | None = None
    frequency: int | None = Field(None, ge=0, le=5)


class NotificationSettingsResponse(BaseModel):
    enabled: bool
    frequency: int


@router.get('/v1/users/notification-settings', tags=['users'], response_model=NotificationSettingsResponse)
def get_notification_settings(uid: str = Depends(auth.get_current_user_uid)):
    return users_db.get_notification_settings(uid)


@router.patch('/v1/users/notification-settings', tags=['users'], response_model=NotificationSettingsResponse)
def update_notification_settings(
    request: UpdateNotificationSettingsRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    return users_db.update_notification_settings(uid, enabled=request.enabled, frequency=request.frequency)


# ============================================================================
# Assistant Settings
# ============================================================================


class SharedAssistantSettings(BaseModel):
    cooldown_interval: int | None = None
    glow_overlay_enabled: bool | None = None
    analysis_delay: int | None = None
    screen_analysis_enabled: bool | None = None


class FocusAssistantSettings(BaseModel):
    enabled: bool | None = None
    analysis_prompt: str | None = Field(None, max_length=10000)
    cooldown_interval: int | None = None
    notifications_enabled: bool | None = None
    excluded_apps: list[str] | None = None


ASSISTANT_ANALYSIS_PROMPT_MAX_LENGTH = 10000


class TaskAssistantSettings(BaseModel):
    enabled: bool | None = None
    analysis_prompt: str | None = Field(None, max_length=ASSISTANT_ANALYSIS_PROMPT_MAX_LENGTH)
    extraction_interval: float | None = None
    min_confidence: float | None = Field(None, ge=0.0, le=1.0)
    notifications_enabled: bool | None = None
    allowed_apps: list[str] | None = None
    browser_keywords: list[str] | None = None


class AdviceAssistantSettings(BaseModel):
    enabled: bool | None = None
    analysis_prompt: str | None = Field(None, max_length=10000)
    extraction_interval: float | None = None
    min_confidence: float | None = Field(None, ge=0.0, le=1.0)
    notifications_enabled: bool | None = None
    excluded_apps: list[str] | None = None


class MemoryAssistantSettings(BaseModel):
    enabled: bool | None = None
    analysis_prompt: str | None = Field(None, max_length=10000)
    extraction_interval: float | None = None
    min_confidence: float | None = Field(None, ge=0.0, le=1.0)
    notifications_enabled: bool | None = None
    excluded_apps: list[str] | None = None


class FloatingBarSettings(BaseModel):
    voice_answers_enabled: bool | None = None
    elevenlabs_voice_id: str | None = Field(None, max_length=200)


class WebSearchAssistantSettings(BaseModel):
    enabled: bool | None = None


class UpdateAssistantSettingsRequest(BaseModel):
    shared: SharedAssistantSettings | None = None
    focus: FocusAssistantSettings | None = None
    task: TaskAssistantSettings | None = None
    advice: AdviceAssistantSettings | None = None
    memory: MemoryAssistantSettings | None = None
    floating_bar: FloatingBarSettings | None = None
    web_search: WebSearchAssistantSettings | None = None
    update_channel: str | None = Field(None, max_length=50)


class AssistantSettingsResponse(UpdateAssistantSettingsRequest):
    model_config = ConfigDict(extra='allow')


@router.get('/v1/users/assistant-settings', tags=['users'], response_model=AssistantSettingsResponse)
def get_assistant_settings(uid: str = Depends(auth.get_current_user_uid)):
    return users_db.get_assistant_settings(uid)


@router.patch('/v1/users/assistant-settings', tags=['users'], response_model=AssistantSettingsResponse)
def update_assistant_settings(
    request: UpdateAssistantSettingsRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    settings = request.model_dump(exclude_unset=True)
    return users_db.update_assistant_settings(uid, settings)


# ============================================================================
# AI User Profile
# ============================================================================


class UpdateAIUserProfileRequest(BaseModel):
    profile_text: str | None = Field(None, max_length=50000)
    # Released desktop builds still mirror their own generation with these two.
    generated_at: Optional[str] = None
    data_sources_used: int | None = Field(None, ge=0)
    # Current clients say who wrote the text; the backend folds it into the next refresh.
    source: Literal['user_edit', 'exploration'] | None = None


class AIUserProfileResponse(BaseModel):
    profile_text: str | None = None
    generated_at: Optional[str] = None
    data_sources_used: int | None = None
    source: Optional[str] = None
    refreshed_at: Optional[str] = None


@router.get('/v1/users/ai-profile', tags=['users'], response_model=AIUserProfileResponse | None)
def get_ai_profile(uid: str = Depends(auth.get_current_user_uid)):
    """The backend-owned profile. Never blocks on generation; a stale one is refreshed in the background."""
    profile = users_db.get_ai_user_profile(uid)
    ai_profile_refresh.schedule_refresh(uid, profile, known=True)
    return profile


@router.patch('/v1/users/ai-profile', tags=['users'], response_model=AIUserProfileResponse)
def update_ai_profile(
    request: UpdateAIUserProfileRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    return users_db.update_ai_user_profile(
        uid,
        profile_text=request.profile_text,
        generated_at=request.generated_at,
        data_sources_used=request.data_sources_used,
        source=request.source,
    )


@router.delete('/v1/users/ai-profile', tags=['users'], status_code=204)
def delete_ai_profile(uid: str = Depends(auth.get_current_user_uid)):
    """Forget the profile; the backend builds a new one on the next refresh trigger."""
    users_db.delete_ai_user_profile(uid)
    return Response(status_code=204)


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


@router.get('/v1/users/me/llm-usage/total', tags=['users'], response_model=LlmTotalCostResponse)
def get_total_llm_cost(uid: str = Depends(auth.get_current_user_uid)):
    total = llm_usage_db.get_total_llm_cost(uid)
    return {'total_cost_usd': total}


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

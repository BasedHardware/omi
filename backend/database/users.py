from database.people_generation import bump_people_generation, write_person
from database.person_speech_samples import add_sample_transaction
from database.people_projection import project_people
from config.account_cloud_sync import account_cloud_sync_setting
from config.refactor_modes import serving_for
from config.plan_catalog import PAID_PLAN_IDS
from config.subscription_promo import (
    PROMO_FIELD,
    effective_promo_subscription_payload,
    normalize_subscription_promo,
)
from config.summary_guarantee import first_week_enabled
from utils.speakers.person_pool import (
    HELD_KEY,
    held_from,
    held_samples,
    pool_profile,
    retract_profile,
    remove_sample,
    PersonVoiceQualityError,
    SPEAKER_EMBEDDING_MODEL,
    shadow_profile,
    voiceprint_fields,
)
from config.firestore_read_levers import lever_enabled
import hashlib
import uuid
from database.fsr_read_cache import cache_writer, cached_read, memo, plane_id, ttl, user_snapshot, writing
from collections.abc import Callable, Collection
from functools import partial
from database import rpc_deadline
from datetime import datetime, timedelta, timezone
from itertools import islice, zip_longest
from typing import Any, Literal, Mapping, NotRequired, Optional, TypedDict

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter, transactional
from ._client import db, delete_collection_recursive, document_id_from_seed, get_firestore_client
from ._client import get_data_plane_firestore_client, run_transactional
from database.go_queue_erase import ARMED_AT, PROTECTED_ATTEMPT, mark_wipe_running, running_stale_window
from database.account_deletion_marker import (
    account_deletion_collection,
    account_deletion_document,
    account_deletion_firestore_client,
    get_user_deletion_wipe_status as get_user_deletion_wipe_status,
)
import database.account_deletion_grace as account_deletion_grace_db
from database import go_paid_release, guarded_scan, legal_holds, stripe_checkout
from utils.observability.fallback import record_fallback
from database.batch_account_authority import (
    account_authority_writer_enabled,
    merge_account_authority,
    mutate_account_authority,
    write_account_authority,
)
from database.conversation_effect_fence import (
    AccountUnavailable,
    ConversationEffectFenced,
    ConversationEffectSource,
    ProfileConversationInput,
    require_active_account,
)
from database.live_account_writes import merge_user_row, set_for_account, write_projected_user_row
from database.account_deletion_policy import (
    ACCOUNT_DELETION_GRACE_STATUS,
    ACCOUNT_DELETION_HOLD_BLOCKED_STATUS,
    ACCOUNT_DELETION_HOLD_BLOCK_CLASS,
    ACCOUNT_DELETION_HOLD_BLOCK_OPERATION,
    LEGAL_HOLD_BLOCK_CLASS,
    LEGAL_HOLD_BLOCK_OPERATION,
    blocked_deletion_wipe_can_retry,
    deletion_billing_error_is_already_gone,
    deletion_wipe_retry_delay,
    wipe_blocked_by_legal_hold,
)
from database.account_deletion_transitions import (
    adopt_legacy_late_agent_vm_cleanup as _adopt_legacy_late_agent_vm_cleanup_txn,
    mark_wipe_completed as _mark_user_deletion_wipe_completed_txn,
    record_late_agent_vm_cleanup as _record_late_agent_vm_cleanup_txn,
)
from database.firestore_cache import CachePolicy, get_or_fetch, invalidate
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.batch_privacy_masked_writes import masked_writes_enabled
from database.batch_go_privacy import (
    legacy_projection_enabled,
    push_owner_privacy,
)
from google.api_core.exceptions import NotFound
from database.firestore_tier_context import invalidate_subscription, observe_subscription
from database.person_aliases import (
    dismiss_person_soft,
    find_person_by_name,
    list_people,
    rename_person_retaining_aliases,
)
from database.read_boundary import parse_payload_strict, parse_snapshot_or_none, parse_snapshot_strict
from database.speaker_learning_fields import project_person_learning, speech_sample_source, voice_learning_fields
from database.speaker_profile_authority import person_teaching_authorized
from database import speaker_auto_enroll as auto_enroll_db, transcript_pointer
from database.redis_db import (
    delete_cached_user_geolocation,
    try_acquire_client_device_write_lock,
    try_acquire_user_platform_write_lock,
)
from utils.other.request_deadline import request_deadline_remaining_seconds
from utils.other.list_budget import ListReadBudget, budgeted_document_get, budgeted_get_all
from models.stripe_subscription_write import StripeSubscriptionWrite
from models.users import (
    LOCATION_CONTEXT_DISCLOSED_PROVIDERS,
    LOCATION_CONTEXT_PURPOSE,
    LocationContextConsent,
    LocationContextConsentStatus,
    Subscription,
    PlanType,
    SubscriptionStatus,
)
from models.other import Person
import logging

logger = logging.getLogger(__name__)


def _request_deadline_firestore_kwargs() -> dict[str, float]:
    """Pass the active route budget to Firestore, or skip work after expiry."""
    remaining = request_deadline_remaining_seconds()
    if remaining is None:
        return {}
    if remaining <= 0.0:
        raise TimeoutError('request deadline expired before Firestore call')
    return {'timeout': remaining}


# Run-lock TTL (30 minutes) plus grace for a dead worker's last heartbeat.
DELETION_WIPE_RUNNING_STALE_AFTER = timedelta(minutes=45)
_DELETION_WIPE_TERMINAL_STATUSES = frozenset({'completed', 'cancelled'})
LOCATION_CONTEXT_CONSENT_TTL = timedelta(days=30)
ONBOARDING_ADMISSION_PATH = "onboarding_admission/current"
ONBOARDING_ADMISSION_TTL = timedelta(minutes=20)


class DeletionWipeTaskResolution(TypedDict):
    outcome: Literal['resolved', 'missing', 'ambiguous', 'completed', 'not_actionable']
    uid: str | None
    erase_armed: NotRequired[bool]


class DeletionWipeIntent(TypedDict):
    """Result of creating or joining an account-deletion wipe authority."""

    wipe_job_id: str
    dispatch_claimed: bool


# Conservative low-risk user projections. Do NOT use these policies for
# entitlement, BYOK, data-protection, privacy-consent, or full user-doc caching.
_USER_LANGUAGE_CACHE = CachePolicy(namespace='user_language', version=1, ttl_seconds=300)
_USER_TRANSCRIPTION_PREFS_CACHE = CachePolicy(namespace='user_transcription_prefs', version=1, ttl_seconds=120)
_USER_AI_PROFILE_CACHE = CachePolicy(namespace='user_ai_profile', version=1, ttl_seconds=300)


# Industry-standard two-field pattern (Mixpanel / Amplitude / PostHog):
#   signup_platform       — set once at account creation, immutable
#   last_active_platform  — overwritten on every authenticated request
#   platforms_used        — array union of every platform the user has ever
#                           authenticated from (for cross-platform segmentation)
#
# We normalize the raw header into a coarse `desktop | mobile` bucket, matching
# the profitability dashboard splits, and preserve the granular value
# (`ios`/`android`/`macos`/`windows`) in `last_active_os` for finer drill-down.
_PLATFORM_ALIASES = {
    'macos': 'desktop',
    'mac': 'desktop',
    'mac os x': 'desktop',
    'windows': 'desktop',
    'win32': 'desktop',
    'desktop': 'desktop',
    'ios': 'mobile',
    'iphone os': 'mobile',
    'android': 'mobile',
    'mobile': 'mobile',
    'web': 'web',
    'browser': 'web',
}


def _normalize_platform(raw: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Return (coarse_platform, os_value) for a raw `X-App-Platform` header.

    `coarse_platform` is one of 'desktop' / 'mobile' (None if unrecognized).
    `os_value` is the normalized OS string preserved for drill-down.
    """
    if not raw or not isinstance(raw, str):
        return None, None
    os_value = raw.strip().lower()
    if not os_value:
        return None, None
    coarse = _PLATFORM_ALIASES.get(os_value)
    return coarse, os_value


def record_client_device(
    uid: str,
    *,
    client_device_id: Optional[str],
    platform: Optional[str],
    app_version: Optional[str] = None,
    label: Optional[str] = None,
) -> None:
    """Upsert users/{uid}/client_devices/{client_device_id} from request headers.

    Throttled via Redis (same 10-minute window as record_user_platform). Fail-open telemetry.
    """
    if not client_device_id or not platform:
        return

    try:
        if not try_acquire_client_device_write_lock(uid, client_device_id):
            return

        now = datetime.now(timezone.utc)
        coarse, _os_value = _normalize_platform(platform)
        doc_ref = db.collection('users').document(uid).collection('client_devices').document(client_device_id)
        updates = {
            'platform': platform,
            'device_class': coarse,
            'last_seen_at': now,
        }
        if app_version:
            updates['app_version'] = app_version
        if label:
            updates['label'] = label

        _request_deadline_firestore_kwargs()  # Skips the write once the request's budget is spent.
        set_for_account(uid, doc_ref, updates, client=db, merge=True, first_write={'first_seen_at': now}, attempts=1)
    except Exception as e:  # noqa: BLE001
        logger.warning("record_client_device failed for uid=%s: %s", uid, e)


def record_user_platform(uid: str, raw_platform: Optional[str]) -> None:
    """Write the user-platform fields from an `X-App-Platform` header value.

    Called on every authenticated request. Throttled to one Firestore write
    per (uid, coarse_platform) every 10 minutes via Redis so chatty endpoints
    don't hot-spot the user doc. Fail-open: any error is logged and swallowed
    because this is a telemetry side-effect, not a request-correctness path.

    - `signup_platform` is set once via `Firestore.ArrayUnion` semantics:
      we read the doc and only write it if it's not already present.
    - `last_active_platform` / `last_active_os` / `last_active_at` are
      overwritten every throttle-window.
    - `platforms_used` accumulates via `firestore.ArrayUnion`.
    """
    coarse, os_value = _normalize_platform(raw_platform)
    if not coarse:
        return

    try:
        if not try_acquire_user_platform_write_lock(uid, coarse):
            return

        now = datetime.now(timezone.utc)
        user_ref = db.collection('users').document(uid)

        updates = {
            'last_active_platform': coarse,
            'last_active_os': os_value,
            'last_active_at': now,
            f'last_active_at_{coarse}': now,
            'platforms_used': firestore.ArrayUnion([coarse]),
        }

        # `signup_platform` is set_once. Read the doc (single read) and only
        # include the field in the write if it's not already present. Cheaper
        # than a transaction for a field that almost never changes.
        snapshot = user_ref.get(**_request_deadline_firestore_kwargs())
        if snapshot.exists:
            data = snapshot.to_dict() or {}
            if not data.get('signup_platform'):
                updates['signup_platform'] = coarse
                updates['signup_os'] = os_value
                updates['signup_platform_at'] = data.get('created_at') or now
        else:
            # First-ever auth'd request for this uid — treat as sign-up.
            updates['signup_platform'] = coarse
            updates['signup_os'] = os_value
            updates['signup_platform_at'] = now

        if snapshot.exists and masked_writes_enabled():
            # An existence-preconditioned, field-masked update of telemetry
            # fields does not rotate the batch privacy token (SCA-3508).
            try:
                user_ref.update(updates, **_request_deadline_firestore_kwargs())
                return
            except NotFound:
                pass  # Deleted since the read: fall through to the upsert.
        _request_deadline_firestore_kwargs()  # Skips the write once the request's budget is spent.
        merge_user_row(uid, updates, client=db, attempts=1)
    except Exception as e:  # noqa: BLE001
        logger.warning("record_user_platform failed for uid=%s: %s", uid, e)


def is_exists_user(uid: str):
    user_ref = db.collection('users').document(uid)
    snapshot = user_ref.get(field_paths=['uid'])
    return parse_snapshot_or_none(lambda _payload: True, snapshot) is not None


def get_user_profile(uid: str) -> dict:
    """Gets the full user profile document."""
    user_ref = db.collection('users').document(uid)
    user_doc = user_ref.get()
    if user_doc.exists:
        return user_doc.to_dict()
    return {}


def get_user_store_recording_permission(uid: str):
    user_ref = db.collection('users').document(uid)
    user_data = user_ref.get().to_dict() or {}
    return user_data.get('store_recording_permission', False)


def set_user_store_recording_permission(uid: str, value: bool):
    if legacy_projection_enabled():
        write_projected_user_row(get_data_plane_firestore_client(), uid, {'store_recording_permission': value})
        return
    user_ref = db.collection('users').document(uid)
    user_ref.update({'store_recording_permission': value})


def get_meeting_note_screenshots_enabled(uid: str, *, rpc_timeout: Optional[float] = None) -> bool:
    """Account-level setting gating screen-frame egress admission (contract
    §6). Default true — off means the feature does nothing and existing
    frames stay hidden (contract §9); ``rpc_timeout`` bounds it to one attempt."""
    user_ref = db.collection('users').document(uid)
    user_data = (
        user_ref.get(**({'timeout': rpc_timeout, 'retry': FIRESTORE_NO_RETRY} if rpc_timeout else {})).to_dict() or {}
    )
    return user_data.get('meeting_note_screenshots_enabled', True)


def set_meeting_note_screenshots_enabled(uid: str, value: bool):
    user_ref = db.collection('users').document(uid)
    user_ref.update({'meeting_note_screenshots_enabled': value})


def get_user_private_cloud_sync_enabled(uid: str) -> bool:
    """Check if user has private cloud sync enabled."""
    user_ref = db.collection('users').document(uid)
    user_data = user_ref.get().to_dict() or {}
    return account_cloud_sync_setting(user_data) is True


def set_user_private_cloud_sync_enabled(
    uid: str,
    value: bool,
    *,
    operation_id: str | None = None,
    request_deadline: float | None = None,
    trace_id: str = '-',
):
    """Enable or disable private cloud sync for a user."""
    # Let update_privacy pin and time the HTTP write on the scrub worker's data plane.
    client = None
    if request_deadline is None:
        client = get_data_plane_firestore_client() if account_authority_writer_enabled() else db
    auto_enroll_db.update_privacy(
        uid,
        {'private_cloud_sync_enabled': value},
        firestore_client=client,
        operation_id=operation_id,
        request_deadline=request_deadline,
        trace_id=trace_id,
    )


def set_user_pendant_stop_feedback(
    uid: str, reason: str, details: str, days_without_connection: int, *, firestore_client=None
) -> None:
    # Replace the single feedback record. Update cannot recreate a deleted profile.
    client = firestore_client if firestore_client is not None else get_firestore_client()
    client.collection('users').document(uid).update(
        {
            'pendant_stop_feedback': {
                'reason': reason,
                'details': details,
                'days_without_connection': days_without_connection,
                'timestamp': datetime.now(timezone.utc),
            }
        }
    )


def get_onboarding_paywall_test_arms(uid: str, *, firestore_client=None) -> dict:
    """``users/{uid}.paywall_tests`` (the onboarding paywall tests' stored arms); {} when absent."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = client.collection('users').document(uid).get(field_paths=['paywall_tests'])
    value = (snapshot.to_dict() or {}).get('paywall_tests') if snapshot.exists else None
    return value if isinstance(value, dict) else {}


def set_paywall_test_arm(uid: str, test: str, record: dict, *, firestore_client=None) -> None:
    """Store one test's arm. Update cannot recreate a deleted profile."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    client.collection('users').document(uid).update({f'paywall_tests.{test}': record})


def set_user_cancellation_feedback(uid: str, reason: str, reason_details: Optional[str] = None):
    merge_user_row(
        uid,
        {
            'cancellation_feedback': {
                'reason': reason,
                'reason_details': reason_details or '',
                'timestamp': datetime.now(timezone.utc),
            }
        },
        client=db,
    )


# BYOK (Bring Your Own Keys) — free-plan flag.
# We never store keys themselves; only SHA-256 fingerprints so we can detect
# rotation. `active` is the subscription-bypass gate.

BYOK_HEARTBEAT_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days


def get_byok_state(uid: str, *, firestore_client: Any | None = None) -> dict:
    client = firestore_client or get_data_plane_firestore_client()

    def fetch():
        data = user_snapshot(uid, client).to_dict() or {}
        return data.get('byok', {})

    return memo(
        uid,
        ('byok', plane_id(client)),
        lambda: cached_read(
            'subscription_cache',
            uid,
            'byok:' + plane_id(client),
            fetch,
            seconds=ttl('FSR_SUBSCRIPTION_TTL_SECONDS', 60),
            validate=lambda state: isinstance(state, dict),
        ),
    )


def is_byok_active(uid: str, *, firestore_client: Any | None = None, user_data: dict | None = None) -> bool:
    """Check the heartbeat's TTL, reusing a supplied live user row when available."""
    state = get_byok_state(uid, firestore_client=firestore_client) if user_data is None else user_data.get('byok', {})
    if not state.get('active'):
        return False
    last_seen = state.get('last_seen_at')
    if not last_seen:
        return False
    if isinstance(last_seen, datetime):
        age = (datetime.now(timezone.utc) - last_seen).total_seconds()
    else:
        return False
    return age <= BYOK_HEARTBEAT_TTL_SECONDS


@transactional
def _set_byok_active_transaction(transaction, client, user_ref, fingerprints: dict):
    require_active_account(transaction, client, user_ref.id)
    snapshot = user_ref.get(transaction=transaction)
    data = snapshot.to_dict() or {}
    byok = data.get('byok') or {}
    enrolled_fingerprints = dict(fingerprints) if isinstance(fingerprints, dict) else {}
    fingerprints_write = dict(enrolled_fingerprints)
    existing_fingerprints = byok.get('fingerprints')
    if isinstance(existing_fingerprints, dict):
        for provider in existing_fingerprints:
            if provider not in enrolled_fingerprints:
                fingerprints_write[provider] = firestore.DELETE_FIELD
    transaction.set(
        user_ref,
        {
            'byok': {
                'active': True,
                'fingerprints': fingerprints_write,
                'last_seen_at': datetime.now(timezone.utc),
            }
        },
        merge=True,
    )


@cache_writer('subscription_cache')
def set_byok_active(uid: str, fingerprints: dict):
    client = get_data_plane_firestore_client()
    user_ref = client.collection('users').document(uid)
    _set_byok_active_transaction(client.transaction(), client, user_ref, fingerprints)


@cache_writer('subscription_cache')
def clear_byok_active(uid: str):
    merge_user_row(
        uid,
        {
            'byok': {
                'active': False,
                'fingerprints': {},
                'last_seen_at': datetime.now(timezone.utc),
            }
        },
        client=get_data_plane_firestore_client(),
    )


@cache_writer('deletion_marker_cache')
def set_user_deletion_feedback(uid: str, reason: Optional[str], reason_details: Optional[str] = None):
    """Attach deletion feedback to an existing wipe marker. Never creates one.

    The feedback fields used to be merge-written before the wipe intent. A failed
    intent then left a marker with only feedback fields and no wipe_status, which
    blocks sign-in with no restore path. Update-only fails when no marker exists,
    so feedback can no longer create a marker. Callers run after the intent write
    and treat a failure as best-effort.
    """
    account_deletion_document(uid).update(
        {
            'uid': uid,
            'reason': reason or '',
            'reason_details': reason_details or '',
            'timestamp': datetime.now(timezone.utc),
        }
    )


@cache_writer('deletion_marker_cache')
def mark_user_deletion_wipe_running(uid: str, job_id: str | None = None, claim: str | None = None) -> bool | None:
    """Mark a legacy wipe running or bind a protected wipe to its current claim."""
    from database import account_wipe_budget

    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    ref = account_deletion_document(uid, firestore_client=client)
    if job_id is None:
        patch = {'wipe_status': 'running', 'wipe_running_at': datetime.now(timezone.utc)}
        if account_wipe_budget.delivery_job_id() is None:
            merge_account_authority(client, ref, patch)
            return None
        operation_id = uuid.uuid4().hex

        @transactional
        def start(transaction):
            snapshot = ref.get(transaction=transaction)
            data = snapshot.to_dict() or {}
            if (
                not account_wipe_budget.matches_delivery(data)
                or data.get('wipe_status') != 'retrying'
                or data.get(ARMED_AT) is not None
            ):
                raise account_wipe_budget.WipeRevoked('account wipe claim changed')
            write_account_authority(transaction, ref, patch, preimage=snapshot, operation_id=operation_id, merge=True)

        run_transactional(client, start)
        push_owner_privacy(client, uid)
        return None
    if claim is None:
        raise RuntimeError('Go queue erase requires a durable task claim')
    started = run_transactional(client, mark_wipe_running, ref, job_id, claim, uuid.uuid4().hex)
    if started:
        push_owner_privacy(client, uid)
    return started


@transactional
def _heartbeat_user_deletion_wipe_txn(transaction, doc_ref, protected: bool = False) -> bool | None:
    from database.account_wipe_budget import delivery_job_id, matches_delivery

    snapshot = doc_ref.get(transaction=transaction)
    data = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if delivery_job_id() is not None and (
        not matches_delivery(data) or data.get('wipe_status') not in ('running', 'retrying')
    ):
        return False
    if not protected and data.get(ARMED_AT) is not None:
        return False
    if data.get('wipe_status') == 'running':
        now = datetime.now(timezone.utc)
        fields = {'wipe_running_at': now}
        previous = data.get('wipe_running_at')
        if protected and previous and data.get(PROTECTED_ATTEMPT) == previous:
            fields[PROTECTED_ATTEMPT] = now
        transaction.update(doc_ref, fields)
    return None


@cache_writer('deletion_marker_cache')
def heartbeat_user_deletion_wipe(uid: str, protected: bool = False) -> bool | None:
    """Refresh a live wipe without resurrecting a failed/completed marker."""
    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    return run_transactional(
        client, _heartbeat_user_deletion_wipe_txn, account_deletion_document(uid, firestore_client=client), protected
    )


@cache_writer('deletion_marker_cache')
def mark_user_deletion_auth_deleted(uid: str) -> None:
    """Keep retries fenced once Firebase Auth deletion has succeeded."""
    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    merge_account_authority(
        client,
        account_deletion_document(uid, firestore_client=client),
        {'wipe_auth_deleted_at': datetime.now(timezone.utc)},
    )


@transactional
def _mark_user_deletion_wipe_intent_txn(transaction, doc_ref, wipe_job_id: str) -> DeletionWipeIntent:
    snapshot = doc_ref.get(transaction=transaction)
    if snapshot.exists:
        data = snapshot.to_dict() or {}
        existing_job_id = data.get('wipe_job_id')
        # A repeat request must join the existing durable deletion authority,
        # never reset a claimed/running/completed job backwards.
        if isinstance(existing_job_id, str) and existing_job_id:
            status = data.get('wipe_status')
            # ``deleting_auth`` is a legacy pre-worker state. New admissions
            # create ``pending`` atomically, but a retry may safely promote an
            # older durable intent because the worker owns Firebase Auth
            # deletion.
            if status == 'deleting_auth':
                write_account_authority(
                    transaction,
                    doc_ref,
                    {'wipe_status': 'pending', 'wipe_queued_at': datetime.now(timezone.utc)},
                    preimage=snapshot,
                    operation_id=f'wipe-intent-promote:{wipe_job_id}',
                )
                return {'wipe_job_id': existing_job_id, 'dispatch_claimed': True}
            if status in {
                'pending',
                'retrying',
                'running',
                'failed',
                'completed',
                ACCOUNT_DELETION_HOLD_BLOCKED_STATUS,
            }:
                return {'wipe_job_id': existing_job_id, 'dispatch_claimed': False}
    write_account_authority(
        transaction,
        doc_ref,
        {
            'wipe_status': 'pending',
            'wipe_intent_at': datetime.now(timezone.utc),
            'wipe_queued_at': datetime.now(timezone.utc),
            'wipe_job_id': wipe_job_id,
        },
        merge=True,
        preimage=snapshot,
        operation_id=f'wipe-intent:{wipe_job_id}',
    )
    return {'wipe_job_id': wipe_job_id, 'dispatch_claimed': True}


@cache_writer('deletion_marker_cache')
def mark_user_deletion_wipe_intent(uid: str) -> DeletionWipeIntent:
    """Create or join the durable account-deletion authority.

    New intents become ``pending`` in the same transaction that creates their
    opaque job id, eliminating the crash window between intent and admission.
    Repeated requests reuse an existing active job id rather than moving a
    claimed, running, failed, or completed wipe backwards. ``deleting_auth``
    remains a legacy recovery state and is promoted by a retry or reconciler.
    """
    wipe_job_id = uuid.uuid4().hex
    client = account_deletion_firestore_client()
    doc_ref = account_deletion_document(uid, firestore_client=client)
    transaction = client.transaction()
    result = _mark_user_deletion_wipe_intent_txn(transaction, doc_ref, wipe_job_id)
    push_owner_privacy(client, uid)
    return result


@transactional
def _mark_user_deletion_wipe_started_txn(transaction, doc_ref, wipe_job_id: str) -> bool:
    """Promote a newly-created intent to pending exactly once.

    The status and opaque job id are checked in the same transaction as the
    write. This fences a retry/repeated request from moving an already claimed,
    running, failed, or completed wipe backwards before it can enqueue again.
    """
    snapshot = doc_ref.get(transaction=transaction)
    if not snapshot.exists:
        return False
    data = snapshot.to_dict() or {}
    if data.get('wipe_status') != 'deleting_auth' or data.get('wipe_job_id') != wipe_job_id:
        return False
    write_account_authority(
        transaction,
        doc_ref,
        {'wipe_status': 'pending', 'wipe_queued_at': datetime.now(timezone.utc)},
        preimage=snapshot,
        operation_id=f'wipe-started:{wipe_job_id}',
    )
    return True


@cache_writer('deletion_marker_cache')
def mark_user_deletion_wipe_started(uid: str, wipe_job_id: str) -> bool:
    """Atomically promote one newly-created wipe intent to queue-pending."""
    client = account_deletion_firestore_client()
    doc_ref = account_deletion_document(uid, firestore_client=client)
    transaction = client.transaction()
    started = _mark_user_deletion_wipe_started_txn(transaction, doc_ref, wipe_job_id)
    if started:
        push_owner_privacy(client, uid)
    return started


@cache_writer('deletion_marker_cache')
def mark_user_deletion_wipe_completed(uid: str) -> bool:
    """Complete the wipe only if no provider cleanup remains outstanding."""
    operation_id = uuid.uuid4().hex
    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    return run_transactional(
        client,
        _mark_user_deletion_wipe_completed_txn,
        account_deletion_document(uid, firestore_client=client),
        operation_id=operation_id,
        firestore_client=client,
    )


@cache_writer('deletion_marker_cache')
def mark_user_deletion_wipe_continuing(uid: str) -> bool:
    """Leave a reclaimable delivery with no failed-attempt charge."""
    from database.account_wipe_budget import made_progress, matches_delivery

    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    reference = account_deletion_document(uid, firestore_client=client)
    operation_id = uuid.uuid4().hex

    @transactional
    def defer(transaction):
        snapshot = reference.get(transaction=transaction)
        data = snapshot.to_dict() or {}
        if not matches_delivery(data) or data.get('wipe_status') not in ('running', 'retrying'):
            return None
        stalled = 0 if made_progress() else int(data.get('wipe_no_progress') or 0) + 1
        write_account_authority(
            transaction,
            reference,
            {'wipe_status': 'retrying', 'wipe_claimed_at': datetime.now(timezone.utc), 'wipe_no_progress': stalled},
            preimage=snapshot,
            operation_id=operation_id,
        )
        return stalled

    stalled = run_transactional(client, defer)
    if stalled is not None and stalled >= 3:
        logger.error('delete_account step=continuation no_confirmed_deletion=%d', stalled)
    return stalled is not None


@cache_writer('deletion_marker_cache')
def mark_user_deletion_wipe_failed(uid: str):
    """Mark the background data wipe as failed so a reconciliation worker can retry."""
    from database.account_wipe_budget import delivery_job_id, matches_delivery

    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    reference = account_deletion_document(uid, firestore_client=client)
    patch = {
        'wipe_status': 'failed',
        'wipe_failed_at': datetime.now(timezone.utc),
        'wipe_attempts': firestore.Increment(1),
    }
    if delivery_job_id() is None:
        merge_account_authority(client, reference, patch)
        return
    operation_id = uuid.uuid4().hex

    @transactional
    def fail(transaction):
        snapshot = reference.get(transaction=transaction)
        data = snapshot.to_dict() or {}
        if not matches_delivery(data) or data.get('wipe_status') not in ('running', 'retrying'):
            return False
        write_account_authority(transaction, reference, patch, preimage=snapshot, operation_id=operation_id, merge=True)
        return True

    if run_transactional(client, fail):
        push_owner_privacy(client, uid)


@transactional
def _mark_user_deletion_wipe_hold_blocked_txn(transaction, doc_ref, *, operation_id: str, legal_hold: bool) -> bool:
    from database.account_wipe_budget import matches_delivery

    snapshot = doc_ref.get(transaction=transaction)
    marker = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if not matches_delivery(marker):
        return False
    now = datetime.now(timezone.utc)
    if legal_hold:
        # Gate acquisition precedes 'running'. A claimed task is still 'retrying'
        # at that point, and an inline development wipe is still 'pending'.
        if marker.get('wipe_status') not in ('pending', 'retrying', 'running'):
            return False
        fields = {
            'wipe_status': 'failed',
            'wipe_failed_at': now,
            'wipe_blocked_at': now,
            'wipe_blocked_operation': LEGAL_HOLD_BLOCK_OPERATION,
            'wipe_blocked_class': LEGAL_HOLD_BLOCK_CLASS,
        }
    else:
        if marker.get('wipe_status') != 'running':
            return False
        # Reviewed registration can write only to failed or blocked jobs, never
        # running jobs. Record whether this attempt already had an approval.
        fields = {
            'wipe_status': ACCOUNT_DELETION_HOLD_BLOCKED_STATUS,
            'wipe_blocked_at': now,
            'wipe_blocked_operation': ACCOUNT_DELETION_HOLD_BLOCK_OPERATION,
            'wipe_blocked_class': ACCOUNT_DELETION_HOLD_BLOCK_CLASS,
            'wipe_hold_had_approval': marker.get('operational_hold_release_approval') is not None,
            'wipe_hold_retry_requested': False,
        }
    write_account_authority(transaction, doc_ref, fields, preimage=snapshot, operation_id=operation_id)
    return True


@cache_writer('deletion_marker_cache')
def mark_user_deletion_wipe_hold_blocked(uid: str, *, legal_hold: bool = False) -> bool:
    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    return _mark_user_deletion_wipe_hold_blocked_txn(
        client.transaction(),
        account_deletion_document(uid, firestore_client=client),
        operation_id=uuid.uuid4().hex,
        legal_hold=legal_hold,
    )


@cache_writer('deletion_marker_cache')
def record_late_agent_vm_cleanup(
    uid: str,
    vm_name: str,
    zone: str,
    expected_instance_id: str | None = None,
) -> bool:
    """Persist a late VM only when an admitted deletion owns its cleanup."""
    operation_id = uuid.uuid4().hex
    client = account_deletion_firestore_client()
    doc_ref = account_deletion_document(uid, firestore_client=client)
    return _record_late_agent_vm_cleanup_txn(
        client.transaction(),
        doc_ref,
        vm_name,
        zone,
        expected_instance_id,
        operation_id=operation_id,
    )


def get_late_agent_vm_cleanup(uid: str) -> dict[str, str] | None:
    """Return a late-created VM that must be retried independently of user data."""
    snapshot = account_deletion_document(uid).get()
    data = snapshot.to_dict() or {}
    pending = data.get('late_agent_vm_cleanup') if snapshot.exists else None
    if not isinstance(pending, dict):
        return None
    vm_name = pending.get('vmName')
    zone = pending.get('zone')
    if not isinstance(vm_name, str) or not vm_name or not isinstance(zone, str) or not zone:
        return None
    result = {'vmName': vm_name, 'zone': zone}
    expected_instance_id = pending.get('expectedInstanceId')
    if expected_instance_id is not None:
        if (
            not isinstance(expected_instance_id, str)
            or not expected_instance_id.isascii()
            or not expected_instance_id.isdigit()
        ):
            raise RuntimeError('late Agent VM cleanup instance identity is malformed')
        result['expectedInstanceId'] = expected_instance_id
    return result


@cache_writer('deletion_marker_cache')
def adopt_legacy_late_agent_vm_cleanup(uid: str, vm_name: str, zone: str, expected_instance_id: str) -> bool:
    """CAS-upgrade a pre-instance-ID cleanup record before provider deletion."""
    client = account_deletion_firestore_client()
    doc_ref = account_deletion_document(uid, firestore_client=client)
    return _adopt_legacy_late_agent_vm_cleanup_txn(client.transaction(), doc_ref, vm_name, zone, expected_instance_id)


@cache_writer('deletion_marker_cache')
def clear_late_agent_vm_cleanup(uid: str, vm_name: str) -> None:
    """Clear a late-VM retry record only after its matching GCE instance is gone."""
    doc_ref = account_deletion_document(uid)
    snapshot = doc_ref.get()
    pending = (snapshot.to_dict() or {}).get('late_agent_vm_cleanup') if snapshot.exists else None
    if isinstance(pending, dict) and pending.get('vmName') == vm_name:
        doc_ref.update({'late_agent_vm_cleanup': firestore.DELETE_FIELD})


def get_pending_chat_provider_files(uid: str) -> list[str]:
    """Ids of chat files an earlier wipe attempt could not delete at the provider."""
    snapshot = account_deletion_document(uid).get()
    data = (snapshot.to_dict() or {}) if snapshot.exists else {}
    return [str(file_id) for file_id in data.get('pending_chat_provider_files') or []]


@cache_writer('deletion_marker_cache')
def set_pending_chat_provider_files(uid: str, file_ids: list[str]) -> None:
    """Keep those ids on the deletion record; an empty list lets the wipe complete."""
    client = account_deletion_firestore_client()
    merge_account_authority(
        client,
        account_deletion_document(uid, firestore_client=client),
        {'pending_chat_provider_files': file_ids or firestore.DELETE_FIELD},
    )


@transactional
def _ensure_deletion_wipe_job_id_txn(transaction, doc_ref, generated_job_id: str) -> str | None:
    snapshot = doc_ref.get(transaction=transaction)
    if not snapshot.exists:
        return None
    existing_job_id = (snapshot.to_dict() or {}).get('wipe_job_id')
    if isinstance(existing_job_id, str) and existing_job_id:
        return existing_job_id
    transaction.update(doc_ref, {'wipe_job_id': generated_job_id})
    return generated_job_id


@cache_writer('deletion_marker_cache')
def ensure_deletion_wipe_job_id(uid: str) -> str | None:
    """Backfill an opaque job id for a pre-job-id deletion record.

    Records created before the job-scoped payload migration remain recoverable:
    the reconciler claims the state first, then atomically assigns an opaque id
    before it re-enqueues the task.
    """
    client = account_deletion_firestore_client()
    doc_ref = account_deletion_document(uid, firestore_client=client)
    transaction = client.transaction()
    return _ensure_deletion_wipe_job_id_txn(transaction, doc_ref, uuid.uuid4().hex)


def resolve_deletion_wipe_job_id(wipe_job_id: str) -> DeletionWipeTaskResolution:
    """Resolve an opaque task id to one canonical deletion job document."""
    docs = list(account_deletion_collection().where('wipe_job_id', '==', wipe_job_id).limit(2).stream())
    if not docs:
        return {'outcome': 'missing', 'uid': None}
    if len(docs) != 1:
        return {'outcome': 'ambiguous', 'uid': None}

    doc = docs[0]
    marker = doc.to_dict() or {}
    status = marker.get('wipe_status')
    if status == 'completed':
        return {'outcome': 'completed', 'uid': None}
    if status in _DELETION_WIPE_TERMINAL_STATUSES:
        return {'outcome': 'not_actionable', 'uid': None}
    if status == ACCOUNT_DELETION_HOLD_BLOCKED_STATUS and not blocked_deletion_wipe_can_retry(marker):
        return {'outcome': 'not_actionable', 'uid': None}
    if marker.get(ARMED_AT) is not None:
        return {'outcome': 'resolved', 'uid': doc.id, 'erase_armed': True}
    return {'outcome': 'resolved', 'uid': doc.id}


@transactional
def _mark_user_deletion_billing_failed_txn(
    transaction, doc_ref, uid: str, subscription_id: str | None, error: str, *, operation_id: str
):
    snapshot = doc_ref.get(transaction=transaction)
    if snapshot.exists:
        data = snapshot.to_dict() or {}
        if (
            data.get('wipe_status') in ('cancelled', 'completed')
            or data.get('wipe_auth_deleted_at')
            or data.get(ARMED_AT) is not None
        ):
            return False

    write_account_authority(
        transaction,
        doc_ref,
        {
            'wipe_status': 'billing_failed',
            'billing_failed_at': datetime.now(timezone.utc),
            'billing_subscription_id': subscription_id or '',
            'billing_error': error,
        },
        merge=True,
        preimage=snapshot,
        operation_id=operation_id,
    )
    return True


@cache_writer('deletion_marker_cache')
def mark_user_deletion_billing_failed(uid: str, subscription_id: str | None, error: str) -> bool:
    """Record that account deletion is blocked on Stripe cancellation.

    The worker must first verify Firebase Auth still exists. Started wipes may
    park here before Auth deletion; a post-Auth or terminal marker stays fenced.
    """
    operation_id = uuid.uuid4().hex
    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    doc_ref = account_deletion_document(uid, firestore_client=client)
    transaction = client.transaction()
    changed = _mark_user_deletion_billing_failed_txn(
        transaction, doc_ref, uid, subscription_id, error, operation_id=operation_id
    )
    if changed:
        push_owner_privacy(client, uid)
    return changed


@cache_writer('deletion_marker_cache')
def cancel_user_deletion_wipe(uid: str):
    """Cancel a pending deletion-wipe marker.

    Called when the Firebase auth deletion fails after the marker was already
    persisted. Without this, the reconciliation worker would later wipe the
    user's data even though their Firebase account still exists.
    """
    client = account_deletion_firestore_client()
    merge_account_authority(
        client,
        account_deletion_document(uid, firestore_client=client),
        {'wipe_status': 'cancelled', 'wipe_cancelled_at': datetime.now(timezone.utc)},
    )


# The account-deletion reconciler's scan (SCA-7909). ``OMI_GUARDED_SCAN_LEGACY`` naming it restores the
# previous selection: one ``limit`` filled in status order.
DELETION_RECONCILE_LOOP = 'account_deletion_reconcile'
# Marker documents one status reads per pass (SCA-7909, panel F3): one ``order_by(__name__)`` page after
# the status's cursor. 8 statuses x 200 = at most 1,600 reads a pass at the default ``limit`` of 100.
RECONCILE_MARKER_READS_PER_STATUS = 200
# Per status: the id of the last marker the scan is past. The next pass reads the page after it; a short
# page (the end of the status) sends the next pass back to the head. Process-local and advisory: a
# restart starts every status at the head, and each pass still moves a page forward.
_RECONCILE_LANE_CURSORS: dict[str, str] = {}
guarded_scan.on_reset_all(_RECONCILE_LANE_CURSORS.clear)


class _StatusPage:
    """One bounded page of one status's markers, in document-id order, after the status's cursor."""

    def __init__(self, status: str, reads: int):
        self.status, self.reads = status, reads
        self.after = _RECONCILE_LANE_CURSORS.get(status)
        self.read: list[str] = []  # Marker ids in read order.
        self.ended = False  # The page reached the end of the status.

    def stream(self) -> Any:
        collection = account_deletion_collection()
        query = collection.where('wipe_status', '==', self.status).order_by('__name__')
        if self.after is not None:
            query = query.start_after({'__name__': collection.document(self.after)})
        self.ended = True
        for doc in query.limit(self.reads).stream():
            self.read.append(doc.id)
            yield doc
        self.ended = len(self.read) < self.reads

    def stop(self) -> None:
        """The caller stopped reading early: the status has more rows past the last one read."""
        self.ended = False

    def remember(self, taken: list[dict], selected_uids: set[str]) -> None:
        """Move past every row read, except the first candidate the fair selection did not hand out."""
        skipped = next((row['uid'] for row in taken if row['uid'] not in selected_uids), None)
        if skipped is not None:
            index = self.read.index(skipped)
            cursor = self.read[index - 1] if index else self.after
        else:
            cursor = None if self.ended else (self.read[-1] if self.read else self.after)
        if cursor is None:
            _RECONCILE_LANE_CURSORS.pop(self.status, None)
        else:
            _RECONCILE_LANE_CURSORS[self.status] = cursor


def get_pending_deletion_wipes(
    limit: int = 100,
    stale_after: timedelta = timedelta(minutes=10),
    running_stale_after: timedelta = DELETION_WIPE_RUNNING_STALE_AFTER,
) -> list[dict]:
    """Return account_deletions documents whose wipe needs retry.

    Returns incomplete grace records whose immediate actions need retry (once
    their per-failure backoff has elapsed) and due grace records whose window
    has elapsed, plus ``failed`` records whose per-attempt backoff has elapsed,
    ``billing_failed`` records with historical already-gone billing errors,
    stale ``pending`` records
    (queued more than ``stale_after`` ago), stale ``deleting_auth`` records
    (intent written but never transitioned to ``pending`` — usually a crash
    after ``auth.delete_account()`` succeeded), stale ``running`` records (worker
    started but hasn't finished within ``running_stale_after`` — probably
    crashed), and stale ``retrying`` claims (worker probably crashed). Fresh
    ``pending``, ``deleting_auth``, and ``running`` markers from in-progress
    deletions are excluded so the reconciler doesn't double-enqueue a wipe that
    is still running.

    ``limit`` is shared fairly (SCA-7909): each lane (one per status; grace
    splits into due wipes and immediate-action retries) contributes its
    candidates round-robin, so a lane full of records that keep failing takes
    at most its share and the share a lane leaves unused flows to the others.
    Previously the budget was filled in status order, so ``limit`` records that
    stay due in an early status starved every later status on every pass.
    Under the ``OMI_GUARDED_SCAN_LEGACY`` kill switch the previous order and
    selection (no grace backoff) return unchanged.

    The caller is responsible for verifying the Firebase auth user is actually
    gone before recovering a ``deleting_auth`` record — this function returns
    candidates, and ``claim_deletion_wipe`` also age-guards inside a transaction.

    All queries are single-field equality filters on ``wipe_status`` to avoid
    requiring Firestore composite indexes. Age filtering is done in Python.
    A tight ``.limit()`` from the head could return a page made entirely of
    records that are not due yet (fresh, or inside their backoff window) and
    starve one that is ready. Each status therefore reads one page of at most
    ``max(limit, RECONCILE_MARKER_READS_PER_STATUS)`` markers in document-id
    order (the equality index serves it) after that status's cursor, and stops
    early once ``limit`` are eligible. The next pass continues after the last
    marker it moved past and wraps to the head at the end of the status, so a
    stale record behind any number of fresh ones is reached within
    ``ceil(markers / page)`` passes. The legacy path still streams each status.
    """
    stale_cutoff = datetime.now(timezone.utc) - stale_after
    now = datetime.now(timezone.utc)

    def failed_ready(data: dict) -> bool:
        if wipe_blocked_by_legal_hold(data):
            # A parked wipe does not spend a retry slot or wait out an older
            # failure's backoff. Check again in the transaction that claims it.
            try:
                hold = legal_holds.read_legal_hold(data['uid'], timeout=5)
            except Exception as error:
                logger.warning('Cannot recheck legal hold for blocked wipe: %s', type(error).__name__)
                return False
            return hold is None or hold['active'] is False
        failed_at = data.get('wipe_failed_at')
        # A record with no ``wipe_failed_at`` predates the backoff and stays immediately
        # actionable: a missing timestamp must never be a reason to stop retrying a wipe.
        return not (failed_at and failed_at + deletion_wipe_retry_delay(data.get('wipe_attempts') or 1) > now)

    def billing_ready(data: dict) -> bool:
        return deletion_billing_error_is_already_gone(data.get('billing_error'))

    def pending_stale(data: dict) -> bool:
        queued_at = data.get('wipe_queued_at')
        return bool(queued_at and queued_at < stale_cutoff)

    def running_stale(data: dict) -> bool:
        # Recover stale ``running`` markers — the worker started but hasn't
        # finished within ``running_stale_after``. This is much longer than the
        # ``pending`` stale window because a legitimately slow wipe (queued
        # behind other cleanup jobs) can take several minutes; we only want to
        # reclaim a ``running`` marker when the worker has almost certainly
        # crashed or the pod was killed mid-execution.
        running_at = data.get('wipe_running_at')
        return bool(running_at and running_at < now - running_stale_window(data, running_stale_after))

    def deleting_auth_stale(data: dict) -> bool:
        # A stale 'deleting_auth' record (intent written but never transitioned to
        # 'pending') usually means a crash/deploy after auth.delete_account()
        # succeeded. The reconciler verifies the Firebase user is gone before
        # recovering these — see reconcile_pending_deletion_wipes.
        intent_at = data.get('wipe_intent_at')
        return bool(intent_at and intent_at < stale_cutoff)

    def retrying_stale(data: dict) -> bool:
        # Use the longer ``running_stale_after`` window so a queued-but-
        # not-yet-running retrying claim is not returned as a candidate
        # before the worker has had a chance to start.
        claimed_at = data.get('wipe_claimed_at')
        return bool(claimed_at and claimed_at < now - running_stale_window(data, running_stale_after))

    statuses = (
        ('failed', failed_ready),
        ('billing_failed', billing_ready),
        (ACCOUNT_DELETION_GRACE_STATUS, None),
        ('pending', pending_stale),
        ('running', running_stale),
        ('deleting_auth', deleting_auth_stale),
        ('retrying', retrying_stale),
        (ACCOUNT_DELETION_HOLD_BLOCKED_STATUS, blocked_deletion_wipe_can_retry),
    )

    def eligible(status: str, keep) -> Any:
        for doc in account_deletion_collection().where('wipe_status', '==', status).stream():
            data = doc.to_dict() | {'uid': doc.id}
            if keep(data):
                yield data

    if guarded_scan.legacy(DELETION_RECONCILE_LOOP):
        result: list[dict] = []
        for status, keep in statuses:
            if len(result) >= limit:
                break
            if keep is None:
                grace_docs = account_deletion_collection().where('wipe_status', '==', status).stream()
                result.extend(account_deletion_grace_db.pending_grace_wipes(grace_docs, limit - len(result), now))
            else:
                result.extend(islice(eligible(status, keep), limit - len(result)))
        return result

    cap = max(limit, 0)
    reads = max(cap, RECONCILE_MARKER_READS_PER_STATUS)
    pages: list[tuple[_StatusPage, list[list[dict]]]] = []
    for status, keep in statuses:
        page = _StatusPage(status, reads)
        if keep is not None:
            rows: list[dict] = []
            for doc in page.stream():
                data = doc.to_dict() | {'uid': doc.id}
                if keep(data):
                    rows.append(data)
                    if len(rows) >= cap:
                        page.stop()
                        break
            pages.append((page, [rows]))
            continue
        # One grace stream feeds two lanes, so admissions whose immediate actions keep failing never
        # crowd out wipes whose grace window has ended.
        grace_lanes: dict[str, list[dict]] = {'due': [], 'actions': []}
        for doc in page.stream():
            data = doc.to_dict() or {}
            lane = grace_lanes.get(account_deletion_grace_db.grace_reconcile_lane(data, now) or '')
            if lane is not None and len(lane) < cap:
                lane.append(data | {'uid': doc.id})
            if all(len(rows) >= cap for rows in grace_lanes.values()):
                page.stop()
                break
        pages.append((page, list(grace_lanes.values())))
    lanes = [rows for _, status_lanes in pages for rows in status_lanes]
    fair = [row for rank in zip_longest(*lanes) for row in rank if row is not None][:cap]
    selected = {row['uid'] for row in fair}
    for page, status_lanes in pages:
        taken = sorted((row for rows in status_lanes for row in rows), key=lambda row: page.read.index(row['uid']))
        page.remember(taken, selected)
    return fair


def _legal_hold_still_active(transaction, uid: str, marker: dict) -> bool:
    """Recheck parked jobs inside both claims, including a manual task retry after release."""
    if not wipe_blocked_by_legal_hold(marker):
        return False
    hold = legal_holds.read_legal_hold(uid, transaction=transaction)
    return hold is not None and hold['active'] is True


@transactional
def _claim_deletion_wipe_txn(
    transaction, doc_ref, stale_after: timedelta, running_stale_after: timedelta, *, operation_id: str
) -> str | None:
    """Atomically claim a wipe for re-enqueueing inside a Firestore transaction.

    Transitions ``wipe_status`` from ``failed``, already-gone ``billing_failed``,
    stale ``pending``, stale
    ``deleting_auth`` (auth user verified gone by caller), stale ``running``
    (worker crashed mid-execution), or stale ``retrying`` to ``retrying`` so
    concurrent workers cannot re-enqueue the same wipe. Fresh ``pending``,
    ``deleting_auth``, and ``running`` markers (recently written by an
    in-progress deletion) are left untouched to avoid wiping data before
    Firebase auth deletion succeeds or interrupting a live worker. ``retrying``
    claims that are not yet stale are also refused (another worker owns them).
    """
    snapshot = doc_ref.get(transaction=transaction)
    if not snapshot.exists:
        return None
    data = snapshot.to_dict()
    status = data.get('wipe_status')
    now = datetime.now(timezone.utc)
    if status == 'billing_failed':
        if not deletion_billing_error_is_already_gone(data.get('billing_error')):
            return None
        write_account_authority(
            transaction,
            doc_ref,
            {'wipe_status': 'retrying', 'wipe_claimed_at': now},
            preimage=snapshot,
            operation_id=operation_id,
        )
        return snapshot.id
    if status == ACCOUNT_DELETION_GRACE_STATUS:
        return account_deletion_grace_db.claim_due_grace_txn(
            transaction, doc_ref, snapshot.id, data, now, preimage=snapshot, operation_id=operation_id
        )
    if status == 'deleting_auth':
        # Recoverable only after the caller verified the Firebase auth user is
        # gone. Re-validate the age inside the transaction so a fresh intent
        # from an in-progress deletion is never claimed prematurely.
        intent_at = data.get('wipe_intent_at')
        if intent_at and intent_at >= now - stale_after:
            return None
        write_account_authority(
            transaction,
            doc_ref,
            {'wipe_status': 'retrying', 'wipe_claimed_at': now},
            preimage=snapshot,
            operation_id=operation_id,
        )
        return snapshot.id
    if status == 'pending':
        # Re-validate the pending marker age *inside* the transaction. The
        # reconciler query may have returned a stale record that was since
        # refreshed by a new delete request; claiming a fresh marker could
        # enqueue a wipe before Firebase auth deletion has succeeded.
        queued_at = data.get('wipe_queued_at')
        if queued_at and queued_at >= now - stale_after:
            return None
        write_account_authority(
            transaction,
            doc_ref,
            {'wipe_status': 'retrying', 'wipe_claimed_at': now},
            preimage=snapshot,
            operation_id=operation_id,
        )
        return snapshot.id
    if status == 'running':
        # A ``running`` marker means the worker started executing. Only reclaim
        # it if it's stale beyond ``running_stale_after`` — the worker almost
        # certainly crashed or the pod was killed mid-execution. A fresh or
        # moderately recent ``running`` marker belongs to a live worker.
        running_at = data.get('wipe_running_at')
        if running_at and running_at >= now - running_stale_window(data, running_stale_after):
            return None
        write_account_authority(
            transaction,
            doc_ref,
            {'wipe_status': 'retrying', 'wipe_claimed_at': now},
            preimage=snapshot,
            operation_id=operation_id,
        )
        return snapshot.id
    if status == 'failed' or (status == ACCOUNT_DELETION_HOLD_BLOCKED_STATUS and blocked_deletion_wipe_can_retry(data)):
        if _legal_hold_still_active(transaction, snapshot.id, data):
            return None
        write_account_authority(
            transaction,
            doc_ref,
            {'wipe_status': 'retrying', 'wipe_claimed_at': now},
            preimage=snapshot,
            operation_id=operation_id,
        )
        return snapshot.id
    if status == 'retrying':
        claimed_at = data.get('wipe_claimed_at')
        # Use the longer ``running_stale_after`` window (not ``stale_after``)
        # because a retrying wipe was just claimed by the reconciler and
        # enqueued. If the worker queue is delayed, the task may sit queued
        # beyond ``stale_after`` (10 min) without transitioning to ``running``.
        # Using the short window would let the periodic reconciler enqueue
        # another copy every pass, causing duplicate wipes to race.
        if claimed_at and claimed_at < now - running_stale_window(data, running_stale_after):
            # Stale claim (worker probably crashed). Re-claim it.
            transaction.update(doc_ref, {'wipe_claimed_at': now})
            return snapshot.id
    return None


@cache_writer('deletion_marker_cache')
def claim_deletion_wipe(
    uid: str,
    stale_after: timedelta = timedelta(minutes=10),
    running_stale_after: timedelta = DELETION_WIPE_RUNNING_STALE_AFTER,
) -> str | None:
    """Attempt to claim a pending/failed/stale wipe for re-enqueueing.

    Returns the uid if claimed (caller should enqueue the wipe), or ``None`` if
    another worker already owns a non-stale claim. This prevents the same wipe
    from being re-enqueued concurrently by multiple workers or scheduler runs.
    """
    operation_id = uuid.uuid4().hex
    client = account_deletion_firestore_client()
    doc_ref = account_deletion_document(uid, firestore_client=client)
    transaction = client.transaction()
    claimed = _claim_deletion_wipe_txn(
        transaction, doc_ref, stale_after, running_stale_after, operation_id=operation_id
    )
    if claimed:
        push_owner_privacy(client, uid)
    return claimed


@transactional
def _claim_deletion_wipe_task_txn(
    transaction,
    doc_ref,
    running_stale_after: timedelta,
    *,
    operation_id: str,
    expected_job_id: str | None = None,
    protected: bool = False,
) -> str:
    """Claim a Cloud Tasks delivery before running an account-deletion wipe.

    The claim intentionally stays in ``retrying`` until the cleanup worker
    starts and ``background_wipe_user_data`` marks it ``running``. If the HTTP
    request is cancelled while waiting for a cleanup thread, a later delivery can
    retry without waiting for the long running-stale lease.
    """
    snapshot = doc_ref.get(transaction=transaction)
    if not snapshot.exists:
        return 'missing'

    data = snapshot.to_dict()
    if expected_job_id is not None and data.get('wipe_job_id') != expected_job_id:
        return 'not_actionable'
    status = data.get('wipe_status')
    now = datetime.now(timezone.utc)

    if status == 'completed':
        return 'completed'
    if status in ('cancelled', 'deleting_auth'):
        return 'not_actionable'
    if _legal_hold_still_active(transaction, snapshot.id, data):
        return 'not_actionable'
    if (not protected or expected_job_id is None) and data.get(ARMED_AT) is not None:
        return 'erase_required'
    if status == ACCOUNT_DELETION_GRACE_STATUS:
        if not account_deletion_grace_db.grace_wipe_is_due(data, now):
            return 'not_actionable'
    if status == 'running':
        running_at = data.get('wipe_running_at')
        if running_at and running_at >= now - running_stale_window(data, running_stale_after):
            return 'running'

    # A queued task retries transient pre-Auth billing failures. The reconciler
    # only recovers historical already-gone billing errors, never an outage.
    if status in ('pending', 'retrying', 'failed', 'running', 'billing_failed', ACCOUNT_DELETION_GRACE_STATUS) or (
        status == ACCOUNT_DELETION_HOLD_BLOCKED_STATUS and blocked_deletion_wipe_can_retry(data)
    ):
        write_account_authority(
            transaction,
            doc_ref,
            {'wipe_status': 'retrying', 'wipe_claimed_at': now},
            preimage=snapshot,
            operation_id=operation_id,
        )
        return 'claimed'

    return 'not_actionable'


@cache_writer('deletion_marker_cache')
def claim_deletion_wipe_for_task(
    uid: str,
    running_stale_after: timedelta = DELETION_WIPE_RUNNING_STALE_AFTER,
    *,
    expected_job_id: str | None = None,
    protected: bool = False,
) -> str:
    """Claim a Cloud Tasks wipe; only a claimed delivery may run the wipe."""
    operation_id = uuid.uuid4().hex
    client = rpc_deadline.bind_firestore_client(account_deletion_firestore_client())
    doc_ref = account_deletion_document(uid, firestore_client=client)
    with rpc_deadline.rpc_deadline(rpc_deadline.now() + 10):
        result = run_transactional(
            client,
            _claim_deletion_wipe_task_txn,
            doc_ref,
            running_stale_after,
            operation_id=operation_id,
            expected_job_id=expected_job_id,
            protected=protected,
        )
        if result == 'claimed':
            push_owner_privacy(client, uid)
        return result


def create_person(uid: str, data: dict):
    people_ref = db.collection('users').document(uid).collection('people')
    write_person(db, people_ref.document(data['id']), 'set', {**data, 'is_user_created': True})
    return data


def get_person(uid: str, person_id: str, *, include_dismissed: bool = False, budget=None):
    """Return one owner-scoped person, hiding soft-dismissed records by default.

    ``include_dismissed`` is reserved for complete-account export paths. Normal
    product reads must not make dismissed people or their voice data visible.
    Budgeted identity reads use the stored person without reconciling the
    separate voice-learning ledger.
    """

    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    person_doc = budgeted_document_get(person_ref, budget)
    if not person_doc.exists:
        return None
    person_data = person_doc.to_dict()
    if not include_dismissed and person_data.get('is_dismissed') is True:
        return None
    person_data.setdefault('id', person_doc.id)
    return person_data if budget is not None else project_person_learning(uid, person_data, firestore_client=db)


def get_people(uid: str, *, include_dismissed: bool = False, memoize: bool = False):
    return project_people(db, uid, include_dismissed, memoize, list_people, project_person_learning)


def count_people(uid: str, *, firestore_client: Any = None) -> int:
    """Server-side count of active people, excluding soft-dismissed profiles like `get_people`."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    people_ref = client.collection('users').document(uid).collection('people')
    total = int(people_ref.count().get()[0][0].value or 0)
    dismissed = int(people_ref.where(filter=FieldFilter('is_dismissed', '==', True)).count().get()[0][0].value or 0)
    return max(total - dismissed, 0)


def get_person_by_name(uid: str, name: str):
    person = find_person_by_name(db, uid, name)
    if person is None:
        return None
    return project_person_learning(uid, person, firestore_client=db)


def get_people_by_ids(uid: str, person_ids: list[str], *, budget: Optional[ListReadBudget] = None):
    """Fetch people docs by ID using db.get_all().

    Note: db.get_all() returns results in arbitrary order (Firestore behavior).
    Callers must not assume the result order matches person_ids order.
    Dismissed people are returned on purpose: callers resolve IDs already stored on past
    segments, and dismissal hides a profile from lists without rewriting that history.
    Budgeted callers use the stored names without reconciling the voice-learning ledger.
    """
    if not person_ids:
        return []
    people_ref = db.collection('users').document(uid).collection('people')
    # Use document ID fetches instead of where("id", "in", ...) to handle
    # legacy docs that may not have a stored 'id' field.
    doc_refs = [people_ref.document(pid) for pid in person_ids]
    all_people, cache = [], {}
    for doc in budgeted_get_all(db, doc_refs, budget):
        if doc.exists:
            data = doc.to_dict()
            data.setdefault('id', doc.id)
            if parse_snapshot_or_none(Person, doc, document_id_field='id') is not None:
                all_people.append(
                    data
                    if budget is not None
                    else project_person_learning(uid, data, firestore_client=db, projection_cache=cache)
                )
    return all_people


def update_person(uid: str, person_id: str, name: str, *, expected_chat_state: dict | None = None) -> bool:
    """Rename a stable person and retain old names as owner-scoped aliases."""

    if expected_chat_state is not None:
        return rename_person_retaining_aliases(db, uid, person_id, name, expected_chat_state=expected_chat_state)
    return rename_person_retaining_aliases(db, uid, person_id, name)


def dismiss_person(uid: str, person_id: str) -> bool:
    return dismiss_person_soft(db, uid, person_id)


def delete_person(uid: str, person_id: str):
    auto_enroll_db.revoke_person(uid, person_id, firestore_client=db)
    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    write_person(db, person_ref, 'delete')


def add_person_speech_sample(
    uid: str, person_id: str, sample_path: str, transcript: Optional[str] = None, max_samples: int = 5
) -> bool:
    """Atomically append a sample; return False for a missing person or a full sample list."""
    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    transaction = db.transaction()
    return add_sample_transaction(transaction, person_ref, sample_path, transcript, max_samples)


def person_references_sample(uid: str, person_id: str, sample_path: str) -> bool:
    """Read the committed profile, including dismissed people, before retiring a staged sample."""
    ref = db.collection('users').document(uid).collection('people').document(person_id)
    snapshot = ref.get()
    return snapshot.exists and sample_path in snapshot.to_dict().get('speech_samples', [])


def get_person_speech_samples_count(uid: str, person_id: str) -> int:
    """Get the count of speech samples for a person."""
    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    person_doc = person_ref.get()

    if not person_doc.exists:
        return 0

    person_data = person_doc.to_dict()
    return len(person_data.get('speech_samples', []))


@transactional
def _replace_speech_profile_transaction(
    transaction,
    person_ref,
    expected_updated_at,
    profile,
    user_ref=None,
    source=None,
    enrollment_privacy_version=None,
    checked_recording=None,
):
    if source and not person_teaching_authorized(
        transaction, user_ref, person_ref.id, *source, publication_client=db, checked_recording=checked_recording
    ):
        return None
    snapshot = person_ref.get(transaction=transaction)
    if not snapshot.exists:
        return None
    user_doc = (user_ref.get(transaction=transaction).to_dict() or {}) if user_ref is not None else {}
    if user_ref is not None and not user_doc.get('save_other_voice_profiles', True):
        return None
    if enrollment_privacy_version is not None and (
        not source
        or not auto_enroll_db.authorize_audio(
            transaction,
            user_ref,
            user_doc,
            person_ref.id,
            source,
            profile.get('speaker_embedding'),
            enrollment_privacy_version,
            firestore_client=db,
        )
    ):
        return None
    person = snapshot.to_dict()
    if person.get('speaker_auto_enroll_revoked'):
        return None
    if person.get('updated_at') != expected_updated_at:
        return None  # Deleted, corrected or replaced while audio work was in flight.
    old_samples = person.get('speech_samples', [])
    if source:
        shadow_profile(source[0], person, profile)
    # refactor: superseded by utils.speakers.person_pool when SPEAKER_EVIDENCE_MODE=serve
    if source and serving_for('SPEAKER_EVIDENCE_MODE', source[0]):
        try:
            profile, old_samples = pool_profile(person, profile)
        except PersonVoiceQualityError:
            return None  # Caller retires the unpublished blob; existing enrollment is untouched.
    elif person.get('person_voice_confirmations') is not None:
        profile = {**profile, 'person_voice_confirmations': None, 'person_voice_base': None}
    transaction.update(person_ref, {**profile, 'updated_at': datetime.now(timezone.utc)})
    bump_people_generation(transaction, person_ref)
    return old_samples


def replace_person_speech_profile(
    uid: str,
    person_id: str,
    expected_updated_at,
    sample_path: str,
    transcript: str,
    embedding: list,
    conversation_id: str,
    segment_ids: list[str],
    *,
    speech_seconds: Optional[float] = None,
    expected_receipt_generation: Optional[int] = None,
    enrollment_privacy_version: Optional[int] = None,
    checked_recording=None,
) -> Optional[list[str]]:
    """Publish verified teaching atomically; None means its source/version fence failed."""
    user_ref = db.collection('users').document(uid)
    ref = user_ref.collection('people').document(person_id)
    profile = {
        'speech_samples': [sample_path],
        'speech_sample_transcripts': [transcript],
        'speech_samples_version': 3,
        **voiceprint_fields(embedding),
        'speech_sample_source': speech_sample_source(conversation_id, segment_ids, expected_receipt_generation),
        **voice_learning_fields('learned', 'stored', speech_seconds),
    }
    return transcript_pointer.run_preloaded_transactional(
        db,
        _replace_speech_profile_transaction,
        ref,
        expected_updated_at,
        profile,
        user_ref=user_ref,
        source=(uid, conversation_id, segment_ids, expected_receipt_generation),
        checked_recording=checked_recording,
        enrollment_privacy_version=enrollment_privacy_version,
    )


@transactional
def _invalidate_speech_profile_transaction(transaction, person_ref, conversation_id, segment_ids, retain=False):
    snapshot = person_ref.get(transaction=transaction)
    if not snapshot.exists:
        return []
    person = snapshot.to_dict()
    source = person.get('speech_sample_source') or {}
    # Always fence in-flight teaching, even when it has not published provenance yet.
    update = {'updated_at': datetime.now(timezone.utc)}
    pooled, removed = retract_profile(person, [conversation_id], segment_ids)
    if person.get('person_voice_confirmations') is not None:
        update.update(pooled)
    elif source.get('conversation_id') == conversation_id and set(source.get('segment_ids', [])) & set(segment_ids):
        removed = person.get('speech_samples', [])
        update.update(
            speech_samples=[], speech_sample_transcripts=[], speaker_embedding=None, speech_sample_source=None
        )
    held = held_from(person, conversation_id)
    if retain and len(update) > 1:
        update[HELD_KEY] = held_samples(person, update)
    elif held and not retain:
        update[HELD_KEY] = [sample for sample in person[HELD_KEY] if sample not in held]
    transaction.update(person_ref, update)
    bump_people_generation(transaction, person_ref)
    return removed


def invalidate_person_speech_profile(
    uid: str, person_id: str, conversation_id: str, segment_ids: list[str], *, retain: bool = False
) -> list[str]:
    """A corrected teaching label must stop identifying that voice as the old person.

    ``retain`` keeps what is taken out in the person's row, for an account under a legal hold.
    """
    ref = db.collection('users').document(uid).collection('people').document(person_id)
    return _invalidate_speech_profile_transaction(db.transaction(), ref, conversation_id, segment_ids, retain)


@transactional
def _remove_sample_transaction(transaction, person_ref, sample_path: str) -> bool:
    """Atomically remove a sample and its aligned transcript."""
    snapshot = person_ref.get(transaction=transaction)
    if not snapshot.exists:
        return False

    person_data = snapshot.to_dict()
    samples = list(person_data.get('speech_samples', []))
    transcripts = list(person_data.get('speech_sample_transcripts', []))

    try:
        idx = samples.index(sample_path)
    except ValueError:
        return False

    samples.pop(idx)
    if idx < len(transcripts):
        transcripts.pop(idx)

    transaction.update(
        person_ref,
        {
            'speech_samples': samples,
            'speech_sample_transcripts': transcripts,
            # A legacy profile can contain multiple samples. The remaining sample
            # must be re-embedded; retaining the deleted voice's vector is unsafe.
            'speaker_embedding': None,
            'speech_sample_source': None,
            'updated_at': datetime.now(timezone.utc),
            **remove_sample(person_data, sample_path),
        },
    )
    bump_people_generation(transaction, person_ref)
    return True


def remove_person_speech_sample(uid: str, person_id: str, sample_path: str) -> bool:
    """Remove sample, transcript and pooled vector; False if already absent."""
    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    transaction = db.transaction()
    return _remove_sample_transaction(transaction, person_ref, sample_path)


def set_user_speaker_embedding(uid: str, embedding: list) -> bool:
    """Store speaker embedding for the user's own voice on their user document."""
    user_ref = db.collection('users').document(uid)
    user_ref.update(
        {
            'speaker_embedding': embedding,
            'speaker_embedding_model_version': SPEAKER_EMBEDDING_MODEL,
            'speaker_embedding_updated_at': datetime.now(timezone.utc),
        }
    )
    return True


def get_user_speaker_embedding(uid: str) -> Optional[list]:
    """Get the user's own speaker embedding from their user document."""
    user_ref = db.collection('users').document(uid)
    user_doc = user_ref.get()
    if not user_doc.exists:
        return None
    return user_doc.to_dict().get('speaker_embedding')


def set_person_speaker_embedding(uid: str, person_id: str, embedding: list, *, expected_updated_at) -> bool:
    """Recover a vector only while the sample snapshot that produced it is current."""
    # user_ref revalidates save_other_voice_profiles; recovery needs no source fence.
    user_ref = db.collection('users').document(uid)
    ref = user_ref.collection('people').document(person_id)
    return (
        _replace_speech_profile_transaction(
            db.transaction(), ref, expected_updated_at, voiceprint_fields(embedding), user_ref=user_ref
        )
        is not None
    )


def get_person_speaker_embedding(uid: str, person_id: str) -> Optional[list]:
    """
    Get speaker embedding for a person.

    Args:
        uid: User ID
        person_id: Person ID

    Returns:
        List of floats representing the embedding, or None if not found
    """
    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    person_doc = person_ref.get()

    if not person_doc.exists:
        return None

    person_data = person_doc.to_dict()
    return person_data.get('speaker_embedding')


def update_person_speech_samples_after_migration(
    uid: str,
    person_id: str,
    samples: list,
    transcripts: list,
    version: int,
    speaker_embedding: Optional[list] = None,
) -> bool:
    """
    Replace all samples/transcripts/embedding and set version atomically.
    Used after v1 to v2 migration to update all related fields together.

    Args:
        uid: User ID
        person_id: Person ID
        samples: List of sample paths (may have dropped invalid samples)
        transcripts: List of transcript strings (parallel array with samples)
        version: Version number to set (typically 2)
        speaker_embedding: Optional new speaker embedding, or None to clear

    Returns:
        True if updated successfully, False if person not found
    """
    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    person_doc = person_ref.get()

    if not person_doc.exists:
        return False

    update_data = {
        'speech_samples': samples,
        'speech_sample_transcripts': transcripts,
        'speech_samples_version': version,
        'updated_at': datetime.now(timezone.utc),
    }

    # Set or clear speaker embedding
    if speaker_embedding is not None:
        update_data.update(voiceprint_fields(speaker_embedding))
    else:
        update_data['speaker_embedding'] = firestore.DELETE_FIELD

    write_person(db, person_ref, 'update', update_data)
    return True


def clear_person_speaker_embedding(uid: str, person_id: str) -> bool:
    """
    Clear speaker embedding for a person.
    Used when all samples are dropped during migration.

    Args:
        uid: User ID
        person_id: Person ID

    Returns:
        True if cleared successfully, False if person not found
    """
    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    person_doc = person_ref.get()

    if not person_doc.exists:
        return False

    write_person(
        db,
        person_ref,
        'update',
        {
            'speaker_embedding': firestore.DELETE_FIELD,
            'updated_at': datetime.now(timezone.utc),
        },
    )
    return True


def update_person_speech_samples_version(uid: str, person_id: str, version: int) -> bool:
    """
    Update just the speech_samples_version field.

    Args:
        uid: User ID
        person_id: Person ID
        version: Version number to set

    Returns:
        True if updated successfully, False if person not found
    """
    person_ref = db.collection('users').document(uid).collection('people').document(person_id)
    person_doc = person_ref.get()

    if not person_doc.exists:
        return False

    write_person(
        db,
        person_ref,
        'update',
        {
            'speech_samples_version': version,
            'updated_at': datetime.now(timezone.utc),
        },
    )
    return True


@cache_writer('subscription_cache')
@cache_writer('usage_month_cache')
def delete_user_data(
    uid: str,
    *,
    preserved_plugin_app_ids: Collection[str] | None = None,
    check_budget: Callable[[], None] | None = None,
):
    from database.user_data_deletion import purge_user_subtree

    client = get_data_plane_firestore_client() if account_authority_writer_enabled() else db
    return purge_user_subtree(
        uid,
        client,
        (
            partial(delete_collection_recursive, check_budget=check_budget)
            if check_budget
            else delete_collection_recursive
        ),
        preserved_plugin_app_ids=preserved_plugin_app_ids,
        check_budget=check_budget,
    )


# **************************************
# ************* Analytics **************
# **************************************


def get_conversation_summary_rating_score(conversation_id: str):
    doc_id = document_id_from_seed('memory_summary' + conversation_id)
    doc_ref = db.collection('analytics').document(doc_id)
    doc = doc_ref.get()
    if doc.exists:
        return doc.to_dict()
    return None


def get_all_ratings(rating_type: str = 'memory_summary'):
    ratings = db.collection('analytics').where('type', '==', rating_type).stream()
    return [rating.to_dict() for rating in ratings]


def set_chat_message_rating_score(
    uid: str,
    message_id: str,
    value: int,
    reason: str = None,
    platform: str = None,
    app_version: str = None,
    app_build: str = None,
    notification_kind: str = None,
    app_id: str = None,
):
    """
    Store chat message rating/feedback.

    Args:
        uid: User ID
        message_id: Message ID being rated
        value: Rating value (1 = thumbs up, -1 = thumbs down, 0 = user cleared the rating)
        reason: Optional enum reason for thumbs down
        platform: 'desktop' or 'mobile' — always written; absence is not a value
        app_version: App version string (e.g. '0.11.276')
        notification_kind: Parsed `notification:<kind>:<uuid>` prefix, when present
        app_id: Message app_id (Mentor vs default), copied so encryption cannot hide it
    """
    doc_id = document_id_from_seed('chat_message' + message_id)
    data = {
        'id': doc_id,
        'message_id': message_id,
        'uid': uid,
        'value': value,
        'created_at': datetime.now(timezone.utc),
        'type': 'chat_message',
    }
    if reason:
        data['reason'] = reason
    if platform:
        data['platform'] = platform
    if app_version:
        data['app_version'] = app_version
    if app_build:
        data['app_build'] = app_build
    if notification_kind:
        data['notification_kind'] = notification_kind
    if app_id:
        data['app_id'] = app_id
    db.collection('analytics').document(doc_id).set(data)


# **************************************
# ************** Payments **************
# **************************************


def get_stripe_connect_account_id(uid: str):
    user_ref = db.collection('users').document(uid)
    user_data = user_ref.get().to_dict() or {}
    return user_data.get('stripe_account_id', None)


def set_stripe_connect_account_id(uid: str, account_id: str):
    user_ref = db.collection('users').document(uid)
    user_ref.update({'stripe_account_id': account_id})


def set_paypal_payment_details(uid: str, data: dict):
    user_ref = db.collection('users').document(uid)
    user_ref.update({'paypal_details': data})


def get_paypal_payment_details(uid: str):
    user_ref = db.collection('users').document(uid)
    user_data = user_ref.get().to_dict() or {}
    return user_data.get('paypal_details', None)


def set_default_payment_method(uid: str, payment_method_id: str):
    user_ref = db.collection('users').document(uid)
    user_ref.update({'default_payment_method': payment_method_id})


def get_default_payment_method(uid: str):
    user_ref = db.collection('users').document(uid)
    user_data = user_ref.get().to_dict() or {}
    return user_data.get('default_payment_method', None)


def get_stripe_customer_id(uid: str) -> Optional[str]:
    """Get the Stripe customer ID for a user.

    Reads through the request-scoped entitlement projection, so a request that already read the
    subscription or BYOK state does not pay for a second user-document read.
    """
    user_doc = user_snapshot(uid, db, ['stripe_customer_id'])
    if user_doc.exists:
        user_data = user_doc.to_dict()
        return user_data.get('stripe_customer_id')
    return None


def set_stripe_customer_id(uid: str, customer_id: str):
    user_ref = db.collection('users').document(uid)
    user_ref.update({'stripe_customer_id': customer_id})


def get_user_by_stripe_customer_id(customer_id: str):
    users_ref = db.collection('users')
    query = users_ref.where(filter=FieldFilter('stripe_customer_id', '==', customer_id)).limit(1)
    docs = list(query.stream())
    if docs:
        user_dict = docs[0].to_dict()
        user_dict['uid'] = docs[0].id
        return user_dict
    return None


PAID_START_STATUSES = frozenset({'active'})
PENDING_PAID_START_STATUSES = frozenset({'incomplete', 'past_due', 'unpaid'})
FIRST_WEEK_PAID_PLAN_IDS = PAID_PLAN_IDS - {'operator'}
FIRST_WEEK_TRIALING_FIELD = 'first_week_trialing'
FIRST_WEEK_PENDING_PAID_START_FIELD = 'first_week_pending_paid_start'


def _plan_value(subscription: Any) -> str:
    if not isinstance(subscription, dict):
        return ''
    plan = subscription.get('plan')
    value = getattr(plan, 'value', plan)
    return value.strip().lower() if isinstance(value, str) else ''


def _status_value(subscription: Any) -> str:
    if not isinstance(subscription, dict):
        return ''
    status = subscription.get('status')
    value = getattr(status, 'value', status)
    return value.strip().lower() if isinstance(value, str) else ''


def _is_paid_plan(subscription: Any) -> bool:
    plan = _plan_value(subscription)
    return bool(
        plan in FIRST_WEEK_PAID_PLAN_IDS and isinstance(subscription, dict) and subscription.get('prepaid') is not True
    )


def _pending_paid_start_matches(marker: Any, incoming: dict) -> bool:
    if not isinstance(marker, dict):
        return False
    period_start = incoming.get('current_period_start')
    if not isinstance(period_start, (int, float)) or isinstance(period_start, bool) or period_start <= 0:
        return False
    provider = incoming.get('provider')
    provider = getattr(provider, 'value', provider)
    return (
        marker.get('period_start') == int(period_start)
        and marker.get('plan') == _plan_value(incoming)
        and marker.get('provider') == provider
    )


def pending_paid_start_patch(
    stored: Any,
    incoming: dict,
    *,
    stored_user_paid_since: Any = None,
    stored_user_pending_paid_start: Any = None,
) -> dict[str, Any]:
    """Remember a new paid plan that is not active yet, then clear it on transition.

    This distinguishes a first subscription that first appears ``past_due`` from
    a legacy paid account that later recovers from a failed renewal. Only the
    former may receive a first-paid epoch when an active payment assertion lands.
    """
    marker = stored_user_pending_paid_start
    status = incoming.get('_first_week_payment_status')
    if not _is_paid_plan(incoming):
        return {FIRST_WEEK_PENDING_PAID_START_FIELD: None} if marker else {}
    if isinstance(stored_user_paid_since, int) and not isinstance(stored_user_paid_since, bool):
        if stored_user_paid_since > 0:
            return {FIRST_WEEK_PENDING_PAID_START_FIELD: None} if marker else {}
    if not isinstance(status, str):
        return {}
    if status == 'trialing' or status in PAID_START_STATUSES:
        return {FIRST_WEEK_PENDING_PAID_START_FIELD: None} if marker else {}
    if status not in PENDING_PAID_START_STATUSES:
        return {FIRST_WEEK_PENDING_PAID_START_FIELD: None} if marker else {}

    period_start = incoming.get('current_period_start')
    if not isinstance(period_start, (int, float)) or isinstance(period_start, bool) or period_start <= 0:
        return (
            {FIRST_WEEK_PENDING_PAID_START_FIELD: None}
            if marker and not _pending_paid_start_matches(marker, incoming)
            else {}
        )
    if _pending_paid_start_matches(marker, incoming):
        return {}
    if _is_paid_plan(stored):
        return {FIRST_WEEK_PENDING_PAID_START_FIELD: None} if marker else {}
    provider = incoming.get('provider')
    provider = getattr(provider, 'value', provider)
    return {
        FIRST_WEEK_PENDING_PAID_START_FIELD: {
            'period_start': int(period_start),
            'plan': _plan_value(incoming),
            'provider': provider,
        }
    }


def first_week_trialing_patch(stored_user_first_week_trialing: Any, payment_status: Any) -> dict[str, bool]:
    """Keep a trial-origin marker through payment retries, clearing it on payment or termination."""
    if not isinstance(payment_status, str):
        return {}
    if payment_status == 'trialing':
        return {FIRST_WEEK_TRIALING_FIELD: True}
    if payment_status in PENDING_PAID_START_STATUSES and stored_user_first_week_trialing is True:
        return {}
    return {FIRST_WEEK_TRIALING_FIELD: False}


def paid_since_patch(
    stored: Any,
    incoming: dict,
    *,
    stored_user_paid_since: Any = None,
    stored_user_first_week_trialing: Any = None,
    stored_user_pending_paid_start: Any = None,
    now: float | None = None,
) -> dict[str, int]:
    """The commercial first-paid epoch, set once on the free->paid transition.

    Stored as a user-document field beside ``subscription`` so replacing the
    subscription payload can never wipe it. ``current_period_start`` moves on
    every renewal, so it cannot identify a first week. A row that predates this
    field has no epoch and is never covered. A trial that was never charged, and
    a renewal of an already-paid plan, do not start a window (SCA-4790).
    """
    if isinstance(stored_user_paid_since, int) and not isinstance(stored_user_paid_since, bool):
        if stored_user_paid_since > 0:
            return {'paid_since': stored_user_paid_since}
    # Only a provider-specific payment assertion can start this clock. In
    # particular, an active entitlement projection (for example a Play trial)
    # is not proof that a paid period has begun.
    status = incoming.get('_first_week_payment_status')
    if not isinstance(status, str):
        return {}
    prior_trial = stored_user_first_week_trialing is True or (
        isinstance(stored, dict) and stored.get('_first_week_trialing') is True
    )
    trial_conversion = incoming.get('_first_week_trial_conversion') is True
    if status == 'trialing' or not _is_paid_plan(incoming):
        return {}
    carried = incoming.get('paid_since')
    if isinstance(carried, int) and not isinstance(carried, bool) and carried > 0:
        return {'paid_since': carried}
    if status and status not in PAID_START_STATUSES:
        return {}
    pending_start = _pending_paid_start_matches(stored_user_pending_paid_start, incoming)
    if _is_paid_plan(stored) and not (prior_trial or trial_conversion) and not pending_start:
        return {}
    paid_at = None
    provider = incoming.get('provider')
    provider = getattr(provider, 'value', provider)
    if prior_trial and provider == 'play':
        # Play reports the original grant time on a trial subscription. The prior
        # period end is the confirmed trial-to-paid boundary when the first paid
        # period replaces that trial.
        trial_end = stored.get('current_period_end') if isinstance(stored, dict) else None
        if not isinstance(trial_end, (int, float)) or isinstance(trial_end, bool) or trial_end <= 0:
            return {}
        paid_at = trial_end
    else:
        paid_at = incoming.get('_first_week_paid_since')
    if not isinstance(paid_at, (int, float)) or isinstance(paid_at, bool) or paid_at <= 0:
        paid_at = incoming.get('current_period_start')
    if not isinstance(paid_at, (int, float)) or isinstance(paid_at, bool) or paid_at <= 0:
        return {}
    return {'paid_since': int(paid_at)}


STRIPE_RENEWAL_FIELD = 'stripe_renewal_state'
_NO_EXPECTED_STRIPE_RENEWAL_REVISION = object()


def _apply_stripe_renewal_projection(subscription: dict, user: dict) -> None:
    # The fence describes a live paid subscription only. A terminal or Basic row
    # that still carries the same Stripe id must not inherit a stale cancellation.
    if subscription.get('plan') in (PlanType.basic.value, 'free', None):
        return
    if subscription.get('status') in ('canceled', 'incomplete_expired'):
        return
    renewal = user.get(STRIPE_RENEWAL_FIELD) or {}
    if (
        subscription.get('provider') != 'play'
        and renewal.get('subscription_id')
        and renewal['subscription_id'] == subscription.get('stripe_subscription_id')
    ):
        subscription['cancel_at_period_end'] = renewal['cancel_at_period_end']


def stripe_renewal_state(uid: str) -> dict:
    user = db.collection('users').document(uid).get(field_paths=[STRIPE_RENEWAL_FIELD])
    return (user.to_dict() or {}).get(STRIPE_RENEWAL_FIELD) or {}


@cache_writer('subscription_cache')
def set_stripe_renewal_state(
    uid: str,
    subscription_id: str,
    *,
    cancel_at_period_end: bool,
    expected_revision: object = _NO_EXPECTED_STRIPE_RENEWAL_REVISION,
) -> bool:
    """Apply the confirmed renewal state only to the current Stripe subscription."""
    document = db.collection('users').document(uid)
    next_revision = uuid.uuid4().hex

    @transactional
    def apply(transaction):
        snapshot = document.get(field_paths=['subscription', STRIPE_RENEWAL_FIELD], transaction=transaction)
        data = snapshot.to_dict() or {}
        current = data.get('subscription') or {}
        if current.get('stripe_subscription_id') != subscription_id or current.get('provider') == 'play':
            return False
        renewal = data.get(STRIPE_RENEWAL_FIELD) or {}
        if (
            expected_revision is not _NO_EXPECTED_STRIPE_RENEWAL_REVISION
            and renewal.get('revision') != expected_revision
        ):
            return False
        transaction.update(
            document,
            {
                'subscription.cancel_at_period_end': cancel_at_period_end,
                STRIPE_RENEWAL_FIELD: {
                    'subscription_id': subscription_id,
                    'cancel_at_period_end': cancel_at_period_end,
                    'revision': next_revision,
                },
            },
        )
        return True

    invalidate_subscription(uid)
    try:
        return run_transactional(db, apply, transient=True)
    finally:
        invalidate_subscription(uid)


@cache_writer('subscription_cache')
def clear_stripe_renewal_state(uid: str, subscription_id: str) -> bool:
    """Persist terminal cancellation and remove its renewal fence atomically."""
    document = db.collection('users').document(uid)

    @transactional
    def clear(transaction):
        snapshot = document.get(field_paths=['subscription', STRIPE_RENEWAL_FIELD], transaction=transaction)
        data = snapshot.to_dict() or {}
        subscription = data.get('subscription') or {}
        current_matches = (
            subscription.get('stripe_subscription_id') == subscription_id and subscription.get('provider') != 'play'
        )
        renewal = data.get(STRIPE_RENEWAL_FIELD) or {}
        renewal_matches = renewal.get('subscription_id') == subscription_id
        if not current_matches and not renewal_matches:
            return False
        updates: dict[str, Any] = {}
        if current_matches:
            updates['subscription.cancel_at_period_end'] = True
        if renewal_matches:
            updates[STRIPE_RENEWAL_FIELD] = firestore.DELETE_FIELD
        transaction.update(document, updates)
        return True

    invalidate_subscription(uid)
    try:
        return run_transactional(db, clear, transient=True)
    finally:
        invalidate_subscription(uid)


StripeGraceWriteOutcome = Literal['applied', 'obsolete', 'deleting', 'changed']


@cache_writer('subscription_cache')
def update_user_subscription(
    uid: str,
    subscription_data: dict,
    *,
    expected_stripe_grace: Subscription | None = None,
    stripe_write: StripeSubscriptionWrite | None = None,
    checkout_token: str | None = None,
    checkout_customer: str | None = None,
) -> StripeGraceWriteOutcome | None:
    """Store commercial fields, optionally fencing an invoice-grace downgrade at commit."""
    subscription_data_to_store = subscription_data.copy()
    for field in ('features', 'limits', '_first_week_trialing'):
        subscription_data_to_store.pop(field, None)
    payment_status = subscription_data_to_store.pop('_first_week_payment_status', None)
    trial_conversion = subscription_data_to_store.pop('_first_week_trial_conversion', None)
    paid_since_at = subscription_data_to_store.pop('_first_week_paid_since', None)
    feature_enabled = first_week_enabled()
    paid_since_input = {
        **subscription_data_to_store,
        **({'_first_week_payment_status': payment_status} if isinstance(payment_status, str) else {}),
        **({'_first_week_trial_conversion': True} if trial_conversion is True else {}),
        **({'_first_week_paid_since': paid_since_at} if paid_since_at is not None else {}),
    }

    client = db
    if expected_stripe_grace is not None or stripe_write is not None:
        authority = get_data_plane_firestore_client()
        if (client.project, client._database) != (authority.project, authority._database):
            raise RuntimeError('Stripe write requires the account deletion authority in the same database')
    user_ref = client.collection('users').document(uid)

    def check_stripe_write(transaction, data: dict) -> StripeGraceWriteOutcome | None:
        raw = data.get('subscription')
        try:
            require_active_account(transaction, client, uid)
        except ConversationEffectFenced:
            return 'deleting'
        if stripe_write is not None:
            # A checkout or another event may have committed during provider reads.
            if data.get('stripe_customer_id') != stripe_write.previous_customer:
                return 'changed'
            current = None
            if raw is not None:
                payload = dict(raw)
                _apply_stripe_renewal_projection(payload, data)
                if payload.get('plan') == 'free':
                    payload['plan'] = PlanType.basic.value
                current = parse_payload_strict(Subscription, payload, document_path=f'users/{uid}')
            return None if current == stripe_write.previous else 'changed'
        if expected_stripe_grace is None or raw is None or (isinstance(raw, dict) and raw.get('plan') == 'free'):
            return 'obsolete'
        current = parse_payload_strict(Subscription, raw, document_path=f'users/{uid}')
        if (
            current.stripe_subscription_id != expected_stripe_grace.stripe_subscription_id
            or current.provider is not None
            or current.status != SubscriptionStatus.active
            or current.plan.value not in PAID_PLAN_IDS
        ):
            return 'obsolete'
        # A new term needs a fresh Stripe decision. Display fields can change without changing entitlement.
        term_fields = ('plan', 'current_period_start', 'current_period_end', 'prepaid')
        if any(getattr(current, field) != getattr(expected_stripe_grace, field) for field in term_fields):
            return 'changed'
        return None

    guard = check_stripe_write if expected_stripe_grace is not None or stripe_write is not None else None
    invalidate_subscription(uid)
    try:
        if not (feature_enabled or guard or checkout_token or go_paid_release.above_free(subscription_data_to_store)):
            user_ref.update({'subscription': subscription_data_to_store})
            return None

        @transactional
        def apply_paid_subscription(transaction):
            fields = ['subscription']
            if stripe_write is not None:
                fields.extend([STRIPE_RENEWAL_FIELD, 'stripe_customer_id'])
            if checkout_token:
                fields.append(stripe_checkout.FIELD)
            if feature_enabled:
                fields.extend(['paid_since', FIRST_WEEK_TRIALING_FIELD, FIRST_WEEK_PENDING_PAID_START_FIELD])
            data = user_ref.get(field_paths=fields, transaction=transaction).to_dict() or {}
            checkout_patch = {}
            if checkout_token:
                stripe_checkout.require_owner(data, checkout_token)
                if checkout_customer:
                    checkout_patch['stripe_customer_id'] = checkout_customer
            stored = data.get('subscription')
            if guard is not None and (refusal := guard(transaction, data)) is not None:
                return refusal
            if stripe_write is not None and stripe_write.customer:
                checkout_patch['stripe_customer_id'] = stripe_write.customer
            paid_patch = {}
            pending_patch = {}
            trialing_patch = {}
            if feature_enabled:
                stored_paid_since = data.get('paid_since')
                stored_trialing = data.get(FIRST_WEEK_TRIALING_FIELD)
                stored_pending = data.get(FIRST_WEEK_PENDING_PAID_START_FIELD)
                paid_patch = paid_since_patch(
                    stored,
                    paid_since_input,
                    stored_user_paid_since=stored_paid_since,
                    stored_user_first_week_trialing=stored_trialing,
                    stored_user_pending_paid_start=stored_pending,
                )
                pending_patch = pending_paid_start_patch(
                    stored,
                    paid_since_input,
                    stored_user_paid_since=stored_paid_since,
                    stored_user_pending_paid_start=stored_pending,
                )
                trialing_patch = first_week_trialing_patch(stored_trialing, payment_status)
            go_paid_release.owe_if_plan_changed(transaction, client, uid, stored, subscription_data_to_store)
            transaction.update(
                user_ref,
                {
                    'subscription': subscription_data_to_store,
                    **paid_patch,
                    **trialing_patch,
                    **pending_patch,
                    **checkout_patch,
                },
            )
            return 'applied' if guard is not None else None

        return run_transactional(client, apply_paid_subscription, transient=True)
    finally:
        invalidate_subscription(uid)


# **************************************
# ********* Data Protection ************
# **************************************


def get_data_protection_level(uid: str) -> str:
    """
    Get the user's data protection level.

    Args:
        uid: User ID

    Returns:
        'enhanced' or 'e2ee'. Defaults to 'enhanced'.
    """
    user_ref = db.collection('users').document(uid)
    user_doc = user_ref.get()

    if user_doc.exists:
        user_data = user_doc.to_dict()
        return user_data.get('data_protection_level', 'enhanced')

    return 'enhanced'


def _set_protection_and_purge(uid: str, patch: dict, operation_id: str | None) -> None:
    from database.batch_pipeline_purge import purge_batch_owner

    if not account_authority_writer_enabled():
        if legacy_projection_enabled():
            write_projected_user_row(get_data_plane_firestore_client(), uid, patch, merge=True)
        else:
            merge_user_row(uid, patch, client=db)
        purge_batch_owner(uid, reason='data_protection')
        return

    from database._client import run_transactional

    client = get_data_plane_firestore_client()
    user = client.collection('users').document(uid)
    stable_id = operation_id or uuid.uuid4().hex

    @transactional
    def begin(transaction):
        return mutate_account_authority(
            transaction, user, stable_id, patch, client=client, merge=True, begin_purge=True
        )

    intent = run_transactional(client, begin, transient=True)
    push_owner_privacy(client, uid)
    purge_batch_owner(
        uid, firestore_client=client, reason='data_protection', protection_generation=intent.purge_generation
    )


def set_data_protection_level(uid: str, level: str, *, operation_id: str | None = None) -> None:
    """Set the supported user protection level and erase stale batch state."""
    if level not in {'enhanced', 'e2ee'}:
        raise ValueError("Invalid data protection level. Only 'enhanced' or 'e2ee' are supported.")
    _set_protection_and_purge(uid, {'data_protection_level': level}, operation_id)


def set_migration_status(uid: str, target_level: str, *, operation_id: str | None = None) -> None:
    """Set migration status and begin erasing batch state before acknowledging."""
    migration = {'target_level': target_level, 'status': 'in_progress', 'started_at': datetime.now(timezone.utc)}
    _set_protection_and_purge(uid, {'migration_status': migration}, operation_id)


class MigrationSuperseded(RuntimeError):
    """The requested finalizer no longer matches the active privacy choice."""


def finalize_migration(uid: str, target_level: str, *, operation_id: str | None = None) -> None:
    """Set the protection level and remove the migration marker in one commit."""
    patch = {'data_protection_level': target_level, 'migration_status': firestore.DELETE_FIELD}
    if not account_authority_writer_enabled():
        if legacy_projection_enabled():
            write_projected_user_row(get_data_plane_firestore_client(), uid, patch)
        else:
            db.collection('users').document(uid).update(patch)
        return

    from database._client import run_transactional

    client = get_data_plane_firestore_client()
    user = client.collection('users').document(uid)
    stable_id = operation_id or uuid.uuid4().hex

    def validate(snapshot, privacy):
        data = snapshot.to_dict() or {}
        migration = data.get('migration_status')
        if migration is not None:
            if not isinstance(migration, dict) or migration.get('target_level') != target_level:
                raise MigrationSuperseded('migration target changed')
            binding = migration.get('batch_purge_binding')
            if isinstance(binding, dict) and binding.get('started_at') == migration.get('started_at'):
                if privacy.get('generation') != binding.get('generation'):
                    raise MigrationSuperseded('migration was superseded by a protection change')
        elif data.get('data_protection_level') == 'e2ee' and target_level != 'e2ee':
            raise MigrationSuperseded('removing end-to-end encryption requires an active migration')

    @transactional
    def finalize(transaction):
        mutate_account_authority(transaction, user, stable_id, patch, client=client, validate=validate)

    run_transactional(client, finalize, transient=True)
    push_owner_privacy(client, uid)


# **************************************
# ************* Language ***************
# **************************************


def get_user_language_preference(uid: str) -> str:
    """
    Get the user's preferred language.

    Args:
        uid: User ID

    Returns:
        Language code (e.g., 'en', 'vi') or empty string if not set
    """

    def fetch_language():
        user_ref = db.collection('users').document(uid)
        user_doc = user_ref.get(['language'])

        if user_doc.exists:
            user_data = user_doc.to_dict()
            return user_data.get('language', '')

        return ''  # Return empty string if not set

    # DESIGN DECISION: cache this typed user projection, not the full users/{uid} doc.
    #
    # Rationale:
    # - Language preference is a low-risk, frequently-read setting used during
    #   listen startup.
    # - Full user-doc caching is intentionally avoided because users/{uid} also
    #   contains entitlement, BYOK, privacy, and data-protection fields.
    #
    # Safety: cache is disabled by default, Redis failures fall back to Firestore,
    # and set_user_language_preference() invalidates this namespace.
    return get_or_fetch(_USER_LANGUAGE_CACHE, uid, fetch_language)


def set_user_language_preference(uid: str, language: str) -> None:
    """
    Set the user's preferred language.

    Args:
        uid: User ID
        language: Language code (e.g., 'en', 'vi')
    """
    merge_user_row(uid, {'language': language}, client=db)
    invalidate(_USER_LANGUAGE_CACHE, uid)
    invalidate(_USER_TRANSCRIPTION_PREFS_CACHE, uid)


def get_user_onboarding_state(uid: str) -> dict:
    """Get the user's onboarding state from Firestore."""
    user_ref = db.collection('users').document(uid)
    user_doc = user_ref.get()
    if user_doc.exists:
        user_data = user_doc.to_dict()
        return user_data.get('onboarding', {})
    return {}


def get_user_onboarding_field(uid: str, *, firestore_client: Any = None) -> Any:
    """Only ``users/{uid}.onboarding`` (projected read); ``{}`` when the user or field is missing."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = client.collection('users').document(uid).get(field_paths=['onboarding'])
    if not getattr(snapshot, 'exists', False):
        return {}
    return (snapshot.to_dict() or {}).get('onboarding', {})


def ensure_backend_onboarding_admission(uid: str, *, firestore_client: Any = None) -> bool:
    """Issue a short-lived server-owned admission for pending onboarding.

    The listen query flag is not an authority.  This marker is written only by
    authenticated backend code after reading the durable account state and is
    the provenance gate used by the transcript writer.
    """

    client = firestore_client or db
    user_ref = client.collection("users").document(uid)
    admission_ref = client.document(f"users/{uid}/{ONBOARDING_ADMISSION_PATH}")
    now = datetime.now(timezone.utc)

    @transactional
    def admit(transaction: Any) -> bool:
        user_snapshot = transaction.get(user_ref)
        user_payload = user_snapshot.to_dict() if getattr(user_snapshot, "exists", False) else {}
        onboarding = user_payload.get("onboarding", {}) if isinstance(user_payload, dict) else {}
        if not isinstance(onboarding, dict):
            onboarding = {}
        if onboarding.get("completed") is True or onboarding.get("device_onboarding_completed") is True:
            return False
        admission_snapshot = transaction.get(admission_ref)
        existing = admission_snapshot.to_dict() if getattr(admission_snapshot, "exists", False) else {}
        expires_at = existing.get("expires_at") if isinstance(existing, dict) else None
        if (
            isinstance(existing, dict)
            and existing.get("status") == "active"
            and isinstance(expires_at, datetime)
            and expires_at > now
            and isinstance(existing.get("session_id"), str)
            and len(existing["session_id"]) >= 16
        ):
            return True
        transaction.set(
            admission_ref,
            {
                "schema_version": "onboarding_admission.v1",
                "uid": uid,
                "session_id": uuid.uuid4().hex,
                "status": "active",
                "issued_at": now,
                "expires_at": now + ONBOARDING_ADMISSION_TTL,
            },
        )
        return True

    return bool(admit(client.transaction()))


def get_backend_onboarding_admission(uid: str, *, firestore_client: Any = None) -> Optional[str]:
    """Return the active server-owned onboarding session, if one exists."""

    client = firestore_client or db
    try:
        user_snapshot = client.collection("users").document(uid).get()
        user_payload = user_snapshot.to_dict() if getattr(user_snapshot, "exists", False) else {}
        onboarding = user_payload.get("onboarding", {}) if isinstance(user_payload, dict) else {}
        if (
            not getattr(user_snapshot, "exists", False)
            or not isinstance(onboarding, dict)
            or onboarding.get("completed") is True
            or onboarding.get("device_onboarding_completed") is True
        ):
            return None
        admission_snapshot = client.document(f"users/{uid}/{ONBOARDING_ADMISSION_PATH}").get()
        payload = admission_snapshot.to_dict() if getattr(admission_snapshot, "exists", False) else {}
        expires_at = payload.get("expires_at") if isinstance(payload, dict) else None
        if (
            isinstance(payload, dict)
            and payload.get("schema_version") == "onboarding_admission.v1"
            and payload.get("uid") == uid
            and payload.get("status") == "active"
            and isinstance(payload.get("session_id"), str)
            and len(payload["session_id"]) >= 16
            and isinstance(expires_at, datetime)
            and expires_at > datetime.now(timezone.utc)
        ):
            return payload["session_id"]
        return None
    except Exception:
        return None


def set_user_onboarding_state(uid: str, onboarding_data: dict, *, firestore_client: Any = None) -> None:
    """Merge only submitted fields; concurrent updates must not replay stale state."""
    if not onboarding_data:
        return
    client = firestore_client if firestore_client is not None else get_firestore_client()
    merge_user_row(
        uid, {'onboarding': onboarding_data}, client=client, merge=[f'onboarding.{field}' for field in onboarding_data]
    )


def get_user_subscription(uid: str, *, firestore_client: Any | None = None, read_only: bool = False) -> Subscription:
    return _get_user_subscription_and_promo(uid, firestore_client=firestore_client, read_only=read_only)[0]


def _read_user_subscription_and_promo_uncached(
    uid: str, *, firestore_client: Any | None = None, read_only: bool = False
) -> tuple[Subscription, Optional[dict]]:
    """Read subscription and normalized promotional fallback in one user snapshot."""
    user_ref = (firestore_client or db).collection('users').document(uid)
    user_doc = user_snapshot(uid, firestore_client or db, ['subscription', STRIPE_RENEWAL_FIELD, PROMO_FIELD])
    if user_doc.exists:
        user_data = user_doc.to_dict()
        promo = normalize_subscription_promo(user_data.get(PROMO_FIELD))
        if 'subscription' in user_data:
            sub_data = user_data['subscription']
            legacy_free_plan = isinstance(sub_data, dict) and sub_data.get('plan') == 'free'

            def subscription_payload(_snapshot: object) -> dict:
                if not isinstance(sub_data, dict):
                    raise TypeError('Firestore subscription payload must be a mapping')
                payload = dict(sub_data)
                _apply_stripe_renewal_projection(payload, user_data)
                if legacy_free_plan:
                    payload['plan'] = PlanType.basic.value
                return payload

            subscription = parse_snapshot_strict(Subscription, user_doc, payload_from_snapshot=subscription_payload)
            # Handle migration for old 'free' plan identifier after validating the normalized payload.
            if legacy_free_plan and not read_only:
                sub_data['plan'] = PlanType.basic.value
                update_user_subscription(uid, sub_data)
            observe_subscription(uid, subscription)
            return subscription, promo
    else:
        promo = None

    # If subscription doesn't exist for the user, create and return a default free plan.
    # Imported here, not at module scope: utils.subscription imports this module, so a
    # module-level import makes utils.subscription unimportable on its own (see
    # get_user_valid_subscription, which defers the same import for the same reason).
    from utils.subscription import get_default_basic_subscription

    default_subscription = get_default_basic_subscription()
    if read_only:
        return default_subscription, promo
    # Strip dynamic fields before storing
    sub_to_store = default_subscription.model_dump()
    sub_to_store.pop('features', None)
    sub_to_store.pop('limits', None)
    client = firestore_client or db

    @transactional
    def _provision_default(transaction) -> bool:
        try:
            require_active_account(transaction, client, uid)
        except ConversationEffectFenced:
            return False
        existing = user_ref.get(field_paths=['subscription'], transaction=transaction)
        if existing.exists and 'subscription' in (existing.to_dict() or {}):
            return False
        transaction.set(user_ref, {'subscription': sub_to_store}, merge=True)
        return True

    with writing('subscription_cache', uid):
        written = run_transactional(client, _provision_default, transient=True)
    if written:
        observe_subscription(uid, default_subscription)
    return default_subscription, promo


def _s4_get_user_subscription_uncached(
    uid: str, *, firestore_client: Any | None = None, read_only: bool = False
) -> Subscription:
    """Get a subscription; read_only suppresses default creation and legacy migration."""
    return _read_user_subscription_and_promo_uncached(uid, firestore_client=firestore_client, read_only=read_only)[0]


def _get_user_subscription_and_promo(
    uid: str, *, firestore_client: Any | None = None, read_only: bool = False
) -> tuple[Subscription, Optional[dict]]:
    """Read subscription and normalized ``subscription_promo`` through S4 cache when enabled."""
    if not lever_enabled('subscription_cache', uid) and not lever_enabled('request_read_dedupe', uid):
        return _read_user_subscription_and_promo_uncached(uid, firestore_client=firestore_client, read_only=read_only)
    client = firestore_client or db
    variant = f'subscription_v2:{bool(read_only)}:{plane_id(client)}'

    def valid(value: Any) -> bool:
        return (
            isinstance(value, dict)
            and isinstance(value.get('subscription'), dict)
            and (value.get('promo') is None or isinstance(value.get('promo'), dict))
        )

    def fetch() -> dict[str, Any]:
        subscription, promo = _read_user_subscription_and_promo_uncached(
            uid, firestore_client=client, read_only=read_only
        )
        return {'subscription': subscription.model_dump(), 'promo': promo}

    payload = memo(
        uid,
        ('subscription', variant),
        lambda: cached_read(
            'subscription_cache',
            uid,
            variant,
            fetch,
            seconds=ttl('FSR_SUBSCRIPTION_TTL_SECONDS', 60),
            cacheable=valid,
            validate=lambda value: bool(
                valid(value) and parse_payload_strict(Subscription, value['subscription'], document_path=f'users/{uid}')
            ),
        ),
    )
    subscription = parse_payload_strict(Subscription, payload['subscription'], document_path=f'users/{uid}')
    observe_subscription(uid, subscription)
    return subscription, payload['promo']


def get_user_subscription_promo(uid: str, *, firestore_client: Any | None = None) -> Optional[dict]:
    """Read raw ``users/{uid}.subscription_promo`` without provisioning."""
    user_doc = user_snapshot(uid, firestore_client or db, [PROMO_FIELD])
    if not getattr(user_doc, 'exists', True):
        return None
    data = user_doc.to_dict() or {}
    promo = data.get(PROMO_FIELD)
    return dict(promo) if isinstance(promo, Mapping) else None


def get_existing_user_subscription(uid: str, *, firestore_client: Any | None = None) -> Optional[Subscription]:
    """Gets the user's stored subscription without creating a default record."""
    return get_existing_user_subscription_and_fields(uid, (), firestore_client=firestore_client)[0]


_DEFAULT_GET_USER_SUBSCRIPTION = get_user_subscription
_DEFAULT_GET_EXISTING_USER_SUBSCRIPTION = get_existing_user_subscription


def get_existing_user_subscription_and_fields(
    uid: str, fields: tuple[str, ...], *, firestore_client: Any | None = None, transaction=None
) -> tuple[Optional[Subscription], dict]:
    """The stored subscription plus top-level ``fields`` of the user document, in the same single read."""
    user_ref = (firestore_client or db).collection('users').document(uid)
    user_doc = user_ref.get(
        ['subscription', STRIPE_RENEWAL_FIELD, *fields],
        **({'transaction': transaction} if transaction is not None else {}),
    )
    if not user_doc.exists:
        observe_subscription(uid, None)
        return None, {}

    user_data = user_doc.to_dict()
    extra = {name: user_data.get(name) for name in fields}
    if 'subscription' not in user_data:
        observe_subscription(uid, None)
        return None, extra

    sub_data = user_data['subscription']

    def subscription_payload(_snapshot: object) -> dict:
        if not isinstance(sub_data, dict):
            raise TypeError('Firestore subscription payload must be a mapping')
        payload = dict(sub_data)
        _apply_stripe_renewal_projection(payload, user_data)
        if payload.get('plan') == 'free':
            payload['plan'] = PlanType.basic.value
        return payload

    subscription = parse_snapshot_strict(Subscription, user_doc, payload_from_snapshot=subscription_payload)
    observe_subscription(uid, subscription)
    return subscription, extra


def get_existing_user_subscription_and_fields_cached(
    uid: str, fields: tuple[str, ...], *, firestore_client: Any | None = None
) -> tuple[Optional[Subscription], dict]:
    """Read the commercial subscription and user fields through the 60 s S4 cache."""
    client = firestore_client or db
    variant = f"existing:{plane_id(client)}:{','.join(fields)}"

    def valid(value: Any) -> bool:
        return (
            isinstance(value, dict)
            and isinstance(value.get('fields'), dict)
            and (value.get('subscription') is None or isinstance(value.get('subscription'), dict))
        )

    def fetch() -> dict[str, Any]:
        subscription, extra = get_existing_user_subscription_and_fields(uid, fields, firestore_client=client)
        return {
            'subscription': subscription.model_dump() if subscription is not None else None,
            'fields': extra,
        }

    payload = memo(
        uid,
        ('existing_subscription_fields', variant),
        lambda: cached_read(
            'subscription_cache',
            uid,
            variant,
            fetch,
            seconds=ttl('FSR_SUBSCRIPTION_TTL_SECONDS', 60),
            cacheable=valid,
            validate=valid,
        ),
    )
    extra = payload['fields']
    raw_subscription = payload['subscription']
    if raw_subscription is None:
        observe_subscription(uid, None)
        return None, extra
    subscription = parse_payload_strict(Subscription, raw_subscription, document_path=f'users/{uid}')
    observe_subscription(uid, subscription)
    return subscription, extra


def get_user_training_data_opt_in(uid: str) -> Optional[dict]:
    """Get user's training data opt-in status."""
    user_ref = db.collection('users').document(uid)
    user_data = user_ref.get().to_dict() or {}
    return user_data.get('training_data_opt_in', None)


def get_user_location_context_consent(
    uid: str, *, firestore_client: Any | None = None
) -> Optional[LocationContextConsent]:
    """Read the uncached, server-owned city-context consent record fail-closed."""
    client = firestore_client or get_firestore_client()
    snapshot = client.collection('users').document(uid).get(['location_context_consent'])
    user_data = snapshot.to_dict() or {}
    if not isinstance(user_data, dict):
        return None
    raw_consent = user_data.get('location_context_consent')
    if not isinstance(raw_consent, dict):
        return None
    return parse_snapshot_or_none(
        LocationContextConsent,
        snapshot,
        payload_from_snapshot=lambda _snapshot: raw_consent,
    )


def set_user_location_context_consent(
    uid: str,
    *,
    enabled: bool,
    now: datetime | None = None,
    firestore_client: Any | None = None,
) -> LocationContextConsent:
    """Persist the only authority for city-context disclosure and revoke fail-closed."""
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        raise ValueError('location-context consent timestamp must be timezone-aware')

    if enabled:
        consent = LocationContextConsent(
            status=LocationContextConsentStatus.granted,
            purpose=LOCATION_CONTEXT_PURPOSE,
            disclosed_providers=LOCATION_CONTEXT_DISCLOSED_PROVIDERS,
            granted_at=current_time,
            expires_at=current_time + LOCATION_CONTEXT_CONSENT_TTL,
        )
    else:
        consent = LocationContextConsent(
            status=LocationContextConsentStatus.revoked,
            purpose=LOCATION_CONTEXT_PURPOSE,
            disclosed_providers=LOCATION_CONTEXT_DISCLOSED_PROVIDERS,
            granted_at=current_time,
            expires_at=current_time,
            revoked_at=current_time,
        )

    client = firestore_client or get_firestore_client()
    merge_user_row(uid, {'location_context_consent': consent.model_dump()}, client=client)
    if not enabled:
        try:
            delete_cached_user_geolocation(uid)
        except Exception as error:
            # The persisted revocation is the read gate; Redis cleanup is a best-effort reduction of retained cache.
            logger.warning('location-context cache deletion failed uid=%s error_type=%s', uid, type(error).__name__)
    return consent


def set_user_training_data_opt_in(uid: str, status: str):
    """Set user's training data opt-in status. Status can be: pending_review, approved, rejected"""
    user_ref = db.collection('users').document(uid)
    user_ref.update(
        {
            'training_data_opt_in': {
                'status': status,
                'requested_at': datetime.now(timezone.utc),
            }
        }
    )


def get_user_valid_subscription(
    uid: str,
    *,
    firestore_client: Any | None = None,
    provision: bool = True,
    include_promotions: bool = True,
    use_cache: bool = False,
) -> Optional[Subscription]:
    """
    Gets the user's subscription if it is currently valid for use.

    A subscription is considered valid if:
    - It's a basic (free) plan with 'active' status.
    - It's a paid plan with a 'current_period_end' that has not passed yet.
      This allows users to use the service until the end of the billing period
      they paid for, even after cancelling.
    - Or, when commercial access is absent/expired and ``include_promotions=True``,
      an unexpired ``subscription_promo`` grant on the user document.

    Returns the Subscription object if valid, otherwise None.

    ``provision=False`` never merge-writes a default Free plan. Desktop-backend
    quota must use that mode against the customer Firestore so a miss cannot
    stamp ``plan: basic`` onto a paying user.
    """
    # Imported here, not at module scope: utils.subscription imports this module, and a
    # module-level import back into it forms a cycle that makes utils.subscription raise
    # ImportError whenever it is the first of the pair to be imported.
    from utils.subscription import get_default_basic_subscription

    promo = None
    if provision:
        # Preserve monkeypatch hooks in unit tests that stub `get_user_subscription` without Firestore.
        if include_promotions and get_user_subscription is _DEFAULT_GET_USER_SUBSCRIPTION:
            subscription, promo = _get_user_subscription_and_promo(uid, firestore_client=firestore_client)
        else:
            subscription = get_user_subscription(uid, firestore_client=firestore_client)
    else:
        if include_promotions and get_existing_user_subscription is _DEFAULT_GET_EXISTING_USER_SUBSCRIPTION:
            reader = (
                get_existing_user_subscription_and_fields_cached
                if use_cache
                else get_existing_user_subscription_and_fields
            )
            subscription, extra = reader(uid, (PROMO_FIELD,), firestore_client=firestore_client)
            promo = extra.get(PROMO_FIELD)
        else:
            subscription = get_existing_user_subscription(uid, firestore_client=firestore_client)
        if subscription is None:
            subscription = get_default_basic_subscription()

    if include_promotions and promo is not None:
        original = subscription.model_dump()
        projected = effective_promo_subscription_payload(original, promo)
        if projected != original:
            subscription = parse_payload_strict(Subscription, projected, document_path=f'users/{uid}')

    # Basic (free) plans are only valid if their status is active.
    if subscription.plan == PlanType.basic:
        return subscription if subscription.status == SubscriptionStatus.active else None

    # For paid plans, validity is determined by the period end.
    if subscription.current_period_end:
        period_end_dt = datetime.fromtimestamp(subscription.current_period_end, tz=timezone.utc)
        if period_end_dt >= datetime.now(timezone.utc):
            return subscription

    # Fallback to default basic subscription
    return get_default_basic_subscription()


def first_week_stamp_for(uid: str, created_at: Any, *, interval_from: tuple[Any, Any] | None = None) -> dict | None:
    """The first-week window for a conversation this owner created inside a paid start.

    Reads the commercial subscription through the existing 60 s cache, never
    inside a conversation write codec. A missing epoch or unavailable
    eligibility read returns None and preserves today's behavior (SCA-4790).
    """
    from config.summary_guarantee import first_week_enabled, first_week_interval, first_week_stamp

    if not first_week_enabled():
        return None
    try:
        subscription, fields = get_existing_user_subscription_and_fields_cached(uid, ('paid_since',))
    except Exception:
        record_fallback(
            component='other',
            from_mode='first_week_subscription_read',
            to_mode='today_policy',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return None
    if subscription is None:
        return None
    subscription_data = subscription.model_dump() if hasattr(subscription, 'model_dump') else subscription
    if not _is_paid_plan(subscription_data) or _status_value(subscription_data) != 'active':
        return None
    period = interval_from or (subscription.current_period_start, subscription.current_period_end)
    return first_week_stamp(fields.get('paid_since'), created_at, interval=first_week_interval(*period))


# **************************************
# ******** Task Integrations ***********
# **************************************


def get_task_integrations(uid: str) -> dict:
    """
    Get all task integration connections for a user.

    Args:
        uid: User ID

    Returns:
        Dictionary with app_key as keys and connection details as values
    """
    user_ref = db.collection('users').document(uid)
    integrations_ref = user_ref.collection('task_integrations')

    integrations = {}
    for doc in integrations_ref.stream():
        integrations[doc.id] = _own_connection(uid, doc.id, doc.to_dict())

    return integrations


def get_task_integration(uid: str, app_key: str) -> Optional[dict]:
    """
    Get a specific task integration connection.

    Args:
        uid: User ID
        app_key: Task integration app key (e.g., 'asana', 'todoist')

    Returns:
        Connection details or None if not found
    """
    user_ref = db.collection('users').document(uid)
    integration_ref = user_ref.collection('task_integrations').document(app_key)
    doc = integration_ref.get()

    if doc.exists:
        return _own_connection(uid, app_key, doc.to_dict())
    return None


# Everything that lets Omi act as one sign-in. A new sign-in replaces all of it.
TASK_INTEGRATION_CREDENTIALS = ('access_token', 'refresh_token', 'expires_at')


def _credential_marks(data: dict) -> list[str]:
    tokens = (data.get('access_token'), data.get('refresh_token'))
    return [hashlib.sha256(token.encode()).hexdigest() if isinstance(token, str) else '' for token in tokens]


def own_credentials(stored: dict) -> dict:
    """
    The connection, or one that needs a new sign-in when its tokens were not stored for this one.

    A server from before sign-ins had an id stores a late refresh, or somebody's next sign-in, over whatever
    is there. It leaves ``credential_marks`` as they were. Whose tokens those are cannot be told any more, so
    none of them is used and nothing started with the old sign-in may write here.
    """
    marks = stored.get('credential_marks')
    if marks is None or marks == _credential_marks(stored):
        return stored
    unclear = (*TASK_INTEGRATION_CREDENTIALS, 'connection_id')
    return {**{name: value for name, value in stored.items() if name not in unclear}, 'connected': False}


def _own_connection(uid: str, app_key: str, stored: dict) -> dict:
    """The connection as ``own_credentials`` leaves it; one it withdraws is stored as not connected.

    The Go status reads the stored ``connected`` and no token, so it cannot tell by itself.
    """
    own = own_credentials(stored)
    if stored.get('connected') and not own.get('connected'):
        try:
            update_task_integration_sign_in(uid, app_key, own, {'connected': False})
        except AccountUnavailable:
            pass  # The account is being deleted: nothing more is stored, and the read still answers.
    return own


def set_task_integration(uid: str, app_key: str, data: dict) -> bool:
    """
    Save or update a task integration connection.

    A save that brings an access token is a new sign-in: it gets its own ``connection_id``, and the same
    write drops every credential of the sign-in it replaces. What a refresh or a refused call says goes
    through ``update_task_integration_sign_in`` instead.

    Any other save only changes a connection that is there. The phone sends ``connected: true`` along with a
    list choice, and that may arrive after the app was removed or refused. Apple Reminders has no sign-in.

    Args:
        uid: User ID
        app_key: Task integration app key (e.g., 'asana', 'todoist')
        data: Connection details to save

    Returns:
        False when there is no connection to change

    Raises:
        ValueError: the data replaces only a part of the credentials
    """
    if data.get('access_token'):
        data['connection_id'] = uuid.uuid4().hex
        data.update({name: firestore.DELETE_FIELD for name in TASK_INTEGRATION_CREDENTIALS if not data.get(name)})
        data['credential_marks'] = _credential_marks(data)
    elif any(name in data for name in TASK_INTEGRATION_CREDENTIALS):
        raise ValueError('a sign-in needs its access token')
    connects = bool(data.get('access_token')) or app_key == 'apple_reminders'
    if not connects and data.get('connected'):
        del data['connected']
    if 'connected' in data:
        # What the person chose. No refresh that is still on its way may change it.
        data['sign_in_refused'] = False
    user_ref = db.collection('users').document(uid)
    integration_ref = user_ref.collection('task_integrations').document(app_key)

    data['updated_at'] = datetime.now(timezone.utc)
    if connects:
        set_for_account(
            uid, integration_ref, data, client=db, merge=True, first_write={'created_at': data['updated_at']}
        )
        return True

    @transactional
    def change(transaction) -> bool:
        require_active_account(transaction, db, uid)
        if not integration_ref.get(transaction=transaction).exists:
            return False
        transaction.update(integration_ref, data)
        return True

    return run_transactional(db, change, transient=True)


def update_task_integration_sign_in(uid: str, app_key: str, started: dict, update: dict) -> Optional[dict]:
    """
    Save what a token refresh or a refused call says about the sign-in it started with.

    Args:
        uid: User ID
        app_key: Task integration app key
        started: The connection as it was read before the call
        update: New credentials, or ``{'connected': False}`` when the app refused the old ones

    Returns:
        The connection to go on with: with ``update``, or as another refresh of the same sign-in left it
        first. None when the person signed in again, disconnected or was signed out since; nothing is saved.
    """
    integration_ref = db.collection('users').document(uid).collection('task_integrations').document(app_key)

    @transactional
    def save(transaction) -> Optional[dict]:
        require_active_account(transaction, db, uid)
        snapshot = integration_ref.get(transaction=transaction)
        stored = own_credentials(snapshot.to_dict()) if snapshot.exists else None
        if not stored or stored.get('connection_id') != started.get('connection_id'):
            return None
        refused = update.get('connected') is False
        if stored.get('connected') is False and started.get('connected') is not False:
            # Another refresh was refused because this one had used the token up. Only a disconnect stands.
            if refused or not stored.get('sign_in_refused'):
                return None
        if any(stored.get(name) != started.get(name) for name in TASK_INTEGRATION_CREDENTIALS):
            return stored
        fields = {**update, 'sign_in_refused': refused, 'updated_at': datetime.now(timezone.utc)}
        if stored.get('connection_id'):
            fields['credential_marks'] = _credential_marks({**stored, **fields})
        transaction.update(integration_ref, fields)
        return {**stored, **fields}

    return save(db.transaction())


def delete_task_integration(uid: str, app_key: str) -> bool:
    """
    Delete a task integration connection.
    Also clears default_task_integration if it matches the deleted app.

    Args:
        uid: User ID
        app_key: Task integration app key

    Returns:
        True if deleted, False if not found
    """
    user_ref = db.collection('users').document(uid)
    integration_ref = user_ref.collection('task_integrations').document(app_key)

    if not integration_ref.get().exists:
        return False

    # Check if this is the default integration
    user_doc = user_ref.get()
    is_default = False
    if user_doc.exists:
        user_data = user_doc.to_dict()
        is_default = user_data.get('default_task_integration') == app_key

    # Delete integration
    integration_ref.delete()

    # Clear default if needed
    if is_default:
        user_ref.update({'default_task_integration': firestore.DELETE_FIELD})

    return True


def get_default_task_integration(uid: str) -> Optional[str]:
    """
    Get the user's default task integration app.

    Args:
        uid: User ID

    Returns:
        App key of default integration or None
    """
    user_ref = db.collection('users').document(uid)
    user_doc = user_ref.get()

    if user_doc.exists:
        user_data = user_doc.to_dict()
        return user_data.get('default_task_integration')

    return None


def set_default_task_integration(uid: str, app_key: str) -> None:
    """
    Set the user's default task integration app.

    Args:
        uid: User ID
        app_key: Task integration app key to set as default
    """
    merge_user_row(uid, {'default_task_integration': app_key}, client=db)


# **************************************
# ******** Integrations ********
# **************************************


def get_integration(uid: str, app_key: str) -> Optional[dict]:
    """
    Get a specific integration connection.

    Args:
        uid: User ID
        app_key: Integration app key (e.g., 'google_calendar', 'whoop')

    Returns:
        Connection details or None if not found
    """
    user_ref = db.collection('users').document(uid)
    integration_ref = user_ref.collection('integrations').document(app_key)
    doc = integration_ref.get()

    if doc.exists:
        return doc.to_dict()
    return None


def set_integration(uid: str, app_key: str, data: dict, *, during_grace: bool = False) -> None:
    """
    Save or update an integration connection.

    Args:
        uid: User ID
        app_key: Integration app key (e.g., 'google_calendar', 'whoop')
        data: Connection details to save
        during_grace: Keep a refreshed token of an existing connection while the owner can still cancel a deletion
    """
    user_ref = db.collection('users').document(uid)
    integration_ref = user_ref.collection('integrations').document(app_key)

    data['updated_at'] = datetime.now(timezone.utc)
    set_for_account(
        uid,
        integration_ref,
        data,
        client=db,
        merge=True,
        during_grace=during_grace,
        first_write={'created_at': data['updated_at']},
    )


def delete_integration(uid: str, app_key: str) -> bool:
    """
    Delete an integration connection.

    Args:
        uid: User ID
        app_key: Integration app key

    Returns:
        True if deleted, False if not found
    """
    user_ref = db.collection('users').document(uid)
    integration_ref = user_ref.collection('integrations').document(app_key)

    if not integration_ref.get().exists:
        return False

    integration_ref.delete()
    return True


# **************************************
# ***** Transcription Preferences ******
# **************************************


def get_user_transcription_preferences(uid: str) -> dict:
    """
    Get the user's transcription preferences.

    Returns:
        dict with 'single_language_mode' (bool), 'vocabulary' (List[str]), and 'language' (str)
    """

    def fetch_preferences():
        user_ref = db.collection('users').document(uid)
        user_doc = user_ref.get(['transcription_preferences', 'language'])

        if user_doc.exists:
            user_data = user_doc.to_dict()
            prefs = user_data.get('transcription_preferences', {})
            return {
                'single_language_mode': prefs.get('single_language_mode', False),
                'vocabulary': prefs.get('vocabulary', []),
                'language': user_data.get('language', ''),
                'uses_custom_stt': prefs.get('uses_custom_stt', False),
                'custom_stt_since': prefs.get('custom_stt_since'),
            }

        return {
            'single_language_mode': False,
            'vocabulary': [],
            'language': '',
            'uses_custom_stt': False,
            'custom_stt_since': None,
        }

    # DESIGN DECISION: cache this typed user projection, not the full users/{uid} doc.
    # It includes only transcription startup preferences and language. It does not
    # include entitlement, BYOK, data-protection, or privacy-consent fields.
    return get_or_fetch(_USER_TRANSCRIPTION_PREFS_CACHE, uid, fetch_preferences)


def get_agent_vm(uid: str) -> Optional[dict]:
    """Get the user's agent VM info from Firestore.

    Returns:
        Dict with VM details (ip, auth_token, status, etc.) or None if no VM.
    """
    user_ref = db.collection('users').document(uid)
    user_doc = user_ref.get()

    if user_doc.exists:
        user_data = user_doc.to_dict()
        return user_data.get('agentVm')

    return None


def set_user_transcription_preferences(uid: str, single_language_mode: bool = None, vocabulary: list = None) -> None:
    """
    Set the user's transcription preferences.

    Args:
        uid: User ID
        single_language_mode: If True, use exact language instead of multi-language detection
        vocabulary: List of custom keywords/terms for better transcription accuracy
    """
    user_ref = db.collection('users').document(uid)
    update_data = {}

    if single_language_mode is not None:
        update_data['transcription_preferences.single_language_mode'] = single_language_mode

    if vocabulary is not None:
        # Limit vocabulary to 100 terms max
        update_data['transcription_preferences.vocabulary'] = vocabulary[:100]

    if update_data:
        user_ref.update(update_data)
        invalidate(_USER_TRANSCRIPTION_PREFS_CACHE, uid)


def set_user_custom_stt_usage(uid: str, uses_custom_stt: bool) -> None:
    """Persist whether the user is using a custom (third-party) mobile STT provider.

    There is no other record that a user is on custom STT — the app only sends a
    per-session `custom_stt=enabled` WS param. This stamps it onto the user doc so
    custom-STT users are queryable/meterable (see #7690).

    - `transcription_preferences.uses_custom_stt`: current state (bool).
    - `transcription_preferences.custom_stt_since`: when the current custom-STT
      streak began (set on the off->on transition; cleared when turned off).

    Callers should only invoke this when the value actually changes, so the
    `_since` timestamp is not overwritten on every session and writes stay rare.
    """
    user_ref = db.collection('users').document(uid)
    update_data = {'transcription_preferences.uses_custom_stt': uses_custom_stt}
    update_data['transcription_preferences.custom_stt_since'] = datetime.now(timezone.utc) if uses_custom_stt else None
    user_ref.update(update_data)
    invalidate(_USER_TRANSCRIPTION_PREFS_CACHE, uid)


# ============================================================================
# DESKTOP USER SETTINGS — fields on users/{uid} document
# ============================================================================


def get_notification_settings(uid: str) -> dict:
    """Return notification settings with Swift-compatible field names.

    Firestore stores ``notifications_enabled`` / ``notification_frequency`` on
    the user doc.  The Swift ``NotificationSettingsResponse`` decodes
    ``enabled`` / ``frequency``, so we map to the wire names here.
    """
    # Proactive desktop notifications are OFF by default (frequency 0). Users opt in
    # via the Settings frequency slider; an explicit stored value always wins.
    user_ref = db.collection('users').document(uid)
    doc = user_ref.get()
    if not doc.exists:
        return {'enabled': True, 'frequency': 0}
    data = doc.to_dict()
    return {
        'enabled': data.get('notifications_enabled', True),
        'frequency': data.get('notification_frequency', 0),
    }


def update_notification_settings(uid: str, enabled: bool = None, frequency: int = None) -> dict:
    user_ref = db.collection('users').document(uid)
    updates = {}
    if enabled is not None:
        updates['notifications_enabled'] = enabled
    if frequency is not None:
        updates['notification_frequency'] = frequency
    if updates:
        user_ref.update(updates)
    return get_notification_settings(uid)


def _get_raw_assistant_settings(uid: str) -> dict:
    """Read only the assistant_settings sub-map (without update_channel injection)."""
    user_ref = get_data_plane_firestore_client().collection('users').document(uid)
    doc = user_ref.get()
    if not doc.exists:
        return {}
    return doc.to_dict().get('assistant_settings') or {}


def get_assistant_settings(uid: str) -> dict:
    """Read assistant settings for the API response.

    Injects top-level ``update_channel`` into the response dict (it lives
    outside ``assistant_settings`` in Firestore but the API returns it together).
    """
    user_ref = get_data_plane_firestore_client().collection('users').document(uid)
    doc = user_ref.get()
    if not doc.exists:
        return {}
    data = doc.to_dict()
    result = (data.get('assistant_settings') or {}).copy()
    if data.get('update_channel') is not None:
        result['update_channel'] = data['update_channel']
    return result


def update_assistant_settings(uid: str, settings: dict) -> dict:
    """Deep-merge partial settings into existing assistant_settings.

    The Swift client sends tiny partial updates (e.g. {"focus": {"enabled": true}})
    on every toggle.  A naive overwrite would erase sibling sections.

    ``update_channel`` is a special case — it lives as a top-level field on the
    user doc (not inside assistant_settings), matching Rust backend behavior.
    """
    # Read raw sub-map (without injected update_channel) to avoid leaking it back
    existing = _get_raw_assistant_settings(uid)

    # Extract update_channel — it goes to a top-level user doc field
    update_channel = settings.pop('update_channel', None)

    for section, values in settings.items():
        if isinstance(values, dict) and isinstance(existing.get(section), dict):
            existing[section].update(values)
        else:
            existing[section] = values

    user_ref = get_data_plane_firestore_client().collection('users').document(uid)
    updates = {'assistant_settings': existing}
    if update_channel is not None:
        updates['update_channel'] = update_channel
    user_ref.update(updates)

    # Build response (include update_channel for the caller)
    if update_channel is not None:
        existing['update_channel'] = update_channel
    return existing


def _get_ai_user_profile_from_firestore(uid: str) -> Optional[dict]:
    user_ref = db.collection('users').document(uid)
    doc = user_ref.get(['ai_user_profile'])
    if not doc.exists:
        return None
    return doc.to_dict().get('ai_user_profile')


def get_ai_user_profile(uid: str) -> Optional[dict]:
    # DESIGN DECISION: cache only the low-risk ai_user_profile projection.
    # Avoid full user-doc caching because high-risk entitlement/BYOK/privacy
    # fields live on the same Firestore document.
    return get_or_fetch(_USER_AI_PROFILE_CACHE, uid, lambda: _get_ai_user_profile_from_firestore(uid))


def get_ai_user_profile_fresh(uid: str) -> Optional[dict]:
    """Uncached read for read-modify-write and refresh cadence decisions."""
    return _get_ai_user_profile_from_firestore(uid)


def update_ai_user_profile(
    uid: str,
    profile_text: str = None,
    generated_at=None,
    data_sources_used: int = None,
    source: Optional[str] = None,
) -> dict:
    """Update AI user profile.  Only writes non-None fields (partial update).

    ``source`` records who wrote the text (``user_edit``/``exploration`` from clients);
    a legacy PATCH without one is recorded as ``client``.
    """
    # Read existing profile directly from Firestore — never from cache — because
    # this is a read-modify-write path. Using a stale cached projection here
    # could overwrite newer profile fields.
    existing = _get_ai_user_profile_from_firestore(uid) or {}
    if profile_text is not None:
        existing.pop('source_memory_ids', None)
        existing['profile_text'] = profile_text
        existing['source'] = source or 'client'
    if generated_at is not None:
        existing['generated_at'] = generated_at
    elif profile_text is not None and source:
        existing['generated_at'] = datetime.now(timezone.utc).isoformat()
    if data_sources_used is not None:
        existing['data_sources_used'] = data_sources_used
    user_ref = db.collection('users').document(uid)
    user_ref.update({'ai_user_profile': existing})
    invalidate(_USER_AI_PROFILE_CACHE, uid)
    return existing


@transactional
def _write_ai_user_profile_if_unchanged_txn(
    transaction,
    client,
    uid: str,
    expected_text: str,
    profile: dict,
    effect_source: ConversationEffectSource | None,
    conversation_inputs: tuple[ProfileConversationInput, ...],
) -> bool:
    require_active_account(transaction, client, uid)
    if effect_source is not None:
        effect_source.validate(transaction, client, uid)
    for source in conversation_inputs:
        source.validate(transaction, client, uid)
    user_ref = client.collection('users').document(uid)
    snapshot = user_ref.get(transaction=transaction)
    if not snapshot.exists:
        return False
    current = (snapshot.to_dict() or {}).get('ai_user_profile') or {}
    if str(current.get('profile_text') or '').strip() != expected_text:
        return False
    transaction.update(user_ref, {'ai_user_profile': profile})
    return True


def write_ai_user_profile_if_unchanged(
    uid: str,
    expected_text: str,
    profile: dict,
    *,
    effect_source: ConversationEffectSource | None = None,
    conversation_inputs: tuple[ProfileConversationInput, ...] = (),
    firestore_client: Any = None,
) -> bool:
    """Replace the generated profile if the account, source inputs and stored text are current."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    written = _write_ai_user_profile_if_unchanged_txn(
        client.transaction(), client, uid, expected_text, profile, effect_source, conversation_inputs
    )
    invalidate(_USER_AI_PROFILE_CACHE, uid)
    return written


def delete_ai_user_profile(uid: str) -> None:
    db.collection('users').document(uid).update({'ai_user_profile': firestore.DELETE_FIELD})
    invalidate(_USER_AI_PROFILE_CACHE, uid)

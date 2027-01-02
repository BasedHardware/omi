"""
Notifications database module

Structure:
users/{uid}/fcm_tokens (subcollection)
  └── {device_key} (document)
      ├── token: "actual_token_value"
      ├── created_at: timestamp
      └── time_zone: "America/New_York"

users/{uid} always carries daily_summary_enabled and daily_summary_hour_local
once a time_zone or preference write has run (and after the one-time backfill).
Those two fields are the write-time form of the Python defaults True / 22.
"""

from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from models.time_zone_admission import is_schedulable_time_zone

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud.firestore_v1.base_query import FieldFilter
from google.cloud import firestore
from google.cloud.firestore import DELETE_FIELD
from config.daily_summary_depth import VALID_DAILY_SUMMARY_DEPTHS, normalize_daily_summary_depth
from config.plan_catalog import PAID_PLAN_IDS
from ._client import db, get_firestore_client, run_transactional
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.conversation_effect_fence import AccountUnavailable, require_active_account
from database.live_account_writes import merge_user_row, set_for_account
from .cache import get_memory_cache
from .firestore_index_registry import DAILY_SUMMARY_RECIPIENTS_QUERY
from .firestore_transaction_retry import run_with_transaction_contention_retry
import logging
import datetime as _dt
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Mapping, NamedTuple, Optional, Tuple, Union, cast
from utils.other.daily_summary_budget import DeferredTokens
from utils.other.list_budget import ListReadBudget, budgeted_document_get

logger = logging.getLogger(__name__)

# FCM can answer "not registered" for a valid token during its first seconds.
# The Admin SDK reports that answer as NOT_FOUND.
_NOT_REGISTERED_CODES = frozenset({'UNREGISTERED', 'NOT_FOUND'})
FRESH_TOKEN_GRACE = timedelta(minutes=10)
_PLATFORMS = frozenset({'ios', 'android', 'web', 'macos', 'windows'})


def _typed_doc(doc: Any) -> Dict[str, Any]:
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}


def save_token(uid: str, data: Dict[str, Any], *, firestore_client: Any = None) -> bool:
    """
    Store token in subcollection with device key as document ID
    Structure: users/{uid}/fcm_tokens/{device_key}
    Also maintains time_zone in main user document for backward compatibility
    Migrates legacy fcm_token to subcollection. Returns False for a superseded write.
    """
    device_key = data.get('device_key', 'unknown_default')
    token = data.get('fcm_token')
    time_zone = data.get('time_zone')

    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    token_ref = user_ref.collection('fcm_tokens').document(device_key)
    token_patch = {'token': token, 'time_zone': time_zone, 'created_at': firestore.SERVER_TIMESTAMP}
    schedule_patch = {'time_zone': time_zone} if is_schedulable_time_zone(time_zone) else {}
    registration_order = data.get('registration_order')

    needs_takeover_cleanup = False
    if registration_order is not None:

        @firestore.transactional
        def save_ordered(transaction):
            nonlocal needs_takeover_cleanup
            needs_takeover_cleanup = False
            require_active_account(transaction, client, uid)
            token_snapshot = token_ref.get(transaction=transaction)
            current = _typed_doc(token_snapshot) if token_snapshot.exists else {}
            previous = current.get('registration_order')
            if previous is not None and registration_order <= previous:
                # A transport retry may repeat the accepted POST. Its timezone
                # must not overwrite a newer schedule setting on that retry.
                is_same_retry = registration_order == previous and (token, time_zone) == (
                    current.get('token'),
                    current.get('time_zone'),
                )
                if is_same_retry and current.get('takeover_cleaned') is False:
                    needs_takeover_cleanup = True
                return is_same_retry
            token_changed = current.get('token') != token
            needs_takeover_cleanup = token_changed or current.get('takeover_cleaned') is False
            ordered_patch = {**token_patch, 'registration_order': registration_order}
            if needs_takeover_cleanup:
                ordered_patch['takeover_cleaned'] = False
            user_snapshot = user_ref.get(transaction=transaction)
            defaults = daily_summary_schedule_defaults(_typed_doc(user_snapshot) if user_snapshot.exists else {})
            transaction.set(token_ref, ordered_patch, merge=True)
            if defaults or schedule_patch:
                transaction.set(user_ref, {**defaults, **schedule_patch}, merge=True)
            return True

        if not run_with_transaction_contention_retry(
            client.transaction, save_ordered, operation_name='notification_token_registration'
        ):
            return False
    else:
        existing_snapshot = token_ref.get()
        existing = _typed_doc(existing_snapshot) if getattr(existing_snapshot, 'exists', False) else {}
        needs_takeover_cleanup = existing.get('token') != token or existing.get('takeover_cleaned') is False

    # Migrate legacy tokens only after an ordered registration is accepted.
    user_doc = user_ref.get()
    user_data: Dict[str, Any] = {}
    if getattr(user_doc, "exists", False):
        user_data = _typed_doc(user_doc)
        legacy_token = user_data.get('fcm_token')

        if legacy_token:
            # Check if legacy token already exists in subcollection
            existing_tokens: List[object] = [
                t for t in (_typed_doc(d).get('token') for d in user_ref.collection('fcm_tokens').stream())
            ]

            if legacy_token not in existing_tokens and (registration_order is None or device_key != 'unknown_default'):
                # Migrate to unknown_default
                set_for_account(
                    uid,
                    user_ref.collection('fcm_tokens').document('unknown_default'),
                    {
                        'token': legacy_token,
                        'time_zone': user_data.get('time_zone'),
                        'created_at': firestore.SERVER_TIMESTAMP,
                    },
                    client=client,
                    merge=True,
                )

            # Remove legacy field
            user_ref.update({'fcm_token': DELETE_FIELD})

    if registration_order is None:
        # Released clients still use the unversioned request. Read schedule
        # defaults transactionally so migration cannot undo a concurrent opt-out.
        write_patch = {**token_patch, 'takeover_cleaned': False} if needs_takeover_cleanup else token_patch
        set_for_account(uid, token_ref, write_patch, client=client, merge=True)
        _update_summary_schedule(uid, schedule_patch, firestore_client=client)

    # A token names one app install: only when the token actually changed, is new,
    # or a previous cleanup attempt failed, drop every other copy under this account
    # or an earlier one. Fail-soft so a transient Firestore error never turns save_token
    # into a 500, while leaving takeover_cleaned=False so the next save_token retries.
    if needs_takeover_cleanup and isinstance(token, str) and token:
        try:
            for doc in client.collection_group('fcm_tokens').where(filter=FieldFilter('token', '==', token)).stream():
                if doc.reference.path != token_ref.path:
                    owner_uid = _fcm_token_doc_owner(doc.reference)
                    if owner_uid is not None:
                        _delete_fcm_token_doc(owner_uid, doc.reference, token, client=client)
            for doc in client.collection('users').where(filter=FieldFilter('fcm_token', '==', token)).stream():
                if doc.id != uid:
                    _clear_legacy_token(doc.id, token, client=client)
            _mark_takeover_cleaned(uid, token_ref, token, client=client)
        except Exception as e:
            logger.warning('save_token cross-account token cleanup failed uid=%s error=%s', uid, type(e).__name__)
    return True


def remove_token(uid: str, token: str, *, firestore_client: Any = None) -> None:
    """Forget one push token of this account. Repeating the call changes nothing."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    for doc in user_ref.collection('fcm_tokens').stream():
        if _typed_doc(doc).get('token') == token:
            doc.reference.delete()
    user_doc = user_ref.get()
    if user_doc.exists and _typed_doc(user_doc).get('fcm_token') == token:
        user_ref.update({'fcm_token': DELETE_FIELD})


def get_user_time_zone(uid: str) -> Optional[str]:
    """Get timezone from main user document"""
    user_ref = db.collection('users').document(uid).get()
    if getattr(user_ref, "exists", False):
        user_data = _typed_doc(user_ref)
        tz = user_data.get('time_zone')
        return str(tz) if tz is not None else None
    return None


def get_cached_user_time_zone(uid: str, *, read_budget: Optional[ListReadBudget] = None) -> Optional[str]:
    """The stored IANA zone for read-time labels, reused for 10 minutes per process.

    Projected field read only. A missing zone is cached as absent too, so Home
    rows without one never re-read per row. Callers treat ``None`` as UTC.
    """

    def fetch() -> str:
        ref = db.collection('users').document(uid)
        doc = budgeted_document_get(ref, read_budget, field_paths=['time_zone'])
        if getattr(doc, "exists", False):
            tz = _typed_doc(doc).get('time_zone')
            return str(tz) if tz else ''
        return ''

    cache = get_memory_cache()
    key = f"home_time_zone:{uid}"
    if read_budget is None:
        return cache.get_or_fetch(key, fetch, ttl=600) or None
    value = cache.get(key)
    if value is None:
        # An unbudgeted reader can hold the singleflight lock during its RPC.
        value = fetch()
        cache.set(key, value, ttl=600)
    return value or None


def set_user_time_zone(uid: str, time_zone: str, *, firestore_client: Any = None) -> None:
    """Persist the client timezone and atomically fill absent schedule fields.

    Tokenless clients need the same defaults as token registration to match the
    indexed recipient query. Present values, including False and 0, are preserved.
    """
    schedulable_tz = time_zone if is_schedulable_time_zone(time_zone) else None
    _update_summary_schedule(
        uid, {'time_zone': schedulable_tz} if schedulable_tz else {}, firestore_client=firestore_client
    )


def resolve_user_timezone(uid: str) -> str:
    """Return a schedulable IANA timezone for ``uid``, or ``UTC`` when missing/unusable."""
    tz = get_user_time_zone(uid)
    if tz is None:
        return "UTC"
    if is_schedulable_time_zone(tz):
        return tz
    return "UTC"


def sync_user_time_zone_from_client(uid: str, request_tz: Optional[str], *, strict: bool = False) -> str:
    """Persist a client-reported IANA timezone when it changes and return the resolved zone."""
    if not request_tz:
        return resolve_user_timezone(uid)
    if not is_schedulable_time_zone(request_tz):
        logger.warning("sync_user_time_zone_from_client - invalid request_tz, ignoring")
        return resolve_user_timezone(uid)
    stored = get_user_time_zone(uid)
    if stored != request_tz:
        try:
            set_user_time_zone(uid, request_tz)
        except Exception:
            logger.exception(
                "sync_user_time_zone_from_client - failed to persist time_zone uid=%s",
                uid,
            )
            # The time-zone route reports the failure so the phone retries; chat keeps going.
            if strict:
                raise
    return request_tz


def set_user_time_zone_if_missing(uid: str, time_zone: str, *, firestore_client: Any = None) -> bool:
    """Write ``time_zone`` on the user document only when it has none. Returns True when it wrote.

    ``save_token`` above is otherwise the only writer, and it runs from the mobile app's FCM
    registration. A desktop-only owner never registers a token, so their document never carried
    the field — and ``get_users_for_daily_summary_indexed`` selects users *by* it, so the
    daily-summary cron never saw them. Mobile stays authoritative: a zone already present is never
    replaced here.
    """
    if not is_schedulable_time_zone(time_zone):
        return False
    return _update_summary_schedule(
        uid, {'time_zone': time_zone}, only_if_timezone_missing=True, firestore_client=firestore_client
    )


# **************************************
# *** Daily Summary Time Preferences ***
# **************************************

# Default: 22:00 local time (10 PM); enabled unless the user turned it off.
DEFAULT_DAILY_SUMMARY_HOUR_LOCAL = 22
DEFAULT_DAILY_SUMMARY_ENABLED = True


def get_daily_summary_depth(uid: str, *, firestore_client: Any = None) -> str:
    """Read the account's recap depth, including the brief default for older users."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = client.collection('users').document(uid).get()
    data = _typed_doc(snapshot) if snapshot.exists else {}
    return normalize_daily_summary_depth(data.get('daily_summary_depth'))


def set_daily_summary_depth(uid: str, depth: str, *, firestore_client: Any = None) -> bool:
    """Persist a validated depth without changing notification schedule fields."""
    if depth not in VALID_DAILY_SUMMARY_DEPTHS:
        raise ValueError('Invalid daily summary depth')
    return _update_summary_schedule(uid, {'daily_summary_depth': depth}, firestore_client=firestore_client)


def daily_summary_schedule_defaults(user_data: Mapping[str, Any]) -> Dict[str, Any]:
    """Return write-time defaults for whichever schedule fields are absent.

    Present values, including explicit ``False`` and hour ``0``, are never
    included. Empty dict when both fields are already on the document.
    """
    patch: Dict[str, Any] = {}
    if not isinstance(user_data.get('daily_summary_enabled'), bool):
        patch['daily_summary_enabled'] = DEFAULT_DAILY_SUMMARY_ENABLED
    if not isinstance(h := user_data.get('daily_summary_hour_local'), (int, float)) or isinstance(h, bool):
        patch['daily_summary_hour_local'] = DEFAULT_DAILY_SUMMARY_HOUR_LOCAL
    return patch


def _update_summary_schedule(
    uid: str, patch: Dict[str, Any], *, only_if_timezone_missing: bool = False, firestore_client: Any = None
) -> bool:
    """Fill absent defaults from the same snapshot whose write is committed.

    Explicit fields remain authoritative; implicit defaults and desktop timezone
    seeding must never overwrite a concurrent client choice.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)

    @firestore.transactional
    def update(transaction):
        require_active_account(transaction, client, uid)
        snapshot = user_ref.get(transaction=transaction)
        current = _typed_doc(snapshot) if snapshot.exists else {}
        if only_if_timezone_missing and current.get('time_zone'):
            return False
        payload = {**daily_summary_schedule_defaults(current), **patch}
        if not payload:
            return False
        if snapshot.exists:
            transaction.update(user_ref, payload)
        else:
            transaction.create(user_ref, payload)
        return True

    return bool(
        run_with_transaction_contention_retry(client.transaction, update, operation_name='notification_schedule_update')
    )


def get_daily_summary_hour_local(uid: str) -> int | None:
    """Get user's preferred daily summary hour in local time. Returns None if not set."""
    user_ref = db.collection('users').document(uid).get()
    if getattr(user_ref, "exists", False):
        user_data = _typed_doc(user_ref)
        value = user_data.get('daily_summary_hour_local')
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    return None


def set_daily_summary_hour_local(uid: str, hour_local: int, *, firestore_client: Any = None) -> bool:
    """
    Set user's preferred daily summary hour in local time.

    Args:
        uid: User ID
        hour_local: Hour in local timezone (0-23)

    Returns:
        True if successful
    """
    if not (0 <= hour_local <= 23):
        raise ValueError(f"Invalid hour: {hour_local}. Must be 0-23.")

    return _update_summary_schedule(uid, {'daily_summary_hour_local': hour_local}, firestore_client=firestore_client)


def get_daily_summary_enabled(uid: str) -> bool:
    """Check if daily summary is enabled for user. Enabled by default."""
    user_ref = db.collection('users').document(uid).get()
    if getattr(user_ref, "exists", False):
        user_data = _typed_doc(user_ref)
        return DEFAULT_DAILY_SUMMARY_ENABLED if (val := user_data.get('daily_summary_enabled')) is None else bool(val)
    return True


def set_daily_summary_enabled(uid: str, enabled: bool, *, firestore_client: Any = None) -> bool:
    """Enable or disable daily summary for user."""
    return _update_summary_schedule(uid, {'daily_summary_enabled': enabled}, firestore_client=firestore_client)


# **************************************
# *** Mentor Notification Frequency ***
# **************************************

# Default: 0 (disabled by default, user must explicitly enable)
# Range: 0-5 where 0=disabled, 1=most selective, 5=most proactive
DEFAULT_MENTOR_NOTIFICATION_FREQUENCY = 0


def get_mentor_notification_frequency(uid: str) -> int:
    """
    Get user's mentor notification frequency preference.
    Returns 0-5 where:
    - 0 = disabled
    - 1 = ultra selective (least frequent)
    - 3 = balanced (default)
    - 5 = very proactive (most frequent)

    Uses in-memory cache (30s TTL) + field projection to avoid reading the full
    user doc every 1s per stream. (#5439 sub-task 2)
    """
    cache = get_memory_cache()

    def fetch() -> int:
        doc = db.collection('users').document(uid).get(field_paths=['mentor_notification_frequency'])
        if getattr(doc, "exists", False):
            data = _typed_doc(doc)
            value = data.get('mentor_notification_frequency', DEFAULT_MENTOR_NOTIFICATION_FREQUENCY)
            return int(value) if isinstance(value, (int, float)) else DEFAULT_MENTOR_NOTIFICATION_FREQUENCY
        return DEFAULT_MENTOR_NOTIFICATION_FREQUENCY

    return cache.get_or_fetch(f"mentor_frequency:{uid}", fetch, ttl=30)


def set_mentor_notification_frequency(uid: str, frequency: int) -> bool:
    """
    Set user's mentor notification frequency preference.

    Args:
        uid: User ID
        frequency: Notification frequency (0-5)

    Returns:
        True if successful

    Raises:
        ValueError if frequency is not in valid range
    """
    if not (0 <= frequency <= 5):
        raise ValueError(f"Invalid frequency: {frequency}. Must be 0-5.")

    merge_user_row(uid, {'mentor_notification_frequency': frequency}, client=db)
    # Invalidate local cache so this instance sees the update immediately
    get_memory_cache().delete(f"mentor_frequency:{uid}")
    return True


def get_all_tokens(uid: str, *, legacy_token: Optional[str] = None, user_document_loaded: bool = False) -> list[str]:
    """Get device and legacy tokens; reuse a selected owner document when supplied.

    ``user_document_loaded`` distinguishes an absent legacy field from an unread
    owner, so even tokenless selected owners avoid another parent-document read.
    """
    tokens: List[str] = []

    # Get tokens from new subcollection
    token_docs = db.collection('users').document(uid).collection('fcm_tokens').stream()
    for doc in token_docs:
        token_data = _typed_doc(doc)
        token_value = token_data.get('token')
        if token_value:
            tokens.append(str(token_value))

    # Get legacy token from main user document (backward compatibility)
    if not user_document_loaded:
        user_ref = db.collection('users').document(uid).get()
        if getattr(user_ref, "exists", False):
            user_data = _typed_doc(user_ref)
            legacy_value = user_data.get('fcm_token')
            legacy_token = str(legacy_value) if legacy_value else None
    tokens = list(dict.fromkeys(tokens))
    if legacy_token and legacy_token not in tokens:
        tokens.append(legacy_token)

    return tokens


def remove_invalid_token(token: str) -> None:
    """Remove invalid token using collection group query (rare operation)"""
    # Query across ALL users' fcm_tokens subcollections
    query = db.collection_group('fcm_tokens').where(filter=FieldFilter('token', '==', token)).limit(1)

    for doc in query.stream():
        doc.reference.delete()
        return


def remove_bulk_tokens(refused: Mapping[str, str]) -> int:
    """Remove tokens FCM refused, given with its error code. Returns how many were removed.

    A token its account registered within FRESH_TOKEN_GRACE survives "not registered":
    FCM may not know it yet, and a dead one is removed by a later send.
    """
    if not refused:
        return 0

    tokens = list(refused)
    removed = 0
    fresh_since = datetime.now(timezone.utc) - FRESH_TOKEN_GRACE

    # Firestore IN queries support up to 30 items
    chunk_size = 30
    token_chunks = [tokens[i : i + chunk_size] for i in range(0, len(tokens), chunk_size)]

    for chunk in token_chunks:
        # Query for all tokens in this chunk at once
        query = db.collection_group('fcm_tokens').where(filter=FieldFilter('token', 'in', chunk))

        # Batch delete for efficiency
        batch = db.batch()
        count = 0

        for doc in query.stream():
            data = _typed_doc(doc)
            token_val = data.get('token')
            if not isinstance(token_val, str) or not token_val or token_val not in refused:
                continue
            created_at = data.get('created_at')
            if isinstance(created_at, _dt.datetime) and created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if (
                refused[token_val] in _NOT_REGISTERED_CODES
                and isinstance(created_at, _dt.datetime)
                and created_at > fresh_since
            ):
                platform = doc.id.split('_', 1)[0]
                logger.warning('fresh push token kept platform=%s', platform if platform in _PLATFORMS else 'other')
                continue
            batch.delete(doc.reference)
            count += 1
            removed += 1

            # Firestore batch limit is 500 operations
            if count >= 500:
                batch.commit()
                batch = db.batch()
                count = 0

        if count:
            batch.commit()

        # The legacy field has no registration timestamp. Clear each profile under the
        # account-deletion fence and re-check the stored value so a rotated token is kept.
        users = db.collection('users').where(filter=FieldFilter('fcm_token', 'in', chunk))
        for doc in users.stream():
            legacy = _typed_doc(doc).get('fcm_token')
            if not isinstance(legacy, str) or not legacy or legacy not in refused:
                continue
            uid = getattr(doc, 'id', None) or getattr(getattr(doc, 'reference', None), 'id', None)
            if not isinstance(uid, str) or not uid:
                continue
            if _clear_legacy_token(uid, legacy):
                removed += 1

    return removed


def _fcm_token_doc_owner(doc_ref: Any) -> Optional[str]:
    path = getattr(doc_ref, 'path', None)
    if isinstance(path, tuple) and len(path) >= 4 and path[0] == 'users' and path[2] == 'fcm_tokens':
        return str(path[1])
    if isinstance(path, str):
        parts = path.split('/')
        if len(parts) >= 4 and parts[0] == 'users' and parts[2] == 'fcm_tokens':
            return parts[1]
    parent = getattr(doc_ref, 'parent', None)
    grandparent = getattr(parent, 'parent', None)
    owner_id = getattr(grandparent, 'id', None)
    return str(owner_id) if isinstance(owner_id, str) and owner_id else None


def _mark_takeover_cleaned(uid: str, token_ref: Any, expected_token: str, *, client: Any) -> None:
    @firestore.transactional
    def write(transaction):
        require_active_account(transaction, client, uid)
        snapshot = token_ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return
        if _typed_doc(snapshot).get('token') != expected_token:
            return
        transaction.set(token_ref, {'takeover_cleaned': True}, merge=True)

    run_transactional(client, write, transient=True)


def _delete_fcm_token_doc(target_uid: str, doc_ref: Any, expected_token: str, *, client: Any) -> bool:
    deleted = False

    @firestore.transactional
    def write(transaction):
        nonlocal deleted
        deleted = False
        require_active_account(transaction, client, target_uid)
        snapshot = doc_ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return
        if _typed_doc(snapshot).get('token') != expected_token:
            return
        transaction.delete(doc_ref)
        deleted = True

    try:
        run_transactional(client, write, transient=True)
    except (AccountUnavailable, FailedPrecondition, NotFound):
        return False
    return deleted


def _clear_legacy_token(uid: str, expected_token: str, *, client: Any = None) -> bool:
    client = client if client is not None else db
    ref = client.collection('users').document(uid)
    cleared = False

    @firestore.transactional
    def write(transaction):
        nonlocal cleared
        cleared = False
        require_active_account(transaction, client, uid)
        snapshot = ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return
        if _typed_doc(snapshot).get('fcm_token') != expected_token:
            return
        transaction.update(ref, {'fcm_token': DELETE_FIELD})
        cleared = True

    try:
        run_transactional(client, write, transient=True)
    except (AccountUnavailable, FailedPrecondition, NotFound):
        return False
    return cleared


def get_users_token_in_timezones(timezones: list[str]) -> List[str]:
    return _get_users_in_timezones(timezones, 'fcm_token')


def get_users_id_in_timezones(timezones: list[str]) -> List[Union[str, Tuple[str, List[str], Any]]]:
    return _get_users_in_timezones(timezones, 'id')


def get_users_for_daily_summary_indexed(
    timezones: list[str], target_local_hour: int, *, firestore_client: Any = None
) -> List[Tuple[str, DeferredTokens, Any]]:
    """Read only due owners using the existing schedule index.

    The token slot carries the already-selected legacy token. The sender
    resolves device tokens only before it creates a recap; existing, locked, dormant and
    budget-deferred owners cost no FCM-token reads. Tokenless owners still get
    their durable recap. Query errors propagate to the cohort coordinator so
    it checkpoints the failed chunk instead of declaring a partial pass done.
    """
    if not timezones:
        return []

    client = firestore_client if firestore_client is not None else get_firestore_client()
    users: List[Tuple[str, DeferredTokens, Any]] = []
    query_count = 0
    complete = False
    try:
        for offset in range(0, len(timezones), 30):
            query_count += 1
            query = DAILY_SUMMARY_RECIPIENTS_QUERY.build(
                client.collection('users'),
                {'enabled': True, 'hour_local': target_local_hour, 'time_zones': timezones[offset : offset + 30]},
                field_filter_factory=FieldFilter,
            )
            for user_doc in query.stream():
                uid = str(user_doc.id)
                if account_deletion_blocks_user_work(uid):
                    continue
                user_data = _typed_doc(user_doc)
                legacy_value = user_data.get('fcm_token')
                users.append(
                    (
                        uid,
                        DeferredTokens(str(legacy_value) if legacy_value else None),
                        user_data.get('time_zone'),
                    )
                )
        complete = True
        return users
    finally:
        # Returned-document reads, not all billed Firestore operations: empty
        # queries and generation reads are accounted separately by the platform.
        logger.info(
            'daily_summary_recipient_reads user_docs_read=%d token_docs_read=0 queries=%d complete=%s',
            len(users),
            query_count,
            complete,
        )


def _daily_summary_recipient(user_doc: Any) -> Optional[Tuple[str, DeferredTokens, Any]]:
    uid = str(user_doc.id)
    if account_deletion_blocks_user_work(uid):
        return None
    user_data = _typed_doc(user_doc)
    legacy_value = user_data.get('fcm_token')
    return uid, DeferredTokens(str(legacy_value) if legacy_value else None), user_data.get('time_zone')


def get_daily_summary_recipients_page(
    timezones: list[str], target_local_hour: int, start_uid: Optional[str], limit: int, *, firestore_client: Any = None
) -> Tuple[List[Tuple[str, DeferredTokens, Any]], Optional[str]]:
    """One uid-ordered page of a partition (at most 30 zones), from ``start_uid`` inclusive.

    Returns ``(rows, next_uid)``: ``next_uid`` is the first uid of the next page, read as one
    extra document, or None once the partition is walked. Same index as the full read.
    """
    if not timezones or len(timezones) > 30:
        raise ValueError('daily summary page needs 1-30 time zones')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = DAILY_SUMMARY_RECIPIENTS_QUERY.build(
        client.collection('users'),
        {'enabled': True, 'hour_local': target_local_hour, 'time_zones': timezones},
        field_filter_factory=FieldFilter,
    ).order_by('__name__')
    if start_uid:
        query = query.start_at({'__name__': start_uid})
    docs = list(query.limit(limit + 1).stream())
    next_uid = str(docs[limit].id) if len(docs) > limit else None
    rows = [row for row in map(_daily_summary_recipient, docs[:limit]) if row is not None]
    logger.info('daily_summary_recipient_reads user_docs_read=%d token_docs_read=0 queries=1 paged=true', len(docs))
    return rows, next_uid


def get_daily_summary_recipients_by_uid(
    uids: list[str], timezones: list[str], target_local_hour: int, *, firestore_client: Any = None
) -> List[Tuple[str, DeferredTokens, Any]]:
    """Owed retries by id; a recipient who opted out or left the partition is no longer due."""
    if not uids:
        return []
    client = firestore_client if firestore_client is not None else get_firestore_client()
    users = client.collection('users')
    rows = []
    for doc in client.get_all([users.document(uid) for uid in uids]):
        data = _typed_doc(doc) if doc.exists else {}
        if (
            data.get('daily_summary_enabled') is True
            and data.get('daily_summary_hour_local') == target_local_hour
            and data.get('time_zone') in timezones
        ):
            row = _daily_summary_recipient(doc)
            if row is not None:
                rows.append(row)
    return sorted(rows, key=lambda row: row[0])


# The silent-device push (utils/other/silent_device_push.py). Its reads are served by automatic
# single-field indexes, and none of them writes.
# ``language``: the account's language, for a push whose rule carries text in it.
_SILENT_DEVICE_USER_FIELDS = ['subscription', 'time_zone', 'notifications_enabled', 'fcm_token', 'language']

# Conversation sources an Omi pendant writes ('friend' is its earlier name).
OMI_DEVICE_SOURCES = ('omi', 'friend')
# The phone app names its platform on every capture it relays. A client that names no source is
# tagged ``omi`` by default, so the source alone proves no pendant; the phone app saying so does.
PHONE_APP_PLATFORMS = ('ios', 'android')
# A card cut from more recordings than this is not proven at all: one read per recording, per account.
MAX_PROVEN_RECORDINGS = 8


class NewestConversation(NamedTuple):
    """What the silent-device push reads off an account's newest conversation."""

    last_activity_at: datetime  # its end when stored, else its start
    source: Optional[str]
    client_platform: Optional[str]
    recording_ids: Tuple[str, ...]  # the recordings a server-cut conversation came from; empty when too many


class DatedConversation(NamedTuple):
    """One conversation as the first-week silence push reads it: its start and what ``NewestConversation`` holds."""

    created_at: datetime
    last_activity_at: datetime
    source: Optional[str]
    client_platform: Optional[str]
    recording_ids: Tuple[str, ...]


def get_paid_plan_users(limit: int, *, firestore_client: Any = None) -> List[Tuple[str, Dict[str, Any]]]:
    """Up to ``limit`` accounts whose stored plan is a paid one, as ``(uid, fields)``.

    A past_due or fully cancelled subscription is stored as Basic (utils/subscription_state_machine.py),
    so those accounts are not read at all.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = (
        client.collection('users')
        .where(filter=FieldFilter('subscription.plan', 'in', sorted(PAID_PLAN_IDS)))
        .limit(limit)
        .select(_SILENT_DEVICE_USER_FIELDS)
    )
    return [(str(doc.id), _typed_doc(doc)) for doc in query.stream()]


def get_silent_device_user(uid: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    """One account's fields as ``get_paid_plan_users`` reads them, fresh; None when it is gone."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    doc = client.collection('users').document(uid).get(field_paths=_SILENT_DEVICE_USER_FIELDS)
    return _typed_doc(doc) if doc.exists else None


_CONVERSATION_MARK_FIELDS = [
    'created_at',
    'finished_at',
    'recorded_end',
    'source',
    'client_platform',
    'recording_pieces',
    'v3_recording_ids',
    'pre_pairing_quarantined',
    'home_hidden_reason',
]


def _newest_conversation(fields: Dict[str, Any]) -> Optional[NewestConversation]:
    """One conversation row as the silence pushes read it; None when it has no creation time."""
    if is_pre_pairing_quarantined(fields):
        return None
    created_at = fields.get('created_at')
    if not isinstance(created_at, datetime):
        return None
    ends = [fields.get(name) for name in ('finished_at', 'recorded_end')]
    source, platform, pieces = fields.get('source'), fields.get('client_platform'), fields.get('recording_pieces')
    # Every recording the card was cut from: the ones that gave it words (``v3_recording_ids``;
    # a capture can give words and no audio piece) and the ones that gave it audio. Not the last
    # in a list: neither list is in time order.
    worded = fields.get('v3_recording_ids')
    named = list(worded) if isinstance(worded, list) else []
    named += [
        piece.get('recording_id') for piece in (pieces if isinstance(pieces, list) else ()) if isinstance(piece, dict)
    ]
    recording_ids = tuple(dict.fromkeys(rid for rid in named if isinstance(rid, str) and rid))
    return NewestConversation(
        last_activity_at=max([created_at] + [end for end in ends if isinstance(end, datetime)]),
        source=source if isinstance(source, str) else None,
        client_platform=platform if isinstance(platform, str) else None,
        recording_ids=recording_ids if len(recording_ids) <= MAX_PROVEN_RECORDINGS else (),
    )


def get_conversations_from(
    uid: str, since: Optional[datetime], limit: int, *, firestore_client: Any = None
) -> List[DatedConversation]:
    """Up to ``limit`` of the account's conversations of any source created at or after ``since``
    (from its first when None), oldest first. Read by the first-week silence push
    (utils/other/first_week_silence_push.py); served by the automatic single-field index."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = client.collection('users').document(uid).collection('conversations')
    if since is not None:
        query = query.where(filter=FieldFilter('created_at', '>=', since))
    query = query.order_by('created_at').limit(limit).select(_CONVERSATION_MARK_FIELDS)
    rows: List[DatedConversation] = []
    for doc in query.stream():
        fields = _typed_doc(doc)
        seen = _newest_conversation(fields)
        if seen is not None:
            rows.append(DatedConversation(fields['created_at'], *seen))
    return rows


class SeenConversation(NamedTuple):
    """One conversation row as the silence pushes' outcomes read it."""

    created_at: datetime
    source: Optional[str]
    # Shown in the app's list (``is_visible_conversation``): not a v3 recording row, discarded,
    # deleted, failed or a settling fragment.
    visible: bool


def iter_conversations_seen(
    uid: str, since: datetime, until: datetime, limit: int, *, firestore_client: Any = None
) -> Iterator[SeenConversation]:
    """Up to ``limit`` of the account's conversations of any source created in ``[since, until)``,
    oldest first, read lazily: a caller that stops early reads no further page. Rows are read whole
    (a read is billed per document, not per field) so ``is_visible_conversation`` sees every field
    it decides on. Served by the automatic single-field index."""
    from .conversations import is_visible_conversation

    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('created_at', '>=', since))
        .where(filter=FieldFilter('created_at', '<', until))
        .order_by('created_at')
        .limit(limit)
    )
    for doc in query.stream():
        fields = _typed_doc(doc)
        created_at, source = fields.get('created_at'), fields.get('source')
        if isinstance(created_at, datetime):
            yield SeenConversation(
                created_at, source if isinstance(source, str) else None, is_visible_conversation(fields)
            )


def get_newest_conversation(uid: str, *, firestore_client: Any = None) -> Optional[NewestConversation]:
    """The account's newest conversation of any source; None when it has none with a creation time."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .limit(1)
        .select(_CONVERSATION_MARK_FIELDS)
    )
    for doc in query.stream():
        return _newest_conversation(_typed_doc(doc))
    return None


def recording_relayed_by_phone_app(uid: str, recording_id: Optional[str], *, firestore_client: Any = None) -> bool:
    """Whether the phone app relayed this recording and named it an Omi pendant's.

    The proof behind a conversation the server cut from uploaded audio, which carries no platform
    itself. The server keeps no pairing record, so this is as close as it gets to a paired Omi.
    """
    if not recording_id:
        return False
    client = firestore_client if firestore_client is not None else get_firestore_client()
    doc = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .document(recording_id)
        .get(field_paths=['source', 'client_platform'])
    )
    fields = _typed_doc(doc) if doc.exists else {}
    return fields.get('source') in OMI_DEVICE_SOURCES and fields.get('client_platform') in PHONE_APP_PLATFORMS


# Rows each capture read looks at, newest first. A read that comes back full with no sign of
# capture shows nothing: it says nothing about the rows it did not read.
CAPTURE_LEDGER_ROWS = 20
CAPTURE_SESSION_ROWS = 5
# Upload ledger states whose audio is still on its way to a conversation (database/sync_ledger.py).
# A retryable, cancelled or completed upload is not waiting on anything.
UNFINISHED_UPLOAD_STATUSES = ('processing', 'held', 'partial')
# A capture socket's lease runs this long past its last audio (database/recording_sessions.py
# RECORDING_SESSION_LEASE_DURATION; a test pins the two).
CAPTURE_SESSION_LEASE = timedelta(minutes=5)
_CAPTURE_LEDGER_FIELDS = ['created_at', 'status', 'result.new_memories', 'result.updated_memories']


def _upload_made_conversation(row: Mapping[str, Any]) -> bool:
    """A completed upload that created or extended a conversation."""
    result = row.get('result')
    return (
        row.get('status') == 'completed'
        and isinstance(result, Mapping)
        and bool(result.get('new_memories') or result.get('updated_memories'))
    )


def capture_since(
    uid: str, silent_since: datetime, day_ago: datetime, now: datetime, *, firestore_client: Any = None
) -> Optional[str]:
    """Which server record shows the account captured audio though no conversation came of it; None when none does.

    ``upload_arrived``: an offline upload reached the server in ``[day_ago, now)`` and no
    conversation came of it (anything but a completed upload that created or extended one).
    ``upload_unfinished``: an upload that reached the server in ``[silent_since, day_ago)`` is still
    processing, held or partial. ``listen_session``: a capture socket had audio in ``[day_ago, now)``
    and its conversation row was not kept. Neither record names the device, so a phone-microphone
    capture counts too. Each read looks at a few rows, newest first.
    """
    from utils.sync.stage import collection_name

    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    ledger = user.collection(collection_name('sync_content_ledger'))
    arrivals = (
        ledger.where(filter=FieldFilter('created_at', '>=', day_ago))
        .where(filter=FieldFilter('created_at', '<', now))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .limit(CAPTURE_LEDGER_ROWS)
        .select(_CAPTURE_LEDGER_FIELDS)
    )
    if any(not _upload_made_conversation(_typed_doc(doc)) for doc in arrivals.stream()):
        return 'upload_arrived'
    if silent_since < day_ago:
        earlier = (
            ledger.where(filter=FieldFilter('created_at', '>=', silent_since))
            .where(filter=FieldFilter('created_at', '<', day_ago))
            .order_by('created_at', direction=firestore.Query.DESCENDING)
            .limit(CAPTURE_LEDGER_ROWS)
            .select(['status'])
        )
        if any(_typed_doc(doc).get('status') in UNFINISHED_UPLOAD_STATUSES for doc in earlier.stream()):
            return 'upload_unfinished'
    # The lease is renewed on audio (at most once a minute), so a socket resumed under an older
    # session is read too, not only one opened in the window.
    sessions = (
        user.collection('recording_sessions')
        .where(filter=FieldFilter('lease_expires_at', '>=', day_ago + CAPTURE_SESSION_LEASE))
        .where(filter=FieldFilter('lease_expires_at', '<', now + CAPTURE_SESSION_LEASE))
        .order_by('lease_expires_at', direction=firestore.Query.DESCENDING)
        .limit(CAPTURE_SESSION_ROWS)
        .select(['conversation_id'])
    )
    conversation_ids = [
        str(conversation_id)
        for conversation_id in (_typed_doc(doc).get('conversation_id') for doc in sessions.stream())
        if conversation_id
    ]
    if conversation_ids:
        conversations = user.collection('conversations')
        refs = [conversations.document(conversation_id) for conversation_id in conversation_ids]
        # A kept row is one the silence check reads itself: a pendant's ended in the window makes
        # the account not silent, and another source's is no pendant capture.
        kept = {str(doc.id) for doc in client.get_all(refs, field_paths=['created_at']) if doc.exists}
        if any(conversation_id not in kept for conversation_id in conversation_ids):
            return 'listen_session'
    return None


def _get_users_in_timezones(timezones: list[str], filter: str) -> List[Any]:
    """Query main user documents by timezone, then get tokens from subcollection and legacy field"""
    users: List[Any] = []

    # 'Where in' query only supports 30 or fewer items in list so we split in chunks
    timezone_chunks = [timezones[i : i + 30] for i in range(0, len(timezones), 30)]

    for chunk in timezone_chunks:
        chunk_users: List[Any] = []
        try:
            # Query main user documents by time_zone
            query = db.collection('users').where(filter=FieldFilter('time_zone', 'in', chunk))

            for user_doc in query.stream():
                uid = str(user_doc.id)
                if account_deletion_blocks_user_work(uid):
                    continue
                user_data = _typed_doc(user_doc)

                # Collect tokens from subcollection
                tokens: List[str] = []
                token_docs = db.collection('users').document(uid).collection('fcm_tokens').stream()
                for token_doc in token_docs:
                    token_data = _typed_doc(token_doc)
                    token_value = token_data.get('token')
                    if token_value:
                        tokens.append(str(token_value))

                # Add legacy token if exists and not already in list
                legacy_token = user_data.get('fcm_token')
                if legacy_token and legacy_token not in tokens:
                    tokens.append(str(legacy_token))

                # Skip users with no tokens
                if not tokens:
                    continue

                if filter == 'fcm_token':
                    # Return flat list of tokens
                    chunk_users.extend(tokens)
                else:
                    # Return list of (uid, [tokens], time_zone) tuples
                    time_zone = user_data.get('time_zone')
                    chunk_users.append((uid, tokens, time_zone))

        except Exception as e:
            logger.error(f"Error querying chunk {chunk}: {e}")
        users.extend(chunk_users)

    return users

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, cast

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud.firestore_v1.base_query import BaseCompositeFilter, FieldFilter
from google.cloud.firestore_v1.field_path import FieldPath
from google.cloud import firestore
from google.cloud.firestore import ArrayUnion, ArrayRemove, transactional


from pydantic import TypeAdapter, ValidationError

from models.app import (
    App,
    ChatTool,
    UsageHistoryType,
    has_mcp_integration,
    is_persona,
    redact_app_credentials,
    sent_app_fields,
)
from .app_subscription_stops import (
    DELETED,
    REJECTED,
    new_order,
    offered_again,
    order_offered_again,
    sold_subscriptions,
    stop_ref,
)
from .cache import get_memory_cache, get_pubsub_manager
from .apps_catalog_cache import (
    delete_public_approved_apps_cache,
    get_public_approved_apps_cache,
    set_public_approved_apps_cache,
)
from .redis_db import (
    POPULAR_APPS_CACHE_KEY as POPULAR_APPS_CACHE_KEY,
    PUBLIC_APPROVED_APPS_CACHE_KEY as PUBLIC_APPROVED_APPS_CACHE_KEY,
    claim_username_latch,
    delete_generic_cache,
)
from database.account_deletion_marker import (
    ACCOUNT_DELETION_COLLECTION,
    account_deletion_blocks_user_work,
    account_deletion_firestore_client,
)
from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
from ._client import data_plane_db, db, get_data_plane_firestore_client, get_firestore_client
import json
import logging
import math
import time

logger = logging.getLogger(__name__)

# BaseCompositeFilter expects Operator enum but accepts 'AND' string at runtime.
# Typed as Any to satisfy pyright without importing StructuredQuery (which fails
# on some google-cloud-firestore versions).
_AND_OP: Any = 'AND'


def _typed_doc(doc: Any) -> Dict[str, Any]:
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}


def is_creator_deletion_blocked_for_write(
    creator_uid: object,
    *,
    client: Any,
    transaction: Any = None,
) -> bool:
    """Return True when ``creator_uid`` has a blocking deletion marker on the data plane.

    Reads ``account_deletions/{creator_uid}`` atomically inside ``transaction`` when ``client``
    is on the same Firestore plane as the deletion authority (or is an injected test fake), and
    reads fresh from ``account_deletion_firestore_client()`` on split-plane deployments so a
    compute-plane default can never miss a data-plane deletion marker.
    """
    if not isinstance(creator_uid, str) or not creator_uid.strip():
        return False
    if client is data_plane_db or type(client) is type(data_plane_db):
        raw_client: Any = get_data_plane_firestore_client()
    elif client is db or type(client) is type(db):
        raw_client = get_firestore_client()
    else:
        raw_client = client
    marker_client = account_deletion_firestore_client() if isinstance(raw_client, firestore.Client) else raw_client
    if marker_client is raw_client:
        ref = raw_client.collection(ACCOUNT_DELETION_COLLECTION).document(creator_uid)
        snap = ref.get(transaction=transaction) if transaction is not None else ref.get()
        exists = getattr(snap, 'exists', False) is True
        raw: object = snap.to_dict() if exists else None
        marker_data = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        wipe_status = normalize_account_deletion_status(
            marker_exists=exists,
            raw_status=marker_data.get('wipe_status'),
        )
        return account_deletion_blocks_access(wipe_status)
    return bool(account_deletion_blocks_user_work(creator_uid, firestore_client=marker_client, fresh=True))


def _first_active_persona_doc(docs: Any, *, include_id: bool = False) -> Optional[Dict[str, Any]]:
    """Return the first persona doc whose creator is not blocked by an account-deletion marker.

    Preserved personas of deleted creators stay in ``plugins_data``; scanning a small bounded
    page avoids older preserved ULIDs permanently shadowing a reclaimed username/handle.
    Fails closed (returns None) if deletion authority is unavailable.
    """
    for doc in docs or ():
        raw: object = doc.to_dict()
        if not isinstance(raw, dict):
            continue
        data = cast(Dict[str, Any], raw)
        creator_uid = data.get('uid')
        if isinstance(creator_uid, str) and creator_uid.strip():
            try:
                if account_deletion_blocks_user_work(creator_uid):
                    continue
            except Exception:
                logger.warning('persona lookup hidden because deletion authority is unavailable')
                return None
        return {**data, 'id': doc.id} if include_id else data
    return None


# *****************************
# ********** CRUD *************
# *****************************

apps_collection = 'plugins_data'
app_analytics_collection = 'plugins'
testers_collection = 'testers'
APP_SUBSCRIPTION_IDS_FIELD = 'paid_app_subscription_ids'
APP_SUBSCRIPTION_ASKS_FIELD = 'app_subscription_asked_at'
_FIRESTORE_IN_LIMIT = 30


def record_paid_app_subscription_id(uid: str, app_id: str, subscription_id: str) -> None:
    """Persist each acknowledged checkout without overwriting earlier purchases or recreating a deleted user."""
    field = FieldPath(APP_SUBSCRIPTION_IDS_FIELD, app_id).to_api_repr()
    get_firestore_client().collection('users').document(uid).update({field: ArrayUnion([subscription_id])})


def get_paid_app_subscription_ids(uid: str, app_id: str) -> list[str]:
    field = FieldPath(APP_SUBSCRIPTION_IDS_FIELD, app_id).to_api_repr()
    snapshot = get_firestore_client().collection('users').document(uid).get(field_paths=[field])
    app_ids = (_typed_doc(snapshot).get(APP_SUBSCRIPTION_IDS_FIELD) or {}).get(app_id) or []
    return [subscription_id for subscription_id in app_ids if isinstance(subscription_id, str) and subscription_id]


def get_all_paid_app_subscription_ids(uid: str) -> dict[str, list[str]]:
    """Every checkout receipt of this person, by app."""
    snapshot = get_firestore_client().collection('users').document(uid).get(field_paths=[APP_SUBSCRIPTION_IDS_FIELD])
    receipts = _typed_doc(snapshot).get(APP_SUBSCRIPTION_IDS_FIELD) or {}
    return {app_id: [i for i in ids if isinstance(i, str) and i] for app_id, ids in receipts.items()}


def record_app_subscription_ask(uid: str, app_id: str) -> None:
    """Remember that this person looked for the app's billing: they may have wanted it to end."""
    field = FieldPath(APP_SUBSCRIPTION_ASKS_FIELD, app_id).to_api_repr()
    try:
        get_firestore_client().collection('users').document(uid).update({field: datetime.now(timezone.utc)})
    except NotFound:
        logger.warning('app subscription ask not recorded: no user record')


def asked_about_app_subscription(uid: str, app_id: str, since: datetime) -> bool:
    """Whether they did since then. A missing record counts as yes: nobody can tell. A failed read raises."""
    field = FieldPath(APP_SUBSCRIPTION_ASKS_FIELD, app_id).to_api_repr()
    snapshot = get_firestore_client().collection('users').document(uid).get(field_paths=[field])
    if not snapshot.exists:
        return True
    asked_at = (_typed_doc(snapshot).get(APP_SUBSCRIPTION_ASKS_FIELD) or {}).get(app_id)
    return asked_at is not None and asked_at >= since


def get_app_by_id_db(app_id: str) -> Optional[Dict[str, Any]]:
    app_ref = db.collection(apps_collection).document(app_id)
    doc = app_ref.get()
    if doc.exists:
        raw: object = doc.to_dict()
        return cast(Dict[str, Any], raw) if isinstance(raw, dict) else None
    return None


def get_audio_apps_count(app_ids: List[str]) -> int:
    if not app_ids or len(app_ids) == 0:
        return 0
    filters = [FieldFilter('id', 'in', app_ids), FieldFilter('external_integration.triggers_on', '==', 'audio_bytes')]
    apps_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).count().get()
    return apps_ref[0][0].value


def get_private_apps_db(uid: str) -> List[Dict[str, Any]]:
    filters = [FieldFilter('uid', '==', uid), FieldFilter('private', '==', True)]
    private_apps = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).stream()
    return [_typed_doc(doc) for doc in private_apps]


# This returns public unapproved apps of all users
def get_unapproved_public_apps_db(*, review_versions: bool = False) -> List[Dict[str, Any]]:
    filters = [FieldFilter('approved', '==', False), FieldFilter('private', '==', False)]
    public_apps = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).stream()
    if review_versions:
        return [
            {
                **_typed_doc(doc),
                'id': doc.id,
                'review_version': doc.update_time.rfc3339() if doc.update_time else None,
            }
            for doc in public_apps
        ]
    return [_typed_doc(doc) for doc in public_apps]


def get_public_approved_apps_db() -> List[Dict[str, Any]]:
    filters = [FieldFilter('approved', '==', True), FieldFilter('private', '==', False)]
    public_apps = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).stream()
    return [_typed_doc(doc) for doc in public_apps]


# Redis and process lifetimes of the shared approved+public catalog. The process copy is invalidated
# across instances over pub/sub (`database.cache` subscribes to `PUBLIC_APPROVED_APPS_CACHE_KEY*`),
# so its TTL only bounds staleness when an invalidation message is lost.
PUBLIC_APPROVED_APPS_REDIS_TTL_SECONDS = 60 * 10
PUBLIC_APPROVED_APPS_MEMORY_TTL_SECONDS = 60 * 10
PUBLIC_APPROVED_APPS_REVIEW_KEYS = tuple(f'{PUBLIC_APPROVED_APPS_CACHE_KEY}:reviews={n}' for n in (0, 1))


def _fetch_public_approved_apps() -> List[Dict[str, Any]]:
    cached = get_public_approved_apps_cache()
    if cached:
        logger.info('get_public_approved_apps_data from Redis cache')
        return [redact_app_credentials(app) for app in cached]
    logger.info('get_public_approved_apps_data from db')
    reduced = [App.reduce_dict(app) for app in get_public_approved_apps_db()]
    set_public_approved_apps_cache(reduced, PUBLIC_APPROVED_APPS_REDIS_TTL_SECONDS)
    return reduced


def get_public_approved_apps_cached_db() -> List[Dict[str, Any]]:
    """The approved+public app set (reduced, credential-redacted records) through the shared caches.

    One process-wide copy (singleflight, `PUBLIC_APPROVED_APPS_MEMORY_TTL_SECONDS`) in front of one
    compressed Redis copy (`PUBLIC_APPROVED_APPS_REDIS_TTL_SECONDS`) in front of Firestore. The
    marketplace list builders in `utils.apps` and `search_apps_db` all read this one entry, so no
    reader can serve a staler view than the list the user just came from.

    The returned list and its records are shared by every caller in the process: copy a record
    before changing it.
    """
    apps = get_memory_cache().get_or_fetch(
        PUBLIC_APPROVED_APPS_CACHE_KEY, _fetch_public_approved_apps, ttl=PUBLIC_APPROVED_APPS_MEMORY_TTL_SECONDS
    )
    return cast(List[Dict[str, Any]], apps or [])


def invalidate_public_approved_apps_cache() -> None:
    """Drop the catalog and the list views built from it here, in Redis, and on every other instance."""
    keys = [PUBLIC_APPROVED_APPS_CACHE_KEY, *PUBLIC_APPROVED_APPS_REVIEW_KEYS]
    memory_cache = get_memory_cache()
    for key in keys:
        memory_cache.delete(key)
    delete_public_approved_apps_cache()
    get_pubsub_manager().publish_invalidation(keys)


def invalidate_popular_apps_cache_db() -> None:
    """Drop the popular apps catalog cache here, in Redis, and on every other instance."""
    get_memory_cache().delete(POPULAR_APPS_CACHE_KEY)
    delete_generic_cache(POPULAR_APPS_CACHE_KEY)
    get_pubsub_manager().publish_invalidation([POPULAR_APPS_CACHE_KEY])


def get_popular_apps_db() -> List[Dict[str, Any]]:
    filters = [FieldFilter('approved', '==', True), FieldFilter('is_popular', '==', True)]
    popular_apps = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).stream()
    # Filtered here rather than in the query so no new composite index is needed.
    return [app for app in map(_typed_doc, popular_apps) if is_listable_popular_app(app)]


def is_listable_popular_app(app: Dict[str, Any]) -> bool:
    return not (app.get('private') or app.get('disabled'))


def set_app_popular_db(app_id: str, popular: bool) -> None:
    app_ref = db.collection(apps_collection).document(app_id)
    app_ref.set({'is_popular': popular}, merge=True)


def set_app_popular_if_active_db(app_id: str, popular: bool, *, firestore_client: Any = None) -> bool:
    """Atomically set ``is_popular`` unless the app's creator is blocked by a deletion marker."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    app_ref = client.collection(apps_collection).document(app_id)

    @transactional
    def _set(tx: Any) -> bool:
        snapshot = app_ref.get(transaction=tx)
        if snapshot.exists:
            app = _typed_doc(snapshot)
            if is_creator_deletion_blocked_for_write(app.get('uid'), client=client, transaction=tx):
                return False
        tx.set(app_ref, {'is_popular': popular}, merge=True)
        return True

    return _set(client.transaction())


def search_apps_db(
    uid: str,
    category: str | None = None,
    capability: str | None = None,
    my_apps: bool = False,
    installed_apps: bool = False,
    enabled_app_ids: List[str] | None = None,
) -> List[Dict[str, Any]]:
    """
    Optimized search function that applies filters at database level.
    Uses smart filter ordering to minimize data fetched from Firestore.

    Note: Rating filter is NOT applied here as rating_avg is calculated from Redis,
    not stored in Firestore. Apply rating filter after fetching from DB.

    Args:
        uid: User ID for private apps and filtering
        category: Filter by category ID
        capability: Filter by capability ID
        my_apps: Only return user's own apps
        installed_apps: Only return user's enabled apps
        enabled_app_ids: Pre-fetched list of enabled app IDs (for installed_apps filter)

    Returns:
        List of app dictionaries matching the filters
    """
    filters: List[FieldFilter] = []
    # Whether the primary read is the whole approved+public app set. That set is 3k+ documents and
    # streaming it per request is what made `?q=` search a p50-13s / p90-30s endpoint in prod; the
    # marketplace list path already serves the same documents from Redis, so read through it here too.
    reads_public_set = False

    # 1. Apply most restrictive filter first
    if my_apps:
        filters.append(FieldFilter('uid', '==', uid))

    elif installed_apps:
        if not enabled_app_ids or len(enabled_app_ids) == 0:
            # User has no enabled apps
            return []

        if len(enabled_app_ids) > 30:
            # Firestore 'in' limited to 30 items
            # Query public approved apps first, then add user's own apps
            reads_public_set = True
        else:
            # Query by specific IDs
            filters.append(FieldFilter('id', 'in', enabled_app_ids))

    else:
        # Default: Public approved apps
        reads_public_set = True

    # 2. Add category filter
    if category and not my_apps:  # Don't add if already filtering by my_apps
        filters.append(FieldFilter('category', '==', category))

    # 3. Add capability filter
    if capability and not my_apps:
        filters.append(FieldFilter('capabilities', 'array_contains', capability))

    # Execute query with all filters
    apps: List[Dict[str, Any]] = []
    if reads_public_set:
        # Shallow copies: callers annotate these records per user, and the cached set is shared.
        apps = [dict(app) for app in get_public_approved_apps_cached_db()]
    elif filters:
        query = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters))
        apps = [_typed_doc(doc) for doc in query.stream()]

    # For installed_apps with > 30 enabled apps, we need to also fetch user's own apps
    # because the main query only returns approved+public apps
    if installed_apps and enabled_app_ids and len(enabled_app_ids) > 30:
        enabled_set = set(enabled_app_ids)
        # Filter to only enabled apps from the public approved set
        apps = [app for app in apps if app.get('id') in enabled_set]

        # Also fetch user's own enabled apps (which may be private or unapproved)
        user_apps_filter = FieldFilter('uid', '==', uid)
        user_apps_query = db.collection(apps_collection).where(filter=user_apps_filter)
        user_apps = [_typed_doc(doc) for doc in user_apps_query.stream()]

        # Add user's own enabled apps that aren't already in the list
        existing_ids = {app.get('id') for app in apps}
        for user_app in user_apps:
            if user_app.get('id') in enabled_set and user_app.get('id') not in existing_ids:
                apps.append(user_app)

    # Post-filter category/capability whenever the primary read did not push them to Firestore
    # (cached public-set reads, >30 installed_apps user_apps merge, and my_apps).
    if reads_public_set or my_apps:
        if category:
            apps = [app for app in apps if app.get('category') == category]
        if capability:
            apps = [app for app in apps if capability in (app.get('capabilities') or [])]

    if installed_apps and not my_apps:
        apps = [
            app
            for app in apps
            if app.get('uid') == uid or not has_mcp_integration(app) or (app.get('approved') and not app.get('private'))
        ]
    return apps


# This returns public unapproved apps for a user
def get_public_unapproved_apps_db(uid: str) -> List[Dict[str, Any]]:
    filters = [FieldFilter('approved', '==', False), FieldFilter('uid', '==', uid), FieldFilter('private', '==', False)]
    public_apps = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).stream()
    return [_typed_doc(doc) for doc in public_apps]


def get_apps_for_tester_db(uid: str) -> List[Dict[str, Any]]:
    tester_ref = db.collection(testers_collection).document(uid)
    doc = tester_ref.get()
    if not doc.exists:
        return []
    apps = _typed_doc(doc).get('apps') or []
    app_ids = list(dict.fromkeys(apps))
    if not app_ids:
        return []
    results: List[Dict[str, Any]] = []
    for i in range(0, len(app_ids), _FIRESTORE_IN_LIMIT):
        chunk = app_ids[i : i + _FIRESTORE_IN_LIMIT]
        filters = [FieldFilter('approved', '==', False), FieldFilter('id', 'in', chunk)]
        public_apps = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).stream()
        results.extend(_typed_doc(app_doc) for app_doc in public_apps)
    return results


def add_app_to_db(app_data: Dict[str, Any]) -> None:
    app_id = app_data.get('id')
    if not app_id:
        raise ValueError("app_data must include 'id'")
    app_ref = db.collection(apps_collection)
    app_ref.add(app_data, app_id)


def upsert_app_to_db(app_data: Dict[str, Any]) -> None:
    app_id = app_data.get('id')
    if not app_id:
        raise ValueError("app_data must include 'id'")
    app_ref = db.collection(apps_collection).document(app_id)
    app_ref.set(app_data, merge=True)


def mark_mcp_sign_in_required(
    app_id: str,
    uid: str,
    refused_access_token: Optional[str],
    refused_refresh_token: Optional[str],
    *,
    firestore_client: Any = None,
) -> bool:
    """Mark an MCP connection as needing a new sign-in while the refused credentials are still stored.

    A concurrent refresh or re-authorization replaces them, and that connection works. Both
    also clear the mark, so it never outlives the credentials it describes.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    app_ref = client.collection(apps_collection).document(app_id)

    @transactional
    def _mark(transaction: Any) -> bool:
        snapshot = app_ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        current = _typed_doc(snapshot)
        integration = current.get('external_integration') or {}
        tokens = integration.get('mcp_oauth_tokens') or {}
        if (
            current.get('uid') != uid
            or tokens.get('access_token') != refused_access_token
            or tokens.get('refresh_token') != refused_refresh_token
        ):
            return False
        if is_creator_deletion_blocked_for_write(current.get('uid'), client=client, transaction=transaction):
            return False
        if not integration.get('mcp_sign_in_required'):
            transaction.update(app_ref, {'external_integration.mcp_sign_in_required': True})
        return True

    return _mark(client.transaction())


def set_mcp_code_verifier(app_id: str, code_verifier: str, *, firestore_client: Any = None) -> bool:
    """Rotate only the pending PKCE verifier of an MCP app while the creator is not deleting.

    A field-path update leaves every other stored OAuth value (for example tokens a
    concurrent callback has just saved) untouched, unlike replacing the token map.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    app_ref = client.collection(apps_collection).document(app_id)

    @transactional
    def _set_verifier(transaction: Any) -> bool:
        snapshot = app_ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        current = _typed_doc(snapshot)
        if is_creator_deletion_blocked_for_write(current.get('uid'), client=client, transaction=transaction):
            return False
        transaction.update(app_ref, {'external_integration.mcp_oauth_tokens.code_verifier': code_verifier})
        return True

    return _set_verifier(client.transaction())


_CHAT_TOOL_LIST = TypeAdapter(List[ChatTool])


def _tool_list_key(chat_tools: Any) -> str:
    try:
        normalized = _CHAT_TOOL_LIST.dump_python(_CHAT_TOOL_LIST.validate_python(chat_tools or []), mode='json')
    except ValidationError:
        normalized = chat_tools
    return json.dumps(normalized, sort_keys=True, default=str)


def _oauth_completion_status(current: Dict[str, Any], chat_tools: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Status fields an OAuth completion writes alongside the discovered tools."""
    is_public = not current.get('private')
    if (
        is_public
        and current.get('approved')
        and _tool_list_key(current.get('chat_tools')) != _tool_list_key(chat_tools)
    ):
        # A reconnect replaced the reviewed tool surface of a public app.
        return {'approved': False, 'status': 'under-review'}
    if current.get('status') == 'pending_mcp_auth':
        # Released clients use this status to detect that a private connection is ready.
        # Marketplace approval is tracked separately by the approved flag.
        return {'status': 'under-review' if is_public and not current.get('approved') else 'approved'}
    return {}


def complete_mcp_oauth_authorization(
    app_id: str,
    uid: str,
    oauth_tokens: Dict[str, Any],
    server_url: str,
    chat_tools: List[Dict[str, Any]],
    *,
    firestore_client: Any = None,
) -> bool:
    """Commit a callback only while its owner and PKCE attempt are still current.

    Provider exchange/discovery run outside Firestore. A retry may rotate the
    verifier during either await; an ordinary snapshot write would restore the
    old verifier or overwrite a newer callback's credentials. The transaction
    fences that commit without holding a database lock during provider IO.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    app_ref = client.collection(apps_collection).document(app_id)

    @transactional
    def _complete(transaction):
        snapshot = app_ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        current = _typed_doc(snapshot)
        integration = current.get('external_integration') or {}
        tokens = integration.get('mcp_oauth_tokens') or {}
        if current.get('uid') != uid or tokens.get('code_verifier') != oauth_tokens.get('code_verifier'):
            return False
        if is_creator_deletion_blocked_for_write(current.get('uid'), client=client, transaction=transaction):
            return False
        updates: Dict[str, Any] = {
            'external_integration': {
                **integration,
                'mcp_server_url': server_url,
                'mcp_oauth_tokens': oauth_tokens,
                'mcp_sign_in_required': False,
            },
            'chat_tools': chat_tools,
        }
        updates.update(_oauth_completion_status(current, chat_tools))
        transaction.update(app_ref, updates)
        return True

    return _complete(client.transaction())


def _positive_finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        return None
    return numeric


def commit_mcp_oauth_token_refresh(
    app_id: str,
    expected_refresh_token: str,
    refreshed_tokens: Dict[str, Any],
    *,
    expected_uid: Optional[str] = None,
    clear_code_verifier: bool = True,
    firestore_client: Any = None,
) -> tuple[bool, Optional[Dict[str, Any]]]:
    """Atomically persist refreshed MCP OAuth tokens via CAS on refresh_token.

    Reads the document inside a Firestore transaction before any write:
    - Returns ``(False, None)`` if the document is missing or ``expected_uid`` does not match.
    - Returns ``(False, dict(stored_tokens))`` without writing if ``refresh_token`` has already
      been changed by a concurrent refresh or re-authorization.
    - On match, merges refreshed token fields while preserving sibling ``external_integration``
      fields and leaving ``status`` untouched, returning ``(True, updated_tokens)``.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    app_ref = client.collection(apps_collection).document(app_id)

    @transactional
    def _commit(transaction: Any) -> tuple[bool, Optional[Dict[str, Any]]]:
        snapshot = app_ref.get(transaction=transaction)
        if not snapshot.exists:
            return False, None
        current = _typed_doc(snapshot)
        if expected_uid is not None and current.get('uid') != expected_uid:
            return False, None
        if is_creator_deletion_blocked_for_write(current.get('uid'), client=client, transaction=transaction):
            return False, None
        raw_integration: object = current.get('external_integration')
        integration: Dict[str, Any] = (
            dict(cast(Dict[str, Any], raw_integration)) if isinstance(raw_integration, dict) else {}
        )
        raw_tokens: object = integration.get('mcp_oauth_tokens')
        stored_tokens: Dict[str, Any] = dict(cast(Dict[str, Any], raw_tokens)) if isinstance(raw_tokens, dict) else {}
        if not expected_refresh_token or stored_tokens.get('refresh_token') != expected_refresh_token:
            return False, dict(stored_tokens)

        updated_tokens: Dict[str, Any] = dict(stored_tokens)
        access_token = refreshed_tokens.get('access_token')
        if isinstance(access_token, str) and access_token:
            updated_tokens['access_token'] = access_token
        new_refresh = refreshed_tokens.get('refresh_token')
        if isinstance(new_refresh, str) and new_refresh.strip():
            updated_tokens['refresh_token'] = new_refresh
        expires_at = _positive_finite_number(refreshed_tokens.get('expires_at'))
        if expires_at is not None:
            updated_tokens['expires_at'] = expires_at
        else:
            expires_in = _positive_finite_number(refreshed_tokens.get('expires_in'))
            if expires_in is not None:
                updated_tokens['expires_at'] = time.time() + expires_in
        if clear_code_verifier:
            updated_tokens.pop('code_verifier', None)

        transaction.update(
            app_ref,
            {
                'external_integration': {
                    **integration,
                    'mcp_oauth_tokens': updated_tokens,
                    'mcp_sign_in_required': False,
                }
            },
        )
        return True, updated_tokens

    return _commit(client.transaction())


def update_app_in_db(app_data: Dict[str, Any]) -> None:
    app_id = app_data.get('id')
    if not app_id:
        raise ValueError("app_data must include 'id'")
    app_ref = db.collection(apps_collection).document(app_id)
    app_ref.update(sent_app_fields(app_data))


def delete_app_from_db(app_id: str, app: Dict[str, Any]) -> None:
    client = get_firestore_client()
    batch = client.batch()
    if sold_subscriptions(app):
        batch.set(stop_ref(app_id, firestore_client=client), new_order(app, DELETED))
    batch.delete(client.collection(apps_collection).document(app_id))
    batch.commit()


def _follow_review_decision(writer: Any, stop: Any, stop_snapshot: Any, app: Dict[str, Any], approved: bool) -> None:
    """Order the stop with a new rejection; open it again, to be taken back, with an approval."""
    if not approved:
        if app.get('status') != 'rejected':
            writer.set(stop, new_order(app, REJECTED))
    elif stop_snapshot.exists and not app.get('private'):
        writer.update(stop, offered_again())


def order_subscriptions_back(app_id: str, app: Dict[str, Any]) -> None:
    """After an owner shows an app again: open its order if that change really put the app back."""
    if sold_subscriptions(app):
        order_offered_again(app_id, get_app_by_id_db(app_id))


def update_app_visibility_in_db(app_id: str, private: bool) -> None:
    app_ref = db.collection(apps_collection).document(app_id)
    # Update in place: re-minting the document id orphans everything keyed on the
    # old id — reviews, api_keys, usage history, per-user installed entries, and
    # the Redis reviews mirror — because Firestore does not cascade. The
    # '-private' suffix staying in a now-public app's id is cosmetic.
    app_ref.update({'private': private})


def change_app_approval_status(app_id: str, approved: bool) -> Optional[Dict[str, Any]]:
    client = get_firestore_client()
    ref = client.collection(apps_collection).document(app_id)

    @transactional
    def change(tx):
        snapshot = ref.get(transaction=tx)
        if not snapshot.exists:
            return None
        app = _typed_doc(snapshot)
        if is_creator_deletion_blocked_for_write(app.get('uid'), client=client, transaction=tx):
            return None
        stop = stop_ref(app_id, firestore_client=client) if sold_subscriptions(app) else None
        stop_snapshot = stop.get(transaction=tx) if stop is not None else None
        tx.update(ref, {'approved': approved, 'status': 'approved' if approved else 'rejected'})
        if stop is not None:
            _follow_review_decision(tx, stop, stop_snapshot, app, approved)
        return app

    return change(client.transaction())


def apply_versioned_app_review(app_id: str, uid: str, approved: bool, review_version: str) -> Optional[str]:
    """Update the exact public submission reviewed and return its name for notification."""
    try:
        version = DatetimeWithNanoseconds.from_rfc3339(review_version)
    except ValueError:
        return None
    client = get_firestore_client()
    ref = client.collection(apps_collection).document(app_id)
    snapshot = ref.get()
    app = _typed_doc(snapshot)
    if (
        snapshot.update_time is None
        or snapshot.update_time.rfc3339() != review_version
        or app.get('status') != 'under-review'
        or app.get('approved') is not False
        or app.get('private') is not False
        or app.get('uid') != uid
        or not isinstance(app.get('name'), str)
    ):
        return None
    if is_creator_deletion_blocked_for_write(uid, client=client):
        return None
    decision = {'approved': approved, 'status': 'approved' if approved else 'rejected'}
    option = client.write_option(last_update_time=version)
    try:
        if sold_subscriptions(app):
            stop = stop_ref(app_id, firestore_client=client)
            batch = client.batch()
            batch.update(ref, decision, option=option)
            _follow_review_decision(batch, stop, stop.get(), app, approved)
            batch.commit()
        else:
            ref.update(decision, option=option)
    except (FailedPrecondition, NotFound):
        return None
    return app['name']


def get_app_usage_history_db(app_id: str) -> List[Dict[str, Any]]:
    usage = db.collection(app_analytics_collection).document(app_id).collection('usage_history').stream()
    return [_typed_doc(doc) for doc in usage]


def get_app_memory_created_integration_usage_count_db(app_id: str) -> Any:
    usage = (
        db.collection(app_analytics_collection)
        .document(app_id)
        .collection('usage_history')
        .where(filter=FieldFilter('type', '==', UsageHistoryType.memory_created_external_integration))
        .count()
        .get()
    )
    return usage[0][0].value


def get_app_memory_prompt_usage_count_db(app_id: str) -> Any:
    usage = (
        db.collection(app_analytics_collection)
        .document(app_id)
        .collection('usage_history')
        .where(filter=FieldFilter('type', '==', UsageHistoryType.memory_created_prompt))
        .count()
        .get()
    )
    return usage[0][0].value


def get_app_chat_message_sent_usage_count_db(app_id: str) -> Any:
    usage = (
        db.collection(app_analytics_collection)
        .document(app_id)
        .collection('usage_history')
        .where(filter=FieldFilter('type', '==', UsageHistoryType.chat_message_sent))
        .count()
        .get()
    )
    return usage[0][0].value


def get_app_usage_count_db(app_id: str) -> Any:
    usage = db.collection(app_analytics_collection).document(app_id).collection('usage_history').count().get()
    return usage[0][0].value


# ********************************
# *********** REVIEWS ************
# ********************************


def set_app_review_in_db(app_id: str, uid: str, review: Dict[str, Any]) -> None:
    app_ref = db.collection(apps_collection).document(app_id).collection('reviews').document(uid)
    app_ref.set(review)


def get_app_reviews_from_db(app_id: str) -> Dict[str, Dict[str, Any]]:
    """Every review of one app, keyed by reviewer uid: the source the Redis copy is rebuilt from."""
    reviews = db.collection(apps_collection).document(app_id).collection('reviews').stream()
    return {doc.id: _typed_doc(doc) for doc in reviews}


_REVIEW_LOOKUP_BATCH = 300


def reviewed_app_ids_by_uid(uid: str, client: Any) -> List[str]:
    """Ids of the marketplace apps this user has reviewed.

    Reviews are keyed by reviewer uid (plugins_data/{app_id}/reviews/{uid}), so this
    reads that one document per app instead of a collection-group query, which would
    need an index and would also match Dream's unrelated `reviews` subcollections.
    """
    reviewed: List[str] = []
    app_refs = list(client.collection(apps_collection).list_documents())
    for start in range(0, len(app_refs), _REVIEW_LOOKUP_BATCH):
        review_refs = [
            ref.collection('reviews').document(uid) for ref in app_refs[start : start + _REVIEW_LOOKUP_BATCH]
        ]
        reviewed.extend(
            snapshot.reference.parent.parent.id for snapshot in client.get_all(review_refs) if snapshot.exists
        )
    return reviewed


def delete_reviews_by_uid(uid: str, app_ids: List[str], client: Any) -> None:
    for start in range(0, len(app_ids), _REVIEW_LOOKUP_BATCH):
        batch = client.batch()
        for app_id in app_ids[start : start + _REVIEW_LOOKUP_BATCH]:
            batch.delete(client.collection(apps_collection).document(app_id).collection('reviews').document(uid))
        batch.commit()


# ********************************
# ************ TESTER ************
# ********************************


def add_tester_db(data: Dict[str, Any]) -> None:
    app_ref = db.collection(testers_collection).document(data['uid'])
    app_ref.set(data)


def add_app_access_for_tester_db(app_id: str, uid: str) -> None:
    app_ref = db.collection(testers_collection).document(uid)
    app_ref.set({'apps': ArrayUnion([app_id])}, merge=True)


def remove_app_access_for_tester_db(app_id: str, uid: str) -> None:
    app_ref = db.collection(testers_collection).document(uid)
    app_ref.set({'apps': ArrayRemove([app_id])}, merge=True)


def remove_tester_db(uid: str) -> None:
    app_ref = db.collection(testers_collection).document(uid)
    app_ref.delete()


def can_tester_access_app_db(app_id: str, uid: str) -> bool:
    app_ref = db.collection(testers_collection).document(uid)
    doc = app_ref.get()
    if doc.exists:
        return app_id in _typed_doc(doc).get('apps', [])
    return False


def is_tester_db(uid: str) -> bool:
    app_ref = db.collection(testers_collection).document(uid)
    return app_ref.get().exists


# ********************************
# *********** APPS USAGE *********
# ********************************


def record_app_usage(
    uid: str,
    app_id: str,
    usage_type: UsageHistoryType,
    conversation_id: Optional[str] = None,
    message_id: Optional[str] = None,
    timestamp: Optional[datetime] = None,
) -> Dict[str, Any]:
    if not conversation_id and not message_id:
        raise ValueError('memory_id or message_id must be provided')

    data: Dict[str, Any] = {
        'uid': uid,
        'memory_id': conversation_id,
        'message_id': message_id,
        'timestamp': datetime.now(timezone.utc) if timestamp is None else timestamp,
        'type': usage_type,
    }

    db.collection(app_analytics_collection).document(app_id).collection('usage_history').document(
        conversation_id or message_id
    ).set(data)
    return data


# ********************************
# *********** PERSONAS ***********
# ********************************


def delete_persona_db(persona_id: str) -> None:
    persona_ref = db.collection(apps_collection).document(persona_id)
    persona_ref.delete()


def delete_persona_if_active_db(persona_id: str, *, firestore_client: Any = None) -> bool:
    """Atomically delete a persona only if it exists and its creator is not deletion-blocked."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    persona_ref = client.collection(apps_collection).document(persona_id)

    @transactional
    def _delete(tx: Any) -> bool:
        snapshot = persona_ref.get(transaction=tx)
        if not snapshot.exists:
            return False
        persona = _typed_doc(snapshot)
        if is_creator_deletion_blocked_for_write(persona.get('uid'), client=client, transaction=tx):
            return False
        if sold_subscriptions(persona):
            tx.set(stop_ref(persona_id, firestore_client=client), new_order(persona, DELETED))
        tx.delete(persona_ref)
        return True

    return _delete(client.transaction())


def get_personas_by_username_db(persona_id: str) -> Optional[List[Dict[str, Any]]]:
    persona_ref = db.collection(apps_collection).where('username', '==', persona_id)
    docs = persona_ref.get()
    if not docs:
        return None
    return [{**_typed_doc(doc), 'doc_id': doc.id} for doc in docs]


def persona_username_owners_db(username: str) -> Set[str]:
    """Uids of active persona docs that hold this username. An ordinary app's username field never counts.

    Preserved personas whose creators are blocked by an account-deletion marker do not hold the
    username, preventing handle squatting and existence oracles after account deletion.
    """
    filters = [FieldFilter('username', '==', username), FieldFilter('capabilities', 'array_contains', 'persona')]
    docs = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).limit(10).get()
    active_owners: Set[str] = set()
    for doc in docs:
        uid = _typed_doc(doc).get('uid')
        if not isinstance(uid, str) or not uid.strip():
            continue
        try:
            if account_deletion_blocks_user_work(uid):
                continue
        except Exception:
            # Fail closed against duplicate username claims if deletion authority is unreachable.
            pass
        active_owners.add(uid)
    return active_owners


def username_owner_db(username: str) -> Optional[str]:
    """The uid of a persona doc that holds this username, if any."""
    return next(iter(sorted(persona_username_owners_db(username))), None)


def claim_username(username: str, uid: str) -> None:
    """Claim a persona username for uid. Raises ValueError('username_taken') when another
    account's persona holds it, or another account's claim is in flight; writes nothing then.

    The persona docs are the record. The Redis latch can be missing (expired, evicted, a cold
    Valkey), so it is never the only check.
    """
    if persona_username_owners_db(username) - {uid} or not claim_username_latch(username, uid):
        raise ValueError('username_taken')


def get_persona_by_username_db(username: str) -> Optional[Dict[str, Any]]:
    filters = [FieldFilter('username', '==', username), FieldFilter('capabilities', 'array_contains', 'persona')]
    persona_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).limit(10)
    return _first_active_persona_doc(persona_ref.get(), include_id=False)


def get_persona_by_id_db(persona_id: str) -> Optional[Dict[str, Any]]:
    persona_ref = db.collection(apps_collection).document(persona_id)
    doc = persona_ref.get()
    if doc.exists:
        raw: object = doc.to_dict()
        return cast(Dict[str, Any], raw) if isinstance(raw, dict) else None
    return None


def save_verified_twitter_persona(uid: str, persona_id: str, fields: Dict[str, Any], *, create: bool = False) -> bool:
    """Bind the profile only if the authenticated user still owns this persona."""
    client = get_firestore_client()
    ref = client.collection(apps_collection).document(persona_id)

    @transactional
    def link(transaction):
        snapshot = ref.get(transaction=transaction)
        if create:
            if snapshot.exists or not uid or fields.get('uid') != uid:
                return False
            if is_creator_deletion_blocked_for_write(uid, client=client, transaction=transaction):
                return False
            transaction.create(ref, fields)
            return True
        persona = _typed_doc(snapshot)
        if not uid or persona.get('uid') != uid:
            return False
        if not is_persona(persona):
            return False
        if is_creator_deletion_blocked_for_write(persona.get('uid'), client=client, transaction=transaction):
            return False
        accounts = persona.get('connected_accounts') or []
        if 'twitter' not in accounts:
            accounts = [*accounts, 'twitter']
        transaction.update(ref, {**fields, 'connected_accounts': accounts})
        return True

    return link(client.transaction())


def get_persona_by_uid_db(uid: str) -> Optional[Dict[str, Any]]:
    filters = [FieldFilter('uid', '==', uid), FieldFilter('capabilities', 'array_contains', 'persona')]
    persona_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).limit(1)
    docs = persona_ref.get()
    if not docs:
        return None
    doc = next(iter(docs), None)
    if not doc:
        return None
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else None


def get_user_persona_by_uid(uid: str) -> Optional[Dict[str, Any]]:
    filters = [
        FieldFilter('capabilities', 'array_contains', 'persona'),
        FieldFilter('category', '==', 'personality-emulation'),
        FieldFilter('uid', '==', uid),
    ]
    persona_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).limit(1)
    docs = persona_ref.get()
    if not docs:
        return None
    doc = next(iter(docs), None)
    if not doc:
        return None
    return {'id': doc.id, **_typed_doc(doc)}


def get_persona_by_twitter_handle_db(handle: str) -> Optional[Dict[str, Any]]:
    filters = [FieldFilter('category', '==', 'personality-emulation'), FieldFilter('twitter.username', '==', handle)]
    persona_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).limit(10)
    return _first_active_persona_doc(persona_ref.get(), include_id=True)


def get_persona_by_username_twitter_handle_db(username: str, handle: str) -> Optional[Dict[str, Any]]:
    filters = [
        FieldFilter('username', '==', username),
        FieldFilter('category', '==', 'personality-emulation'),
        FieldFilter('twitter.username', '==', handle),
    ]
    persona_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).limit(10)
    return _first_active_persona_doc(persona_ref.get(), include_id=True)


def get_personas_by_uid_db(uid: str) -> List[Dict[str, Any]]:
    filters = [FieldFilter('uid', '==', uid), FieldFilter('capabilities', 'array_contains', 'persona')]
    persona_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters))
    docs = persona_ref.get()
    if not docs:
        return []
    return [_typed_doc(doc) for doc in docs]


def get_omi_personas_by_uid_db(uid: str) -> List[Dict[str, Any]]:
    # A persona still waiting for a rebuild is retried by the daily refresh whatever its accounts are.
    return [
        persona
        for persona in get_personas_by_uid_db(uid)
        if 'omi' in (persona.get('connected_accounts') or []) or persona.get('persona_rebuild')
    ]


def get_omi_persona_apps_by_uid_db(uid: str) -> List[Dict[str, Any]]:
    filters = [FieldFilter('uid', '==', uid), FieldFilter('category', '==', 'personality-emulation')]
    persona_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters))
    docs = persona_ref.get()
    if not docs:
        return []
    return [_typed_doc(doc) for doc in docs]


def migrate_app_owner_id_db(new_id: str, old_id: str) -> None:
    filters = [FieldFilter('uid', '==', old_id)]
    apps_ref = db.collection(apps_collection).where(filter=BaseCompositeFilter(_AND_OP, filters)).stream()
    for app in apps_ref:
        app_ref = db.collection(apps_collection).document(app.id)
        app_ref.update({'uid': new_id})


def create_api_key_db(app_id: str, api_key_data: Dict[str, Any]) -> Dict[str, Any]:
    """Create a new API key for an app in the database"""
    api_key_ref = db.collection(apps_collection).document(app_id).collection('api_keys').document(api_key_data['id'])
    api_key_ref.set(api_key_data)
    return api_key_data


def get_api_key_by_hash_db(app_id: str, hashed_key: str) -> Optional[Dict[str, Any]]:
    """Get an API key by its hash value"""
    filters = [FieldFilter('hashed', '==', hashed_key)]
    api_keys_ref = (
        db.collection(apps_collection)
        .document(app_id)
        .collection('api_keys')
        .where(filter=BaseCompositeFilter(_AND_OP, filters))
        .limit(1)
    )
    docs = api_keys_ref.get()
    if not docs:
        return None
    doc = next(iter(docs), None)
    if not doc:
        return None
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else None


def list_api_keys_db(app_id: str) -> List[Dict[str, Any]]:
    """List all API keys for an app (excluding the hashed values)"""
    api_keys_ref = (
        db.collection(apps_collection)
        .document(app_id)
        .collection('api_keys')
        .order_by('created_at', direction='DESCENDING')
        .stream()
    )
    return [{k: v for k, v in _typed_doc(doc).items() if k != 'hashed'} for doc in api_keys_ref]


def delete_api_key_db(app_id: str, key_id: str) -> bool:
    """Delete an API key.

    Returns False when no key was stored under [key_id], so callers can tell a
    confirmed revocation from a delete that removed nothing.
    """
    api_key_ref = db.collection(apps_collection).document(app_id).collection('api_keys').document(key_id)
    if not api_key_ref.get().exists:
        return False
    api_key_ref.delete()
    return True

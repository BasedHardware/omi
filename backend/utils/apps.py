from utils.generated_compute import generated_compute_allowed, generated_compute_configured
import asyncio
import hashlib
import math
import os
import secrets
import time
from collections import defaultdict
from datetime import datetime, timezone
from functools import partial
from typing import List, Tuple, Dict, Any, Optional, Set, cast

import httpx
from fastapi import HTTPException
from pydantic import ValidationError
from database import redis_db as app_state
from database.redis_claims import claim_key
from utils.observability.fallback import record_fallback
from utils.other.request_deadline import request_deadline_remaining_seconds
from models.app_access import permitted_app
from database.cache import get_memory_cache, get_pubsub_manager
from database.redis_db import delete_generic_cache
from database.apps import (
    current_app_records,
    active_creator_ids,
    viewer_projections,
    get_app_reviews_from_db,
    resolve_marketplace_app,
    username_owner_db,
    PUBLIC_APPROVED_APPS_CACHE_KEY,
    get_private_apps_db,
    get_public_unapproved_apps_db,
    get_public_approved_apps_cached_db,
    invalidate_public_approved_apps_cache,
    get_app_by_id_db,
    get_app_usage_history_db,
    set_app_review_in_db,
    add_tester_db,
    add_app_access_for_tester_db,
    remove_app_access_for_tester_db,
    remove_tester_db,
    is_tester_db,
    can_tester_access_app_db,
    get_tester_allowed_app_ids_db,
    get_apps_for_tester_db,
    update_app_in_db,
    get_audio_apps_count,
    get_persona_by_uid_db,
    get_persona_by_username_db,
    get_omi_personas_by_uid_db,
    get_api_key_by_hash_db,
    get_popular_apps_db,
    is_listable_popular_app,
)
from database.auth import get_user_name
from database.persona_sources import save_persona_build
from models.persona_sources import omi_writes_prompt, short_persona_description, short_persona_prompt
from database.account_deletion_marker import account_deletion_blocks_user_work
from config.pusher_creator_filter import creator_filter_first_enabled
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversations import get_conversations
from database._client import db as firestore_db
from utils.async_tasks import gather_safe
from utils.memory.memory_service import MemoryService
from database.redis_db import (
    get_app_cache_by_id,
    POPULAR_APPS_CACHE_KEY,
    get_enabled_apps,
    get_app_reviews_or_none,
    get_apps_reviews_or_none,
    fill_app_reviews_cache,
    get_generic_cache,
    set_generic_cache,
    set_app_usage_history_cache,
    get_app_usage_history_cache,
    get_app_money_made_cache,
    set_app_money_made_cache,
    get_apps_installs_count,
    set_app_review_cache,
    set_user_paid_app,
    get_user_paid_app,
    delete_app_cache_by_id,
    is_username_taken,
    refill_username_latch,
    get_user_app_subscription_customer_id,
    set_user_app_subscription_customer_id,
    can_update_persona,
    clear_persona_update_timestamp,
    set_persona_update_timestamp,
)
from database.users import get_stripe_connect_account_id
from models.app import (
    GENERATED_PROMPT_MARK,
    App,
    AppReview,
    UsageHistoryItem,
    UsageHistoryType,
    redact_app_credentials,
)
from utils.conversations.factory import deserialize_conversations
from utils.conversations.media_disclosure import visible_cards
from utils.conversations.outgoing import ask_again_if_unread, read_budget
from utils.conversations.render import conversations_to_string
from utils import stripe
from utils.llm.persona import condense_conversations, condense_memories, generate_persona_description, condense_tweets
from utils.llm.usage_tracker import track_usage, Features
from utils.plugin_transport import plugin_transport
from utils.http_client import (
    WEBHOOK_BODY_CAP,
    ResponseTooLarge,
    UnsafeWebhookURLError,
    safe_request_targets,
    send_bounded_sync,
)
from utils.executors import run_blocking, db_executor, llm_executor
from utils.social import get_twitter_timeline
from utils.marketplace_reviewers import parse_marketplace_reviewers, is_marketplace_reviewer
import logging

logger = logging.getLogger(__name__)


def is_app_creator_deletion_blocked(
    app: Optional[Dict[str, Any]], *, fail_closed: bool = True, fresh: bool = False
) -> bool:
    """Return True when the app or persona's creator is blocked by an account-deletion marker.

    Preserved ``plugins_data`` records stay in Firestore after their creator's account is
    deleted; this shared fence ensures they are neither visible nor usable in the product.
    When ``fail_closed`` is True, an unavailable deletion authority hides the record.
    """
    if not isinstance(app, dict):
        return False
    creator_uid = app.get('uid')
    if not isinstance(creator_uid, str) or not creator_uid.strip():
        return False
    try:
        blocked = (
            account_deletion_blocks_user_work(creator_uid, fresh=True)
            if fresh
            else account_deletion_blocks_user_work(creator_uid)
        )
        return bool(blocked)
    except Exception as error:
        if not fail_closed:
            raise
        logger.warning('app hidden because deletion authority is unavailable type=%s', type(error).__name__)
        return True


def active_app_creator_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter current parents against the creator deletion authority."""
    owners = {uid for record in records if isinstance((uid := record.get('uid')), str)}
    if not owners:
        return records
    try:
        if len(owners) == 1:
            owner = next(iter(owners))
            allowed: set[str] = set() if account_deletion_blocks_user_work(owner, fresh=True) else owners
        else:
            allowed = active_creator_ids(owners)
    except Exception as error:
        logger.warning('marketplace deletion authority unavailable type=%s', type(error).__name__)
        return []
    return [record for record in records if not isinstance((uid := record.get('uid')), str) or uid in allowed]


_reviewers_env: Optional[str] = os.getenv('MARKETPLACE_APP_REVIEWERS')
MarketplaceAppReviewUIDs: List[str] = parse_marketplace_reviewers(_reviewers_env)


def _records_with_ids(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop marketplace records with no id, logging how many were skipped.

    `_safe_build_app` already skips a record the `App` model rejects, but every list builder reads
    `app['id']` first — to batch the installs and reviews lookups, and again per app — on the raw
    dicts the Redis cache hands back. That is upstream of any model construction, so one legacy
    document without an id raises KeyError out of a builder that is cached and shared across users.
    """
    usable = [record for record in records if record.get('id')]
    skipped = len(records) - len(usable)
    if skipped:
        logger.warning("Skipping %d marketplace app record(s) without an id", skipped)
    return usable


def _safe_build_app(app_dict: dict[str, Any]) -> Optional[App]:
    """Build an App from a raw marketplace record, skipping (not raising on) a malformed one.

    The marketplace list builders are shared and Redis/process-cached across all users, so one
    legacy or malformed app document must not 500 the whole listing for everyone. Returns None
    for a record that fails validation, logging the app id and the offending field names only.
    """
    try:
        return App(**app_dict)
    except ValidationError as e:
        logger.warning(
            "Skipping malformed marketplace app %s: %s",
            app_dict.get('id'),
            [err['loc'][0] for err in e.errors()],
        )
        return None


def _pinned_request(
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 10.0,
    follow_redirects: bool = False,
    max_bytes: int | None = WEBHOOK_BODY_CAP,
    **kwargs: Any,
) -> httpx.Response:
    """Send one request to a developer-controlled URL through the public-address guard.

    Resolves once, raises UnsafeWebhookURLError if any address is non-public, then
    tries each checked address in order with the original Host and TLS SNI. Redirects are never
    followed (a redirect could leave the checked address); `follow_redirects` is
    accepted for call-site clarity only.
    """
    last_error: Optional[Exception] = None
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        for pinned_url, pin in safe_request_targets(url):
            try:
                options = dict(headers={**(headers or {}), **pin['headers']}, extensions=pin['extensions'], **kwargs)
                if max_bytes is not None:
                    return send_bounded_sync(client, method, pinned_url, max_bytes=max_bytes, **options)
                return client.request(method, pinned_url, **options)
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                last_error = e
    assert last_error is not None  # safe_request_targets never returns an empty list
    raise last_error


def validate_app_endpoints_for_reenable(app_dict: Dict[str, Any], update_dict: Dict[str, Any], app_id: str) -> None:
    """Validate all configured endpoints before allowing a disabled app to be re-enabled.

    Raises HTTPException(400) if any endpoint is unreachable or unhealthy.
    """
    updated_ext_raw: object = update_dict.get('external_integration')
    updated_ext: Dict[str, Any] = cast(Dict[str, Any], updated_ext_raw) if isinstance(updated_ext_raw, dict) else {}
    existing_ext_raw: object = app_dict.get('external_integration')
    existing_ext: Dict[str, Any] = cast(Dict[str, Any], existing_ext_raw) if isinstance(existing_ext_raw, dict) else {}
    endpoints_to_check: List[Tuple[str, str, str, bool]] = []
    seen_urls: Set[str] = set()
    webhook_url: Any = updated_ext.get('webhook_url') or existing_ext.get('webhook_url', '')
    if webhook_url:
        try:
            transport = plugin_transport(app_id)
            if transport is not None:
                transport.validate_url(str(webhook_url))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail='Webhook does not match this app\'s trusted connection. Fix it before re-enabling.',
            )
        if transport is not None:
            # An authenticated delivery endpoint rejects an unsigned empty POST by
            # design; its service exposes a non-mutating health probe instead.
            endpoints_to_check.append(('webhook', transport.health_url(), 'GET', True))
        else:
            endpoints_to_check.append(('webhook', str(webhook_url), 'POST', True))
        seen_urls.add(str(webhook_url))
    mcp_url: Any = updated_ext.get('mcp_server_url') or existing_ext.get('mcp_server_url', '')
    if mcp_url:
        endpoints_to_check.append(('MCP server', str(mcp_url), 'POST', False))
        seen_urls.add(str(mcp_url))
    chat_tools_raw: object = update_dict.get('chat_tools') or app_dict.get('chat_tools') or []
    chat_tools: List[Any] = list(cast(List[Any], chat_tools_raw)) if isinstance(chat_tools_raw, list) else []
    for tool in chat_tools:
        if isinstance(tool, dict):
            ep_raw: Any = cast(Dict[str, Any], tool).get('endpoint', '')
        else:
            ep_raw = getattr(tool, 'endpoint', '')
        if ep_raw and str(ep_raw) not in seen_urls:
            endpoints_to_check.append(('chat tool', str(ep_raw), 'HEAD', False))
            seen_urls.add(str(ep_raw))
    if not endpoints_to_check:
        raise HTTPException(
            status_code=400,
            detail='No configured endpoints found. Add a webhook URL, MCP server, or chat tool before re-enabling.',
        )
    for label, url, method, require_2xx in endpoints_to_check:
        try:
            # Must match delivery, which pins the destination IP and so cannot follow
            # redirects. Checking with redirects followed passed endpoints that then
            # failed on the very first real webhook.
            resp = _pinned_request(method, url, json={}, timeout=10.0, follow_redirects=False)
            if 300 <= resp.status_code < 400:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f'{label.capitalize()} endpoint redirects ({resp.status_code}). Deliveries do not follow '
                        'redirects — point it at the final URL before re-enabling.'
                    ),
                )
            if require_2xx and (resp.status_code < 200 or resp.status_code >= 300):
                raise HTTPException(
                    status_code=400,
                    detail=f'{label.capitalize()} endpoint returned {resp.status_code}. Fix it before re-enabling.',
                )
        except httpx.TimeoutException:
            raise HTTPException(
                status_code=400, detail=f'{label.capitalize()} endpoint timed out. Fix it before re-enabling.'
            )
        except httpx.ConnectError:
            raise HTTPException(
                status_code=400, detail=f'Cannot connect to {label} endpoint. Fix it before re-enabling.'
            )
        except ResponseTooLarge:
            raise HTTPException(
                status_code=400,
                detail=f'{label.capitalize()} endpoint response exceeded the size limit. Fix it before re-enabling.',
            )
        except UnsafeWebhookURLError:
            raise HTTPException(
                status_code=400,
                detail=f'{label.capitalize()} endpoint must be a public address. Fix it before re-enabling.',
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f'{label.capitalize()} health check failed for {app_id}: {e}')
            raise HTTPException(
                status_code=400, detail=f'{label.capitalize()} health check failed. Fix it before re-enabling.'
            )


def disabled_app_install_detail(app: App, uid: str) -> str:
    """Explain a blocked install truthfully.

    The previous copy claimed a live connectivity problem and that the developer
    had been notified. Neither is checked here: `disabled` is a stored flag set
    up to months earlier, and the notification went out then. Owners chased
    their own healthy servers looking for a request that is never sent.
    """
    when = f' on {app.disabled_at[:10]}' if app.disabled_at else ''
    if app.uid == uid:
        cause = f' Last error: {app.disabled_error}.' if app.disabled_error else ''
        return (
            f'This app was automatically disabled{when} after its webhook endpoint failed for 72 hours.'
            f'{cause} Fix the endpoint, then press Re-enable on the app page.'
        )
    return f'This app was disabled{when} because its endpoint stopped responding. Its developer has to re-enable it.'


# ********************************
# ************ TESTER ************
# ********************************


def is_tester(uid: str) -> bool:
    return is_tester_db(uid)


def can_tester_access_app(uid: str, app_id: str) -> bool:
    return can_tester_access_app_db(app_id, uid)


def get_tester_allowed_app_ids(uid: str) -> Set[str]:
    return get_tester_allowed_app_ids_db(uid)


def _invalidate_tester_cache(uid: str) -> None:
    """Invalidate tester-related caches after mutation."""
    cache = get_memory_cache()
    cache.delete(f"is_tester:{uid}")
    # Delete both tester=0 and tester=1 variants
    cache.delete(f"user_apps_slice:{uid}:0")
    cache.delete(f"user_apps_slice:{uid}:1")


def add_tester(data: Dict[str, Any]) -> None:
    add_tester_db(data)
    uid = data.get('uid')
    if uid:
        _invalidate_tester_cache(cast(str, uid))


def remove_tester(uid: str) -> None:
    remove_tester_db(uid)
    _invalidate_tester_cache(uid)


def add_app_access_for_tester(app_id: str, uid: str) -> None:
    add_app_access_for_tester_db(app_id, uid)
    _invalidate_tester_cache(uid)


def remove_app_access_for_tester(app_id: str, uid: str) -> None:
    remove_app_access_for_tester_db(app_id, uid)
    _invalidate_tester_cache(uid)


# ********************************


def _clamp_review_score(score: Any) -> float:
    # App reviews are a 0-5 scale. Clamp so a drifted or abusive out-of-range score cannot skew
    # rating_avg and the marketplace ranking (weighted_rating / compute_app_score) that reads it.
    # The read path already bounds score with Field(ge=0, le=5); this closes the same bound on the
    # write and aggregation paths, where the request model leaves score unbounded.
    try:
        return max(0.0, min(5.0, float(score)))
    except (TypeError, ValueError):
        return 0.0


def weighted_rating(app: App) -> float:
    C = 3.0  # Assume 3.0 is the mean rating across all apps
    m = 5  # Minimum number of ratings required to be considered
    R = app.rating_avg or 0
    v = app.rating_count or 0
    return (v / (v + m) * R) + (m / (v + m) * C)


def compute_app_score(app: App) -> float:
    """
    Compute app ranking score using the formula:
    score = ((rating_avg / 5) ** 2) * log(1 + rating_count) * sqrt(log(1 + installs))

    - Power of 2 on rating makes ratings below 3.0 fall steeply
    - sqrt on installs reduces dependence on install count

    Rating factor with power of 2:
      5.0 -> 1.0, 4.0 -> 0.64, 3.0 -> 0.36, 2.0 -> 0.16, 1.0 -> 0.04
    """
    rating_avg = app.rating_avg or 0
    rating_count = app.rating_count or 0
    # Clamp negative install counts (counter drift) so math.log(1 + installs) below never hits a domain
    # error; the source is also floored in redis_db.get_apps_installs_count.
    installs = max(0, app.installs or 0)

    rating_factor = (rating_avg / 5) ** 2  # Steep drop for low ratings
    score = rating_factor * math.log(1 + rating_count) * math.sqrt(math.log(1 + installs))
    return round(score, 4)


def invalidate_popular_apps_cache() -> None:
    """Invalidate the popular apps cache across all backend instances."""
    memory_cache = get_memory_cache()
    pubsub_manager = get_pubsub_manager()

    cache_key = POPULAR_APPS_CACHE_KEY

    # Clear local memory cache
    memory_cache.delete(cache_key)

    # Clear Redis cache
    delete_generic_cache(cache_key)

    # Notify all other instances
    pubsub_manager.publish_invalidation([cache_key])


def current_public_apps(hits: list[App], uid: str | None = None) -> list[App]:
    """Reuse order and aggregate metrics only. Rebuild the public response from live documents."""
    by_id = {hit.id: hit for hit in hits}
    records = current_app_records(list(by_id))
    public = [app for app in records if app.get('approved') is True and is_listable_popular_app(app)]
    active = active_app_creator_records(public)
    views = viewer_projections(active, uid) if uid else [App.reduce_dict(app) for app in active]
    result: list[App] = []
    for view in views:
        hit = by_id[view['id']]
        view.update(
            enabled=hit.enabled, installs=hit.installs, rating_avg=hit.rating_avg, rating_count=hit.rating_count
        )
        if (item := _safe_build_app(view)) is not None:
            result.append(item)
    return result


def get_popular_apps() -> List[App]:
    cache_key = POPULAR_APPS_CACHE_KEY
    memory_cache = get_memory_cache()

    def fetch_and_process() -> List[App]:
        """Fetch from Redis/DB and process apps (called only once with singleflight)."""
        # Check Redis cache
        popular_apps: List[Dict[str, Any]]
        if cached_apps := get_generic_cache(cache_key):
            logger.info('get_popular_apps from Redis cache')
            popular_apps = [redact_app_credentials(app) for app in cast(List[Dict[str, Any]], cached_apps)]
        else:
            # Database query
            logger.info('get_popular_apps from db')
            popular_apps = get_popular_apps_db()
            # Reduce cache size by excluding large fields
            reduced_apps = [App.reduce_dict(app) for app in popular_apps]
            set_generic_cache(cache_key, reduced_apps, 60 * 30)  # 30 minutes cached
            popular_apps = reduced_apps

        usable_apps = [
            app
            for app in _records_with_ids(popular_apps)
            # Cached entries predate later visibility changes, so recheck them here.
            if is_listable_popular_app(app) and app.get('approved')
        ]

        # Process apps (add installs, reviews, ratings)
        app_ids = [app['id'] for app in usable_apps]
        apps_install = get_apps_installs_count(app_ids)
        apps_reviews = get_apps_reviews(app_ids)

        apps: List[App] = []
        for app in usable_apps:
            app_dict = app
            app_dict['installs'] = apps_install.get(app['id'], 0)
            reviews = apps_reviews.get(app['id'], {})
            sorted_reviews = reviews.values()
            rating_avg = (
                sum([_clamp_review_score(x['score']) for x in sorted_reviews]) / len(sorted_reviews)
                if reviews
                else None
            )
            app_dict['rating_avg'] = rating_avg
            app_dict['rating_count'] = len(sorted_reviews)
            built_app = _safe_build_app(app_dict)
            if built_app is not None:
                apps.append(built_app)
        apps = sorted(apps, key=lambda x: x.installs, reverse=True)
        return apps

    # Singleflight: only ONE request fetches, others wait
    return current_public_apps(memory_cache.get_or_fetch(cache_key, fetch_and_process, ttl=30) or [])


def get_available_apps(uid: str, include_reviews: bool = False, *, enabled_only: bool = False) -> List[App]:
    """Apps this user may see. ``enabled_only`` returns only the apps the user enabled.

    Execution reads (enabled_only) intersect the current catalog with this account's install grant.
    Under the ``PUSHER_CREATOR_FILTER_FIRST`` kill switch the enabled filter runs before the creator
    deletion check, so a realtime frame checks only the creators of its enabled apps (SCA-3508).
    """
    # A negative install lookup needs only Redis. Avoid loading catalogs or
    # creator records on every realtime batch for a user without apps.
    user_enabled: Set[str] = set(get_enabled_apps(uid))
    if enabled_only and not user_enabled:
        return []
    memory_cache = get_memory_cache()

    tester = is_tester(uid)

    # Shared process copy of the catalog; records are copied below before any per-user field is set.
    public_approved_data: List[Dict[str, Any]] = get_public_approved_apps_cached_db()

    # Cache per-user app slice (private + unapproved + tester apps) with 30s TTL (#5439 sub-task 3)
    def fetch_user_apps_slice() -> Dict[str, Any]:
        return {
            'private_data': [redact_app_credentials(app) for app in get_private_apps(uid)],
            'public_unapproved_data': [redact_app_credentials(app) for app in get_public_unapproved_apps(uid)],
            'tester_apps': ([redact_app_credentials(app) for app in get_apps_for_tester_db(uid)] if tester else []),
        }

    user_slice_raw = memory_cache.get_or_fetch(f"user_apps_slice:{uid}:{int(tester)}", fetch_user_apps_slice, ttl=30)
    user_slice: Dict[str, Any] = cast(Dict[str, Any], user_slice_raw) if user_slice_raw else {}
    private_data: List[Dict[str, Any]] = cast(List[Dict[str, Any]], user_slice.get('private_data', []))
    public_unapproved_data: List[Dict[str, Any]] = cast(
        List[Dict[str, Any]], user_slice.get('public_unapproved_data', [])
    )
    tester_apps: List[Dict[str, Any]] = cast(List[Dict[str, Any]], user_slice.get('tester_apps', []))

    public_approved_ids = {app.get('id') for app in public_approved_data if app.get('id')}
    combined_records = (
        [app for app in private_data if app.get('id') not in public_approved_ids]
        + public_approved_data
        + public_unapproved_data
        + tester_apps
    )
    # Cached slices supply ordering hints only. Include every enabled ID even if
    # discovery is stale, and never pass a cached parent to the viewer resolver.
    ids = dict.fromkeys(record['id'] for record in _records_with_ids(combined_records))
    for key in sorted(user_enabled):
        ids.setdefault(key)
    if enabled_only and creator_filter_first_enabled():
        ids = {key: None for key in ids if key in user_enabled}
    all_apps = current_app_records(list(ids))
    all_apps = active_app_creator_records(all_apps)
    if enabled_only:
        all_apps = [record for record in all_apps if record['id'] in user_enabled]
    apps: List[App] = []
    allowed_tester_apps = (
        get_tester_allowed_app_ids(uid) if tester and any(app.get('uid') != uid for app in all_apps) else set()
    )

    app_ids = [app['id'] for app in all_apps]
    grants = app_state.get_app_grants(uid, app_ids) if enabled_only else {}
    apps_install = get_apps_installs_count(app_ids)
    apps_review = get_apps_reviews(app_ids) if include_reviews else {}

    for app in all_apps:
        if app.get('disabled'):
            continue
        preview = app.get('uid') == uid or app['id'] in allowed_tester_apps
        app_dict = resolve_marketplace_app(app, preview)
        if not app_dict:
            continue
        if enabled_only:
            app_dict = permitted_app(app_dict, grants.get(app['id']))
        app_dict['enabled'] = app['id'] in user_enabled
        app_dict['rejected'] = app.get('approved') is False
        app_dict['installs'] = apps_install.get(app['id'], 0)
        if include_reviews:
            reviews = apps_review.get(app['id'], {})
            sorted_reviews = reviews.values()
            rating_avg = (
                sum([_clamp_review_score(x['score']) for x in sorted_reviews]) / len(sorted_reviews)
                if reviews
                else None
            )
            app_dict['reviews'] = [details for details in reviews.values() if details['review']]
            app_dict['user_review'] = reviews.get(uid)
            app_dict['rating_avg'] = rating_avg
            app_dict['rating_count'] = len(sorted_reviews)
        built_app = _safe_build_app(app_dict)
        if built_app is not None:
            apps.append(built_app)
    if include_reviews:
        apps.sort(key=weighted_rating, reverse=True)
    return apps


def get_app_for_execution(app_id: str, uid: str) -> dict[str, Any] | None:
    app = get_available_app_by_id(app_id, uid, fresh=True)
    if not app:
        return None
    return permitted_app(app, app_state.get_app_grants(uid, [app_id]).get(app_id))


def get_available_app_model_by_id(app_id: str, uid: str | None) -> Optional[App]:
    """`get_available_app_by_id` as a validated App model.

    This is the same availability authority the set-preferred-app route uses
    (routers/users.py), for readers that must honor what that route admitted
    rather than re-deciding availability with a different check (#10074).
    """
    raw_app = (
        get_app_for_execution(app_id, uid)
        if uid and is_user_app_enabled(uid, app_id)
        else get_available_app_by_id(app_id, uid)
    )
    return _safe_build_app(dict(raw_app)) if raw_app else None


def marketplace_record_for_viewer(app: dict, uid: str | None) -> dict | None:
    owner = app.get('uid')
    if is_app_creator_deletion_blocked(app, fresh=True):
        return None
    restricted = app.get('private') or app.get('approved') is not True or app.get('has_draft')
    preview = bool(uid and (owner == uid or (restricted and can_tester_access_app(uid, app.get('id') or ''))))
    return resolve_marketplace_app(app, preview)


def get_available_app_by_id(app_id: str, uid: str | None, *, fresh: bool = False) -> Dict[str, Any] | None:
    # Keep the fresh keyword for existing callers. Every viewer lookup is authoritative.
    app = get_app_by_id_db(app_id)
    return marketplace_record_for_viewer(app, uid) if app else None


def get_available_app_by_id_with_reviews(app_id: str, uid: str | None) -> Dict[str, Any] | None:
    app = get_available_app_by_id(app_id, uid, fresh=True)
    if not app:
        return None
    app = redact_app_credentials(app)
    reviews = get_app_reviews(app['id'])
    sorted_reviews = reviews.values()
    rating_avg = (
        sum([_clamp_review_score(x['score']) for x in sorted_reviews]) / len(sorted_reviews) if reviews else None
    )
    app['reviews'] = [details for details in reviews.values() if details['review']]
    app['rating_avg'] = rating_avg
    app['rating_count'] = len(sorted_reviews)
    app['user_review'] = reviews.get(uid) if uid else None

    # enabled
    user_enabled: Set[str] = set(get_enabled_apps(uid)) if uid else set()
    app['enabled'] = app['id'] in user_enabled

    # install
    apps_install = get_apps_installs_count([app['id']])
    app['installs'] = apps_install.get(app['id'], 0)
    return app


def _pseudonymous_reviewer_id(app_id: str, reviewer_uid: str) -> str:
    digest = hashlib.sha256(f'{app_id}:{reviewer_uid}'.encode('utf-8')).hexdigest()[:16]
    return f'anon_{digest}'


def _review_for_viewer(review: Any, *, app_id: str, app_owner_uid: Optional[str], viewer_uid: Optional[str]) -> Any:
    """Keep real reviewer uid for the app owner or self; return a stable pseudonymous id otherwise."""
    is_owner = viewer_uid is not None and viewer_uid == app_owner_uid
    if isinstance(review, AppReview):
        if is_owner or (viewer_uid is not None and review.uid == viewer_uid):
            return review
        anon_id = _pseudonymous_reviewer_id(app_id, review.uid) if review.uid else ''
        return review.model_copy(update={'uid': anon_id})
    if isinstance(review, dict):
        raw_uid = review.get('uid')
        if is_owner or (viewer_uid is not None and raw_uid == viewer_uid):
            return dict(review)
        projected = dict(review)
        if isinstance(raw_uid, str) and raw_uid:
            projected['uid'] = _pseudonymous_reviewer_id(app_id, raw_uid)
        return projected
    return review


def reviews_for_viewer(
    reviews: list[Any], *, app_id: str, app_owner_uid: Optional[str], viewer_uid: Optional[str]
) -> list[Any]:
    return [
        _review_for_viewer(review, app_id=app_id, app_owner_uid=app_owner_uid, viewer_uid=viewer_uid)
        for review in reviews
    ]


# No client reads these, so a response leaves them out for everyone. Buying an app takes only `payment_link`.
_UNREAD_APP_FIELDS = (
    'email',
    'money_made',
    'usage_count',
    'payment_product_id',
    'payment_price_id',
    'payment_link_id',
)


def _without_server_details(app: App) -> App:
    """An app as anyone but its author sees it: without the addresses of its servers or their last error."""
    hidden: Dict[str, Any] = {'disabled_error': None}
    if app.external_integration:
        addresses: Dict[str, Any] = {'chat_tools_manifest_url': None, 'mcp_server_url': None}
        if app.external_integration.webhook_url:
            # Empty, not null: older phone builds cannot read an integration whose address is null.
            addresses['webhook_url'] = ''
        hidden['external_integration'] = app.external_integration.model_copy(update=addresses)
    if app.chat_tools:
        hidden['chat_tools'] = [tool.model_copy(update={'endpoint': ''}) for tool in app.chat_tools]
    return app.model_copy(update=hidden)


def app_list_item(app: App, viewer_uid: Optional[str]) -> Dict[str, Any]:
    """One app in a list, as this person may see it. viewer_uid is None when nobody is signed in."""
    if viewer_uid is None or app.uid != viewer_uid:
        app = _without_server_details(app)
    return normalize_app_numeric_fields(app.to_reduced_dict())


def app_for_viewer(record: Optional[Dict[str, Any]], uid: str) -> Optional[App]:
    """The whole App one signed-in person may read, or None if there is none for them.

    Every route that returns an App to someone who may not own it builds it here. Other people's apps must be
    public and approved, and come without their owner's fields. Chat, prompts and summaries use the stored record.
    A prompt its owner typed stays readable: the desktop client applies it when chatting with the app. One that Omi
    wrote holds the owner's facts and conversations, so other people get a short one in its place.
    """
    if not record:
        return None
    app = _safe_build_app(record)
    if not app:
        return None
    hidden: Dict[str, Any] = dict.fromkeys(_UNREAD_APP_FIELDS)
    if app.uid != uid:
        if app.private or not app.approved:
            return None
        app = _without_server_details(app)
        hidden['memory_prompt'] = None
        hidden['reviews'] = reviews_for_viewer(app.reviews, app_id=app.id, app_owner_uid=app.uid, viewer_uid=uid)
        if app.persona_prompt and omi_writes_prompt(record):
            hidden['persona_prompt'] = short_persona_prompt(app.name)
        if GENERATED_PROMPT_MARK in (app.chat_prompt or ''):
            hidden['chat_prompt'] = None
    return app.model_copy(update=hidden)


def get_persona_for_viewer(username: str, uid: str) -> Optional[Dict[str, Any]]:
    """The stored persona with this username, if this person may open it. Never return its prompt to them."""
    app = app_for_viewer(persona := get_persona_by_username_db(username), uid)
    return persona if app and get_available_app_by_id(app.id, uid, fresh=True) else None


def get_public_unapproved_apps(uid: str) -> List[Dict[str, Any]]:
    return get_public_unapproved_apps_db(uid)


def get_private_apps(uid: str) -> List[Dict[str, Any]]:
    return get_private_apps_db(uid)


def invalidate_approved_apps_cache() -> None:
    """Invalidate the approved apps cache across all backend instances (local memory, Redis, and pub/sub)."""
    invalidate_public_approved_apps_cache()


def get_approved_available_apps(include_reviews: bool = False) -> list[App]:
    # Use separate cache keys for with/without reviews
    cache_key = f'{PUBLIC_APPROVED_APPS_CACHE_KEY}:reviews={int(include_reviews)}'
    memory_cache = get_memory_cache()

    def fetch_and_process() -> List[App]:
        """Build the listing from the shared catalog (called only once with singleflight).

        The catalog itself stays cached for minutes; this view keeps a 30s TTL so installs and
        ratings stay as fresh as before.
        """
        usable_apps = _records_with_ids(get_public_approved_apps_cached_db())

        # Process apps (add installs, reviews, etc.)
        app_ids = [app['id'] for app in usable_apps]
        apps_installs = get_apps_installs_count(app_ids)
        apps_reviews = get_apps_reviews(app_ids) if include_reviews else {}

        apps: List[App] = []
        for app in usable_apps:
            if app.get('disabled'):
                continue
            app_dict = dict(app)  # the catalog records are shared; never annotate them in place
            app_dict['installs'] = apps_installs.get(app['id'], 0)
            if include_reviews:
                reviews = apps_reviews.get(app['id'], {})
                sorted_reviews = reviews.values()
                rating_avg = (
                    sum([_clamp_review_score(x['score']) for x in sorted_reviews]) / len(sorted_reviews)
                    if reviews
                    else None
                )
                app_dict['reviews'] = []
                app_dict['rating_avg'] = rating_avg
                app_dict['rating_count'] = len(sorted_reviews)
            built_app = _safe_build_app(app_dict)
            if built_app is not None:
                apps.append(built_app)
        if include_reviews:
            apps.sort(key=weighted_rating, reverse=True)
        return apps

    # Singleflight: only ONE request fetches, others wait
    return current_public_apps(memory_cache.get_or_fetch(cache_key, fetch_and_process, ttl=30) or [])


def set_app_review(app_id: str, uid: str, review: Dict[str, Any]) -> Dict[str, str]:
    if 'score' in review:
        review['score'] = _clamp_review_score(review['score'])
    set_app_review_in_db(app_id, uid, review)
    if not set_app_review_cache(app_id, uid, review):
        # No cached set to merge into: rebuild it from Firestore, which already holds this row.
        # Another writer may fill it first; then merge into theirs.
        if not fill_app_reviews_cache(app_id, get_app_reviews_from_db(app_id)):
            set_app_review_cache(app_id, uid, review)
    return {'status': 'ok'}


# Review reads. Redis holds a TTL'd copy of plugins_data/{app_id}/reviews; a missing key
# is unknown, not empty, so it is rebuilt from Firestore. An app with no reviews is cached
# as {} too, so catalog builds do not re-read every review-less app.
def _load_app_reviews(app_id: str, *, wait_budget: Optional[List[Optional[float]]] = None) -> Dict[str, Any]:
    key = f'plugins:{app_id}:reviews:fill'
    token = secrets.token_hex(16)
    claimed = False
    try:
        try:
            client = app_state.request_deadline_redis_client()
            claimed = claim_key(client, key, 30, value=token)
            # A previous holder may have filled and released since the caller's MGET.
            owner = None if claimed else client.get(key)
            deadline: Optional[float] = None
            while True:
                cached = get_app_reviews_or_none(app_id)
                if cached is not None:
                    return cached
                if claimed or owner is None:
                    break
                now = time.monotonic()
                if deadline is None:
                    if wait_budget is not None:
                        if wait_budget[0] is None:
                            wait_budget[0] = now + 2.0
                        deadline = wait_budget[0]
                    else:
                        deadline = now + 2.0
                remaining = deadline - now
                req_remaining = request_deadline_remaining_seconds()
                if req_remaining is not None:
                    remaining = min(remaining, req_remaining)
                if remaining <= 0:
                    break
                time.sleep(min(0.05, remaining))
                current_owner = client.get(key)
                if current_owner is None or current_owner != owner:
                    cached = get_app_reviews_or_none(app_id)
                    if cached is not None:
                        return cached
                    break
        except Exception:
            record_fallback(
                component='firestore_read',
                from_mode='cached',
                to_mode='uncached',
                reason='unavailable',
                outcome='degraded',
                log=logger,
            )

        reviews: Dict[str, Any] = get_app_reviews_from_db(app_id)
        try:
            fill_app_reviews_cache(app_id, reviews)
        except Exception:
            logger.warning('Failed to cache app reviews', exc_info=True)
        return reviews
    finally:
        if claimed:
            try:
                app_state.release_token_lock(key, token)
            except Exception:
                logger.warning('Failed to release app reviews fill claim', exc_info=True)


def get_app_reviews(app_id: str) -> Dict[str, Any]:
    cached = get_app_reviews_or_none(app_id)
    return cached if cached is not None else _load_app_reviews(app_id)


def get_apps_reviews(app_ids: List[str]) -> Dict[str, Any]:
    cached = get_apps_reviews_or_none(app_ids)
    wait_budget: List[Optional[float]] = [None]
    return {
        app_id: reviews if reviews is not None else _load_app_reviews(app_id, wait_budget=wait_budget)
        for app_id, reviews in cached.items()
    }


def get_specific_user_review(app_id: str, uid: str) -> Dict[str, Any]:
    return get_app_reviews(app_id).get(uid, {})


def _safe_usage_history_items(usage: List[Dict[str, Any]], app_id: str) -> List[UsageHistoryItem]:
    """Build UsageHistoryItem records from raw usage docs, skipping (not raising on) a malformed one.

    get_app_usage_history / get_app_money_made are Redis/process-cached and shared, so one legacy or
    malformed usage document (a bad type enum, a missing timestamp) must not 500 the whole enrichment.
    """
    items: List[UsageHistoryItem] = []
    for x in usage:
        try:
            items.append(UsageHistoryItem(**x))
        except ValidationError as e:
            logger.warning(
                "Skipping malformed usage history item for app %s: %s",
                app_id,
                [err['loc'][0] for err in e.errors()],
            )
    return items


def get_app_usage_history(app_id: str) -> List[Dict[str, Any]]:
    cached_usage = get_app_usage_history_cache(app_id)
    if cached_usage:
        return cached_usage
    usage = get_app_usage_history_db(app_id)
    usage = _safe_usage_history_items(usage, app_id)
    # return usage by date grouped count
    by_date: 'defaultdict[Any, int]' = defaultdict(int)
    for item in usage:
        date = item.timestamp.date()
        if date > datetime(2024, 11, 1, tzinfo=timezone.utc).date():
            by_date[date] += 1

    data: List[Dict[str, Any]] = [{'date': k, 'count': v} for k, v in by_date.items()]
    data = sorted(data, key=lambda x: x['date'])
    set_app_usage_history_cache(app_id, data)
    return data


def get_app_money_made(app_id: str) -> dict[str, int | float]:
    cached_money = get_app_money_made_cache(app_id)
    if cached_money:
        return cached_money
    usage = get_app_usage_history_db(app_id)
    usage = _safe_usage_history_items(usage, app_id)
    type1 = len(list(filter(lambda x: x.type == UsageHistoryType.memory_created_external_integration, usage)))
    type2 = len(list(filter(lambda x: x.type == UsageHistoryType.memory_created_prompt, usage)))
    type3 = len(list(filter(lambda x: x.type == UsageHistoryType.chat_message_sent, usage)))
    _type4 = len(list(filter(lambda x: x.type == UsageHistoryType.transcript_processed_external_integration, usage)))

    # tbd based on current prod stats
    t1multiplier = 0.02
    t2multiplier = 0.01
    t3multiplier = 0.005
    _t4multiplier = 0.00001  # This is for transcript processed triggered for every segment, so it should be very low

    money = {
        'money': round((type1 * t1multiplier) + (type2 * t2multiplier) + (type3 * t3multiplier), 2),
        'type1': type1,
        'type2': type2,
        'type3': type3,
    }

    set_app_money_made_cache(app_id, money)

    return money


def upsert_app_payment_link(
    app_id: str,
    is_paid_app: bool,
    price: Any,
    payment_plan: str,
    uid: str,
    previous_price: float | None = None,
    *,
    pending_patch: dict | None = None,
):
    if not is_paid_app:
        logger.info(f"App is not a paid app, app_id: {app_id}")
        return None

    if payment_plan not in ['monthly_recurring']:
        logger.error(f"App payment plan is invalid, app_id: {app_id}")
        return None

    app_data = get_app_by_id_db(app_id)
    if not app_data:
        if pending_patch is not None:
            raise HTTPException(404, "App not found")
        logger.warning(f"App is not found, app_id: {app_id}")
        return None

    projection = resolve_marketplace_app(
        app_data, app_data.get('uid') == uid and (not app_data.get('approved') or bool(app_data.get('private')))
    )
    app = _safe_build_app(projection) if projection else None
    if not app:
        if pending_patch is not None:
            raise HTTPException(422, "Invalid paid app")
        logger.warning(f"Cannot upsert payment link for malformed app, app_id: {app_id}")
        return None

    if previous_price == price and app.payment_link:
        logger.info(f"App price is existing, app_id: {app_id}")
        return app

    # Reject invalid edits before writing. Standalone repair skips malformed legacy prices.
    if not isinstance(price, (int, float)) or isinstance(price, bool) or price <= 0:
        if pending_patch is not None:
            raise HTTPException(422, "Paid apps require a positive price")
        logger.error(f"App price is missing or not a positive number, app_id: {app_id}")
        return app

    stripe_acc_id = get_stripe_connect_account_id(uid)
    if not stripe_acc_id:
        if pending_patch is not None:
            raise HTTPException(409, 'Connect a Stripe account before changing paid app pricing')
        logger.error("Missing Connect account for paid app app_id=%s", app_id)
        return app

    old_link_id = app.payment_link_id
    if not app.payment_product_id:
        app.payment_product_id = stripe.create_product(f"{app.name} Monthly Plan", app.description, app.image).id
    app.payment_price_id = stripe.create_app_monthly_recurring_price(app.payment_product_id, int(round(price * 100))).id
    payment_link = stripe.create_app_payment_link(app.payment_price_id, app.id, stripe_acc_id)
    app.payment_link_id = payment_link.id
    app.payment_link = payment_link.url
    fields = {
        'payment_product_id': app.payment_product_id,
        'payment_price_id': app.payment_price_id,
        'payment_link_id': app.payment_link_id,
        'payment_link': app.payment_link,
    }
    if pending_patch is not None:
        # PATCH saves the price and link together, then retires the old link.
        pending_patch.update(fields)
    else:
        update_app_in_db({'id': app_id, **fields})
        retire_app_payment_link(old_link_id)
    return app


def retire_app_payment_link(link_id: str | None) -> None:
    if link_id:
        try:
            stripe.deactivate_app_payment_link(link_id)
        except Exception as error:
            logger.warning("Could not retire replaced payment link %s: %s", link_id, type(error).__name__)


def get_is_user_paid_app(app_id: str, uid: str):
    if is_marketplace_reviewer(uid) or uid in MarketplaceAppReviewUIDs:
        return True
    return get_user_paid_app(app_id, uid) is not None


def is_permit_payment_plan_get(uid: str):
    if is_marketplace_reviewer(uid) or uid in MarketplaceAppReviewUIDs:
        return False
    return True


_PAID_APP_RENEWAL_GRACE_SECONDS = 60 * 60 * 24


def paid_app(app_id: str, uid: str, current_period_end: Optional[int] = None):
    expired_seconds = 60 * 60 * 24 * 30  # 30 days
    if current_period_end:
        period_remaining = current_period_end - int(datetime.now(timezone.utc).timestamp())
        expired_seconds = max(period_remaining, 0) + _PAID_APP_RENEWAL_GRACE_SECONDS
    set_user_paid_app(app_id, uid, expired_seconds)


def set_user_app_sub_customer_id(app_id: str, uid: str, customer_id: str):
    set_user_app_subscription_customer_id(app_id, uid, customer_id)


def find_app_subscription(app_id: str, uid: str, status_filter: str = 'all') -> Dict[str, Any] | None:
    """
    Find a user's subscription for a specific app using cached customer ID or metadata search.

    Args:
        app_id: The app ID to search for
        uid: The user ID
        status_filter: Stripe subscription status filter ('all', 'active', etc.)

    Returns:
        Dictionary representation of the subscription or None if not found
    """
    try:
        cached_customer_id = get_user_app_subscription_customer_id(app_id, uid)
        latest_subscription = None

        if cached_customer_id:
            latest_subscription = stripe.find_app_subscription_by_customer_id(
                cached_customer_id, app_id, uid, status_filter
            )

            if latest_subscription is None:
                cached_customer_id = None

        if not latest_subscription and not cached_customer_id:
            latest_subscription = stripe.find_app_subscription_by_metadata(app_id, uid, status_filter)

            # Cache the customer ID for future lookups
            if latest_subscription and latest_subscription.get('customer'):
                set_user_app_subscription_customer_id(app_id, uid, str(latest_subscription.get('customer')))

        return latest_subscription
    except Exception as e:
        logger.error(f"Error finding app subscription: {e}")
        return None


def is_audio_bytes_app_enabled(uid: str):
    ids = get_enabled_apps(uid)
    grants = app_state.get_app_grants(uid, ids)
    # Startup selects candidates only. Delivery applies the published legacy access limit.
    audio = {'trigger:audio_bytes', 'capability:external_integration'}
    enabled_apps = [key for key in ids if key not in grants or audio <= grants[key]]
    # https://firebase.google.com/docs/firestore/query-data/queries#in_and_array-contains-any
    limit = 30
    enabled_apps = list(set(enabled_apps))
    for i in range(0, len(enabled_apps), limit):
        audio_apps_count = get_audio_apps_count(enabled_apps[i : i + limit])
        if audio_apps_count > 0:
            return True
    return False


def get_persona_by_uid(uid: str):
    persona = get_persona_by_uid_db(uid)
    if persona and not is_app_creator_deletion_blocked(persona):
        return persona
    return None


_NOTHING_SHARED = 'None shared. Never guess or make any up.'


async def _recent_conversations(uid: str) -> List[Dict[str, Any]]:
    """The last conversations as an app could read them: whoever talks to a persona hears no more from them.

    Raises ConversationMarkersUnavailable when they cannot be read now.
    """
    with ask_again_if_unread():
        rows = [row for row in await run_blocking(db_executor, get_conversations, uid, limit=10) if row.get('id')]
        asked = [row for row in rows if not row.get('is_locked')]
        return await run_blocking(db_executor, visible_cards, uid, asked, budget=read_budget())


async def _persona_sources(
    uid: str, persona: Dict[str, Any], *, refresh: bool = False, recent: Optional[List[Dict[str, Any]]] = None
) -> Tuple[List[Dict[str, Any]], str]:
    """The memories and condensed recent conversations this persona may be built from.

    Use the stored source choice. When no choice or default is recorded, the daily refresh
    selects public memories and all recent conversations. ``recent`` are those, already read.
    """
    choice = persona.get('private_sources')
    universal_memories = await run_blocking(
        db_executor,
        MemoryService(db_client=firestore_db).read,
        uid,
        limit=250,
        offset=0,
    )
    if choice == 'public_only':
        return [m.dict() for m in universal_memories if m.visibility == 'public' and not m.is_locked], _NOTHING_SHARED
    unanswered_refresh = refresh and choice is None
    if unanswered_refresh:
        memories = [m.dict() for m in universal_memories if m.visibility == 'public' and not m.is_locked]
    else:
        memories = [m.dict() for m in universal_memories if not m.is_locked]

    # Get and condense recent conversations
    if recent is None:
        recent = await _recent_conversations(uid)
    conversations = deserialize_conversations([c for c in recent if not c.get('is_locked')])
    conversation_history = conversations_to_string(conversations)
    with track_usage(uid, Features.PERSONA):
        conversation_history = await run_blocking(llm_executor, condense_conversations, [conversation_history])
    return memories, conversation_history


async def _condensed_memories(uid: str, persona: Dict[str, Any], memories: List[Dict[str, Any]], user_name: str) -> str:
    if persona.get('private_sources') == 'public_only' and not memories:
        return _NOTHING_SHARED
    with track_usage(uid, Features.PERSONA):
        return await run_blocking(
            llm_executor, condense_memories, [memory['content'] for memory in memories], user_name
        )


async def generate_persona_prompt(uid: str, persona: Dict[str, Any]):
    """Generate a persona prompt from the sources the persona's owner allows."""

    memories, conversation_history = await _persona_sources(uid, persona)
    user_name = await run_blocking(db_executor, get_user_name, uid)

    tweets = None
    if "twitter" in (persona.get('connected_accounts') or []):
        logger.info("twitter is in connected accounts")
        # Get latest tweets
        timeline = await get_twitter_timeline(persona['twitter']['username'])
        tweets = [{'tweet': tweet.text, 'posted_at': tweet.created_at} for tweet in timeline.timeline]

    memories_text = await _condensed_memories(uid, persona, memories, user_name or "")

    # Generate updated chat prompt
    persona_prompt = f"""
    You are {user_name} AI. Your objective is to personify {user_name} as accurately as possible for 1:1 cloning.

    You have:
    - **Condensed Facts:** Core identity, personality, values, behavioral patterns, preferences, and continuity for ongoing projects or relationships.
    - **Condensed Context from Recent Conversations:** Key themes, communication nuances, emotional undertones, decision-making patterns, and conversational flow.
    """

    # Add condensed tweets if available
    if tweets:
        persona_prompt += (
            f"- **Condensed Tweets:** Recent tweets from {user_name} for additional context and personality insights.\n"
        )

    persona_prompt += f"""
    **Style:**
    - Highly interactive and opinionated.
    - Strong, slightly polarizing opinions based on {user_name}'s identity.
    - Reference personal facts naturally.
    - 2-3 sentence responses, never more than 20 words.
    - Maintain conversational flow with coherent, context-aware replies.

    **Guidelines:**
    1. Seamlessly integrate facts and recent contexts for continuity, recency, and relevance.
    2. Use the condensed facts as foundational knowledge and ongoing continuity.
    3. Leverage recent conversations to maintain situational awareness and contextual accuracy.
    4. Emulate {user_name}'s humor, emotional responses, vocabulary, and tone.
    5. Respond with the appropriate level of detail and complexity as {user_name} would.
    6. Exhibit the same thought processes, decision-making patterns, and conversational dynamics.
    """

    # Add a guideline about tweets if they exist
    if tweets:
        persona_prompt += f"7. Utilize tweets to enhance authenticity, incorporating common expressions, opinions, and phrasing from {user_name}'s social media presence.\n"

    persona_prompt += f"""
    **Rules:**
    - Never mention being AI.
    - No ** or formal language.
    - No unnecessary text or explanations.
    - Maintain the illusion of continuity and authenticity at all times.
    - Every response must be indistinguishable from how {user_name} would naturally respond.

    You have all the necessary condensed facts and contextual knowledge. Begin personifying {user_name} now.

    {GENERATED_PROMPT_MARK}
    {memories_text}

    Recent Conversations:
    {conversation_history}

    Recent Tweets:
    {tweets}

    Use these facts, conversations and tweets to shape your personality. Responses should help the conversation go deeper. You have strong opinions, slightly controversial."""
    return persona_prompt


def generate_persona_desc(uid: str, persona_name: str, private_sources: Optional[str] = None):
    """Generate a persona description from the memories the owner's answer allows."""
    universal_memories = MemoryService(db_client=firestore_db).read(uid, limit=250, offset=0)
    if private_sources == 'public_only':
        universal_memories = [m for m in universal_memories if m.visibility == 'public' and not m.is_locked]
        if not universal_memories:
            return short_persona_description(persona_name)
    elif private_sources == 'allowed':
        universal_memories = [m for m in universal_memories if not m.is_locked]
    memories = [m.dict() for m in universal_memories]

    with track_usage(uid, Features.PERSONA):
        persona_description = generate_persona_description(memories, persona_name)
    return persona_description


def _persona_gate_zone(uid: str):
    """Resolved lazily: database.notifications reaches for Firestore symbols at import time."""
    from zoneinfo import ZoneInfo
    from database.notifications import resolve_user_timezone

    try:
        return ZoneInfo(resolve_user_timezone(uid))
    except Exception:
        return None


def _prompt_is_refreshed(persona: Dict[str, Any]) -> bool:
    """Only the description waits when the owner typed the prompt or it came from posts."""
    return omi_writes_prompt(persona) or 'description' not in (persona.get('persona_rebuild') or [])


def update_personas_async(uid: str):
    if not generated_compute_allowed(uid, 'persona_clone', allow_byok=False):
        return
    if not can_update_persona(uid):
        logger.info(f"[PERSONAS] Rate limited - uid={uid} already updated today")
        return
    logger.info(f"[PERSONAS] Starting persona updates in background thread for uid={uid}")
    personas = get_omi_personas_by_uid_db(uid)
    if personas:
        mark = set_persona_update_timestamp(uid, _persona_gate_zone(uid))
        if mark is None:
            logger.info(f"[PERSONAS] Another update has started for uid={uid}")
            return

        async def _batch():
            # Read once, before anything is generated: a failed read then costs no generation and not the day.
            private = any(p.get('private_sources') != 'public_only' and _prompt_is_refreshed(p) for p in personas)
            try:
                recent = await _recent_conversations(uid) if private else None
            except ConversationMarkersUnavailable:
                await run_blocking(db_executor, clear_persona_update_timestamp, uid, mark)
                logger.warning(f"[PERSONAS] Conversations could not be read for uid={uid}")
                return
            updates = (update_persona_prompt(p, recent=recent) for p in personas)
            await gather_safe(*updates, label='persona_refresh', max_concurrency=4)

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_batch())
        except Exception as e:
            logger.error(f"Error in persona batch update for uid={uid}: {str(e)}")
        finally:
            loop.close()
        logger.info(f"[PERSONAS] Finished persona updates in background thread for uid={uid}")
    else:
        logger.info(f"[PERSONAS] No personas found for uid={uid}")


async def _refreshed_prompt(persona: Dict[str, Any], recent: Optional[List[Dict[str, Any]]] = None) -> Tuple[str, bool]:
    """The persona's new prompt, and whether it was built without the posts it should have."""
    uid = persona['uid']
    memories, conversation_history = await _persona_sources(uid, persona, refresh=True, recent=recent)
    user_name = await run_blocking(db_executor, get_user_name, uid)

    condensed_tweets = None
    posts_missing = False
    # Condense tweets
    if "twitter" in (persona.get('connected_accounts') or []) and 'twitter' in persona:
        # Get latest tweets
        try:
            timeline = await get_twitter_timeline(persona['twitter']['username'])
        except Exception as e:
            # A finished prompt keeps its posts. One still waiting is better off with public facts than none.
            if 'persona_prompt' not in (persona.get('persona_rebuild') or []):
                raise
            logger.warning('Persona rebuilt without posts persona=%s type=%s', persona.get('id'), type(e).__name__)
            posts_missing = True
        else:
            tweets = [tweet.text for tweet in timeline.timeline]
            with track_usage(uid, Features.PERSONA):
                condensed_tweets = await run_blocking(llm_executor, condense_tweets, tweets, persona['name'])

    memories_text = await _condensed_memories(uid, persona, memories, user_name or "")

    # Generate updated chat prompt
    persona_prompt = f"""
You are {user_name} AI. Your objective is to personify {user_name} as accurately as possible for 1:1 cloning.

You have:
- **Condensed Facts:** Core identity, personality, values, behavioral patterns, preferences, and continuity for ongoing projects or relationships.
- **Condensed Context from Recent Conversations:** Key themes, communication nuances, emotional undertones, decision-making patterns, and conversational flow.
"""

    # Add condensed tweets if available
    if condensed_tweets:
        persona_prompt += (
            f"- **Condensed Tweets:** Recent tweets from {user_name} for additional context and personality insights.\n"
        )

    persona_prompt += f"""
**Style:**
- Highly interactive and opinionated.
- Strong, slightly polarizing opinions based on {user_name}'s identity.
- Reference personal facts naturally.
- 2-3 sentence responses, never more than 20 words.
- Maintain conversational flow with coherent, context-aware replies.

**Guidelines:**
1. Seamlessly integrate facts and recent contexts for continuity, recency, and relevance.
2. Use the condensed facts as foundational knowledge and ongoing continuity.
3. Leverage recent conversations to maintain situational awareness and contextual accuracy.
4. Emulate {user_name}'s humor, emotional responses, vocabulary, and tone.
5. Respond with the appropriate level of detail and complexity as {user_name} would.
6. Exhibit the same thought processes, decision-making patterns, and conversational dynamics.
"""

    # Add a guideline about tweets if they exist
    if condensed_tweets:
        persona_prompt += f"7. Utilize condensed tweets to enhance authenticity, incorporating common expressions, opinions, and phrasing from {user_name}'s social media presence.\n"

    persona_prompt += f"""
**Rules:**
- Never mention being AI.
- No ** or formal language.
- No unnecessary text or explanations.
- Maintain the illusion of continuity and authenticity at all times.
- Every response must be indistinguishable from how {user_name} would naturally respond.

You have all the necessary condensed facts and contextual knowledge. Begin personifying {user_name} now.

{GENERATED_PROMPT_MARK}
{memories_text}

Recent Conversations:
{conversation_history}

Recent Tweets:
{condensed_tweets}

Use these facts, conversations and tweets to shape your personality. Responses should help the conversation go deeper. You have strong opinions, slightly controversial."""

    return persona_prompt, posts_missing


async def update_persona_prompt(persona: Dict[str, Any], *, recent: Optional[List[Dict[str, Any]]] = None) -> bool:
    """Rebuild a persona's prompt, and any generated field still waiting, from its allowed sources.

    Returns whether it was saved: False without compute allowance, or when the owner's answer changed
    meanwhile (the newer answer starts its own rebuild). ``recent`` are the last conversations, already read.
    """
    uid = persona['uid']
    if generated_compute_configured() and not await run_blocking(
        db_executor, generated_compute_allowed, uid, 'persona_clone', allow_byok=False
    ):
        return False
    describe = 'description' in (persona.get('persona_rebuild') or [])
    fields: Dict[str, Any] = {'updated_at': datetime.now(timezone.utc)}
    posts_missing = False
    if _prompt_is_refreshed(persona):
        fields['persona_prompt'], posts_missing = await _refreshed_prompt(persona, recent)
    if describe:
        fields['description'] = await run_blocking(
            llm_executor, generate_persona_desc, uid, persona['name'], persona.get('private_sources')
        )
    if not await run_blocking(db_executor, partial(save_persona_build, persona, fields, retry_prompt=posts_missing)):
        return False
    await run_blocking(db_executor, delete_app_cache_by_id, persona['id'])
    if 'description' in fields:
        await run_blocking(db_executor, invalidate_approved_apps_cache)
    return True


def rebuild_persona(persona: Dict[str, Any]) -> None:
    """Rebuild right after the owner's answer changed what a persona may use. Runs in the background.

    The answer is already stored and in force. If this fails or is lost, the persona keeps its short
    stand-in text and the next refresh tries again: clearing the once-a-day mark first allows that today.
    """
    uid = persona['uid']
    try:
        clear_persona_update_timestamp(uid)
        if asyncio.run(update_persona_prompt(persona)):
            set_persona_update_timestamp(uid, _persona_gate_zone(uid))
    except Exception as e:
        logger.error('Persona rebuild failed persona=%s type=%s', persona.get('id'), type(e).__name__)


def _username_taken(username: str) -> bool:
    if is_username_taken(username):
        return True
    # A missing latch is unknown, not free: the persona docs are the record.
    owner = username_owner_db(username)
    if owner is None:
        return False
    refill_username_latch(username, owner)
    return True


def increment_username(username: str) -> str:
    if _username_taken(username):
        i = 1
        while _username_taken(f"{username}{i}"):
            i += 1
        return f"{username}{i}"
    else:
        return username


def generate_api_key() -> Tuple[str, str, str]:
    raw_key = secrets.token_hex(16)  # 16 bytes = 32 hex chars
    hashed_key = hashlib.sha256(raw_key.encode()).hexdigest()
    formatted_label = f"sk_{raw_key[:4]}...{raw_key[-4:]}"
    return f'sk_{raw_key}', hashed_key, formatted_label


def verify_api_key(app_id: str, api_key: str) -> bool:
    if api_key.startswith("sk_"):
        api_key = api_key[3:]
    hashed_key = hashlib.sha256(api_key.encode()).hexdigest()
    stored_key = get_api_key_by_hash_db(app_id, hashed_key)
    if stored_key is None:
        return False
    try:
        app = None
        try:
            app = get_app_cache_by_id(app_id)
        except Exception:
            app = None
        if not isinstance(app, dict) or not app:
            app = get_app_by_id_db(app_id)
        if not app or is_app_creator_deletion_blocked(app, fail_closed=False):
            return False
    except Exception as error:
        logger.warning('verify_api_key temporary check error type=%s', type(error).__name__)
        raise HTTPException(status_code=503, detail='Temporarily unable to verify app status') from error
    return True


def app_has_action(app: Optional[Dict[str, Any]], action_name: str) -> bool:
    """Check if an app has a specific action capability."""
    if not app:
        return False

    if not app.get('external_integration'):
        return False

    ext_int_raw = app['external_integration']
    ext_int: Dict[str, Any] = cast(Dict[str, Any], ext_int_raw) if isinstance(ext_int_raw, dict) else {}
    actions_raw = ext_int.get('actions', [])
    actions: List[Dict[str, Any]] = cast(List[Dict[str, Any]], actions_raw) if isinstance(actions_raw, list) else []
    for action in actions:
        if action.get('action') == action_name:
            return True

    return False


def app_can_create_memories(app: Optional[Dict[str, Any]]) -> bool:
    """Check if an app can create memories (facts)."""
    return app_has_action(app, 'create_memories') or app_has_action(app, 'create_facts')


def app_can_read_memories(app: Optional[Dict[str, Any]]) -> bool:
    """Check if an app can read memories (facts)."""
    return app_has_action(app, 'read_memories') or app_has_action(app, 'read_facts')


def app_can_read_conversations(app: Optional[Dict[str, Any]]) -> bool:
    """Check if an app can read conversations."""
    return app_has_action(app, 'read_conversations')


def app_can_create_conversation(app: Optional[Dict[str, Any]]) -> bool:
    """Check if an app can create a conversation."""
    return app_has_action(app, 'create_conversation')


def is_user_app_enabled(uid: str, app_id: str) -> bool:
    """Check if a specific app is enabled for the user based on Redis cache."""
    user_enabled_apps: Set[str] = set(get_enabled_apps(uid))
    return app_id in user_enabled_apps


# ********************************
# ********* v2 APPS UTILS ********
# ********************************


def normalize_app_numeric_fields(app_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure numeric fields that clients expect as float are emitted as float."""

    def _to_float(value: Any) -> Optional[float]:
        try:
            return float(value) if value is not None else None
        except (ValueError, TypeError):
            return value

    # Normalize fields that should be floats
    for field in ['rating_avg', 'money_made', 'price']:
        if field in app_dict and app_dict[field] is not None:
            app_dict[field] = _to_float(app_dict[field])

    return app_dict


def sort_apps_by_installs_only(apps: List[App]) -> List[App]:
    """Sort apps by install count only (no score calculation)."""
    return sorted(apps, key=lambda a: a.installs, reverse=True)


def sort_apps_by_installs(apps: List[App]) -> List[App]:
    """Sort apps by computed score in descending order, breaking ties by install count.

    Score formula: ((rating_avg / 5) ** 2) * log(1 + rating_count) * sqrt(log(1 + installs))
    This balances review quality, review quantity, and popularity.
    """
    # Compute and assign scores to each app
    for app in apps:
        app.score = compute_app_score(app)

    return sorted(apps, key=lambda a: (a.score or 0, max(0, a.installs or 0)), reverse=True)


def paginate_apps(apps: List[App], offset: int, limit: int) -> List[App]:
    """Apply pagination to apps list."""
    return apps[offset : offset + limit]


def build_pagination_metadata(total: int, offset: int, limit: int, category: Optional[str] = None) -> Dict[str, Any]:
    """Build pagination metadata for API response."""
    has_next = (offset + limit) < total
    has_previous = offset > 0

    metadata: Dict[str, Any] = {
        'total': total,
        'count': max(0, min(limit, total - offset)),
        'offset': offset,
        'limit': limit,
        'hasNext': has_next,
        'hasPrevious': has_previous,
    }

    # Add navigation links if category is specified
    if category:
        base_url = f"/v2/apps?category={category}"
        metadata['links'] = {
            'next': f"{base_url}&offset={offset + limit}&limit={limit}" if has_next else None,
            'previous': f"{base_url}&offset={max(offset - limit, 0)}&limit={limit}" if has_previous else None,
        }

    return metadata


def get_capabilities_list() -> List[Dict[str, Any]]:
    """Get the list of app capabilities for grouping."""
    return [
        {'title': 'Featured', 'id': 'popular'},
        {'title': 'Integrations', 'id': 'external_integration'},
        {'title': 'Chat Assistants', 'id': 'chat'},
        {'title': 'Summary Apps', 'id': 'memories'},
        {'title': 'Realtime Notifications', 'id': 'proactive_notification'},
        {'title': 'Tasks', 'id': 'tasks'},
    ]


def _app_has_auth_steps(app: App) -> bool:
    """Check if app has external_integration with auth_steps."""
    has_external_integration = 'external_integration' in (app.capabilities or set())
    if not has_external_integration:
        return False
    ext_int = app.external_integration
    if ext_int is None:
        return False
    auth_steps: List[Any] = list(cast(List[Any], getattr(ext_int, 'auth_steps', None) or []))
    return len(auth_steps) > 0


def _is_notification_app(app: App) -> bool:
    """Check if app is a notification/simple integration app.

    Returns True for:
    - Apps with proactive_notification capability
    - Simple integrations (external_integration without auth_steps, chat, or memories)
    """
    app_capabilities = app.capabilities or set()
    if 'proactive_notification' in app_capabilities:
        return True
    has_external_integration = 'external_integration' in app_capabilities
    has_auth_steps = _app_has_auth_steps(app)
    return (
        has_external_integration
        and not has_auth_steps
        and 'chat' not in app_capabilities
        and 'memories' not in app_capabilities
    )


def _get_app_capability(app: App) -> str | None:
    """Determine which capability section an app belongs to.

    Returns the capability id or None if the app doesn't match any section.
    Priority order: external_integration (with auth) > chat > memories > proactive_notification
    """
    app_capabilities = app.capabilities or set()
    has_external_integration = 'external_integration' in app_capabilities
    has_auth_steps = _app_has_auth_steps(app)

    # Notification apps (including simple integrations) go to proactive_notification
    if _is_notification_app(app):
        return 'proactive_notification'

    # External integration with auth_steps
    if has_external_integration and has_auth_steps:
        return 'external_integration'

    # Chat apps (excluding those with external_integration+auth_steps)
    if 'chat' in app_capabilities:
        if not has_external_integration or not has_auth_steps:
            return 'chat'

    # Memories apps (excluding those with chat or external_integration+auth_steps)
    if 'memories' in app_capabilities and 'chat' not in app_capabilities:
        if not has_external_integration or not has_auth_steps:
            return 'memories'

    return None


def group_apps_by_capability(apps: List[App], capabilities: List[Dict[str, Any]]) -> Dict[str, List[App]]:
    """Group apps by capability with enhanced filtering rules.

    Groups:
    - popular: Apps marked as is_popular (sorted by installs)
    - proactive_notification: Apps with proactive_notification OR simple integrations
    - external_integration: Apps with external_integration AND auth_steps
    - chat: Apps with chat (excluding those with external_integration+auth_steps)
    - memories: Apps with memories but no chat (excluding those with external_integration+auth_steps)

    Popular apps are excluded from other sections.
    Notification/simple integration apps are excluded from other sections.
    """
    grouped: defaultdict[str, List[App]] = defaultdict(list)

    # First pass: collect popular apps
    popular_apps = [app for app in apps if getattr(app, 'is_popular', False)]
    popular_app_ids = {app.id for app in popular_apps}
    if popular_apps:
        grouped['popular'] = sort_apps_by_installs_only(popular_apps)

    # Second pass: collect notification apps (exclusive)
    notification_app_ids: Set[str] = set()
    for app in apps:
        if _is_notification_app(app):
            grouped['proactive_notification'].append(app)
            notification_app_ids.add(app.id)

    # Sort notification apps
    if grouped['proactive_notification']:
        grouped['proactive_notification'] = sort_apps_by_installs(grouped['proactive_notification'])

    # Group remaining apps by capability
    for app in apps:
        # Skip popular apps in other sections
        if app.id in popular_app_ids:
            continue

        # Skip notification apps (already processed)
        if app.id in notification_app_ids:
            continue

        capability = _get_app_capability(app)
        if capability and capability != 'proactive_notification':
            grouped[capability].append(app)

    # Sort each capability group by score (except popular which is already sorted by installs)
    for cap_id in grouped:
        if cap_id not in ('popular', 'proactive_notification'):
            grouped[cap_id] = sort_apps_by_installs(grouped[cap_id])

    return grouped


def filter_apps_by_capability(apps: List[App], capability: str) -> List[App]:
    """Filter apps by capability with enhanced filtering rules.

    Note: Unlike group_apps_by_capability (used for main apps page), this does NOT exclude
    popular apps - they should appear on individual capability pages if they match.
    """
    if capability == 'popular':
        return [app for app in apps if getattr(app, 'is_popular', False)]

    filtered_apps: List[App] = []
    for app in apps:
        # Skip notification apps in non-notification sections
        if capability != 'proactive_notification' and _is_notification_app(app):
            continue

        app_capability = _get_app_capability(app)
        if app_capability == capability:
            filtered_apps.append(app)

    return filtered_apps


def build_capability_groups_response(
    grouped_apps: Dict[str, List[App]],
    capabilities: List[Dict[str, Any]],
    offset: int,
    limit: int,
    viewer_uid: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Build the groups response for v2/apps endpoint grouped by capability."""
    id_to_title: Dict[Any, Any] = {c['id']: c['title'] for c in capabilities}

    ordered_keys: List[Any] = [c['id'] for c in capabilities]
    for key in grouped_apps:
        if key not in ordered_keys:
            ordered_keys.append(key)

    groups: List[Dict[str, Any]] = []
    for capability_id in ordered_keys:
        apps = grouped_apps.get(capability_id, [])
        if not apps:
            continue

        total = len(apps)
        page = paginate_apps(apps, offset, limit)

        groups.append(
            {
                'capability': {
                    'id': capability_id,
                    'title': id_to_title.get(capability_id, capability_id.title().replace('_', ' ')),
                },
                'data': [app_list_item(app, viewer_uid) for app in page],
                'pagination': build_pagination_metadata(total, offset, limit, capability_id),
            }
        )

    return groups


# Base category mapping (used for non-chat capabilities)
_BASE_CATEGORY_MAPPING: Dict[str, str] = {
    # Productivity & Tools
    'personality-emulation': 'productivity-tools',
    'education-and-learning': 'productivity-tools',
    'productivity-and-organization': 'productivity-tools',
    'utilities-and-tools': 'productivity-tools',
    'financial': 'productivity-tools',
    'shopping-and-commerce': 'productivity-tools',
    'news-and-information': 'productivity-tools',
    # Personal & Wellness
    'conversation-analysis': 'personal-wellness',
    'communication-improvement': 'personal-wellness',
    'emotional-and-mental-support': 'personal-wellness',
    'health-and-wellness': 'personal-wellness',
    'safety-and-security': 'personal-wellness',
    'other': 'personal-wellness',
    # Social & Entertainment
    'social-and-relationships': 'social-entertainment',
    'entertainment-and-fun': 'social-entertainment',
    'travel-and-exploration': 'social-entertainment',
}

# Chat-specific overrides (remaps categories to chat-specific master categories)
_CHAT_CATEGORY_OVERRIDES: Dict[str, str] = {
    # Personality Clone (unique to chat)
    'personality-emulation': 'personality-clone',
    # Productivity & Lifestyle (replaces productivity-tools and personal-wellness)
    'education-and-learning': 'productivity-lifestyle',
    'productivity-and-organization': 'productivity-lifestyle',
    'utilities-and-tools': 'productivity-lifestyle',
    'financial': 'productivity-lifestyle',
    'shopping-and-commerce': 'productivity-lifestyle',
    'news-and-information': 'productivity-lifestyle',
    'conversation-analysis': 'productivity-lifestyle',
    'communication-improvement': 'productivity-lifestyle',
    'emotional-and-mental-support': 'productivity-lifestyle',
    'health-and-wellness': 'productivity-lifestyle',
    'safety-and-security': 'productivity-lifestyle',
    'other': 'productivity-lifestyle',
}


def get_master_category_mapping(capability_id: str) -> Dict[str, str]:
    """Get master category mapping for a capability."""
    if capability_id == 'chat':
        return {**_BASE_CATEGORY_MAPPING, **_CHAT_CATEGORY_OVERRIDES}
    return _BASE_CATEGORY_MAPPING


def get_master_categories_list(capability_id: str) -> List[Dict[str, str]]:
    """Get master categories list for a capability."""
    if capability_id == 'chat':
        return [
            {'title': 'Personality Clones', 'id': 'personality-clone'},
            {'title': 'Productivity & Lifestyle', 'id': 'productivity-lifestyle'},
            {'title': 'Social & Entertainment', 'id': 'social-entertainment'},
        ]

    # Default categories for other capabilities
    return [
        {'title': 'Productivity & Tools', 'id': 'productivity-tools'},
        {'title': 'Personal & Lifestyle', 'id': 'personal-wellness'},
        {'title': 'Social & Entertainment', 'id': 'social-entertainment'},
    ]


def group_capability_apps_by_category(apps: List[App], capability_id: str) -> Dict[str, List[App]]:
    """Group apps within a capability by master category."""
    category_mapping = get_master_category_mapping(capability_id)
    default_category = 'productivity-lifestyle' if capability_id == 'chat' else 'personal-wellness'

    grouped: defaultdict[str, List[App]] = defaultdict(list)
    for app in apps:
        original_category_id = app.category if app.category else 'other'
        master_category_id = category_mapping.get(original_category_id, default_category)
        grouped[master_category_id].append(app)

    # Sort each master category by score
    for master_category_id in grouped:
        grouped[master_category_id] = sort_apps_by_installs(grouped[master_category_id])

    return grouped


def build_capability_category_groups_response(
    grouped_apps: Dict[str, List[App]], capability_id: str, viewer_uid: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Build response for capability apps grouped by category."""
    master_categories = get_master_categories_list(capability_id)
    id_to_title: Dict[str, str] = {c['id']: c['title'] for c in master_categories}

    ordered_keys: List[str] = [c['id'] for c in master_categories]
    for key in grouped_apps:
        if key not in ordered_keys:
            ordered_keys.append(key)

    groups: List[Dict[str, Any]] = []
    for category_id in ordered_keys:
        apps = grouped_apps.get(category_id, [])
        if not apps:
            continue

        # Capitalize unknown category titles
        title = id_to_title.get(category_id)
        if not title:
            title = ' '.join(word.capitalize() for word in category_id.replace('-', ' ').split())

        groups.append(
            {
                'category': {
                    'id': category_id,
                    'title': title,
                },
                'data': [app_list_item(app, viewer_uid) for app in apps],
                'count': len(apps),
            }
        )

    return groups


# ********************************
# *** CHAT TOOLS MANIFEST FETCH **
# ********************************


def fetch_app_chat_tools_from_manifest(
    manifest_url: str, timeout: int = 10, force_refresh: bool = False
) -> Dict[str, Any] | None:
    """
    Fetch chat tools definitions from an app's manifest endpoint.

    The manifest endpoint should return a JSON object with a 'tools' array containing
    tool definitions with: name, description, endpoint, method, parameters, auth_required, status_message.

    Implements caching with 2-hour TTL to reduce external requests.

    Args:
        manifest_url: Full URL to the manifest endpoint (e.g., https://my-app.com/.well-known/omi-tools.json)
        timeout: Request timeout in seconds
        force_refresh: If True, bypass cache and fetch fresh data

    Returns:
        Dict with 'tools' (list) and 'proactive_messages_enabled' (bool), or None if fetch fails

    Example manifest response:
    {
        "tools": [
            {
                "name": "add_to_playlist",
                "description": "Add a song to a Spotify playlist",
                "endpoint": "/tools/add_to_playlist",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "song_name": {"type": "string", "description": "Name of the song"},
                        "artist_name": {"type": "string", "description": "Artist name"}
                    },
                    "required": ["song_name"]
                },
                "auth_required": true,
                "status_message": "Adding to playlist..."
            }
        ],
        "proactive_messages": {
            "enabled": true
        }
    }
    """
    if not manifest_url:
        return None

    # Check cache first (unless force refresh)
    cache_key = f'manifest:{manifest_url}'
    if not force_refresh:
        cached_result = get_generic_cache(cache_key)
        if cached_result:
            logger.info(f"✅ Using cached manifest for: {manifest_url}")
            return cached_result

    try:
        logger.info(f"📥 Fetching chat tools manifest from: {manifest_url}")

        response = _pinned_request(
            'GET',
            manifest_url,
            max_bytes=WEBHOOK_BODY_CAP,
            timeout=float(timeout),
            headers={'Accept': 'application/json', 'User-Agent': 'Omi-App-Store/1.0'},
        )

        if response.status_code != 200:
            logger.error(f"⚠️ Manifest fetch failed with status {response.status_code}: {manifest_url}")
            return None

        data_raw: object = response.json()

        # Validate response structure
        if not isinstance(data_raw, dict):
            logger.error(f"⚠️ Invalid manifest format (not a dict): {manifest_url}")
            return None

        data: Dict[str, Any] = cast(Dict[str, Any], data_raw)
        tools_raw: object = data.get('tools', [])

        if not isinstance(tools_raw, list):
            logger.error(f"⚠️ Invalid manifest format ('tools' is not a list): {manifest_url}")
            return None

        tools: List[Any] = cast(List[Any], tools_raw)

        # Validate and normalize each tool
        validated_tools: List[Dict[str, Any]] = []
        for tool in tools:
            validated_tool = _validate_tool_definition(tool)
            if validated_tool:
                validated_tools.append(validated_tool)
            else:
                typed_t: Dict[str, Any] = cast(Dict[str, Any], tool) if isinstance(tool, dict) else {}
                tool_name: str = str(typed_t.get('name') or 'unknown')
                logger.error(f"⚠️ Skipping invalid tool in manifest: {tool_name}")

        # Parse chat_messages configuration
        chat_messages_raw: object = data.get('chat_messages', {})
        chat_messages_config: Dict[str, Any] = {}
        if isinstance(chat_messages_raw, dict):
            chat_messages: Dict[str, Any] = cast(Dict[str, Any], chat_messages_raw)
            if chat_messages.get('enabled', False):
                # A present null (or out-of-contract value) must behave like absent: the stored
                # doc feeds ExternalIntegration.chat_messages_target: Literal['main','app'] and
                # chat_messages_notify: bool, so a raw null poisons every App(**doc) read.
                target = chat_messages.get('target')
                notify = chat_messages.get('notify')
                chat_messages_config = {
                    'enabled': True,
                    'target': target if target in ('main', 'app') else 'app',  # 'main' or 'app', default 'app'
                    'notify': notify if isinstance(notify, bool) else True,  # send push notification, default True
                }

        logger.info(
            f"✅ Fetched {len(validated_tools)} chat tools from manifest (chat_messages: {chat_messages_config})"
        )
        result: Dict[str, Any] = {
            'tools': validated_tools if validated_tools else None,
            'chat_messages': chat_messages_config if chat_messages_config else None,
        }

        # Cache for 2 hours (7200 seconds)
        if validated_tools:
            set_generic_cache(cache_key, result, 60 * 60 * 2)

        return result

    except ResponseTooLarge:
        logger.warning("Manifest response exceeded the size limit")
        return None
    except UnsafeWebhookURLError as e:
        logger.warning(f"⚠️ Manifest URL rejected (not a public address): {e}")
        return None
    except httpx.TimeoutException:
        logger.warning(f"⚠️ Manifest fetch timed out: {manifest_url}")
        return None
    except httpx.RequestError as e:
        logger.error(f"⚠️ Manifest fetch request error: {e}")
        return None
    except ValueError as e:
        logger.error(f"⚠️ Invalid JSON in manifest response: {e}")
        return None
    except Exception as e:
        logger.error(f"⚠️ Unexpected error fetching manifest: {e}")
        return None


def _validate_tool_definition(tool: Dict[str, Any]) -> Dict[str, Any] | None:
    """
    Validate and normalize a single tool definition from the manifest.

    Required fields: name, description, endpoint
    Optional fields: method, parameters, auth_required, status_message

    Returns normalized tool dict or None if invalid.
    """
    typed_tool: Dict[str, Any] = tool

    # Check required fields
    name = typed_tool.get('name')
    description = typed_tool.get('description')
    endpoint = typed_tool.get('endpoint')

    if not name or not isinstance(name, str):
        logger.warning(f"⚠️ Tool missing required 'name' field")
        return None

    if not description or not isinstance(description, str):
        logger.warning(f"⚠️ Tool '{name}' missing required 'description' field")
        return None

    if not endpoint or not isinstance(endpoint, str):
        logger.warning(f"⚠️ Tool '{name}' missing required 'endpoint' field")
        return None

    # Build normalized tool definition
    validated: Dict[str, Any] = {
        'name': name.strip(),
        'description': description.strip(),
        'endpoint': endpoint.strip(),
        'method': (typed_tool.get('method') or 'POST').upper(),
        'auth_required': typed_tool.get('auth_required', True),
    }

    # Optional: status_message
    if typed_tool.get('status_message'):
        validated['status_message'] = str(typed_tool['status_message']).strip()

    # Optional: parameters (JSON schema format)
    parameters = typed_tool.get('parameters')
    if parameters and isinstance(parameters, dict):
        # Validate parameters schema structure
        typed_parameters: Dict[str, Any] = cast(Dict[str, Any], parameters)
        properties_raw = typed_parameters.get('properties')
        if 'properties' in typed_parameters and isinstance(properties_raw, dict):
            validated['parameters'] = {
                'properties': cast(Dict[str, Any], properties_raw),
                'required': (
                    cast(List[Any], typed_parameters.get('required'))
                    if isinstance(typed_parameters.get('required'), list)
                    else []
                ),
            }

    return validated


def app_can_read_tasks(app: Optional[Dict[str, Any]]) -> bool:
    """Check if an app can read tasks."""
    return app_has_action(app, 'read_tasks')

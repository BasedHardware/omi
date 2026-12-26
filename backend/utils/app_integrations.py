from utils.generated_compute import generated_compute_allowed, generated_compute_scope
from config import historical_tier
from config.llm_spend import pinecone_enabled
import asyncio
from collections.abc import Mapping
from datetime import datetime, timezone
from functools import partial
from zoneinfo import ZoneInfo
from typing import List
import os
import time

import httpx
from config.conversation_processing_retry import RetryableDependencyFailure
from utils.plugin_transport import BACKUP_AUDIO, plugin_transport, replace_query_params

from utils.http_client import (
    safe_request_target,
    UnsafeWebhookURLError,
    get_pinned_delivery_client,
    get_webhook_client,
    get_webhook_circuit_breaker,
    get_webhook_semaphore,
    latest_wins_start,
    latest_wins_check,
)
from utils.conversations import transcript_delivery
from utils.delivery_guard import PerAttempt
from utils import live_delivery_metrics
from utils.executors import db_executor, postprocess_executor, run_blocking
from utils.async_tasks import gather_safe
import utils.dev_cache as dev_cache

import database.dev_api_key as dev_api_key_db
from database import mem_db
from database import redis_db
from database.apps import get_app_by_id_db, record_app_usage
from database.redis_db import delete_app_cache_by_id
from database.webhook_health import (
    ACTION_DISABLE,
    ACTION_REDIRECT_NOT_FOLLOWED,
    ACTION_WARN_DAY1,
    ACTION_WARN_DAY2,
    record_app_webhook_failure,
    record_app_webhook_success,
    is_app_webhook_disabled,
    disable_app_in_firestore,
)
from database.chat import add_app_message, get_app_messages
from database.redis_db import (
    get_generic_cache,
    set_generic_cache,
    incr_daily_notification_count,
    get_daily_notification_count,
)
from models.app import App, UsageHistoryType
from models.chat import Message
from models.conversation import Conversation
from models.transcript_segment import transcript_segment_for_client
from models.conversation_enums import ConversationSource
from utils.conversations import history_gate
from utils.conversations.factory import deserialize_conversations
from utils.conversations.render import conversations_to_string
from utils.conversations.search import keyword_search_conversation_ids
from utils.apps import get_available_apps
from utils.notifications import send_notification
from utils.notification_dispatch import (
    NotificationIntent,
    dispatch_notification,
    dispatch_notification_async,
)
from utils.llm.clients import generate_embedding, get_llm
from utils.llm.proactive_notification import MAX_DAILY_NOTIFICATIONS
from utils.llm.usage_tracker import track_usage, Features
from utils.llms.memory import get_prompt_memories
from database.vector_db import query_vectors_by_metadata
import database.conversations as conversations_db
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from utils.app_integration_ownership import AppIntegrationAccountBlocked, AppIntegrationOwnershipLost
from database.pushd_app_integration_claims import (
    guarded_incr,
    guarded_set,
    publish_proactive_message,
)
from utils.conversations.render import conversation_to_dict, redact_conversation_for_integration, serialize_datetimes
from utils.log_sanitizer import sanitize
from utils.journey_metrics_contract import ClientKind, bounded_client_kind, resolve_client_kind
from utils.observability.fallback import record_fallback
from utils.observability.journeys import ClientJourneyAttempt
import logging

logger = logging.getLogger(__name__)


class IntegrationSourcePending(RuntimeError):
    """The source cannot yet be confirmed. Keep its durable delivery pending."""


class ExternalIntegrationFanoutError(RetryableDependencyFailure):
    """At least one durable finalization webhook did not acknowledge delivery.

    Raised only for retryable HTTP outcomes (5xx, 408/425/429), request
    transport errors, or an open circuit. Local setup and processing errors
    stay deterministic; retryable delivery failures keep the full attempt
    budget and are dropped on the terminal attempt.
    """


# A retry only helps when the destination may answer differently next time.
# Webhook health tracking (`record_app_webhook_failure`) owns the permanent
# case: it warns the app owner and auto-disables the webhook after 72h.
_RETRYABLE_DELIVERY_STATUSES = frozenset({408, 425, 429})


def _delivery_failure_is_retryable(status_code: int) -> bool:
    """Whether a non-2xx webhook response leaves the finalization job retryable."""
    return status_code >= 500 or status_code in _RETRYABLE_DELIVERY_STATUSES


def _drop_exhausted_delivery(app_id: str, reason: str) -> None:
    """Give up on a delivery whose finalization job has no attempt left.

    On the terminal attempt the job dead-letters no matter what this delivery
    does, so keeping it retryable buys the webhook nothing and costs the user
    the whole conversation: fanout never completes and the capture journey ends
    in `failure`. An app endpoint answering 5xx for days (Cloudflare 530) took
    every conversation of every user who installed it down with it, because
    webhook health only auto-disables after 72h.
    """
    logger.info('durable webhook delivery dropped on final attempt app=%s reason=%s', app_id, reason)
    record_fallback(
        component='webhook',
        from_mode='durable_delivery',
        to_mode='dropped',
        reason=reason,
        outcome='exhausted',
    )


def _notify_app_owner(app_id: str, title: str, body: str, *, source_check=None):
    """Send a push notification to the app owner about webhook health."""
    try:
        app_data = get_app_by_id_db(app_id)
        if app_data and app_data.get('uid'):
            owner = app_data['uid']

            def allowed():
                return (source_check is None or source_check()) and transcript_delivery.account_allowed(owner)

            if allowed():
                send_notification(owner, title, body, before_send=PerAttempt(allowed))
    except Exception as e:
        logger.warning(f'Failed to notify app owner for {app_id}: {e}')


def _handle_webhook_health_action(app_id: str, action: int, error: str, source_check=None):
    """Handle graduated response from webhook health tracking.
    action: 0=nothing, 1=day1 warn, 2=day2 warn, 3=auto-disable,
    4=redirect not followed (notify only)
    """
    if source_check is not None and action and not source_check():
        return
    notify = partial(_notify_app_owner, source_check=source_check) if source_check else _notify_app_owner
    if action == ACTION_REDIRECT_NOT_FOLLOWED:
        logger.warning(f'Webhook health: app {app_id} endpoint redirects and was not delivered. {error}')
        notify(
            app_id,
            'Webhook Endpoint Redirects',
            f'Your app webhook returned a redirect ({error[:40]}), so the payload was not delivered. '
            'For security we do not follow redirects. Update the webhook URL to the final destination '
            '(check for a missing/extra trailing slash or an http:// to https:// upgrade).',
        )
    elif action == ACTION_WARN_DAY1:
        logger.warning(f'Webhook health: app {app_id} failing for 24h+ (day 1 warning). Last error: {error}')
        notify(
            app_id,
            'Webhook Failing',
            f'Your app webhook has been failing for 24+ hours. Error: {error[:100]}. '
            'Please check your endpoint. It will be auto-disabled in 48 hours if failures continue.',
        )
    elif action == ACTION_WARN_DAY2:
        logger.warning(f'Webhook health: app {app_id} failing for 48h+ (day 2 final warning). Last error: {error}')
        notify(
            app_id,
            'Webhook Final Warning',
            f'Your app webhook has been failing for 48+ hours. Error: {error[:100]}. '
            'It will be auto-disabled in 24 hours if failures continue.',
        )
    elif action == ACTION_DISABLE:
        logger.error(f'Webhook health: auto-disabling app {app_id} after 72h+ of failures. Last error: {error}')
        disable_app_in_firestore(app_id, error, 72)
        delete_app_cache_by_id(app_id)
        notify(
            app_id,
            'Webhook Auto-Disabled',
            f'Your app has been auto-disabled after 72+ hours of webhook failures. Error: {error[:100]}. '
            'Fix your endpoint, then open the app in your developer dashboard and press Re-enable.',
        )


PROACTIVE_NOTI_LIMIT_SECONDS = 30  # 1 noti / 30s


def get_github_docs_content(repo="BasedHardware/omi", path="docs/doc"):
    """
    Recursively retrieves content from GitHub docs folder and subfolders using GitHub API.
    Returns a dict mapping file paths to their raw content.

    If cached, returns cached content. (24 hours)
    So any changes to the docs will take 24 hours to be reflected.
    """
    if cached := get_generic_cache(f'get_github_docs_content_{repo}_{path}'):
        return cached
    docs_content = {}
    headers = {"Authorization": f"token {os.getenv('GITHUB_TOKEN')}"}

    def get_contents(path):
        url = f"https://api.github.com/repos/{repo}/contents/{path}"
        response = httpx.get(url, headers=headers, timeout=30.0)

        if response.status_code != 200:
            logger.error(f"Failed to fetch contents for {path}: {response.status_code}")
            return

        contents = response.json()

        if not isinstance(contents, list):
            return

        for item in contents:
            if item["type"] == "file" and (item["name"].endswith(".md") or item["name"].endswith(".mdx")):
                # Get raw content for documentation files
                raw_response = httpx.get(item["download_url"], headers=headers, timeout=30.0)
                if raw_response.status_code == 200:
                    docs_content[item["path"]] = raw_response.text

            elif item["type"] == "dir":
                # Recursively process subfolders
                get_contents(item["path"])

    get_contents(path)
    set_generic_cache(f'get_github_docs_content_{repo}_{path}', docs_content, 60 * 24 * 7)
    return docs_content


# **************************************************
# ************* EXTERNAL INTEGRATIONS **************
# **************************************************


async def trigger_external_integrations(
    uid: str,
    conversation: Conversation,
    *,
    idempotency_key: str | None = None,
    require_delivery: bool = False,
    last_delivery_attempt: bool = False,
) -> list | None:
    """ON CONVERSATION CREATED — uses asyncio.gather + httpx (Lane 1).

    Durable callers get None when no destination accepted the message, a list
    (possibly empty) on acknowledgement, and an exception for a retry.

    Finalization workers provide a durable key so a lease replay can safely
    retry an interrupted external fanout without creating a second effect.
    They also require a delivery acknowledgement, preserving the existing
    best-effort behavior for non-finalization callers. A retry reaches only the
    apps that have not answered this key yet.

    `last_delivery_attempt` marks the finalization job's terminal attempt: the
    retry budget is spent, so a failed delivery is dropped with telemetry
    instead of failing the conversation's fanout one final time.
    """
    if not conversation or conversation.discarded or historical_tier.is_historical(conversation):
        # Historical-tier rows are never exported (config/historical_tier.py).
        return None if require_delivery else []
    if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
        return None if require_delivery else []
    if conversation.is_locked:
        return None if require_delivery else []

    client_kind = resolve_client_kind(
        x_app_platform=getattr(conversation, 'client_platform', None),
        user_agent=None,
    )
    apps: List[App] = await run_blocking(db_executor, get_available_apps, uid, enabled_only=True)
    filtered_apps = [app for app in apps if app.triggers_on_conversation_creation() and app.enabled]
    if not filtered_apps:
        return None if require_delivery else []

    source_check = partial(transcript_delivery.allowed, uid, conversation.id, None, require_delivery)
    health_check = partial(transcript_delivery.allowed, uid, conversation.id)
    acknowledged = False
    messages: list = []
    failed_deliveries: list[str] = []
    # Keep safe exception type names only; local config errors can contain secret values.
    processing_failures: list[str] = []

    async def _single(app: App):
        nonlocal acknowledged
        if not app.external_integration.webhook_url:
            return

        if await run_blocking(db_executor, is_app_webhook_disabled, app.id):
            return

        if idempotency_key:
            receipt = await run_blocking(db_executor, redis_db.app_delivery_receipt, idempotency_key, app.id)
            if receipt:
                if receipt == 'ack':
                    acknowledged = True
                return

        conversation_dict = redact_conversation_for_integration(conversation_to_dict(conversation))

        # Ignore external data on workflow
        if conversation.source == ConversationSource.workflow and 'external_data' in conversation_dict:
            conversation_dict['external_data'] = None

        url = app.external_integration.webhook_url
        journey_attempt = ClientJourneyAttempt('app_webhook_delivery', client_kind)

        try:
            url = replace_query_params(url, uid=uid)
            transport = plugin_transport(app.id)
            if transport:
                transport.validate_url(url)
        except ValueError:
            journey_attempt.fail('invalid_response')
            logger.warning('Invalid plugin delivery configuration for app %s', app.id)
            return

        # SSRF guard: a developer-configured webhook that resolves to a
        # private/loopback/link-local/metadata address is a configuration
        # error, not a delivery failure — reject it without recording a
        # failure, tripping the circuit breaker, or failing the durable
        # fan-out. Resolution is a blocking getaddrinfo call, so offload it
        # to the owned db executor rather than stalling the event loop.
        try:
            pinned_url, pin_kwargs = await run_blocking(db_executor, safe_request_target, url)
        except UnsafeWebhookURLError as e:
            journey_attempt.fail('invalid_response')
            logger.warning('Rejected non-public webhook URL for app %s: %s', app.id, e)
            return

        cb = get_webhook_circuit_breaker(url)
        if not cb.allow_request():
            journey_attempt.fail('dependency_unavailable')
            logger.info(f'trigger_external_integrations: circuit breaker open for {app.id}')
            if require_delivery:
                if last_delivery_attempt:
                    _drop_exhausted_delivery(app.id, 'circuit_open')
                else:
                    failed_deliveries.append(app.id)
            return

        try:
            payload = dict(serialize_datetimes(conversation_dict))
            headers = dict(pin_kwargs['headers'])
            if idempotency_key:
                headers['X-Omi-Idempotency-Key'] = idempotency_key
            async with get_webhook_semaphore():
                # Delivery may have waited in the queue after the original claim.
                if await run_blocking(db_executor, deleted_ids, uid, [conversation.id]):
                    cb.release_unused_probe()
                    return
                if transport:
                    if BACKUP_AUDIO in transport.capabilities:
                        payload['_omi_backup_audio_token'] = transport.token(
                            uid, 'audio', conversation_id=conversation.id
                        )
                    headers.update(
                        transport.delivery_headers(uid, url, payload, idempotency_key=idempotency_key or None)
                    )
                client = get_pinned_delivery_client() if transport else get_webhook_client()
                if not await run_blocking(db_executor, source_check):
                    cb.release_unused_probe()
                    return
                try:
                    response = await client.post(
                        pinned_url,
                        json=payload,
                        headers=headers,
                        extensions=pin_kwargs['extensions'],
                        follow_redirects=False,
                    )
                except (httpx.RequestError, TimeoutError) as e:
                    if not await run_blocking(db_executor, source_check):
                        cb.release_unused_probe()
                        return
                    is_timeout = isinstance(e, (httpx.TimeoutException, TimeoutError))
                    journey_attempt.fail('upstream_timeout' if is_timeout else 'provider_error')
                    cb.record_failure()
                    error_str = type(e).__name__
                    action = await run_blocking(db_executor, record_app_webhook_failure, app.id, 0, error_str)
                    await run_blocking(
                        db_executor, _handle_webhook_health_action, app.id, action, error_str, health_check
                    )
                    logger.error('Plugin integration request failed app=%s error=%s', app.id, error_str)
                    if require_delivery:
                        if last_delivery_attempt:
                            _drop_exhausted_delivery(app.id, 'timeout' if is_timeout else 'other')
                        else:
                            failed_deliveries.append(app.id)
                    return
            if 200 <= response.status_code < 300:
                # A local follow-up can fail independently of the remote acknowledgement.
                acknowledged = True
                if idempotency_key:
                    await run_blocking(db_executor, redis_db.mark_app_delivery_settled, idempotency_key, app.id)
            elif not await run_blocking(db_executor, source_check):
                cb.release_unused_probe()
                return
            if response.status_code < 200 or response.status_code >= 300:
                journey_attempt.fail('upstream_rejected')
                cb.record_failure()
                error_str = f'HTTP {response.status_code}'
                action = await run_blocking(
                    db_executor, record_app_webhook_failure, app.id, response.status_code, error_str
                )
                await run_blocking(db_executor, _handle_webhook_health_action, app.id, action, error_str, health_check)
                logger.info(
                    f'App integration failed {app.id} status: {response.status_code} result: {sanitize(response.text[:100])}'
                )
                if require_delivery:
                    if _delivery_failure_is_retryable(response.status_code):
                        if last_delivery_attempt:
                            _drop_exhausted_delivery(
                                app.id,
                                'provider_429' if response.status_code == 429 else 'provider_5xx',
                            )
                        else:
                            failed_deliveries.append(app.id)
                    else:
                        # The destination rejected this payload permanently (expired
                        # OAuth token, deleted target, malformed for that app). Every
                        # retry repeats it verbatim, so keeping the conversation's
                        # finalization job retryable would only strand the
                        # conversation until the job dead-letters.
                        record_fallback(
                            component='webhook',
                            from_mode='durable_delivery',
                            to_mode='dropped',
                            reason='auth' if response.status_code in (401, 403) else 'policy',
                            outcome='degraded',
                        )
                        if idempotency_key:
                            await run_blocking(
                                db_executor, redis_db.mark_app_delivery_settled, idempotency_key, app.id, rejected=True
                            )
                return

            journey_attempt.succeed()
            cb.record_success()

            try:
                message = response.json().get('message', '')
            except Exception:
                message = ''
            if message and isinstance(message, str):
                for attempt in range(2):
                    try:
                        if not await run_blocking(db_executor, source_check):
                            return
                        stored = await run_blocking(
                            db_executor,
                            add_app_message,
                            message,
                            app.id,
                            uid,
                            conversation.id,
                            delivery_key=idempotency_key,
                            source_fence=lambda tx, client: transcript_delivery.visible_in(
                                tx, client, uid, conversation.id, None, False
                            ),
                        )
                        break
                    except Exception as e:
                        if not idempotency_key or attempt:
                            logger.error('App message was not stored app=%s error=%s', app.id, type(e).__name__)
                            processing_failures.append(type(e).__name__)
                            return
                if stored is None:
                    return
                messages.append(stored)
            if not await run_blocking(db_executor, health_check):
                return
            await run_blocking(db_executor, record_app_webhook_success, app.id)

            if app.uid is not None:
                if app.uid != uid:
                    await run_blocking(
                        db_executor,
                        record_app_usage,
                        uid,
                        app.id,
                        UsageHistoryType.memory_created_external_integration,
                        conversation_id=conversation.id,
                    )
            else:
                await run_blocking(
                    db_executor,
                    record_app_usage,
                    uid,
                    app.id,
                    UsageHistoryType.memory_created_external_integration,
                    conversation_id=conversation.id,
                )
        except ConversationMarkersUnavailable:
            # Internal read failures must not count against the endpoint's health.
            journey_attempt.fail('dependency_unavailable')
            cb.release_unused_probe()
            if require_delivery:
                processing_failures.append('visibility_unavailable')
            return
        except Exception as e:
            if require_delivery:
                # Only errors from the HTTP request above are retryable delivery failures.
                journey_attempt.fail('unknown')
                error_type = type(e).__name__
                logger.error('Plugin integration processing failed app=%s error=%s', app.id, error_type)
                processing_failures.append(error_type)
                return
            if not await run_blocking(db_executor, source_check):
                cb.release_unused_probe()
                return
            journey_attempt.fail('upstream_timeout' if isinstance(e, TimeoutError) else 'provider_error')
            cb.record_failure()
            error_str = type(e).__name__
            action = await run_blocking(db_executor, record_app_webhook_failure, app.id, 0, error_str)
            await run_blocking(db_executor, _handle_webhook_health_action, app.id, action, error_str, health_check)
            logger.error('Plugin integration request failed app=%s error=%s', app.id, type(e).__name__)
            if require_delivery:
                if last_delivery_attempt:
                    _drop_exhausted_delivery(app.id, 'timeout' if isinstance(e, TimeoutError) else 'other')
                else:
                    failed_deliveries.append(app.id)
            return

    results = await gather_safe(
        *[_single(app) for app in filtered_apps], label="trigger_integrations", max_concurrency=10
    )

    if require_delivery and any(not result.ok for result in results):
        raise ExternalIntegrationFanoutError('Incomplete integration delivery')
    if 'visibility_unavailable' in processing_failures:
        raise IntegrationSourcePending('visibility_unavailable')
    if processing_failures:
        raise RuntimeError(
            f'{len(processing_failures)} finalization app integrations failed during processing '
            f'({processing_failures[0]})'
        )

    if failed_deliveries:
        raise ExternalIntegrationFanoutError(f'{len(failed_deliveries)} durable integration deliveries failed')

    return messages if acknowledged or not require_delivery else None


async def trigger_realtime_integrations(
    uid: str,
    segments: list[dict],
    conversation_id: str | None,
    source: str | None = None,
    *,
    client_kind: ClientKind = 'unknown',
    ownership=None,
    session_id: str | None = None,
):
    logger.debug(f"trigger_realtime_integrations {uid}")
    """REALTIME STREAMING"""
    if ownership is not None:
        await ownership.check()
    elif await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
        return {}
    return await _async_trigger_realtime_integrations(
        uid,
        segments,
        conversation_id,
        source=source,
        client_kind=bounded_client_kind(client_kind),
        ownership=ownership,
        session_id=session_id,
    )


async def trigger_realtime_audio_bytes(uid: str, sample_rate: int, data: bytearray):
    logger.debug(f"trigger_realtime_audio_bytes {uid}")
    """REALTIME AUDIO STREAMING"""
    if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
        return {}
    return await _async_trigger_realtime_audio_bytes(uid, sample_rate, data)


# proactive notification
def _retrieve_contextual_memories(uid: str, user_context):
    # The developer webhook supplies this context: a null or wrong-typed value must not crash the
    # reader (the dispatch boundary swallows the exception and drops the notification).
    user_context = user_context if isinstance(user_context, Mapping) else {}
    question = user_context.get('question')
    if not pinecone_enabled():
        # Pinecone Exit: the keyword index answers; no embedding and no ns1 metadata query.
        if not isinstance(question, str) or not question.strip():
            return []
        conversation_ids = keyword_search_conversation_ids(uid=uid, query=question, limit=5)
        convos = conversations_db.get_conversations_by_id(uid, conversation_ids) if conversation_ids else []
        return [c for c in history_gate.apply(uid, convos) if not c.get('is_locked')]
    with generated_compute_scope(uid):
        vector = generate_embedding(question) if isinstance(question, str) and question else [0] * 3072
    logger.info(f"query_vectors vector: {vector[:5]}")

    date_filters = {}  # not support yet
    filters = user_context.get('filters')
    filters = filters if isinstance(filters, Mapping) else {}

    def filter_list(key: str) -> list:
        value = filters.get(key)
        return value if isinstance(value, list) else []

    memories_id = query_vectors_by_metadata(
        uid,
        vector,
        dates_filter=[date_filters.get("start"), date_filters.get("end")],
        people=filter_list('people'),
        topics=filter_list('topics'),
        entities=filter_list('entities'),
        dates=filter_list('dates'),
    )
    convos = conversations_db.get_conversations_by_id(uid, memories_id)
    return [c for c in history_gate.apply(uid, convos) if not c.get('is_locked')]


def _hit_proactive_notification_rate_limits(uid: str, app: App):
    sent_at = mem_db.get_proactive_noti_sent_at(uid, app.id)
    if sent_at and time.time() - sent_at < PROACTIVE_NOTI_LIMIT_SECONDS:
        return True

    # remote
    sent_at = redis_db.get_proactive_noti_sent_at(uid, app.id)
    if not sent_at:
        return False
    ttl = redis_db.get_proactive_noti_sent_at_ttl(uid, app.id)
    if ttl > 0:
        mem_db.set_proactive_noti_sent_at(uid, app_id=app.id, ts=int(time.time() + ttl), ttl=ttl)

    return time.time() - sent_at < PROACTIVE_NOTI_LIMIT_SECONDS


def _set_proactive_noti_sent_at(uid: str, app: App):
    ts = time.time()
    mem_db.set_proactive_noti_sent_at(uid, app_id=app.id, ts=int(ts), ttl=PROACTIVE_NOTI_LIMIT_SECONDS)
    redis_db.set_proactive_noti_sent_at(uid, app_id=app.id, ts=int(ts), ttl=PROACTIVE_NOTI_LIMIT_SECONDS)


def _is_developer(uid: str) -> bool:
    """A user with at least one developer API key is treated as a developer and
    is exempt from the daily proactive-notification cap (#3346), so building and
    testing an app is not throttled. Result is cached (in ``utils.dev_cache``, and
    invalidated on dev-key changes) to keep the cap check off the Firestore hot
    path. Fails closed (treats the user as a non-developer, and does not cache the
    failure) so a lookup error never silently lifts the cap for everyone."""
    cached = dev_cache.get_cached_developer(uid)
    if cached is not None:
        return cached
    try:
        result = bool(dev_api_key_db.get_dev_keys_for_user(uid))
    except Exception as e:
        logger.warning(f"proactive daily cap: developer check failed uid={uid}, applying cap: {e}")
        return False
    dev_cache.set_cached_developer(uid, result)
    return result


def _user_day_zone(uid: str):
    """The zone whose calendar day the proactive budget is counted in."""
    from database.notifications import resolve_user_timezone

    try:
        return ZoneInfo(resolve_user_timezone(uid))
    except Exception:
        return timezone.utc


def _proactive_daily_cap_reached(uid: str) -> bool:
    """True when the user has already received the day's allotment of proactive
    notifications. Counts every proactive source together (mentor + third-party
    apps) against one per-user daily budget, and exempts developers (#3346)."""
    if _is_developer(uid):
        return False
    return (get_daily_notification_count(uid, _user_day_zone(uid)) or 0) >= MAX_DAILY_NOTIFICATIONS


def _process_proactive_notification(uid: str, app: App, data, ownership=None, source_check=None):
    """Process proactive notifications for external/third-party apps.

    ``data`` is the webhook response's ``notification`` object. The realtime
    webhook contract (docs/doc/developer/apps/Notifications.mdx) documents a
    response shape without one — "Response (when no notification needed):
    {"session_id": ...}" — so an absent payload is a documented no-op, not an
    error. The dispatcher below already skips that shape before calling here;
    the explicit ``is None`` arm keeps any other caller from logging it at
    ERROR level, which is the exact signature this guard used to emit for
    every no-notification webhook response in production.
    """
    if ownership is not None:
        ownership.check_sync()
    elif account_deletion_blocks_user_work(uid):
        return None
    if not generated_compute_allowed(uid, 'app_integration'):
        return None
    if not app.has_capability("proactive_notification"):
        logger.error(f"App {app.id} lacks proactive_notification capability {uid}")
        return None
    if data is None:
        # Documented no-notification response: nothing to process.
        return None
    if not isinstance(data, Mapping):
        # A present payload must be a JSON object; anything else (a bare
        # string, list, number) cannot carry 'prompt'/'params' keys and used
        # to crash on data.get(...) with the attribute error swallowed by the
        # dispatch boundary. Reject typed, once.
        logger.error(f"App {app.id} notification payload data invalid type={type(data).__name__} {uid}")
        return None
    if not data:
        # A present-but-empty JSON object ("notification": {}) carries no
        # prompt or params: nothing to process. The old truthiness guard
        # rejected this shape; the typed Mapping check above must not become
        # a regression that invokes the LLM on an empty prompt.
        logger.info(f"App {app.id} notification payload empty {uid}")
        return None

    # rate limits
    if _hit_proactive_notification_rate_limits(uid, app):
        logger.info(f"App {app.id} is reach rate limits 1 noti per user per {PROACTIVE_NOTI_LIMIT_SECONDS}s {uid}")
        return None

    # Daily cap: third-party proactive notifications share the same per-user daily
    # budget as mentor notifications, so a user with several proactive apps cannot
    # blow past the limit. Developers are exempt (#3346).
    if _proactive_daily_cap_reached(uid):
        logger.info(f"App {app.id} proactive daily_cap_reached {uid}")
        return None

    max_prompt_char_limit = 128000
    min_message_char_limit = 5

    prompt = data.get('prompt')
    if not isinstance(prompt, str):
        # An explicit null (or any non-string) prompt is a present-but-invalid payload: treat it as
        # absent so the len()/replace() below cannot raise into the dispatch boundary's `except: pass`.
        prompt = ''
    if len(prompt) > max_prompt_char_limit:
        if ownership is None or ownership.begin_sync(f'app:{app.id}:prompt_too_long_fcm'):
            if ownership is not None:
                ownership.check_sync()
            if source_check is not None and not source_check():
                if ownership is not None:
                    ownership.finish_sync(f'app:{app.id}:prompt_too_long_fcm')
                return None
            send_app_notification(
                uid,
                app.name,
                app.id,
                f"Prompt too long: {len(prompt)}/{max_prompt_char_limit} characters. Please shorten.",
                before_send=source_check,
            )
            if ownership is not None:
                ownership.finish_sync(f'app:{app.id}:prompt_too_long_fcm')
        logger.info(f"App {app.id}, prompt too long, length: {len(prompt)}/{max_prompt_char_limit} {uid}")
        return None

    params = data.get('params')
    params = [param for param in params if isinstance(param, str)] if isinstance(params, list) else []
    filter_scopes = app.filter_proactive_notification_scopes(params)

    if ownership is not None and not ownership.begin_sync(f'app:{app.id}:proactive_processor'):
        return None

    user_name, user_facts = get_prompt_memories(uid)

    context = None
    if 'user_context' in filter_scopes:
        if ownership is not None:
            ownership.check_sync()
        memories = _retrieve_contextual_memories(uid, data.get('context') or {})
        if len(memories) > 0:
            context = conversations_to_string(deserialize_conversations(memories))

    chat_messages = []
    if 'user_chat' in filter_scopes:
        if ownership is not None:
            ownership.check_sync()
        # Skip any malformed/legacy stored message rather than letting one bad record raise a
        # ValidationError that aborts the whole notification. The sole caller swallows exceptions
        # from here, so an unguarded build silently dropped the proactive notification every run
        # until the bad row aged out of the last-10 window. deserialize_many_safe (#8882) is the
        # shared safe-deserialize path for exactly this class.
        chat_messages = list(reversed(Message.deserialize_many_safe(get_app_messages(uid, app.id, limit=10))))

    # Build prompt with substitutions
    for param in filter_scopes:
        if param == "user_name":
            prompt = prompt.replace("{{user_name}}", user_name)
        elif param == "user_facts":
            prompt = prompt.replace("{{user_facts}}", user_facts)
        elif param == "user_context":
            prompt = prompt.replace("{{user_context}}", context if context else "")
        elif param == "user_chat":
            prompt = prompt.replace(
                "{{user_chat}}", Message.get_messages_as_string(chat_messages) if chat_messages else ""
            )
    prompt = prompt.replace('    ', '').strip()

    if ownership is not None:
        ownership.check_sync()
    if source_check is not None and not source_check():
        if ownership is not None:
            ownership.finish_sync(f'app:{app.id}:proactive_processor')
        return None
    with track_usage(uid, Features.PROACTIVE_NOTIFICATION):
        message = get_llm('app_integration').invoke(prompt).content
    if ownership is not None:
        # A non-cancellable provider call may finish after lease loss. Its output
        # is discarded before any user-facing effect.
        ownership.check_sync()
        ownership.finish_sync(f'app:{app.id}:proactive_processor')
    if not message or len(message) < min_message_char_limit:
        logger.info(f"Plugins {app.id}, message too short {uid}")
        return None

    fcm_effect = f'app:{app.id}:proactive_fcm'
    if ownership is None or ownership.begin_sync(fcm_effect):
        if ownership is not None:
            ownership.check_sync()
        if source_check is not None and not source_check():
            if ownership is not None:
                ownership.finish_sync(fcm_effect)
            return None
        send_app_notification(uid, app.name, app.id, message, before_send=source_check)
        if ownership is not None:
            ownership.finish_sync(fcm_effect)
    else:
        return None

    if source_check is not None and not source_check():
        return None
    rate_effect = f'app:{app.id}:proactive_rate_limit'
    if ownership is None or ownership.begin_sync(rate_effect):
        if ownership is not None:
            ownership.check_sync()
            ts = int(time.time())
            if not guarded_set(
                ownership.claim,
                rate_effect,
                f'{uid}:{app.id}:proactive_noti_sent_at',
                ts,
                PROACTIVE_NOTI_LIMIT_SECONDS,
            ):
                raise AppIntegrationOwnershipLost('pushd app integration token cannot set rate limit')
            ownership.check_sync()
            mem_db.set_proactive_noti_sent_at(uid, app_id=app.id, ts=ts, ttl=PROACTIVE_NOTI_LIMIT_SECONDS)
        else:
            _set_proactive_noti_sent_at(uid, app)
    # Count this against the user's daily proactive budget so mentor + app
    # notifications share one ceiling rather than each having their own.
    count_effect = f'app:{app.id}:proactive_daily_count'
    if ownership is None or ownership.begin_sync(count_effect):
        if ownership is not None:
            ownership.check_sync()
            guarded_incr(
                ownership.claim,
                count_effect,
                redis_db._daily_notification_key(uid, _user_day_zone(uid)),
                172800,
            )
        else:
            incr_daily_notification_count(uid, _user_day_zone(uid))
    return message


async def _async_trigger_realtime_audio_bytes(uid: str, sample_rate: int, data: bytearray):
    apps: List[App] = await run_blocking(db_executor, get_available_apps, uid, enabled_only=True)
    filtered_apps = [app for app in apps if app.triggers_realtime_audio_bytes() and app.enabled]
    if not filtered_apps:
        return {}

    version = latest_wins_start(uid)

    source_check = partial(transcript_delivery.account_allowed, uid)

    async def _single(app: App):
        if not latest_wins_check(uid, version):
            return  # Newer call superseded this one

        if not app.external_integration.webhook_url:
            return

        if await run_blocking(db_executor, is_app_webhook_disabled, app.id):
            return

        url = app.external_integration.webhook_url

        try:
            url = replace_query_params(url, sample_rate=str(sample_rate), uid=uid)
            transport = plugin_transport(app.id)
            if transport:
                transport.validate_url(url)
        except ValueError:
            logger.warning('Invalid plugin delivery configuration for app %s', app.id)
            return

        # SSRF guard (see trigger_external_integrations): a non-public
        # developer-configured webhook URL is a config error, not a delivery
        # failure — reject without recording failure or tripping the breaker.
        try:
            pinned_url, pin_kwargs = await run_blocking(db_executor, safe_request_target, url)
        except UnsafeWebhookURLError as e:
            logger.warning('Rejected non-public webhook URL for app %s: %s', app.id, e)
            return

        cb = get_webhook_circuit_breaker(url)
        if not cb.allow_request():
            return

        body = bytes(data)
        try:
            headers = dict(pin_kwargs['headers'])
            headers['Content-Type'] = 'application/octet-stream'
            async with get_webhook_semaphore():
                if not latest_wins_check(uid, version):
                    return  # Check again after acquiring semaphore
                if transport:
                    headers.update(transport.raw_delivery_headers(uid, url, body))
                client = get_pinned_delivery_client() if transport else get_webhook_client()
                if not await run_blocking(db_executor, source_check):
                    cb.release_unused_probe()
                    return
                response = await client.post(
                    pinned_url,
                    content=body,
                    headers=headers,
                    extensions=pin_kwargs['extensions'],
                    follow_redirects=False,
                )
            if not await run_blocking(db_executor, source_check):
                cb.release_unused_probe()
                return
            if response.status_code >= 200 and response.status_code < 300:
                cb.record_success()
                await run_blocking(db_executor, record_app_webhook_success, app.id)
                logger.debug(f'trigger_realtime_audio_bytes {app.id} status: {response.status_code}')
            else:
                cb.record_failure()
                error_str = f'HTTP {response.status_code}'
                action = await run_blocking(
                    db_executor, record_app_webhook_failure, app.id, response.status_code, error_str
                )
                await run_blocking(db_executor, _handle_webhook_health_action, app.id, action, error_str, source_check)
                logger.warning(f'trigger_realtime_audio_bytes {app.id} status: {response.status_code}')
        except Exception as e:
            if not await run_blocking(db_executor, source_check):
                cb.release_unused_probe()
                return
            cb.record_failure()
            error_str = type(e).__name__
            action = await run_blocking(db_executor, record_app_webhook_failure, app.id, 0, error_str)
            await run_blocking(db_executor, _handle_webhook_health_action, app.id, action, error_str, source_check)
            logger.error(f"Plugin integration error: {e}")

    chunk_size = 8
    for i in range(0, len(filtered_apps), chunk_size):
        chunk = filtered_apps[i : i + chunk_size]
        await gather_safe(*[_single(app) for app in chunk], label="realtime_audio_bytes", max_concurrency=8)
        if not latest_wins_check(uid, version):
            break
    return {}


async def _async_trigger_realtime_integrations(
    uid: str,
    segments: List[dict],
    conversation_id: str | None,
    source: str | None = None,
    *,
    client_kind: ClientKind = 'unknown',
    ownership=None,
    session_id: str | None = None,
) -> dict:
    if ownership is not None:
        await ownership.check()
    apps: List[App] = await run_blocking(db_executor, get_available_apps, uid, enabled_only=True)
    filtered_apps = [app for app in apps if app.triggers_realtime() and app.enabled]
    if not filtered_apps:
        return {}

    results = {}

    source_check = partial(transcript_delivery.allowed, uid, conversation_id, session_id, False, True, segments)

    async def current_source():
        return await run_blocking(db_executor, source_check)

    async def ready_to_post():
        return await run_blocking(
            db_executor, transcript_delivery.allowed, uid, conversation_id, session_id, True, True, segments
        )

    async def _single(app: App):
        if not app.external_integration.webhook_url:
            return
        webhook_effect = f'app:{app.id}:webhook'
        if await run_blocking(db_executor, is_app_webhook_disabled, app.id):
            live_delivery_metrics.outcome('disabled')
            return
        if ownership is not None:
            await ownership.check()

        url = app.external_integration.webhook_url
        journey_attempt = ClientJourneyAttempt('app_webhook_delivery', bounded_client_kind(client_kind))

        try:
            url = replace_query_params(url, uid=uid)
            transport = plugin_transport(app.id)
            if transport:
                transport.validate_url(url)
        except ValueError:
            journey_attempt.fail('invalid_response')
            logger.warning('Invalid plugin delivery configuration for app %s', app.id)
            return

        # SSRF guard (see trigger_external_integrations): a non-public
        # developer-configured webhook URL is a config error, not a delivery
        # failure — reject without recording failure or tripping the breaker.
        try:
            pinned_url, pin_kwargs = await run_blocking(db_executor, safe_request_target, url)
        except UnsafeWebhookURLError as e:
            journey_attempt.fail('invalid_response')
            logger.warning('Rejected non-public webhook URL for app %s: %s', app.id, e)
            return

        cb = get_webhook_circuit_breaker(url)
        if not cb.allow_request():
            journey_attempt.fail('dependency_unavailable')
            logger.info(f'trigger_realtime_integrations: circuit breaker open for {app.id}')
            return

        payload = {"session_id": uid, "segments": [transcript_segment_for_client(s) for s in segments]}
        webhook_pending = False
        try:
            headers = dict(pin_kwargs['headers'])
            async with get_webhook_semaphore():
                if transport:
                    headers.update(transport.delivery_headers(uid, url, payload))
                client = get_pinned_delivery_client() if transport else get_webhook_client()
                if ownership is not None:
                    await ownership.check()
                    if not await ready_to_post():
                        journey_attempt.fail('privacy_blocked')
                        cb.release_unused_probe()
                        return
                    if not await ownership.begin(webhook_effect):
                        live_delivery_metrics.outcome('duplicate')
                        cb.release_unused_probe()
                        return
                    # The lease round trip can outlive the first snapshot. Only undo a
                    # reservation when we know transport has not even been entered.
                    try:
                        ready = await ready_to_post()
                    except ConversationMarkersUnavailable:
                        await ownership.release_unsent(webhook_effect)
                        raise
                    if not ready:
                        await ownership.finish(webhook_effect)
                        journey_attempt.fail('privacy_blocked')
                        cb.release_unused_probe()
                        return
                    webhook_pending = True
                elif not await current_source():
                    journey_attempt.fail('privacy_blocked')
                    cb.release_unused_probe()
                    return
                response = await client.post(
                    pinned_url,
                    json=payload,
                    headers=headers,
                    extensions=pin_kwargs['extensions'],
                    follow_redirects=False,
                )
            if 200 <= response.status_code < 300:
                live_delivery_metrics.outcome('delivered')
            if not await current_source():
                cb.release_unused_probe()
                if ownership is not None:
                    await ownership.finish(webhook_effect)
                return
            webhook_pending = False
            if response.status_code < 200 or response.status_code >= 300:
                if ownership is not None:
                    await ownership.finish(webhook_effect)
                    await ownership.check()
                journey_attempt.fail('upstream_rejected')
                cb.record_failure()
                error_str = f'HTTP {response.status_code}'
                action = await run_blocking(
                    db_executor, record_app_webhook_failure, app.id, response.status_code, error_str
                )
                await run_blocking(db_executor, _handle_webhook_health_action, app.id, action, error_str, source_check)
                logger.info(
                    f'trigger_realtime_integrations {app.id} status: {response.status_code} results: {sanitize(response.text[:100])}'
                )
                return

            journey_attempt.succeed()
            if ownership is not None:
                if not await ownership.finish(webhook_effect):
                    raise AppIntegrationOwnershipLost('app integration request token was lost')
                await ownership.check()
            cb.record_success()
            if ownership is not None:
                await ownership.check()
            await run_blocking(db_executor, record_app_webhook_success, app.id)

            if (app.uid is None or app.uid != uid) and conversation_id is not None:
                if ownership is not None:
                    await ownership.check()
                await run_blocking(
                    db_executor,
                    record_app_usage,
                    uid,
                    app.id,
                    UsageHistoryType.transcript_processed_external_integration,
                    conversation_id=conversation_id,
                )

            try:
                response_data = response.json()
                if not response_data:
                    return

                # proactive_notification
                # The webhook contract (docs/doc/developer/apps/Notifications.mdx)
                # documents a response shape with no ``notification`` object —
                # "Response (when no notification needed): {"session_id": ...}".
                # An absent notification is that documented no-op, not an error:
                # skip dispatch instead of forwarding ``None`` into a processor
                # whose old guard logged it at ERROR level on every such call.
                ordinary_message = response_data.get('message', '')
                ordinary_ok = isinstance(ordinary_message, str) and len(ordinary_message) > 5
                process_notification = app.has_capability("proactive_notification") and 'notification' in response_data
                if ordinary_ok:
                    if ownership is None:
                        if not await current_source():
                            return
                        await send_app_notification_async(
                            uid, app.name, app.id, ordinary_message, before_send=source_check
                        )
                        results[app.id] = ordinary_message
                    else:
                        effect = f'app:{app.id}:ordinary_fcm'
                        if await ownership.begin(effect):
                            await ownership.check()
                            if not await current_source():
                                await ownership.finish(effect)
                                return
                            await send_app_notification_async(
                                uid, app.name, app.id, ordinary_message, before_send=source_check
                            )
                            await ownership.finish(effect)
                            results[app.id] = ordinary_message

                if process_notification and await current_source():
                    with track_usage(uid, Features.REALTIME_INTEGRATIONS):
                        message = await run_blocking(
                            postprocess_executor,
                            _process_proactive_notification,
                            uid,
                            app,
                            response_data.get('notification'),
                            ownership,
                            source_check,
                        )
                    if message:
                        results[app.id] = message
            except Exception:
                if ownership is not None:
                    try:
                        await ownership.check()
                    except (AppIntegrationAccountBlocked, AppIntegrationOwnershipLost):
                        raise
                pass

        except ConversationMarkersUnavailable:
            cb.release_unused_probe()
            raise
        except (AppIntegrationAccountBlocked, AppIntegrationOwnershipLost):
            raise
        except Exception as e:
            if not await current_source():
                cb.release_unused_probe()
                if ownership is not None and webhook_pending:
                    await ownership.finish(webhook_effect)
                return
            journey_attempt.fail('upstream_timeout' if isinstance(e, TimeoutError) else 'provider_error')
            cb.record_failure()
            error_str = type(e).__name__
            if ownership is not None:
                try:
                    await ownership.check()
                except (AppIntegrationAccountBlocked, AppIntegrationOwnershipLost):
                    raise
            action = await run_blocking(db_executor, record_app_webhook_failure, app.id, 0, error_str)
            await run_blocking(db_executor, _handle_webhook_health_action, app.id, action, error_str, source_check)
            logger.error(f"App integration error: {e}")
            return

    async def deliver(app):
        with live_delivery_metrics.fragments('app', len(segments)):
            try:
                await _single(app)
            except ConversationMarkersUnavailable:
                # Only this destination is pending. Release the HTTP slot while waiting.
                await asyncio.sleep(0.25)
                await _single(app)

    deliveries = await gather_safe(
        *[deliver(app) for app in filtered_apps if app.external_integration.webhook_url],
        label="realtime_integrations",
        max_concurrency=10,
    )

    app_name_by_id = {app.id: app.name for app in filtered_apps}
    messages = []

    def source_fence(transaction, client):
        return transcript_delivery.visible_in(transaction, client, uid, conversation_id, session_id, True)

    for key, message in results.items():
        if not message or not await current_source():
            continue
        if ownership is None:
            stored = await run_blocking(
                db_executor, add_app_message, message, key, uid, conversation_id, source_fence=source_fence
            )
            if stored is None:
                continue
            messages.append(stored)
            if not await current_source():
                continue
            await run_blocking(
                db_executor,
                redis_db.publish_proactive_message,
                uid,
                key,
                app_name_by_id.get(key, 'Omi'),
                message,
                conversation_id,
            )
        else:
            app_message_effect = f'app:{key}:chat_message'
            if await ownership.begin(app_message_effect):
                if not await current_source():
                    await ownership.finish(app_message_effect)
                    continue
                stored = await run_blocking(
                    db_executor,
                    add_app_message,
                    message,
                    key,
                    uid,
                    conversation_id,
                    source_fence=source_fence,
                    request_id=ownership.claim.request_id,
                    owner_token=ownership.claim.token,
                    owner_epoch=ownership.claim.epoch,
                )
                await ownership.finish(app_message_effect)
                if stored is None:
                    continue
                messages.append(stored)
            publish_effect = f'app:{key}:listen_publish'
            if await ownership.begin(publish_effect):
                if not await current_source():
                    await ownership.finish(publish_effect)
                    continue
                await run_blocking(
                    db_executor,
                    publish_proactive_message,
                    ownership.claim,
                    key,
                    app_name_by_id.get(key, 'Omi'),
                    message,
                    conversation_id,
                )

    for delivery in deliveries:
        if isinstance(delivery.exception, ConversationMarkersUnavailable):
            raise delivery.exception
    return messages


def send_app_notification(
    user_id: str, app_name: str, app_id: str, message: str, target: str = 'app', *, before_send=None
):
    dispatch_notification(
        NotificationIntent.app_integration(
            user_id=user_id,
            app_name=app_name,
            app_id=app_id,
            message=message,
            target=target,
            before_send=PerAttempt(before_send) if before_send else None,
            source='app_integrations.internal',
        )
    )


async def send_app_notification_async(
    user_id: str, app_name: str, app_id: str, message: str, target: str = 'app', *, before_send=None
) -> None:
    """Async notification boundary for realtime integration coordinators."""
    await dispatch_notification_async(
        NotificationIntent.app_integration(
            user_id=user_id,
            app_name=app_name,
            app_id=app_id,
            message=message,
            target=target,
            before_send=PerAttempt(before_send) if before_send else None,
            source='app_integrations.realtime',
        )
    )

"""Push notification dispatch, token status tracking, and reminder scheduling."""

import asyncio
import hashlib
import json
import math
import os
import time
import uuid
from datetime import datetime
from urllib.parse import quote
from typing import Any, Callable, Dict, List, Optional, Tuple, Union, cast
from config.action_item_reminder_policy import should_schedule_action_item_reminder
from firebase_admin import messaging, auth
import database.notifications as notification_db
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.executors import db_executor, postprocess_executor, run_blocking
from database.redis_db import (
    set_credit_limit_notification_sent,
    has_credit_limit_notification_been_sent,
    set_silent_user_notification_sent,
    has_silent_user_notification_been_sent,
)
from database.auth import get_user_from_uid
from utils.integration_telemetry import emit_posthog_event
from utils.notification_text import to_plain_text
from .llm.notifications import (
    generate_notification_message,
    generate_credit_limit_notification,
    generate_silent_user_notification,
)
import logging

logger = logging.getLogger(__name__)


def _get_user(uid: str) -> Any:
    return auth.get_user(uid)  # type: ignore[reportUnknownMemberType]  # firebase_admin auth untyped


# iOS bundle ID for APNs
IOS_BUNDLE_ID = 'com.friend-app-with-wearable.ios12'

# Error codes that indicate a token is permanently invalid
PERMANENT_FAILURE_CODES = frozenset(
    [
        'UNREGISTERED',  # App uninstalled
        'INVALID_REGISTRATION_TOKEN',  # Token format invalid
        'NOT_FOUND',  # FCM/APNs token no longer maps to a valid registration
    ]
)


def _generate_tag(content: str) -> str:
    """Generate a 16-char hash tag for deduplication."""
    return hashlib.md5(content.encode()).hexdigest()[:16]


def _generate_notification_tag(user_id: str, title: str, body: str, data: Optional[Dict[str, Any]] = None) -> str:
    """Generate a tag for notification deduplication based on content."""
    if data and data.get('_wear_morning') == '1':
        # Different daily tips share one notification slot on this account's phones.
        return _generate_tag(f'{user_id}:wear_morning')
    content = f"{user_id}:{title}:{body}"
    if data:
        unique_id: str = str(data.get('action_item_id') or data.get('app_id') or data.get('type', ''))
        content += f":{unique_id}"
    return _generate_tag(content)


def _build_android_config(tag: str, priority: str = 'normal', is_data_only: bool = False) -> messaging.AndroidConfig:
    """Build Android configuration with deduplication."""
    config_kwargs: Dict[str, Any] = {
        'collapse_key': tag,
        'priority': priority,
    }
    # Only add notification config if not data-only (Android shows empty notification otherwise)
    if not is_data_only:
        config_kwargs['notification'] = messaging.AndroidNotification(tag=tag, channel_id='channel')
    return messaging.AndroidConfig(**config_kwargs)


def _build_apns_config(
    tag: str,
    is_background: bool = False,
    *,
    alert_title: Optional[str] = None,
    alert_body: Optional[str] = None,
) -> messaging.APNSConfig:
    """Build APNs configuration with deduplication.

    When ``alert_title`` / ``alert_body`` are set (client-displayed chat answers),
    emit an explicit APNS alert because the FCM top-level ``notification`` is
    omitted so Android can render BigText locally (#4375).
    """
    headers = {'apns-collapse-id': tag}

    if is_background:
        headers.update(
            {
                'apns-push-type': 'background',
                'apns-priority': '5',
                'apns-topic': IOS_BUNDLE_ID,
            }
        )
        return messaging.APNSConfig(
            headers=headers,
            payload=messaging.APNSPayload(aps=messaging.Aps(content_available=True)),
        )

    if alert_title is not None or alert_body is not None:
        headers.update(
            {
                'apns-push-type': 'alert',
                'apns-priority': '10',
                'apns-topic': IOS_BUNDLE_ID,
            }
        )
        return messaging.APNSConfig(
            headers=headers,
            payload=messaging.APNSPayload(
                aps=messaging.Aps(
                    alert=messaging.ApsAlert(title=alert_title or '', body=alert_body or ''),
                    sound='default',
                ),
            ),
        )

    return messaging.APNSConfig(headers=headers)


def _build_webpush_config(
    tag: str, title: Optional[str] = None, body: Optional[str] = None, link: Optional[str] = None
) -> messaging.WebpushConfig:
    """Build WebPush configuration for browser notifications.

    Note: WebpushNotification must explicitly include title/body because
    browsers use webpush.notification instead of the top-level notification
    when the webpush block is present.

    fcm_options.link must be an absolute HTTPS URL - relative paths will cause
    FCM to reject the entire message batch with 'WebpushFCMOptions.link must be a HTTPS URL'.
    """
    config_kwargs: Dict[str, Any] = {
        'headers': {
            'Topic': tag,  # For deduplication
            'Urgency': 'high',
        },
        'notification': messaging.WebpushNotification(title=title, body=body, icon='/logo.png'),
    }

    if link and link.startswith('/') and not link.startswith('//'):
        # Firebase can open this link directly, bypassing the service worker's route translation.
        route, _, tail = link[1:].partition('/')
        if route in ('daily-summary', 'recaps'):
            link = f'/conversations?recap={quote(tail, safe="")}' if tail else '/conversations'
        elif route == 'tasks':
            link = f'/tasks?highlight={quote(tail, safe="")}' if tail else '/tasks'
        elif route == 'apps':
            link = f'/apps?id={quote(tail, safe="")}' if tail else '/apps'
        elif route == 'chat':
            link = f'/home?chatApp={quote(tail, safe="")}' if tail else '/home'
        origin = os.getenv('WEB_APP_ORIGIN', 'https://app.omi.me').rstrip('/')
        link = f'{origin}{link}'
    if link and link.startswith('https://'):
        config_kwargs['fcm_options'] = messaging.WebpushFCMOptions(link=link)

    return messaging.WebpushConfig(**config_kwargs)


def _stringify_fcm_data(data: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """FCM data payloads require string values."""
    if not data:
        return {}
    return {str(k): '' if v is None else str(v) for k, v in data.items()}


def _build_message(
    token: str,
    tag: str,
    notification: Optional[messaging.Notification] = None,
    data: Optional[Dict[str, Any]] = None,
    is_background: bool = False,
    priority: str = 'normal',
    *,
    client_displayed: bool = False,
    display_title: Optional[str] = None,
    display_body: Optional[str] = None,
) -> messaging.Message:
    """Build a complete FCM message with proper platform configs.

    ``client_displayed`` omits the top-level FCM notification so Android can
    render a local BigText shade entry, while APNS still carries an alert for
    iOS system trays (#4375).
    """
    # Extract navigate_to for webpush click-through link
    link: Optional[str] = data.get('navigate_to') if data else None

    if client_displayed:
        title = display_title
        body = display_body
        return messaging.Message(
            token=token,
            notification=None,
            data=data,
            android=_build_android_config(tag, priority, is_data_only=True),
            apns=_build_apns_config(tag, alert_title=title, alert_body=body),
            webpush=_build_webpush_config(tag, title, body, link),
        )

    # Extract title/body for webpush config (browsers need explicit values)
    title = cast(Any, notification).title if notification else None
    body = cast(Any, notification).body if notification else None

    android = _build_android_config(tag, priority, is_data_only=(notification is None))
    apns = _build_apns_config(tag, is_background)
    webpush = _build_webpush_config(tag, title, body, link)
    if data and data.get('_wear_morning') == '1':
        # An offline phone should not receive this morning's reminder in the evening.
        data = {k: v for k, v in data.items() if k != '_wear_morning'}
        ttl = 3600
        android.ttl = ttl
        apns.headers = {**(apns.headers or {}), 'apns-expiration': str(int(time.time()) + ttl)}
        webpush.headers = {**(webpush.headers or {}), 'TTL': str(ttl)}
    return messaging.Message(
        token=token, notification=notification, data=data, android=android, apns=apns, webpush=webpush
    )


def _send_messages(messages: List[messaging.Message]) -> Any:
    """Send one FCM batch through the synchronous Firebase Admin SDK."""
    return cast(Any, messaging.send_each(messages))  # type: ignore[reportUnknownMemberType]


def _collect_send_results(response: Any, tokens: List[str]) -> Tuple[int, Dict[str, str]]:
    """Return the successful-send count and permanently invalid tokens with their error code."""
    invalid_tokens: Dict[str, str] = {}
    success_count = 0

    for idx, result in enumerate(response.responses):
        if result.success:
            success_count += 1
        elif result.exception:
            error_code = getattr(result.exception, 'code', None)
            if error_code in PERMANENT_FAILURE_CODES:
                invalid_tokens[tokens[idx]] = error_code
                logger.error(f'Invalid token removed - Error: {error_code}')
            else:
                logger.error('FCM send failed error_type=%s', type(result.exception).__name__[:64])

    return success_count, invalid_tokens


def _emit_tokens_invalidated(user_id: str, count: int) -> None:
    """Analytics-only signal that permanent-failure tokens were just removed.

    Feeds churn/re-engagement analysis: an `invalidated` event without a later
    `registered` means the uid has no deliverable push token. Bulk sends carry
    no uid, so this intentionally fires only on per-user send paths.
    """
    try:
        emit_posthog_event(user_id, 'Push Token Status', {'status': 'invalidated', 'invalidated_count': count})
    except Exception as exc:  # noqa: BLE001 — analytics must never break a send
        logger.warning(f'push token invalidated emit failed: {type(exc).__name__}')


def _send_to_user(
    user_id: str,
    tag: str,
    notification: Optional[messaging.Notification] = None,
    data: Optional[Dict[str, Any]] = None,
    is_background: bool = False,
    priority: str = 'normal',
    tokens: Optional[List[str]] = None,
    *,
    client_displayed: bool = False,
    display_title: Optional[str] = None,
    display_body: Optional[str] = None,
    before_send: Optional[Callable[[], bool]] = None,
    raise_on_send_error: bool = False,
) -> int:
    """Send a message to all user's devices using batch send. Returns count of successful sends.

    ``before_send`` is the sender's last word, asked after every read here and right before FCM:
    False sends nothing.
    """
    try:
        if account_deletion_blocks_user_work(user_id):
            logger.info('notification suppressed reason=account_deletion')
            return 0
    except Exception as error:
        logger.warning('notification suppressed reason=deletion_authority_unavailable type=%s', type(error).__name__)
        return 0
    if tokens is None:
        tokens = notification_db.get_all_tokens(user_id)
    if not tokens:
        logger.info(f"No tokens found for user {user_id}")
        return 0

    # Build messages for all tokens
    messages = [
        _build_message(
            token,
            tag,
            notification,
            data,
            is_background,
            priority,
            client_displayed=client_displayed,
            display_title=display_title,
            display_body=display_body,
        )
        for token in tokens
    ]

    if before_send is not None and not before_send():
        logger.info('notification suppressed reason=sender_declined')
        return 0

    try:
        response = _send_messages(messages)
        success_count, invalid_tokens = _collect_send_results(response, tokens)
    except Exception as e:
        logger.error('FCM batch send error_type=%s', type(e).__name__[:64])
        if raise_on_send_error:
            raise RuntimeError('FCM batch send failed') from None
        return 0

    # Token cleanup failure must not turn delivered messages into a reported failure.
    if invalid_tokens:
        try:
            removed = notification_db.remove_bulk_tokens(invalid_tokens)
            if removed:
                _emit_tokens_invalidated(user_id, removed)
        except Exception as e:
            logger.error('FCM invalid token cleanup error_type=%s', type(e).__name__[:64])

    if raise_on_send_error and not success_count and len(invalid_tokens) < len(tokens):
        raise RuntimeError('FCM delivery failed')
    logger.info(f'FCM batch send: {success_count}/{len(tokens)} successful')
    return success_count


async def _send_to_user_async(
    user_id: str,
    tag: str,
    notification: Optional[messaging.Notification] = None,
    data: Optional[Dict[str, Any]] = None,
    is_background: bool = False,
    priority: str = 'normal',
    tokens: Optional[List[str]] = None,
    *,
    client_displayed: bool = False,
    display_title: Optional[str] = None,
    display_body: Optional[str] = None,
    raise_on_send_error: bool = False,
) -> int:
    """Async boundary for the synchronous token store and Firebase Admin SDK."""
    try:
        if await run_blocking(db_executor, account_deletion_blocks_user_work, user_id):
            logger.info('notification suppressed reason=account_deletion')
            return 0
    except Exception as error:
        logger.warning('notification suppressed reason=deletion_authority_unavailable type=%s', type(error).__name__)
        return 0
    if tokens is None:
        tokens = await run_blocking(db_executor, notification_db.get_all_tokens, user_id)
    if not tokens:
        logger.info(f"No tokens found for user {user_id}")
        return 0

    messages = [
        _build_message(
            token,
            tag,
            notification,
            data,
            is_background,
            priority,
            client_displayed=client_displayed,
            display_title=display_title,
            display_body=display_body,
        )
        for token in tokens
    ]

    try:
        response = await run_blocking(postprocess_executor, _send_messages, messages)
        success_count, invalid_tokens = _collect_send_results(response, tokens)
    except Exception as e:
        logger.error('FCM batch send error_type=%s', type(e).__name__[:64])
        if raise_on_send_error:
            raise RuntimeError('FCM batch send failed') from None
        return 0

    # Token cleanup failure must not erase provider receipts already read.
    if invalid_tokens:
        try:
            removed = await run_blocking(db_executor, notification_db.remove_bulk_tokens, invalid_tokens)
            if removed:
                _emit_tokens_invalidated(user_id, removed)
        except Exception as e:
            logger.error('FCM invalid token cleanup error_type=%s', type(e).__name__[:64])

    if raise_on_send_error and not success_count and len(invalid_tokens) < len(tokens):
        raise RuntimeError('FCM delivery failed')
    logger.info(f'FCM batch send: {success_count}/{len(tokens)} successful')
    return success_count


def send_notification(
    user_id: str, title: str, body: str, data: Optional[Dict[str, Any]] = None, tokens: Optional[List[str]] = None
) -> None:
    """Send notification to all user's devices. Optionally pass pre-fetched tokens to avoid DB lookup."""
    logger.info(f'send_notification to user {user_id}')
    body = to_plain_text(body)
    tag = _generate_notification_tag(user_id, title, body, data)
    notification = messaging.Notification(title=title, body=body)
    _send_to_user(user_id, tag, notification=notification, data=data, tokens=tokens)


def send_notification_result(
    user_id: str,
    title: str,
    body: str,
    data: Optional[Dict[str, Any]] = None,
    tokens: Optional[List[str]] = None,
    before_send: Optional[Callable[[], bool]] = None,
    *,
    raise_on_send_error: bool = False,
) -> int:
    """send_notification with the successful-send count returned.

    The self-heal wedge nudge must distinguish a delivered push from an
    undeliverable one (no tokens, or every send rejected), which
    ``send_notification``'s ``None`` return cannot express.
    """
    logger.info(f'send_notification to user {user_id}')
    body = to_plain_text(body)
    tag = _generate_notification_tag(user_id, title, body, data)
    notification = messaging.Notification(title=title, body=body)
    return _send_to_user(
        user_id,
        tag,
        notification=notification,
        data=data,
        tokens=tokens,
        before_send=before_send,
        raise_on_send_error=raise_on_send_error,
    )


async def send_notification_async(
    user_id: str,
    title: str,
    body: str,
    data: Optional[Dict[str, Any]] = None,
    tokens: Optional[List[str]] = None,
    *,
    raise_on_send_error: bool = False,
) -> int:
    """Async counterpart used by event-loop callers while preserving the sync public API."""
    logger.info(f'send_notification to user {user_id}')
    body = to_plain_text(body)
    tag = _generate_notification_tag(user_id, title, body, data)
    notification = messaging.Notification(title=title, body=body)
    return await _send_to_user_async(
        user_id, tag, notification=notification, data=data, tokens=tokens, raise_on_send_error=raise_on_send_error
    )


def send_client_displayed_notification(
    user_id: str,
    title: str,
    body: str,
    data: Optional[Dict[str, Any]] = None,
    tokens: Optional[List[str]] = None,
) -> None:
    """Send a chat/plugin answer push that Flutter renders with BigText on Android (#4375).

    Android: data-only (no system tray fallback) so the client can show BigText.
    iOS: APNS alert with title/body. Both carry ``push_type=chat_answer`` and
    ``navigate_to`` in the data map for deep-linking.
    """
    logger.info(f'send_client_displayed_notification to user {user_id}')
    body = to_plain_text(body)
    payload = _stringify_fcm_data(data)
    payload['push_type'] = 'chat_answer'
    payload['title'] = title
    # Do not set payload['body']: NotificationMessage already carries ``text``,
    # and duplicating the full answer exceeds FCM's 4KB data limit on long
    # replies. Clients resolve the shade body from ``text`` (#4375).
    # APNS/webpush still receive display_body below for system-tray alerts.
    if not payload.get('text'):
        payload['text'] = body
    tag = _generate_tag(f"{user_id}:{title}:{body}:{payload.get('id', '')}")
    _send_to_user(
        user_id,
        tag,
        notification=None,
        data=payload,
        priority='high',
        tokens=tokens,
        client_displayed=True,
        display_title=title,
        display_body=body,
    )


async def send_client_displayed_notification_async(
    user_id: str,
    title: str,
    body: str,
    data: Optional[Dict[str, Any]] = None,
    tokens: Optional[List[str]] = None,
) -> int:
    """Async chat push boundary; return provider-accepted count, not device display (#4375)."""
    logger.info(f'send_client_displayed_notification to user {user_id}')
    body = to_plain_text(body)
    payload = _stringify_fcm_data(data)
    payload['push_type'] = 'chat_answer'
    payload['title'] = title
    # Single copy of the answer in data (``text`` only) — see sync twin above.
    if not payload.get('text'):
        payload['text'] = body
    tag = _generate_tag(f"{user_id}:{title}:{body}:{payload.get('id', '')}")
    return await _send_to_user_async(
        user_id,
        tag,
        notification=None,
        data=payload,
        priority='high',
        tokens=tokens,
        client_displayed=True,
        display_title=title,
        display_body=body,
    )


async def send_subscription_paid_personalized_notification(user_id: str, data: Optional[Dict[str, Any]] = None) -> None:
    """Send a personalized notification to all user's devices when unlimited subscription is purchased"""
    # Get user name from Firebase Auth
    name: str = "there"
    try:
        user = await run_blocking(postprocess_executor, _get_user, user_id)
        name = user.display_name
        if not name and user.email:
            name = user.email.split('@')[0].capitalize()
        if not name:
            name = "there"
    except Exception as e:
        logger.error(f"Error getting user info from Firebase Auth: {e}")
        name = "there"

    # Generate welcome message for unlimited plan with user context
    title, body = await generate_notification_message(user_id, name, "unlimited")

    await send_notification_async(user_id, title, body, data)


async def send_credit_limit_notification(user_id: str) -> None:
    """Send a personalized credit limit notification if not sent recently"""
    # Check if notification was sent recently (within 6 hours). Offloaded: the Redis read is sync
    # and blocks the event loop in this async path.
    if await run_blocking(db_executor, has_credit_limit_notification_been_sent, user_id):
        logger.info(f"Credit limit notification already sent recently for user {user_id}")
        return

    name: str = "there"
    try:
        user = await run_blocking(postprocess_executor, _get_user, user_id)
        name = user.display_name
        if not name and user.email:
            name = user.email.split('@')[0].capitalize()
        if not name:
            name = "there"
    except Exception as e:
        logger.error(f"Error getting user info from Firebase Auth: {e}")
        name = "there"

    # Generate personalized credit limit message
    title, body = await generate_credit_limit_notification(user_id, name)

    # Send notification
    try:
        await send_notification_async(user_id, title, body, raise_on_send_error=True)
    except RuntimeError:
        return

    # Cache that notification was sent (6 hours TTL). Offloaded: the Redis write is sync and blocks
    # the event loop in this async path.
    await run_blocking(db_executor, set_credit_limit_notification_sent, user_id)
    logger.info(f"Credit limit notification sent to user {user_id}")


async def send_silent_user_notification(user_id: str) -> None:
    """Send a notification if a basic-plan user is silent for too long."""
    # Check if notification was sent recently (within 24 hours). Offloaded: the Redis read is sync
    # and blocks the event loop in this async path.
    if await run_blocking(db_executor, has_silent_user_notification_been_sent, user_id):
        logger.info(f"Silent user notification already sent recently for user {user_id}")
        return

    name: str = "there"
    try:
        user = await run_blocking(postprocess_executor, _get_user, user_id)
        name = user.display_name
        if not name and user.email:
            name = user.email.split('@')[0].capitalize()
        if not name:
            name = "there"
    except Exception as e:
        logger.error(f"Error getting user info from Firebase Auth: {e}")
        name = "there"

    # Generate personalized credit limit message
    title, body = generate_silent_user_notification(name)

    # Send notification
    try:
        await send_notification_async(user_id, title, body, raise_on_send_error=True)
    except RuntimeError:
        return

    # Cache that notification was sent (24 hours TTL). Offloaded: the Redis write is sync and blocks
    # the event loop in this async path.
    await run_blocking(db_executor, set_silent_user_notification_sent, user_id)
    logger.info(f"Silent user notification sent to user {user_id}")


def send_training_data_submitted_notification(user_id: str) -> None:
    """Send a notification when user submits their training data opt-in request."""
    # Get user name from Firebase Auth
    name: str = "there"
    try:
        user = _get_user(user_id)
        name = user.display_name
        if not name and user.email:
            name = user.email.split('@')[0].capitalize()
        if not name:
            name = "there"
    except Exception as e:
        logger.error(f"Error getting user info from Firebase Auth: {e}")
        name = "there"

    title = "omi"
    body = f"Hey {name}! Thanks for your interest in our training data program. We've received your request and our team will review it shortly. We'll notify you as soon as it's approved!"

    send_notification(user_id, title, body)
    logger.info(f"Training data submitted notification sent to user {user_id}")


async def send_bulk_notification(user_tokens: List[str], title: str, body: str) -> None:
    """Send notification to multiple users in batches."""
    try:
        batch_size = 500
        num_batches = math.ceil(len(user_tokens) / batch_size)
        body = to_plain_text(body)
        tag = _generate_tag(f"bulk:{title}:{body}")
        notification = messaging.Notification(title=title, body=body)

        def send_batch(batch_tokens: List[str]) -> Tuple[Any, Dict[str, str]]:
            messages = [_build_message(token, tag, notification=notification) for token in batch_tokens]
            response = _send_messages(messages)

            # Collect permanently invalid tokens
            invalid_tokens: Dict[str, str] = {}
            for idx, result in enumerate(response.responses):
                if not result.success and result.exception:
                    error_code = getattr(result.exception, 'code', None)
                    if error_code in PERMANENT_FAILURE_CODES:
                        invalid_tokens[batch_tokens[idx]] = error_code
                        logger.error(f"Invalid token found - Error: {error_code}")

            return response, invalid_tokens

        tasks = [
            run_blocking(postprocess_executor, send_batch, user_tokens[i * batch_size : (i + 1) * batch_size])
            for i in range(num_batches)
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        invalid_tokens: Dict[str, str] = {}
        for index, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error("Bulk notification batch %s failed (%s)", index, type(result).__name__)
            elif isinstance(result, BaseException):
                # In particular, propagate asyncio.CancelledError.
                raise result
            else:
                _, batch_invalid = result
                invalid_tokens.update(batch_invalid)
        if invalid_tokens:
            logger.error(f"Removing {len(invalid_tokens)} invalid tokens")
            await run_blocking(db_executor, notification_db.remove_bulk_tokens, invalid_tokens)

    except Exception as e:
        logger.error(f"Error sending bulk notification: {e}")


def send_app_review_reply_notification(
    reviewer_uid: str, app_owner_uid: str, reply_body: str, app_id: str, app_name: str
):
    """Sends a notification to a user when their app review receives a reply."""
    app_owner = get_user_from_uid(app_owner_uid)
    owner_name = (app_owner or {}).get('display_name') or 'The developer'
    title = f'{owner_name} ({app_name})'
    body = reply_body
    data = {'app_id': app_id, 'type': 'app_review_reply', 'navigate_to': f'/apps/{app_id}'}
    send_notification(reviewer_uid, title, body, data)


def send_new_app_review_notification(
    app_owner_uid: str, reviewer_uid: str, app_id: str, app_name: str, review_body: str
):
    """Sends a notification to the app owner when a new review is submitted."""
    reviewer = get_user_from_uid(reviewer_uid)
    reviewer_name = (reviewer or {}).get('display_name') or 'A user'
    title = f'{reviewer_name} reviewed {app_name}'
    body = review_body
    data = {'app_id': app_id, 'type': 'new_app_review', 'navigate_to': f'/apps/{app_id}'}
    send_notification(app_owner_uid, title, body, data)


def send_action_item_data_message(
    user_id: str,
    action_item_id: str,
    description: str,
    due_at: str,
    *,
    completed: bool = False,
    status: Optional[str] = None,
    deleted: bool = False,
):
    """
    Sends a data-only FCM message for action item reminder scheduling.
    The app receives this in the background and schedules a local notification.
    """
    if not should_schedule_action_item_reminder(completed=completed, due_at=due_at, status=status, deleted=deleted):
        send_action_item_deletion_message(user_id=user_id, action_item_id=action_item_id)
        return
    logger.info(f'send_action_item_data_message to user {user_id}')
    data = {
        'type': 'action_item_reminder',
        'action_item_id': action_item_id,
        'description': description,
        'due_at': due_at,
    }
    tag = _generate_tag(f"{user_id}:action_item_reminder:{action_item_id}")
    _send_to_user(user_id, tag, data=data, is_background=True, priority='high')


# FCM rejects data payloads over 4096 bytes; leave headroom for keys and envelope.
APPLE_REMINDERS_SYNC_MAX_DATA_BYTES = 3400


def _apple_reminders_item_payload(item: Dict[str, Any]) -> Dict[str, Any]:
    due_at = item.get('due_at')
    due_at_str: str = ''
    if due_at:
        if hasattr(due_at, 'isoformat'):
            due_at_str = due_at.isoformat()
        else:
            due_at_str = str(due_at)
    return {
        'id': item['id'],
        'description': item['description'],
        'due_at': due_at_str,
    }


def _apple_reminders_sync_data(items_payload: List[Dict[str, Any]]) -> Dict[str, str]:
    # FCM data values must be strings, so JSON-encode the items list
    # Include first item's fields at top level for backwards compatibility with old app versions
    # that expect action_item_id/description as top-level keys (single-item format).
    # Old apps will create only the first item; new apps read the full 'items' JSON array.
    first = items_payload[0]
    return {
        'type': 'apple_reminders_sync',
        'items': json.dumps(items_payload),
        'action_item_id': first['id'],
        'description': first['description'],
        'due_at': first['due_at'],
    }


def _apple_reminders_data_bytes(data: Dict[str, str]) -> int:
    return sum(len(k.encode('utf-8')) + len(v.encode('utf-8')) for k, v in data.items())


def _build_apple_reminders_sync_messages(
    user_id: str, action_items: List[Dict[str, Any]]
) -> List[Tuple[str, Dict[str, str]]]:
    """Build Apple Reminders payloads, split so each stays under FCM's 4 KB data limit.

    Each chunk holds at least one item, so a single oversized item is still sent
    (and rejected by FCM) rather than silently dropped here.
    """
    chunks: List[List[Dict[str, Any]]] = []
    for item in action_items:
        payload = _apple_reminders_item_payload(item)
        if chunks and (
            _apple_reminders_data_bytes(_apple_reminders_sync_data(chunks[-1] + [payload]))
            <= APPLE_REMINDERS_SYNC_MAX_DATA_BYTES
        ):
            chunks[-1].append(payload)
        else:
            chunks.append([payload])

    messages: List[Tuple[str, Dict[str, str]]] = []
    for chunk in chunks:
        # Use a unique tag per batch based on all item IDs to avoid collapsing different batches
        item_ids = ':'.join(item['id'] for item in chunk)
        tag = _generate_tag(f"{user_id}:apple_reminders_sync:{item_ids}")
        messages.append((tag, _apple_reminders_sync_data(chunk)))
    return messages


def send_apple_reminders_sync_push(user_id: str, action_items: List[Dict[str, Any]]) -> bool:
    """
    Sends silent push notifications with batches of action items to sync to Apple Reminders.
    Items share as few pushes as FCM's 4 KB data limit allows, which avoids the iOS
    throttling that occurs when sending one rapid silent push per item.

    Args:
        user_id: The user's Firebase UID
        action_items: List of dicts, each with 'id', 'description', and optional 'due_at'

    Returns:
        bool: True if at least one batch was delivered
    """
    messages = _build_apple_reminders_sync_messages(user_id, action_items)
    if not messages:
        return False

    logger.info(f'send_apple_reminders_sync_push to user {user_id}, {len(action_items)} items, {len(messages)} pushes')
    delivered = False
    for tag, data in messages:
        if _send_to_user(user_id, tag, data=data, is_background=True, priority='high') > 0:
            delivered = True
    return delivered


async def send_apple_reminders_sync_push_async(user_id: str, action_items: List[Dict[str, Any]]) -> bool:
    """Async Apple Reminders push boundary for event-loop callers."""
    messages = _build_apple_reminders_sync_messages(user_id, action_items)
    if not messages:
        return False

    logger.info(f'send_apple_reminders_sync_push to user {user_id}, {len(action_items)} items, {len(messages)} pushes')
    delivered = False
    for tag, data in messages:
        if await _send_to_user_async(user_id, tag, data=data, is_background=True, priority='high') > 0:
            delivered = True
    return delivered


def send_merge_completed_message(
    user_id: str, merged_conversation_id: str, removed_conversation_ids: List[str]
) -> None:
    """
    Sends a data-only FCM message when conversation merge completes.

    The app receives this and:
    - Foreground: Shows toast "Conversations merged successfully"
    - Background: Shows local notification

    Args:
        user_id: The user's Firebase UID
        merged_conversation_id: ID of the primary (merged) conversation
        removed_conversation_ids: List of secondary conversation IDs that were removed
    """
    logger.info(f'send_merge_completed_message to user {user_id}')
    data = {
        'type': 'merge_completed',
        'merged_conversation_id': merged_conversation_id,
        'removed_conversation_ids': ','.join(removed_conversation_ids),
    }
    tag = _generate_tag(f"{user_id}:merge_completed:{merged_conversation_id}")
    _send_to_user(user_id, tag, data=data, is_background=True, priority='high')


def send_action_item_update_message(user_id: str, action_item_id: str, description: str, due_at: str):
    """
    Sends a data-only FCM message when an action item is updated.
    The app receives this and reschedules the local notification.
    """
    logger.info(f'send_action_item_update_message to user {user_id}')
    data = {
        'type': 'action_item_update',
        'action_item_id': action_item_id,
        'description': description,
        'due_at': due_at,
    }
    tag = _generate_tag(f"{user_id}:action_item_update:{action_item_id}")
    _send_to_user(user_id, tag, data=data, is_background=True, priority='high')


def send_action_item_deletion_message(user_id: str, action_item_id: str):
    """
    Sends a data-only FCM message when an action item is deleted.
    The app receives this and cancels the scheduled local notification.
    """
    logger.info(f'send_action_item_deletion_message to user {user_id}')
    data = {
        'type': 'action_item_delete',
        'action_item_id': action_item_id,
    }
    tag = _generate_tag(f"{user_id}:action_item_delete:{action_item_id}")
    _send_to_user(user_id, tag, data=data, is_background=True, priority='high')


def sync_action_item_reminder(
    user_id: str,
    action_item_id: str,
    description: str,
    completed: bool,
    due_at: Optional[Union[datetime, str]],
    *,
    status: Optional[str] = None,
    deleted: bool = False,
):
    """Reconcile the client-scheduled reminder after an action item is created or updated (#5085).

    The mobile client schedules a local reminder from the action-item update/data message and
    cancels it on the 'action_item_delete' message. The reminder must be cancelled when the task is
    completed, explicitly non-active, deleted, or undated; only an active (or legacy status-absent)
    task with a due date is (re)scheduled. Reusing send_action_item_deletion_message is intentional: the client treats it as
    "cancel the scheduled local notification by id", not as a task deletion.
    """
    if not should_schedule_action_item_reminder(completed=completed, due_at=due_at, status=status, deleted=deleted):
        send_action_item_deletion_message(user_id=user_id, action_item_id=action_item_id)
        return
    # The shared admission predicate requires a due date; retain that narrowing
    # for the datetime/string transport below without duplicating its policy.
    assert due_at is not None
    due_iso: str = due_at.isoformat() if isinstance(due_at, datetime) else due_at
    send_action_item_update_message(
        user_id=user_id, action_item_id=action_item_id, description=description or '', due_at=due_iso
    )


def send_action_items_batch_deletion_message(user_id: str, action_item_ids: List[str]):
    """
    Bulk equivalent of send_action_item_deletion_message — one FCM data
    message per chunk of ids (chunked to stay under FCM's 4KB data payload
    ceiling) instead of one message per id. The app splits the comma-joined
    ids and cancels each scheduled local notification client-side.
    """
    if not action_item_ids:
        return

    # Action item ids are UUID-shaped (~36 chars); 100 per chunk keeps the
    # serialized payload comfortably under FCM's 4KB limit.
    chunk_size = 100
    # Per-invocation nonce so concurrent bulk-delete calls that happen to
    # share a leading id don't collide on FCM tags (which would let the
    # second dispatch silently replace the first).
    nonce = uuid.uuid4().hex[:8]
    for start in range(0, len(action_item_ids), chunk_size):
        chunk = action_item_ids[start : start + chunk_size]
        data = {
            'type': 'action_item_batch_delete',
            'ids': ','.join(chunk),
        }
        tag = _generate_tag(f"{user_id}:action_item_batch_delete:{nonce}:{start}")
        _send_to_user(user_id, tag, data=data, is_background=True, priority='high')
    logger.info(f'send_action_items_batch_deletion_message to user {user_id} count={len(action_item_ids)}')


def send_action_item_created_notification(user_id: str, action_item_description: str):
    """
    Sends a notification when a new action item is created via the agentic chat.
    This provides confirmation that the task was successfully added.
    """
    # Truncate description if too long
    max_length = 60
    display_description = (
        action_item_description[:max_length] + '...'
        if len(action_item_description) > max_length
        else action_item_description
    )

    title = "Task Added"
    body = display_description

    send_notification(user_id, title, body)
    logger.info(f"Action item created notification sent to user {user_id}")


def send_action_item_completed_notification(user_id: str, action_item_description: str):
    """
    Sends a notification when a user completes an action item via the agentic chat.
    This provides positive feedback and confirmation of task completion.
    """
    # Truncate description if too long
    max_length = 60
    display_description = (
        action_item_description[:max_length] + '...'
        if len(action_item_description) > max_length
        else action_item_description
    )

    title = "Task Complete! 🎉"
    body = display_description

    send_notification(user_id, title, body)
    logger.info(f"Action item completed notification sent to user {user_id}")


def send_notification_detailed(
    user_id: str, title: str, body: str, data: Dict[str, Any], *, tokens: List[str]
) -> tuple[list[str], list[str], list[str]]:
    """Return acknowledged, permanently rejected, and retryable devices for a recap."""
    tokens = list(dict.fromkeys(tokens))
    try:
        if account_deletion_blocks_user_work(user_id):
            return [], [], tokens
        body = to_plain_text(body)
        tag = _generate_notification_tag(user_id, title, body, data)
        notification = messaging.Notification(title=title, body=body)
        response = _send_messages([_build_message(token, tag, notification, data) for token in tokens])
        _, invalid = _collect_send_results(response, tokens)
        succeeded = [token for token, result in zip(tokens, response.responses) if result.success]
    except Exception as exc:
        logger.warning('recap_push_unacknowledged type=%s', type(exc).__name__)
        return [], [], tokens
    if invalid:
        try:
            removed = notification_db.remove_bulk_tokens(invalid)
            if removed:
                _emit_tokens_invalidated(user_id, removed)
        except Exception as exc:
            logger.warning('recap_push_cleanup_failed type=%s', type(exc).__name__)
    return succeeded, list(invalid), [token for token in tokens if token not in succeeded and token not in invalid]

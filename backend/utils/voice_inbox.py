"""Hand a pendant voice prompt to the user's Lead Agent instead of Omi's own model.

The routed chat row is the durable record. The Redis wake and the signed webhook only make
delivery fast: whatever they miss stays ``pending`` for ``GET /v1/mcp/voice-inbox``.

ChatGPT and Claude have no such pull path. When one of them does not take a prompt, the person gets a push.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Optional, Tuple, cast
from urllib.parse import urlsplit

import httpx

from config.mcp_agents import APP_KEY_SUFFIX, BUTTON_AGENT_NAMES, button_agent_for_id, button_agent_id
import database.button_agents as button_agents_db
import database.lead_agent as lead_agent_db
import database.voice_inbox as voice_inbox_db
from utils.button_agents import button_event, routine_request, routine_url, signed_event
from utils.executors import db_executor, run_blocking, start_background_task
from utils.http_client import (
    PINNED_FALLBACK_ERRORS,
    UnsafeWebhookURLError,
    assert_public_http_url_all,
    get_pinned_delivery_client,
    get_webhook_circuit_breaker,
    get_webhook_semaphore,
    pinned_request,
)
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification_async

logger = logging.getLogger(__name__)

WEBHOOK_TIMEOUT_SECONDS = 5.0
HOSTED_AGENT_TIMEOUT_SECONDS = 10.0
RETRY_DELAYS_SECONDS = (0, 2, 5)


@dataclass(frozen=True)
class LeadAgent:
    key_id: str
    name: str
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = field(default=None, repr=False)
    # Set for ChatGPT and Claude: the ``button_agents`` row that holds the address above.
    receiver_id: Optional[str] = None


def _agent_from_key(uid: str, key_data: Dict[str, Any]) -> LeadAgent:
    config = lead_agent_db.voice_inbox_config(key_data)
    is_webhook = config.get('mode') == 'webhook' and bool(config.get('webhook_url'))
    return LeadAgent(
        key_id=key_data['id'],
        name=str(key_data.get('name') or '').strip().removesuffix(APP_KEY_SUFFIX).strip() or 'Agent',
        webhook_url=config['webhook_url'] if is_webhook else None,
        webhook_secret=lead_agent_db.webhook_secret(uid, key_data) if is_webhook else None,
    )


def resolve_hosted_agent(uid: str, agent: str) -> Optional[LeadAgent]:
    """ChatGPT or Claude, or None while the person has not set up a way to reach it."""
    receiver = button_agents_db.find_receiver(uid, agent)
    secret = button_agents_db.receiver_secret(uid, receiver) if receiver else None
    if receiver is None or secret is None:
        return None
    url = routine_url(receiver['routine_id']) if agent == 'claude' else receiver['url']
    return LeadAgent(button_agent_id(agent), BUTTON_AGENT_NAMES[agent], url, secret, receiver['id'])


def resolve_lead_agent(uid: str) -> Optional[LeadAgent]:
    """The agent that takes the next prompt. None when Omi answers, also while the chosen agent cannot be reached."""
    agent_id = lead_agent_db.stored_lead_agent_id(uid)
    if agent_id is None:
        return None
    hosted = button_agent_for_id(agent_id)
    if hosted:
        return resolve_hosted_agent(uid, hosted)
    key_data = lead_agent_db.get_listening_key(uid, agent_id)
    return _agent_from_key(uid, key_data) if key_data else None


def resolve_agent(uid: str, key_id: str) -> Optional[LeadAgent]:
    key_data = lead_agent_db.get_owned_key(uid, key_id)
    return _agent_from_key(uid, {**key_data, 'id': key_id}) if key_data else None


def assert_webhook_url_allowed(url: str) -> None:
    """Require a public HTTPS target without embedded credentials. Blocking: resolves DNS."""
    try:
        parts = urlsplit(url)
        _ = parts.port  # Raises on a malformed port.
    except ValueError as e:
        raise UnsafeWebhookURLError('Malformed URL') from e
    if parts.scheme != 'https':
        raise UnsafeWebhookURLError('Webhook URL must use https')
    if '@' in parts.netloc:
        raise UnsafeWebhookURLError('Webhook URL must not contain credentials')
    try:
        assert_public_http_url_all(url)
    except ValueError as e:
        raise UnsafeWebhookURLError('Malformed URL') from e


def new_webhook_secret() -> str:
    return f'whsec_{secrets.token_hex(32)}'


def sign_webhook(secret: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(secret.encode(), f'{timestamp}.'.encode() + body, hashlib.sha256).hexdigest()
    return f't={timestamp},v1={digest}'


async def post_checked(url: str, body: bytes, headers: Dict[str, str], timeout_seconds: float) -> httpx.Response:
    """POST to a public address. It is resolved and checked again here, then connected to as checked."""
    async with get_webhook_semaphore():
        async with asyncio.timeout(timeout_seconds):
            return await pinned_request(
                get_pinned_delivery_client(),
                'POST',
                url,
                headers=headers,
                content=body,
                timeout=httpx.Timeout(timeout_seconds, connect=2.0),
            )


async def post_webhook(agent: LeadAgent, event: str, delivery_id: str, prompt: Dict[str, Any]) -> int:
    """Send one signed event and return the HTTP status. Raises on an unsafe target."""
    if not agent.webhook_url or not agent.webhook_secret:
        raise UnsafeWebhookURLError('Webhook is not configured')
    if agent.receiver_id:
        if button_agent_for_id(agent.key_id) == 'claude':
            body, headers = routine_request(agent.webhook_secret, prompt['text'])
        else:
            body, headers = signed_event(
                agent.webhook_secret, agent.receiver_id, delivery_id, button_event(delivery_id, prompt)
            )
        return (await post_checked(agent.webhook_url, body, headers, HOSTED_AGENT_TIMEOUT_SECONDS)).status_code
    body = json.dumps({'event': event, 'id': delivery_id, **prompt}, ensure_ascii=False).encode()
    timestamp = int(time.time())
    headers = {
        'Content-Type': 'application/json',
        'X-Omi-Event': event,
        'X-Omi-Timestamp': str(timestamp),
        'X-Omi-Signature': sign_webhook(agent.webhook_secret, timestamp, body),
        'X-Omi-Delivery-Id': delivery_id,
    }
    return (await post_checked(agent.webhook_url, body, headers, WEBHOOK_TIMEOUT_SECONDS)).status_code


def delivery_error(error: Exception) -> str:
    """A short reason that is safe to store and to show the agent."""
    if isinstance(error, UnsafeWebhookURLError):
        return 'webhook_url_rejected'
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return 'timeout'
    return type(error).__name__[:64]


def _failure_push(name: str, error: str) -> Tuple[str, str]:
    if error == 'HTTP 429':
        return f'{name} is at its limit', 'What you said is in your Omi chat. Try again later.'
    if error in ('HTTP 401', 'HTTP 403', 'HTTP 404', 'HTTP 410'):
        return f'{name} is not connected', 'What you said is in your Omi chat. Connect it again in Integrations.'
    return f'{name} did not get that', 'What you said is in your Omi chat. Press and try again.'


async def _deliver_to_hosted_agent(uid: str, agent: LeadAgent, message_id: str, prompt: Dict[str, Any]) -> None:
    """Try ChatGPT or Claude up to three times, then tell the person: nothing picks this prompt up later."""
    receiver_id = cast(str, agent.receiver_id)
    error = ''
    for delay in RETRY_DELAYS_SECONDS:
        if delay:
            await asyncio.sleep(delay)
        try:
            status = await post_webhook(agent, 'voice_prompt', message_id, prompt)
        except Exception as e:
            error = delivery_error(e)
            if button_agent_for_id(agent.key_id) == 'claude' and not isinstance(e, PINNED_FALLBACK_ERRORS):
                break  # Claude may have started, and it cannot tell a repeat from a new request.
            continue
        if 200 <= status < 300:
            await run_blocking(db_executor, voice_inbox_db.mark_delivered, uid, agent.key_id, message_id)
            await run_blocking(db_executor, button_agents_db.record_delivery, uid, receiver_id, None)
            logger.info('hosted agent took a prompt agent=%s message_id=%s', agent.name, message_id)
            return
        error = f'HTTP {status}'
        if status == 410:
            # The chat ended its subscription. An older chat may still listen.
            await run_blocking(db_executor, button_agents_db.delete_receiver, uid, receiver_id)
            older = await run_blocking(db_executor, resolve_hosted_agent, uid, button_agent_for_id(agent.key_id))
            if older is None:
                break
            agent, receiver_id = older, cast(str, older.receiver_id)
        elif status < 500:
            break
    logger.warning('hosted agent did not take a prompt agent=%s message_id=%s error=%s', agent.name, message_id, error)
    await run_blocking(db_executor, button_agents_db.record_delivery, uid, receiver_id, error)
    title, body = _failure_push(agent.name, error)
    await dispatch_notification_async(
        NotificationIntent(
            user_id=uid,
            title=title,
            body=body,
            source='voice_inbox',
            kind=NotificationKind.BUTTON_AGENT_FAILED,
            data={'type': 'lead_agent', 'navigate_to': '/integrations'},
        )
    )


async def deliver_voice_prompt(uid: str, agent: LeadAgent, message_id: str, text: str, created_at: datetime) -> None:
    """Try the webhook three times. A failure leaves the prompt pending for the pull path."""
    prompt = {'is_test': False, 'text': text, 'created_at': created_at.isoformat(), 'source': 'pendant'}
    if agent.receiver_id:
        await _deliver_to_hosted_agent(uid, agent, message_id, prompt)
        return
    breaker = get_webhook_circuit_breaker(agent.webhook_url or '')
    error = 'circuit_open'
    for delay in RETRY_DELAYS_SECONDS:
        if delay:
            await asyncio.sleep(delay)
        if not breaker.allow_request():
            continue
        try:
            status = await post_webhook(agent, 'voice_prompt', message_id, prompt)
        except Exception as e:
            breaker.record_failure()
            error = delivery_error(e)
            continue
        if 200 <= status < 300:
            breaker.record_success()
            await run_blocking(db_executor, voice_inbox_db.mark_delivered, uid, agent.key_id, message_id)
            await run_blocking(db_executor, lead_agent_db.record_delivery_error, agent.key_id, None)
            return
        breaker.record_failure()
        error = f'HTTP {status}'
    logger.warning('voice prompt webhook failed uid=%s message_id=%s error=%s', uid, message_id, error)
    await run_blocking(db_executor, lead_agent_db.record_delivery_error, agent.key_id, error)


async def hand_off_voice_prompt(uid: str, agent: LeadAgent, message_id: str, text: str, created_at: datetime) -> None:
    """Wake the agent about a prompt that is already persisted. Never waits for the webhook."""
    from database import voice_chat_wake

    if not agent.receiver_id:
        await voice_chat_wake.publish_voice_inbox_message(uid, agent.key_id, message_id)
    if agent.webhook_url:
        start_background_task(
            deliver_voice_prompt(uid, agent, message_id, text, created_at), name='voice_inbox:webhook'
        )


async def move_pending_prompts(uid: str, old_key_id: str, new_key_id: str) -> None:
    """Give the last hour's undelivered prompts of a replaced Lead Agent to the new one."""
    agent = await run_blocking(db_executor, resolve_lead_agent, uid)
    # ChatGPT and Claude would answer each old prompt at once, as if it was just said.
    if agent is None or agent.key_id != new_key_id or agent.receiver_id:
        return
    moved = await run_blocking(
        db_executor, voice_inbox_db.reassign_recent_pending, uid, old_key_id, agent.key_id, agent.name
    )
    if not moved:
        return
    if await run_blocking(db_executor, lead_agent_db.stored_lead_agent_id, uid) != new_key_id:
        return
    for message in moved:
        await hand_off_voice_prompt(uid, agent, message['id'], message['text'], message['created_at'])

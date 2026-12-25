"""Hand a pendant voice prompt to the user's Lead Agent instead of Omi's own model.

The routed chat row is the durable record. The Redis wake and the signed webhook only make
delivery fast: whatever they miss stays ``pending`` for ``GET /v1/mcp/voice-inbox``.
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
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import httpx

from config.mcp_agents import APP_KEY_SUFFIX
import database.lead_agent as lead_agent_db
import database.voice_inbox as voice_inbox_db
from utils.executors import db_executor, run_blocking, start_background_task
from utils.http_client import (
    UnsafeWebhookURLError,
    assert_public_http_url_all,
    get_pinned_delivery_client,
    get_webhook_circuit_breaker,
    get_webhook_semaphore,
    pinned_request,
)

logger = logging.getLogger(__name__)

WEBHOOK_TIMEOUT_SECONDS = 5.0
RETRY_DELAYS_SECONDS = (0, 2, 5)


@dataclass(frozen=True)
class LeadAgent:
    key_id: str
    name: str
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = field(default=None, repr=False)


def _agent_from_key(uid: str, key_data: Dict[str, Any]) -> LeadAgent:
    config = lead_agent_db.voice_inbox_config(key_data)
    is_webhook = config.get('mode') == 'webhook' and bool(config.get('webhook_url'))
    return LeadAgent(
        key_id=key_data['id'],
        name=str(key_data.get('name') or '').strip().removesuffix(APP_KEY_SUFFIX).strip() or 'Agent',
        webhook_url=config['webhook_url'] if is_webhook else None,
        webhook_secret=lead_agent_db.webhook_secret(uid, key_data) if is_webhook else None,
    )


def resolve_lead_agent(uid: str) -> Optional[LeadAgent]:
    key_data = lead_agent_db.get_lead_agent_key(uid)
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


async def post_webhook(agent: LeadAgent, event: str, delivery_id: str, prompt: Dict[str, Any]) -> int:
    """Send one signed event and return the HTTP status. Raises on an unsafe target."""
    if not agent.webhook_url or not agent.webhook_secret:
        raise UnsafeWebhookURLError('Webhook is not configured')
    body = json.dumps({'event': event, 'id': delivery_id, **prompt}, ensure_ascii=False).encode()
    timestamp = int(time.time())
    headers = {
        'Content-Type': 'application/json',
        'X-Omi-Event': event,
        'X-Omi-Timestamp': str(timestamp),
        'X-Omi-Signature': sign_webhook(agent.webhook_secret, timestamp, body),
        'X-Omi-Delivery-Id': delivery_id,
    }
    async with get_webhook_semaphore():
        async with asyncio.timeout(WEBHOOK_TIMEOUT_SECONDS):
            # Resolves and rejects non-public addresses again, then connects to a checked address.
            response = await pinned_request(
                get_pinned_delivery_client(),
                'POST',
                agent.webhook_url,
                headers=headers,
                content=body,
                timeout=httpx.Timeout(WEBHOOK_TIMEOUT_SECONDS, connect=2.0),
            )
    return response.status_code


def delivery_error(error: Exception) -> str:
    """A short reason that is safe to store and to show the agent."""
    if isinstance(error, UnsafeWebhookURLError):
        return 'webhook_url_rejected'
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return 'timeout'
    return type(error).__name__[:64]


async def deliver_voice_prompt(uid: str, agent: LeadAgent, message_id: str, text: str, created_at: datetime) -> None:
    """Try the webhook three times. A failure leaves the prompt pending for the pull path."""
    prompt = {'is_test': False, 'text': text, 'created_at': created_at.isoformat(), 'source': 'pendant'}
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

    await voice_chat_wake.publish_voice_inbox_message(uid, agent.key_id, message_id)
    if agent.webhook_url:
        start_background_task(
            deliver_voice_prompt(uid, agent, message_id, text, created_at), name='voice_inbox:webhook'
        )


async def move_pending_prompts(uid: str, old_key_id: str, new_key_id: str) -> None:
    """Give the last hour's undelivered prompts of a replaced Lead Agent to the new one."""
    agent = await run_blocking(db_executor, resolve_lead_agent, uid)
    if agent is None or agent.key_id != new_key_id:
        return
    moved = await run_blocking(
        db_executor, voice_inbox_db.reassign_recent_pending, uid, old_key_id, agent.key_id, agent.name
    )
    if not moved:
        return
    current_key_id, _ = await run_blocking(db_executor, lead_agent_db.read_stored_lead_agent, uid)
    if current_key_id != new_key_id:
        return
    for message in moved:
        await hand_off_voice_prompt(uid, agent, message['id'], message['text'], message['created_at'])

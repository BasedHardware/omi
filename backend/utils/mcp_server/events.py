"""MCP Events: ChatGPT subscribes a chat to the pendant button and gets each prompt as a signed webhook.

Follows OpenAI's MCP Events contract (https://developers.openai.com/plugins/build/mcp-events). Only an OAuth
connection of a brand in ``_CALLBACK_DOMAINS`` sees the event. Every other client keeps "method not found".
"""

import hashlib
import hmac
import json
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, cast
from urllib.parse import urlsplit

import httpx

import database.button_agents as button_agents_db
import database.lead_agent as lead_agent_db
from config.mcp_agents import agent_for_oauth_client, button_agent_id
from utils.agent_handoff import agent_connected
from utils.button_agents import EVENT_NAME, event_signing_key, signed_event
from utils.executors import db_executor, run_blocking
from utils.http_client import UnsafeWebhookURLError
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.versions import JsonRpcProtocolError
from utils.webhook_delivery import DeliveryBlocked, DeliveryCheckUnavailable
from utils.voice_inbox import HOSTED_AGENT_TIMEOUT_SECONDS, assert_webhook_url_allowed, post_checked

logger = logging.getLogger(__name__)

# Methods whose ``Mcp-Name`` header must repeat ``params.name``. Tuples: a client can send any JSON as ``method``.
NAMED_EVENT_METHODS = ('events/subscribe', 'events/unsubscribe')
EVENT_METHODS = ('events/list', *NAMED_EVENT_METHODS)
EVENT_CAPABILITIES: Dict[str, Any] = {'events': {}, 'extensions': {'io.modelcontextprotocol/events': {}}}
EVENTS_LIST_TTL_MS = 3_600_000
# ChatGPT subscribes again well before this passes, which also picks up a reconnected account.
SUBSCRIPTION_LIFETIME = timedelta(hours=24)
MIN_LIFETIME = timedelta(minutes=10)
CALLBACK_ERROR = -32015
FORBIDDEN = -32012
INVALID_PARAMS = -32602

# A brand's callbacks stay on its own domains, so its token cannot send what the person says anywhere else.
_CALLBACK_DOMAINS = {'chatgpt': ('openai.com', 'chatgpt.com')}

BUTTON_EVENT: Dict[str, Any] = {
    'name': EVENT_NAME,
    'description': (
        'The user pressed the button on their Omi wearable and said something to you. Each event carries their words.'
    ),
    'delivery': ['webhook'],
    'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    'payloadSchema': {
        'type': 'object',
        'properties': {
            'message_id': {'type': 'string'},
            'text': {'type': 'string', 'description': 'What the user said.'},
            'spoken_at': {'type': 'string', 'description': 'When they said it, ISO 8601.'},
        },
        'required': ['message_id', 'text', 'spoken_at'],
        'additionalProperties': False,
    },
}


def event_agent(auth: MCPAuthContext) -> Optional[str]:
    """The hosted agent this connection belongs to, when it may subscribe to the button."""
    if auth.auth_type != 'oauth' or not auth.grant_id or 'chat.read' not in auth.scopes:
        return None
    agent = agent_for_oauth_client(auth.client_id)
    return agent if agent in _CALLBACK_DOMAINS else None


async def handle_event_method(auth: MCPAuthContext, agent: str, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Answer one ``events/*`` call. Raises ``JsonRpcProtocolError``."""
    if method == 'events/list':
        return {'events': [BUTTON_EVENT], 'ttlMs': EVENTS_LIST_TTL_MS, 'cacheScope': 'private'}
    delivery = params.get('delivery')
    delivery = delivery if isinstance(delivery, dict) else {}
    url = delivery.get('url')
    if params.get('name') != EVENT_NAME:
        raise JsonRpcProtocolError(INVALID_PARAMS, 'Unknown event')
    if params.get('arguments') not in (None, {}):
        raise JsonRpcProtocolError(INVALID_PARAMS, f'{EVENT_NAME} takes no arguments')
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise JsonRpcProtocolError(INVALID_PARAMS, 'delivery.url is required')
    subscription_id = _subscription_id(auth.uid, url)
    if method == 'events/unsubscribe':
        await run_blocking(db_executor, button_agents_db.delete_receiver, auth.uid, subscription_id)
        return {}
    if delivery.get('mode') != 'webhook':
        raise JsonRpcProtocolError(INVALID_PARAMS, 'Only webhook delivery is supported')
    return await _subscribe(auth, agent, subscription_id, url, delivery.get('secret'), params.get('ttlMs'))


def _subscription_id(uid: str, url: str) -> str:
    identity = json.dumps([uid, url, EVENT_NAME, {}], separators=(',', ':'))
    return 'sub_' + hashlib.sha256(identity.encode()).hexdigest()[:32]


def _expires_at(ttl_ms: Any) -> datetime:
    lifetime = SUBSCRIPTION_LIFETIME
    if isinstance(ttl_ms, int) and not isinstance(ttl_ms, bool) and ttl_ms > 0:
        lifetime = max(MIN_LIFETIME, min(lifetime, timedelta(milliseconds=ttl_ms)))
    return (datetime.now(timezone.utc) + lifetime).replace(microsecond=0)


async def _subscribe(
    auth: MCPAuthContext, agent: str, subscription_id: str, url: str, secret: Any, ttl_ms: Any
) -> Dict[str, Any]:
    if not isinstance(secret, str) or event_signing_key(secret) is None:
        raise JsonRpcProtocolError(INVALID_PARAMS, 'delivery.secret must be whsec_ and 24 to 64 base64 bytes')
    try:
        host = urlsplit(url).hostname or ''
        if not any(host == domain or host.endswith(f'.{domain}') for domain in _CALLBACK_DOMAINS[agent]):
            raise UnsafeWebhookURLError('Callback is not on the domain of this agent')
        await run_blocking(db_executor, assert_webhook_url_allowed, url)
    except (UnsafeWebhookURLError, ValueError) as error:
        raise JsonRpcProtocolError(INVALID_PARAMS, 'delivery.url is not an allowed https callback') from error
    known = await run_blocking(db_executor, button_agents_db.get_receiver, auth.uid, subscription_id)
    if known and known.get('ended_at'):
        # ChatGPT renews by itself, so this is no wish of the person, who disconnected this chat in Omi.
        raise JsonRpcProtocolError(
            FORBIDDEN, 'The user disconnected this chat in the Omi app. To connect again, they open Integrations there.'
        )
    if known is None:
        await _verify_callback(auth.uid, subscription_id, url, secret)
    expires_at = _expires_at(ttl_ms)
    await run_blocking(
        db_executor,
        button_agents_db.save_subscription,
        auth.uid,
        subscription_id,
        agent=agent,
        url=url,
        secret=secret,
        grant_id=cast(str, auth.grant_id),  # event_agent() requires one.
        expires_at=expires_at,
    )
    if known is None:
        # A new chat was set up to answer the button, so it takes it unless the person chose another agent.
        await run_blocking(
            db_executor, lead_agent_db.switch_lead_agent, auth.uid, button_agent_id(agent), keep='chosen'
        )
        agent_connected(auth.uid, button_agent_id(agent))
    return {
        'id': subscription_id,
        'refreshBefore': expires_at.isoformat().replace('+00:00', 'Z'),
        'cursor': None,
        'truncated': False,
    }


async def _verify_callback(uid: str, subscription_id: str, url: str, secret: str) -> None:
    """Prove the callback expects these events before it gets anything the person said."""
    challenge = secrets.token_urlsafe(32)
    event_id = f'msg_verification_{uuid.uuid4().hex}'
    body, headers = signed_event(secret, subscription_id, event_id, {'type': 'verification', 'challenge': challenge})
    reason = 'challenge_failed'
    try:
        response = await post_checked(
            url, body, headers, HOSTED_AGENT_TIMEOUT_SECONDS, uid=uid, event_type='mcp_verification'
        )
        if response.status_code >= 400:
            reason = 'http_4xx' if response.status_code < 500 else 'http_5xx'
        elif 200 <= response.status_code < 300:
            answer = response.json()
            echoed = answer.get('challenge') if isinstance(answer, dict) else None
            if isinstance(echoed, str) and hmac.compare_digest(echoed.encode(), challenge.encode()):
                return
    except (DeliveryBlocked, DeliveryCheckUnavailable):
        raise JsonRpcProtocolError(CALLBACK_ERROR, 'Callback verification temporarily unavailable') from None
    except (TimeoutError, httpx.TimeoutException):
        reason = 'timeout'
    except (httpx.TransportError, UnsafeWebhookURLError):  # The second: its name no longer resolves.
        reason = 'connection_refused'
    except ValueError:
        pass  # The answer was not JSON.
    logger.warning('MCP Events callback was not verified reason=%s', reason)
    raise JsonRpcProtocolError(CALLBACK_ERROR, 'Callback verification failed', {'reason': reason})

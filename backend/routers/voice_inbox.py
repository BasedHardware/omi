"""Lead Agent selection for the app, and the voice inbox an agent reads with its MCP API key.

Contract: ``docs/chat-system.md`` (Pendant Lead Agent). Agent-facing guide: ``GET /v1/mcp/voice-inbox/guide``.
"""

import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, Security
from google.api_core.exceptions import NotFound
from pydantic import BaseModel, Field

import database.lead_agent as lead_agent_db
import database.voice_inbox as voice_inbox_db
from config.app_channel import is_testflight
from config.mcp_agents import key_supports_voice_inbox
from database.voice_chat_wake import WaitUnavailable, publish_voice_inbox_message, wait_for_voice_inbox
from dependencies import ApiKeyAuth, api_key_header, get_mcp_api_key_auth, require_mcp_scope_auth
from utils.executors import db_executor, run_blocking
from utils.http_client import UnsafeWebhookURLError
from utils.other import endpoints as auth_endpoints
from utils.scopes import has_scope
from utils.voice_inbox import (
    LeadAgent,
    assert_webhook_url_allowed,
    delivery_error,
    move_pending_prompts,
    new_webhook_secret,
    post_webhook,
    resolve_agent,
    resolve_lead_agent,
)
from utils.voice_inbox_guide import VOICE_INBOX_GUIDE

router = APIRouter()

CHAT_READ_SCOPE = 'chat.read'
# Scans look this far behind an idle cursor, to cover clock skew and slow writes.
CURSOR_OVERLAP = timedelta(seconds=60)


class LeadAgentResponse(BaseModel):
    lead_agent_key_id: Optional[str] = None


class LeadAgentUpdate(BaseModel):
    key_id: Optional[str] = Field(default=None, min_length=1, max_length=128, pattern=r'^[^/]+$')


class LeadAgentTestResponse(BaseModel):
    """``latency_ms`` and ``test_id`` are null when nothing was sent (``not_configured``)."""

    ok: bool
    mode: Optional[Literal['webhook', 'long_poll']] = None
    status_code: Optional[int] = None
    error: Optional[str] = None
    latency_ms: Optional[int] = None
    test_id: Optional[str] = None
    agent_name: str


class VoiceInboxConfigUpdate(BaseModel):
    mode: Literal['webhook', 'long_poll']
    webhook_url: Optional[str] = Field(default=None, max_length=2048)


class VoiceInboxConfigResponse(BaseModel):
    mode: Literal['webhook', 'long_poll']
    ready: bool
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = None
    is_lead_agent: bool
    active_lead_agent_name: Optional[str] = None


class VoiceInboxStatusResponse(BaseModel):
    """What the calling key's agent needs to see why prompts do or do not arrive. Never the webhook secret."""

    mode: Optional[Literal['webhook', 'long_poll']] = None
    ready: bool
    listening: bool
    webhook_url: Optional[str] = None
    is_lead_agent: bool
    active_lead_agent_name: Optional[str] = None
    pending_count: int
    last_delivery_error: Optional[str] = None
    last_seen_at: Optional[datetime] = None


class VoiceInboxWake(BaseModel):
    cursor: str
    message_ids: List[str]
    pending_count: Optional[int] = None


class VoiceInboxItem(BaseModel):
    id: str
    text: str
    created_at: datetime
    source: Literal['pendant'] = 'pendant'
    delivery_status: str
    delivered_at: Optional[datetime] = None


class VoiceInboxResponse(BaseModel):
    items: List[VoiceInboxItem]
    is_lead_agent: bool
    active_lead_agent_name: Optional[str] = None


class VoiceInboxAck(BaseModel):
    id: str
    delivery_status: Literal['delivered'] = 'delivered'


class VoiceInboxTestResponse(BaseModel):
    ok: bool
    mode: Literal['webhook', 'long_poll']
    status_code: Optional[int] = None
    error: Optional[str] = None
    test_id: Optional[str] = None


def _reject_oauth_token(api_key: Optional[str] = Security(api_key_header)) -> None:
    if api_key and api_key.startswith('Bearer omi_oat_'):
        raise HTTPException(
            status_code=403,
            detail='The voice inbox needs an MCP API key (omi_mcp_...), not an OAuth token. '
            'Ask the user for a key from the Omi app (Settings -> Connect an Agent).',
        )


@dataclass(frozen=True)
class VoiceInboxOwner:
    uid: str
    key_id: str


async def get_voice_inbox_auth(
    _: None = Depends(_reject_oauth_token),
    auth: ApiKeyAuth = Depends(require_mcp_scope_auth(CHAT_READ_SCOPE)),
) -> VoiceInboxOwner:
    if not auth.key_id:
        raise HTTPException(status_code=403, detail='The voice inbox needs an MCP API key')
    return VoiceInboxOwner(auth.uid, auth.key_id)


def _lead_status(uid: str, key_id: str) -> Dict[str, Any]:
    lead = resolve_lead_agent(uid)
    is_lead = lead is not None and lead.key_id == key_id
    return {'is_lead_agent': is_lead, 'active_lead_agent_name': lead.name if lead and not is_lead else None}


@dataclass(frozen=True)
class _TestDelivery:
    ok: bool
    test_id: str
    latency_ms: int
    status_code: Optional[int] = None
    error: Optional[str] = None


async def _send_test_prompt(uid: str, agent: LeadAgent) -> _TestDelivery:
    """Send one synthetic prompt through the agent's transport. No retries; writes nothing to chat."""
    test_id = f'test_{uuid.uuid4()}'
    status_code = error = None
    started = monotonic()
    if agent.webhook_url:
        prompt = {
            'is_test': True,
            'text': 'This is a test from Omi.',
            'created_at': datetime.now(timezone.utc).isoformat(),
            'source': 'pendant',
        }
        try:
            status_code = await post_webhook(agent, 'voice_prompt.test', test_id, prompt)
            ok = 200 <= status_code < 300
            error = None if ok else f'HTTP {status_code}'
        except Exception as e:
            ok, error = False, delivery_error(e)
    else:
        ok = await publish_voice_inbox_message(uid, agent.key_id, test_id)
        error = None if ok else 'wake_unavailable'
    return _TestDelivery(ok, test_id, int((monotonic() - started) * 1000), status_code, error)


# --- Omi app (Firebase) ---------------------------------------------------------------------------


@router.get('/v1/users/lead-agent', response_model=LeadAgentResponse, tags=['users'])
def get_lead_agent(uid: str = Depends(auth_endpoints.get_current_user_uid)):
    key = lead_agent_db.get_lead_agent_key(uid)
    return LeadAgentResponse(lead_agent_key_id=key['id'] if key else None)


@router.put('/v1/users/lead-agent', response_model=LeadAgentResponse, tags=['users'])
async def set_lead_agent(
    body: LeadAgentUpdate, request: Request, uid: str = Depends(auth_endpoints.get_current_user_uid)
):
    if not is_testflight(request):
        raise HTTPException(status_code=403, detail='Lead agent is currently available on TestFlight beta only')
    if body.key_id is None:
        await run_blocking(db_executor, lead_agent_db.set_lead_agent_key_id, uid, None)
    else:
        key = await run_blocking(db_executor, lead_agent_db.get_owned_key, uid, body.key_id)
        if key is None:
            raise HTTPException(status_code=404, detail='API key not found')
        if not key_supports_voice_inbox(key.get('name')):
            raise HTTPException(status_code=400, detail='This agent does not support pendant voice control yet')
        replaced_key_id = await run_blocking(db_executor, lead_agent_db.switch_lead_agent, uid, body.key_id)
        if replaced_key_id:
            await move_pending_prompts(uid, replaced_key_id, body.key_id)
    return LeadAgentResponse(lead_agent_key_id=body.key_id)


def _lead_agent_inbox_status(uid: str, key_id: str) -> Optional[Dict[str, Any]]:
    key = lead_agent_db.get_owned_key(uid, key_id)
    return lead_agent_db.voice_inbox_summary(key or {})


@router.post('/v1/users/lead-agent/test', response_model=LeadAgentTestResponse, tags=['users'])
async def test_lead_agent(
    request: Request,
    uid: str = Depends(auth_endpoints.with_rate_limit(auth_endpoints.get_current_user_uid, 'users:lead_agent_test')),
):
    """Send a synthetic prompt to the user's Lead Agent and report whether it can be received."""
    if not is_testflight(request):
        raise HTTPException(status_code=403, detail='Lead agent is currently available on TestFlight beta only')
    agent = await run_blocking(db_executor, resolve_lead_agent, uid)
    if agent is None:
        raise HTTPException(status_code=400, detail='No Lead Agent is selected')
    if agent.webhook_url:
        sent = await _send_test_prompt(uid, agent)
        await run_blocking(db_executor, lead_agent_db.record_delivery_error, agent.key_id, sent.error)
        return LeadAgentTestResponse(mode='webhook', agent_name=agent.name, **asdict(sent))
    status = await run_blocking(db_executor, _lead_agent_inbox_status, uid, agent.key_id)
    if status is None or status['mode'] is None:
        return LeadAgentTestResponse(ok=False, error='not_configured', agent_name=agent.name)
    sent = await _send_test_prompt(uid, agent)
    if not status['listening']:
        sent = replace(sent, ok=False, error='not_listening')
    return LeadAgentTestResponse(mode='long_poll', agent_name=agent.name, **asdict(sent))


# --- Agents (MCP API key) -------------------------------------------------------------------------


@router.get('/v1/mcp/voice-inbox/guide', response_class=Response, tags=['mcp'])
def get_voice_inbox_guide():
    return Response(VOICE_INBOX_GUIDE, media_type='text/markdown; charset=utf-8')


def _save_config(body: VoiceInboxConfigUpdate, auth: VoiceInboxOwner) -> Tuple[Optional[str], Optional[str]]:
    url = secret = None
    if body.mode == 'webhook':
        url = (body.webhook_url or '').strip()
        try:
            assert_webhook_url_allowed(url)
        except UnsafeWebhookURLError as error:
            # The cause can name a resolved internal address, so the reply stays generic.
            raise HTTPException(
                status_code=400,
                detail='webhook_url must be an https URL on a public host, without a username or password',
            ) from error
        secret = new_webhook_secret()
    try:
        lead_agent_db.save_voice_inbox_config(auth.uid, auth.key_id, body.mode, webhook_url=url, webhook_secret=secret)
    except NotFound as error:
        raise HTTPException(status_code=404, detail='API key not found') from error
    return url, secret


def _claim_unused_lead(auth: VoiceInboxOwner) -> Optional[str]:
    """Become the Lead Agent when no working one is set. Returns a replaced key whose prompts must move."""
    key = lead_agent_db.get_owned_key(auth.uid, auth.key_id)
    if key is None or not key_supports_voice_inbox(key.get('name')):
        return None
    return lead_agent_db.switch_lead_agent(auth.uid, auth.key_id, keep_configured=True)


@router.put(
    '/v1/mcp/voice-inbox/config',
    response_model=VoiceInboxConfigResponse,
    response_model_exclude_none=True,
    tags=['mcp'],
)
async def configure_voice_inbox(
    body: VoiceInboxConfigUpdate, response: Response, auth: VoiceInboxOwner = Depends(get_voice_inbox_auth)
):
    response.headers['Cache-Control'] = 'private, no-store'
    url, secret = await run_blocking(db_executor, _save_config, body, auth)
    replaced_key_id = await run_blocking(db_executor, _claim_unused_lead, auth)
    if replaced_key_id:
        await move_pending_prompts(auth.uid, replaced_key_id, auth.key_id)
    lead = await run_blocking(db_executor, _lead_status, auth.uid, auth.key_id)
    return VoiceInboxConfigResponse(mode=body.mode, ready=True, webhook_url=url, webhook_secret=secret, **lead)


@router.get('/v1/mcp/voice-inbox/config', response_model=VoiceInboxStatusResponse, tags=['mcp'])
def get_voice_inbox_config(response: Response, auth: VoiceInboxOwner = Depends(get_voice_inbox_auth)):
    """This key's delivery setup, and whether it is the user's Lead Agent."""
    response.headers['Cache-Control'] = 'private, no-store'
    key = lead_agent_db.get_owned_key(auth.uid, auth.key_id)
    if key is None:
        raise HTTPException(status_code=404, detail='API key not found')
    config = lead_agent_db.voice_inbox_config(key)
    status = lead_agent_db.voice_inbox_summary(key) or {'ready': False, 'listening': False}
    return VoiceInboxStatusResponse(
        **status,
        **_lead_status(auth.uid, auth.key_id),
        webhook_url=config.get('webhook_url'),
        pending_count=len(voice_inbox_db.list_routed_messages(auth.uid, auth.key_id)),
        last_delivery_error=config.get('last_delivery_error'),
    )


def _cursor(moment: datetime) -> str:
    return f'{int(moment.timestamp() * 1000)}-0'


@router.get('/v1/mcp/voice-inbox/wait', response_model=VoiceInboxWake, response_model_exclude_none=True, tags=['mcp'])
async def wait_for_voice_prompts(
    request: Request,
    response: Response,
    after: str = Query('0-1', pattern=r'^[0-9]{1,19}-[0-9]{1,19}$'),
    wait_seconds: int = Query(20, ge=1, le=50),
    auth: VoiceInboxOwner = Depends(get_voice_inbox_auth),
):
    """Return prompts that arrived after the cursor at once, or wait for the next one."""
    response.headers['Cache-Control'] = 'private, no-store'
    started = datetime.now(timezone.utc)
    after_ms = min(int(after.split('-')[0]), int(started.timestamp() * 1000))
    await run_blocking(db_executor, lead_agent_db.record_agent_seen, auth.key_id, adopt_long_poll=True)
    pending = await run_blocking(
        db_executor,
        voice_inbox_db.list_routed_messages,
        auth.uid,
        auth.key_id,
        created_after=datetime.fromtimestamp(after_ms / 1000, timezone.utc),
    )
    if pending:
        # One millisecond past the newest prompt, because created_at is finer than the cursor.
        return VoiceInboxWake(
            cursor=_cursor(pending[0]['created_at'] + timedelta(milliseconds=1)),
            message_ids=[message['id'] for message in reversed(pending)],
            pending_count=len(pending),
        )
    try:
        cursor, ids = await wait_for_voice_inbox(auth.uid, auth.key_id, after, wait_seconds)
    except WaitUnavailable:
        raise HTTPException(status_code=503, detail='Voice wake temporarily unavailable', headers={'Retry-After': '5'})
    if ids:
        # Scope, key revocation, and deletion may change during the wait.
        current = await get_mcp_api_key_auth(request.headers.get('Authorization', ''), request, response)
        if current.key_id != auth.key_id or not has_scope(current.scopes, CHAT_READ_SCOPE):
            raise HTTPException(status_code=403, detail='Voice inbox access is no longer available')
    elif after_ms < int((started - CURSOR_OVERLAP).timestamp() * 1000):
        # Nothing older is pending. Move an idle cursor up so the next scan reads only recent rows.
        cursor = _cursor(started - CURSOR_OVERLAP)
    return VoiceInboxWake(cursor=cursor, message_ids=ids)


@router.get('/v1/mcp/voice-inbox', response_model=VoiceInboxResponse, tags=['mcp'])
def list_voice_inbox(
    response: Response,
    status: Literal['pending', 'delivered', 'all'] = 'pending',
    limit: int = 20,
    auth: VoiceInboxOwner = Depends(get_voice_inbox_auth),
):
    """Prompts routed to this key only, newest first."""
    response.headers['Cache-Control'] = 'private, no-store'
    lead_agent_db.record_agent_seen(auth.key_id)
    messages = voice_inbox_db.list_routed_messages(auth.uid, auth.key_id, status=status, limit=max(1, min(limit, 50)))
    return {'items': messages, **_lead_status(auth.uid, auth.key_id)}


@router.post('/v1/mcp/voice-inbox/{message_id}/ack', response_model=VoiceInboxAck, tags=['mcp'])
def ack_voice_prompt(message_id: str, auth: VoiceInboxOwner = Depends(get_voice_inbox_auth)):
    if not voice_inbox_db.mark_delivered(auth.uid, auth.key_id, message_id):
        raise HTTPException(status_code=404, detail='Voice prompt not found')
    lead_agent_db.record_agent_seen(auth.key_id)
    return VoiceInboxAck(id=message_id)


@router.post(
    '/v1/mcp/voice-inbox/test', response_model=VoiceInboxTestResponse, response_model_exclude_unset=True, tags=['mcp']
)
async def test_voice_inbox(auth: VoiceInboxOwner = Depends(get_voice_inbox_auth)):
    """Send a synthetic prompt through the configured transport. Writes nothing to chat."""
    agent = await run_blocking(db_executor, resolve_agent, auth.uid, auth.key_id)
    if agent is None:
        raise HTTPException(status_code=404, detail='API key not found')
    sent = await _send_test_prompt(auth.uid, agent)
    if agent.webhook_url:
        return VoiceInboxTestResponse(ok=sent.ok, mode='webhook', status_code=sent.status_code, error=sent.error)
    return VoiceInboxTestResponse(ok=sent.ok, mode='long_poll', test_id=sent.test_id)

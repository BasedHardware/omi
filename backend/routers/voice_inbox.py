"""Lead Agent selection for the app, and the voice inbox an agent reads with its MCP API key.

Contract: ``docs/chat-system.md`` (Pendant Lead Agent). Agent-facing guide: ``GET /v1/mcp/voice-inbox/guide``.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Literal, Optional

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
    assert_webhook_url_allowed,
    delivery_error,
    new_webhook_secret,
    post_webhook,
    resolve_agent,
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


class VoiceInboxConfigUpdate(BaseModel):
    mode: Literal['webhook', 'long_poll']
    webhook_url: Optional[str] = Field(default=None, max_length=2048)


class VoiceInboxConfigResponse(BaseModel):
    mode: Literal['webhook', 'long_poll']
    ready: bool
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = None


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


# --- Omi app (Firebase) ---------------------------------------------------------------------------


@router.get('/v1/users/lead-agent', response_model=LeadAgentResponse, tags=['users'])
def get_lead_agent(uid: str = Depends(auth_endpoints.get_current_user_uid)):
    key = lead_agent_db.get_lead_agent_key(uid)
    return LeadAgentResponse(lead_agent_key_id=key['id'] if key else None)


@router.put('/v1/users/lead-agent', response_model=LeadAgentResponse, tags=['users'])
def set_lead_agent(body: LeadAgentUpdate, request: Request, uid: str = Depends(auth_endpoints.get_current_user_uid)):
    if not is_testflight(request):
        raise HTTPException(status_code=403, detail='Lead agent is currently available on TestFlight beta only')
    if body.key_id is not None:
        key = lead_agent_db.get_owned_key(uid, body.key_id)
        if key is None:
            raise HTTPException(status_code=404, detail='API key not found')
        if not key_supports_voice_inbox(key.get('name')):
            raise HTTPException(status_code=400, detail='This agent does not support pendant voice control yet')
    lead_agent_db.set_lead_agent_key_id(uid, body.key_id)
    return LeadAgentResponse(lead_agent_key_id=body.key_id)


# --- Agents (MCP API key) -------------------------------------------------------------------------


@router.get('/v1/mcp/voice-inbox/guide', response_class=Response, tags=['mcp'])
def get_voice_inbox_guide():
    return Response(VOICE_INBOX_GUIDE, media_type='text/markdown; charset=utf-8')


@router.put(
    '/v1/mcp/voice-inbox/config',
    response_model=VoiceInboxConfigResponse,
    response_model_exclude_none=True,
    tags=['mcp'],
)
def configure_voice_inbox(
    body: VoiceInboxConfigUpdate, response: Response, auth: VoiceInboxOwner = Depends(get_voice_inbox_auth)
):
    response.headers['Cache-Control'] = 'private, no-store'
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
    return VoiceInboxConfigResponse(mode=body.mode, ready=True, webhook_url=url, webhook_secret=secret)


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
    return {'items': messages}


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
    test_id = f'test_{uuid.uuid4()}'
    if agent is None or not agent.webhook_url:
        ok = await publish_voice_inbox_message(auth.uid, auth.key_id, test_id)
        return VoiceInboxTestResponse(ok=ok, mode='long_poll', test_id=test_id)
    prompt = {
        'is_test': True,
        'text': 'This is a test from Omi.',
        'created_at': datetime.now(timezone.utc).isoformat(),
        'source': 'pendant',
    }
    try:
        status_code = await post_webhook(agent, 'voice_prompt.test', test_id, prompt)
    except Exception as error:
        return VoiceInboxTestResponse(ok=False, mode='webhook', status_code=None, error=delivery_error(error))
    ok = 200 <= status_code < 300
    return VoiceInboxTestResponse(
        ok=ok, mode='webhook', status_code=status_code, error=None if ok else f'HTTP {status_code}'
    )

"""Which agent takes the pendant button, for the app, and the voice inbox an agent reads with its MCP API key.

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

import database.button_agents as button_agents_db
import database.lead_agent as lead_agent_db
import database.voice_inbox as voice_inbox_db
from config.agent_handoff import button_to_agent_enabled
from config.mcp_agents import (
    BUTTON_AGENT_NAMES,
    button_agent_for_id,
    button_agent_id,
    key_supports_voice_inbox,
)
from database.voice_chat_wake import (
    CONVERSATION_PREFIX,
    WaitUnavailable,
    publish_voice_inbox_message,
    wait_for_voice_inbox,
)
from dependencies import ApiKeyAuth, api_key_header, get_mcp_api_key_auth, require_mcp_scope_auth
from utils.agent_handoff import Sent, agent_connected, decline_handoff, retry_handoff, send_after_yes
from utils.button_agents import parse_routine_trigger, routine_url, setup_step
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
    resolve_hosted_agent,
    resolve_lead_agent,
    with_earlier_words,
)
from utils.voice_inbox_guide import VOICE_INBOX_GUIDE
from utils.webhook_delivery import DeliveryBlocked, DeliveryCheckUnavailable

router = APIRouter()

CHAT_READ_SCOPE = 'chat.read'
CONVERSATIONS_READ_SCOPE = 'conversations.read'
# Scans look this far behind an idle cursor, to cover clock skew and slow writes.
CURSOR_OVERLAP = timedelta(seconds=60)


class HostedAgent(BaseModel):
    """ChatGPT or Claude. ``ready`` once the person set up a chat or routine that takes the button."""

    id: str
    agent: str
    name: str
    ready: bool
    last_delivered_at: Optional[datetime] = None
    last_delivery_error: Optional[str] = None


class LeadAgentResponse(BaseModel):
    """``lead_agent_key_id`` is an API key id or a hosted agent's ``id``; null while Omi answers the button."""

    lead_agent_key_id: Optional[str] = None
    hosted_agents: List[HostedAgent] = []


class ButtonAgentSetup(BaseModel):
    """What the person sends to the agent so that it answers the button, and the page to send it from.

    ``app_url`` opens that page in the agent's own app. It is missing when only the browser can do this step.
    """

    message: str
    url: str
    app_url: Optional[str] = None


class ClaudeRoutine(BaseModel):
    """What Claude shows for a routine's API trigger: the token and the example request."""

    pasted: str = Field(min_length=1, max_length=20_000)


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


class HandoffRetry(BaseModel):
    message_id: str = Field(min_length=1, max_length=128, pattern=r'^[^/]+$')


class HandoffAnswer(HandoffRetry):
    """The answer to "Send this to ChatGPT?"."""

    agent_key_id: str = Field(min_length=1, max_length=128, pattern=r'^[^/]+$')
    send: bool


class HandoffRetryResponse(BaseModel):
    """The same fields as on the chat message."""

    routed_to_agent_key_id: str
    routed_to_agent_name: str
    delivery_status: str
    delivery_error: Optional[str] = None


class HandoffAnswerResponse(HandoffRetryResponse):
    """``took_button``: the yes gave this agent the pendant button, which Omi had until now."""

    took_button: bool = False


class VoiceInboxConfigUpdate(BaseModel):
    mode: Literal['webhook', 'long_poll']
    webhook_url: Optional[str] = Field(default=None, max_length=2048)


class VoiceInboxConfigResponse(BaseModel):
    """``ready`` only when real prompts reach this key. ``next_step`` says what is missing while they do not."""

    mode: Literal['webhook', 'long_poll']
    ready: bool
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = None
    is_lead_agent: bool
    active_lead_agent_name: Optional[str] = None
    next_step: Optional[str] = None


class VoiceInboxStatusResponse(BaseModel):
    """What the calling key's agent needs to see why prompts do or do not arrive. Never the webhook secret.

    ``ready`` needs a working delivery setup and the Lead Agent role; ``listening`` is about delivery alone.
    """

    mode: Optional[Literal['webhook', 'long_poll']] = None
    ready: bool
    listening: bool
    webhook_url: Optional[str] = None
    is_lead_agent: bool
    active_lead_agent_name: Optional[str] = None
    next_step: Optional[str] = None
    events: List[str] = []
    pending_count: int
    last_delivery_error: Optional[str] = None
    last_seen_at: Optional[datetime] = None


class VoiceInboxEvents(BaseModel):
    """What else wakes this key's agent. Independent of the Lead Agent role; an empty list turns all of it off."""

    events: List[Literal['conversation.ready']] = Field(max_length=10)


class VoiceInboxWake(BaseModel):
    """``conversation_ids`` is present when conversations the agent asked to hear about became ready."""

    cursor: str
    message_ids: List[str]
    conversation_ids: Optional[List[str]] = None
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
    """``ok`` is about this one test. Real prompts arrive only while ``is_lead_agent`` is true."""

    ok: bool
    mode: Literal['webhook', 'long_poll']
    status_code: Optional[int] = None
    error: Optional[str] = None
    test_id: Optional[str] = None
    is_lead_agent: bool
    active_lead_agent_name: Optional[str] = None
    next_step: Optional[str] = None


def _reject_oauth_token(api_key: Optional[str] = Security(api_key_header)) -> None:
    if api_key and api_key.startswith('Bearer omi_oat_'):
        raise HTTPException(
            status_code=403,
            detail='The voice inbox needs an MCP API key (omi_mcp_...), not an OAuth token. '
            'Ask the user for a key from the Omi app (Settings -> Integrations).',
        )


@dataclass(frozen=True)
class VoiceInboxOwner:
    uid: str
    key_id: str
    can_read_conversations: bool = False


async def get_voice_inbox_auth(
    _: None = Depends(_reject_oauth_token),
    auth: ApiKeyAuth = Depends(require_mcp_scope_auth(CHAT_READ_SCOPE, policy_name='mcp:voice_inbox')),
) -> VoiceInboxOwner:
    if not auth.key_id:
        raise HTTPException(status_code=403, detail='The voice inbox needs an MCP API key')
    return VoiceInboxOwner(auth.uid, auth.key_id, has_scope(auth.scopes, CONVERSATIONS_READ_SCOPE))


def _lead_status(uid: str, key_id: str) -> Dict[str, Any]:
    lead = resolve_lead_agent(uid)
    is_lead = lead is not None and lead.key_id == key_id
    return {'is_lead_agent': is_lead, 'active_lead_agent_name': lead.name if lead and not is_lead else None}


def _next_step(lead: Dict[str, Any]) -> Optional[str]:
    """What an agent that is not the Lead Agent must tell the user before it calls its setup done."""
    if lead['is_lead_agent']:
        return None
    return (
        f"Real pendant prompts go to {lead['active_lead_agent_name'] or 'Omi'}, not to you. Ask the user to select you "
        'in the Omi app under Settings > Integrations. Setup is done only when is_lead_agent is true.'
    )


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
            status_code = await post_webhook(uid, agent, 'voice_prompt.test', test_id, prompt)
            ok = 200 <= status_code < 300
            error = None if ok else f'HTTP {status_code}'
        except (DeliveryBlocked, DeliveryCheckUnavailable):
            ok, error = False, 'delivery_unavailable'
        except Exception as e:
            ok, error = False, delivery_error(e)
    else:
        ok = await publish_voice_inbox_message(uid, agent.key_id, test_id)
        error = None if ok else 'wake_unavailable'
    return _TestDelivery(ok, test_id, int((monotonic() - started) * 1000), status_code, error)


# --- Omi app (Firebase) ---------------------------------------------------------------------------


def _lead_agent_state(uid: str) -> LeadAgentResponse:
    receivers = button_agents_db.list_receivers(uid)
    hosted = []
    for agent, name in BUTTON_AGENT_NAMES.items():
        rows = [row for row in receivers if row['agent'] == agent]
        live = next((row for row in rows if button_agents_db.is_live(row)), None)
        shown = live or (rows[0] if rows else {})
        hosted.append(
            HostedAgent(
                id=button_agent_id(agent),
                agent=agent,
                name=name,
                ready=live is not None,
                last_delivered_at=shown.get('last_delivered_at'),
                last_delivery_error=shown.get('last_delivery_error'),
            )
        )
    lead_id = lead_agent_db.stored_lead_agent_id(uid) if button_to_agent_enabled() else None
    if button_agent_for_id(lead_id):
        works = any(agent.id == lead_id and agent.ready for agent in hosted)
    else:
        works = bool(lead_id and lead_agent_db.get_listening_key(uid, lead_id))
    return LeadAgentResponse(lead_agent_key_id=lead_id if works else None, hosted_agents=hosted)


@router.get('/v1/users/lead-agent', response_model=LeadAgentResponse, tags=['users'])
def get_lead_agent(uid: str = Depends(auth_endpoints.get_current_user_uid)):
    return _lead_agent_state(uid)


@router.put('/v1/users/lead-agent', response_model=LeadAgentResponse, tags=['users'])
async def set_lead_agent(body: LeadAgentUpdate, uid: str = Depends(auth_endpoints.get_current_user_uid)):
    hosted = button_agent_for_id(body.key_id)
    if body.key_id is None:
        await run_blocking(db_executor, lead_agent_db.set_lead_agent_key_id, uid, None)
    elif hosted:
        if await run_blocking(db_executor, resolve_hosted_agent, uid, hosted) is None:
            raise HTTPException(status_code=400, detail=f'{BUTTON_AGENT_NAMES[hosted]} is not set up for the button')
        await run_blocking(db_executor, lead_agent_db.switch_lead_agent, uid, body.key_id)
    else:
        key = await run_blocking(db_executor, lead_agent_db.get_owned_key, uid, body.key_id)
        if key is None:
            raise HTTPException(status_code=404, detail='API key not found')
        if not key_supports_voice_inbox(key.get('name')):
            raise HTTPException(status_code=400, detail='This agent does not support pendant voice control yet')
        replaced_key_id = await run_blocking(db_executor, lead_agent_db.switch_lead_agent, uid, body.key_id)
        if replaced_key_id:
            await move_pending_prompts(uid, replaced_key_id, body.key_id)
    return await run_blocking(db_executor, _lead_agent_state, uid)


def _button_agent(agent: str) -> str:
    if agent not in BUTTON_AGENT_NAMES:
        raise HTTPException(status_code=404, detail='Unknown agent')
    return agent


@router.get('/v1/users/button-agents/{agent}/setup', response_model=ButtonAgentSetup, tags=['users'])
def get_button_agent_setup(
    agent: str = Depends(_button_agent), uid: str = Depends(auth_endpoints.get_current_user_uid)
):
    """Served from here so that the words can follow ChatGPT and Claude without an app release."""
    return ButtonAgentSetup(**setup_step(agent))


@router.put('/v1/users/button-agents/claude', response_model=LeadAgentResponse, tags=['users'])
async def connect_claude_routine(
    body: ClaudeRoutine,
    uid: str = Depends(auth_endpoints.with_rate_limit(auth_endpoints.get_current_user_uid, 'users:lead_agent_test')),
):
    """Save the person's Claude routine once it accepts a first test prompt, which also shows them the answer."""
    routine_id, token = parse_routine_trigger(body.pasted)
    if not token:
        raise HTTPException(status_code=422, detail='routine_token_missing')
    if not routine_id:
        raise HTTPException(status_code=422, detail='routine_id_missing')
    agent = LeadAgent(
        button_agent_id('claude'),
        BUTTON_AGENT_NAMES['claude'],
        routine_url(routine_id),
        token,
        button_agents_db.CLAUDE_RECEIVER_ID,
    )
    sent = await _send_test_prompt(uid, agent)
    if sent.status_code in (400, 401, 403, 404):  # 400: the routine is paused.
        raise HTTPException(status_code=422, detail='routine_rejected')
    if not sent.ok:
        raise HTTPException(status_code=502, detail='claude_unavailable')
    await run_blocking(db_executor, button_agents_db.save_routine, uid, routine_id, token)
    await run_blocking(db_executor, lead_agent_db.switch_lead_agent, uid, agent.key_id, keep='chosen')
    agent_connected(uid, agent.key_id)
    return await run_blocking(db_executor, _lead_agent_state, uid)


@router.delete('/v1/users/button-agents/{agent}', response_model=LeadAgentResponse, tags=['users'])
def disconnect_button_agent(
    agent: str = Depends(_button_agent), uid: str = Depends(auth_endpoints.get_current_user_uid)
):
    button_agents_db.disconnect_agent(uid, agent)
    lead_agent_db.withdraw_request_consent(uid, button_agent_id(agent))
    return _lead_agent_state(uid)


def _lead_agent_inbox_status(uid: str, key_id: str) -> Optional[Dict[str, Any]]:
    key = lead_agent_db.get_owned_key(uid, key_id)
    return lead_agent_db.voice_inbox_summary(key or {})


@router.post('/v1/users/lead-agent/test', response_model=LeadAgentTestResponse, tags=['users'])
async def test_lead_agent(
    uid: str = Depends(auth_endpoints.with_rate_limit(auth_endpoints.get_current_user_uid, 'users:lead_agent_test')),
):
    """Send a synthetic prompt to the user's Lead Agent and report whether it can be received."""
    agent = await run_blocking(db_executor, resolve_lead_agent, uid)
    if agent is None:
        raise HTTPException(status_code=400, detail='No Lead Agent is selected')
    if agent.webhook_url:
        sent = await _send_test_prompt(uid, agent)
        if sent.error != 'delivery_unavailable':
            if agent.receiver_id:
                await run_blocking(db_executor, button_agents_db.record_delivery, uid, agent.receiver_id, sent.error)
            else:
                await run_blocking(db_executor, lead_agent_db.record_delivery_error, agent.key_id, sent.error)
        return LeadAgentTestResponse(mode='webhook', agent_name=agent.name, **asdict(sent))
    status = await run_blocking(db_executor, _lead_agent_inbox_status, uid, agent.key_id)
    if status is None or status['mode'] is None:
        return LeadAgentTestResponse(ok=False, error='not_configured', agent_name=agent.name)
    sent = await _send_test_prompt(uid, agent)
    if not status['listening']:
        sent = replace(sent, ok=False, error='not_listening')
    return LeadAgentTestResponse(mode='long_poll', agent_name=agent.name, **asdict(sent))


@router.post('/v1/users/lead-agent/retry', response_model=HandoffRetryResponse, tags=['users'])
async def retry_failed_handoff(
    body: HandoffRetry,
    uid: str = Depends(auth_endpoints.with_rate_limit(auth_endpoints.get_current_user_uid, 'users:lead_agent_test')),
):
    """Send a chat message again that ChatGPT or Claude did not take."""
    return _sent(await retry_handoff(uid, body.message_id))


def _sent(sent: Optional[Sent]) -> HandoffAnswerResponse:
    if sent is None:
        raise HTTPException(status_code=409, detail='Nothing to send, or the agent is not connected')
    agent, state, took_button = sent
    return HandoffAnswerResponse(
        routed_to_agent_key_id=agent.key_id,
        routed_to_agent_name=agent.name,
        delivery_status=state.status or 'pending',
        delivery_error=state.error,
        took_button=took_button,
    )


@router.post('/v1/users/lead-agent/answer', response_model=Optional[HandoffAnswerResponse], tags=['users'])
async def answer_handoff_question(
    body: HandoffAnswer,
    uid: str = Depends(auth_endpoints.with_rate_limit(auth_endpoints.get_current_user_uid, 'users:lead_agent_test')),
):
    """Yes or no to "Send this to ChatGPT?". A yes sends the message and answers what became of it, a no answers null."""
    if body.send:
        return _sent(await send_after_yes(uid, body.message_id, body.agent_key_id))
    if not await decline_handoff(uid, body.message_id):
        raise HTTPException(status_code=409, detail='This message was already sent, or nobody asked about it')
    return None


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


def _has_setup(auth: VoiceInboxOwner) -> bool:
    key = lead_agent_db.get_owned_key(auth.uid, auth.key_id)
    return bool(lead_agent_db.voice_inbox_config(key or {}).get('mode'))


def _claim_lead(auth: VoiceInboxOwner, first_setup: bool) -> Optional[str]:
    """Take the button on the first setup, unless the person chose a working agent; later only from a broken one.

    Returns a replaced agent whose prompts must move.
    """
    if lead_agent_db.get_listening_key(auth.uid, auth.key_id) is None:
        return None
    return lead_agent_db.switch_lead_agent(auth.uid, auth.key_id, keep='chosen' if first_setup else 'working')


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
    first_setup = not await run_blocking(db_executor, _has_setup, auth)
    url, secret = await run_blocking(db_executor, _save_config, body, auth)
    replaced_key_id = await run_blocking(db_executor, _claim_lead, auth, first_setup)
    if replaced_key_id:
        await move_pending_prompts(auth.uid, replaced_key_id, auth.key_id)
    if first_setup:  # A later one may come from the agent alone.
        agent_connected(auth.uid, auth.key_id)
    lead = await run_blocking(db_executor, _lead_status, auth.uid, auth.key_id)
    return VoiceInboxConfigResponse(
        mode=body.mode,
        ready=lead['is_lead_agent'],
        webhook_url=url,
        webhook_secret=secret,
        next_step=_next_step(lead),
        **lead,
    )


@router.get('/v1/mcp/voice-inbox/config', response_model=VoiceInboxStatusResponse, tags=['mcp'])
def get_voice_inbox_config(response: Response, auth: VoiceInboxOwner = Depends(get_voice_inbox_auth)):
    """This key's delivery setup, and whether it is the user's Lead Agent."""
    response.headers['Cache-Control'] = 'private, no-store'
    key = lead_agent_db.get_owned_key(auth.uid, auth.key_id)
    if key is None:
        raise HTTPException(status_code=404, detail='API key not found')
    config = lead_agent_db.voice_inbox_config(key)
    status = lead_agent_db.voice_inbox_summary(key) or {'ready': False, 'listening': False}
    lead = _lead_status(auth.uid, auth.key_id)
    return VoiceInboxStatusResponse(
        **{**status, 'ready': status['ready'] and lead['is_lead_agent']},
        **lead,
        next_step=_next_step(lead),
        webhook_url=config.get('webhook_url'),
        events=lead_agent_db.event_names(key),
        pending_count=len(voice_inbox_db.list_routed_messages(auth.uid, auth.key_id)),
        last_delivery_error=config.get('last_delivery_error'),
    )


@router.put('/v1/mcp/voice-inbox/events', response_model=VoiceInboxEvents, tags=['mcp'])
def set_voice_inbox_events(
    body: VoiceInboxEvents, response: Response, auth: VoiceInboxOwner = Depends(get_voice_inbox_auth)
):
    """Choose what else wakes this agent, over the delivery it already set up. Changes nothing else about the key."""
    response.headers['Cache-Control'] = 'private, no-store'
    if body.events and not auth.can_read_conversations:
        raise HTTPException(
            status_code=403, detail=f'Insufficient permissions. Required scope: {CONVERSATIONS_READ_SCOPE}'
        )
    key = lead_agent_db.get_owned_key(auth.uid, auth.key_id)
    if key is None:
        raise HTTPException(status_code=404, detail='API key not found')
    if not lead_agent_db.voice_inbox_config(key).get('mode'):
        if body.events:
            raise HTTPException(status_code=409, detail='Set up delivery first: PUT /v1/mcp/voice-inbox/config')
        return VoiceInboxEvents(events=[])  # Nothing is on, and a write would make the key look set up.
    events = list(dict.fromkeys(body.events))
    try:
        lead_agent_db.save_event_names(auth.key_id, events)
    except NotFound as error:
        raise HTTPException(status_code=404, detail='API key not found') from error
    return VoiceInboxEvents(events=events)


def _split_wakes(ids: List[str]) -> Tuple[List[str], List[str]]:
    """Message ids and conversation ids of one agent's wakes, each in order."""
    messages = [wake for wake in ids if not wake.startswith(CONVERSATION_PREFIX)]
    return messages, [wake.removeprefix(CONVERSATION_PREFIX) for wake in ids if wake.startswith(CONVERSATION_PREFIX)]


async def _ready_conversations(auth: VoiceInboxOwner, after: str) -> Optional[List[str]]:
    """Look once, because the cursor of a new prompt passes any earlier conversation. Never holds up the prompt."""
    if not auth.can_read_conversations:
        return None
    try:
        _cursor_seen, ids = await wait_for_voice_inbox(auth.uid, auth.key_id, after, 0)
    except WaitUnavailable as exc:
        exc.log_refusal('voice-inbox')
        return None
    return _split_wakes(ids)[1] or None


async def _check_access_again(auth: VoiceInboxOwner, request: Request, response: Response) -> bool:
    """Scope, key revocation, and deletion may change during the wait. Returns whether it may see conversations."""
    current = await get_mcp_api_key_auth(request.headers.get('Authorization', ''), request, response)
    if current.key_id != auth.key_id or not has_scope(current.scopes, CHAT_READ_SCOPE):
        raise HTTPException(status_code=403, detail='Voice inbox access is no longer available')
    return has_scope(current.scopes, CONVERSATIONS_READ_SCOPE)


def _cursor(moment: datetime) -> str:
    return f'{int(moment.timestamp() * 1000)}-0'


@router.get('/v1/mcp/voice-inbox/wait', response_model=VoiceInboxWake, response_model_exclude_none=True, tags=['mcp'])
async def wait_for_voice_prompts(
    request: Request,
    response: Response,
    after: str = Query('0-1', pattern=r'^[0-9]{1,19}-[0-9]{1,19}$'),
    wait_seconds: int = Query(20, ge=0, le=50),
    auth: VoiceInboxOwner = Depends(get_voice_inbox_auth),
):
    """Return prompts that arrived after the cursor at once, or wait for the next one. 0 seconds only looks."""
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
        conversation_ids = await _ready_conversations(auth, after)
        if conversation_ids and not await _check_access_again(auth, request, response):
            conversation_ids = None
        # One millisecond past the newest prompt, because created_at is finer than the cursor.
        return VoiceInboxWake(
            cursor=_cursor(pending[0]['created_at'] + timedelta(milliseconds=1)),
            message_ids=[message['id'] for message in reversed(pending)],
            conversation_ids=conversation_ids,
            pending_count=len(pending),
        )
    try:
        cursor, ids = await wait_for_voice_inbox(auth.uid, auth.key_id, after, wait_seconds)
    except WaitUnavailable as exc:
        exc.log_refusal('voice-inbox')
        raise HTTPException(503, 'Voice wake temporarily unavailable', headers={'Retry-After': '5'}) from None
    ids, conversation_ids = _split_wakes(ids)
    if ids or conversation_ids:
        if not await _check_access_again(auth, request, response):
            conversation_ids = []
    elif after_ms < int((started - CURSOR_OVERLAP).timestamp() * 1000):
        # Nothing older is pending. Move an idle cursor up so the next scan reads only recent rows.
        cursor = _cursor(started - CURSOR_OVERLAP)
    return VoiceInboxWake(cursor=cursor, message_ids=ids, conversation_ids=conversation_ids or None)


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
    for message in messages:
        if message.get('routed_as_follow_up'):
            message['text'] = with_earlier_words(
                auth.uid, auth.key_id, message['id'], message['text'], message['created_at']
            )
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
    lead = await run_blocking(db_executor, _lead_status, auth.uid, auth.key_id)
    if not lead['is_lead_agent']:
        lead['next_step'] = _next_step(lead)
    if agent.webhook_url:
        return VoiceInboxTestResponse(
            ok=sent.ok, mode='webhook', status_code=sent.status_code, error=sent.error, **lead
        )
    return VoiceInboxTestResponse(ok=sent.ok, mode='long_poll', test_id=sent.test_id, **lead)

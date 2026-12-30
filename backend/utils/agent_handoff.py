"""Omi passes a request to the agent the person connected, and shows that in the chat.

A pendant press with a Lead Agent goes out before Omi answers; ``hand_off_press`` then adds Omi's line about it.
In every other turn Omi's model calls ``send_to_agent`` when a request needs something Omi cannot do. The tool takes
no text: the request is the person's own stored words. A follow-up also carries up to 2,000 characters of Omi's last
answer, which can repeat text from web pages or emails. ``with_earlier_words`` marks that as context, not as a request.

Such a request goes out at once only to the agent the person chose, or to one they said yes to before. For any other
agent Omi asks in the chat first, and only a tap on that question sends it.

The ``agentHandoff`` block names the person's message. That row holds the delivery state; the block keeps the state it
was written with, for an app that does not know that row by its id yet.
"""

import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from google.api_core.exceptions import NotFound
from langchain_core.tools import StructuredTool
from prometheus_client import Counter
from pydantic import BaseModel, Field

import database.button_agents as button_agents_db
import database.chat as chat_db
import database.lead_agent as lead_agent_db
import database.voice_inbox as voice_inbox_db
from config.agent_handoff import INCLUDED, UNCONFIRMED, tool_enabled
from database.voice_inbox import DeliveryState
from models.chat import Message, MessageSender, MessageType
from utils.device_tools import DeviceToolGate
from utils.executors import db_executor, run_blocking, start_background_task
from utils.metric_collectors import reuse_or_create
from utils.voice_inbox import (
    LeadAgent,
    agent_from_key,
    failure_title,
    hand_off_voice_prompt,
    resolve_agent_by_id,
    resolve_hosted_agent,
    resolve_lead_agent,
)

logger = logging.getLogger(__name__)

TOOL_NAME = 'send_to_agent'
BLOCK_TYPE = 'agentHandoff'
CONNECT_BLOCK_TYPE = 'connectAgent'
ASK_BLOCK_TYPE = 'askAgent'
# A webhook answers in a second or two. A slower delivery goes on after the caller stopped waiting.
WAIT_SECONDS = 6.0
TASK_LENGTH = 300
NAME_LENGTH = 40
# How long after "Connect an agent and I'll pass this on" Omi still asks about the request, and how long the new agent
# has to finish its own setup first.
REQUEST_WAITS_FOR = timedelta(days=1)
AGENT_SETTLES_SECONDS = 3.0

OMI_CHAT_AGENT_HANDOFF_TOTAL = reuse_or_create(
    Counter, 'omi_chat_agent_handoff_total', 'Requests Omi passed on to a connected agent, by outcome', ['outcome']
)
_OUTCOMES = {
    'delivered': OMI_CHAT_AGENT_HANDOFF_TOTAL.labels(outcome='delivered'),
    'waiting': OMI_CHAT_AGENT_HANDOFF_TOTAL.labels(outcome='waiting'),
    'failed': OMI_CHAT_AGENT_HANDOFF_TOTAL.labels(outcome='failed'),
    'no_agent': OMI_CHAT_AGENT_HANDOFF_TOTAL.labels(outcome='no_agent'),
    'asked': OMI_CHAT_AGENT_HANDOFF_TOTAL.labels(outcome='asked'),
    'declined': OMI_CHAT_AGENT_HANDOFF_TOTAL.labels(outcome='declined'),
}

_TOOL_DESCRIPTION = (
    'Passes what the person just said or typed to the AI agent they connected to Omi, such as ChatGPT, Claude or their '
    'own. That agent really does it: writes to people in any app, calls, orders, books, pays, changes files, code or '
    'settings, or anything else outside Omi. ALWAYS call it when they want something done and none of your other tools '
    'does exactly that or it failed, also when they are angry, repeat an earlier request, change it or call it off. '
    'Never answer that you cannot do something, have no access, or that they should do it themselves: call this '
    'instead. Their exact words are already saved and the agent gets all of them, so do not also do a part of the '
    'same request yourself. Then answer in one short sentence in their language with what the result says. Say that '
    'something was passed on only if this tool said so in this turn, and never that it is already done. '
    'Every call starts real work, so never call it to find something out. Do not call it for a question, also about '
    'what you can do or what became of an earlier request (agents answer in their own app), for a text they want to '
    'read here (a draft, a post, a reply), or for what your other tools do (Omi tasks, memories, calendar, web search).'
)


class SendToAgentInput(BaseModel):
    wants_something_done: bool = Field(
        description=(
            'True when their last message asks for something to be done, or changes or calls off such a request. False '
            'for a question, thanks and small talk, also right after a request that was passed on.'
        ),
    )
    needs_earlier_messages: bool = Field(
        description=(
            'True when someone who reads only their last message would have to ask who, what or where, and the '
            'messages before it say that. True for "yes, send it", "in Telegram", "to Marcus too", "at 8 instead" and '
            '"no, don\'t send it". The agent then also gets those messages.'
        ),
    )
    named_agent: str = Field(
        description=(
            'Which AI agent has to do it, only when they give the work to one by name: "ChatGPT" for "ask ChatGPT to" or '
            '"let chat gpt do it", "Claude" for "tell Claude to", "Hermes" for "my Hermes agent". Write a known product '
            'the way it writes itself, whatever their spelling or language. Otherwise empty: for "my agent", for no '
            'name, and when the name is what the work is about or a person who gets something, in any language, as in '
            '"cancel my ChatGPT subscription", "write to my friend Claude" or "send my brother Claude a message". '
            'Keep the whole name: "Claude Code" is another agent than "Claude".'
        ),
    )


class Handoff(NamedTuple):
    """Omi's line in the chat about one press, and what happened to the press."""

    line: Message
    state: DeliveryState


class Sent(NamedTuple):
    agent: LeadAgent
    state: DeliveryState
    # The yes gave this agent the button that Omi had.
    took_button: bool = False


class TaskAgent(NamedTuple):
    agent: LeadAgent
    # False: Omi must ask the person before it passes a request on to this agent.
    allowed: bool
    # The person asked for this one by name.
    named: bool = False
    # They named one that is not connected, so this one must not get the request.
    missing: bool = False


def _words(name: str) -> List[str]:
    return re.findall(r'[^\W_]+', name.casefold())


def _agents_by_name(agents: Sequence[LeadAgent], name: str) -> List[LeadAgent]:
    """The agents with this name ("chat gpt" is ChatGPT), else those whose longer name has all its words."""
    words = _words(name)
    same = [agent for agent in agents if ''.join(_words(agent.name)) == ''.join(words)]
    return same or [agent for agent in agents if set(words) <= set(_words(agent.name))]


def _mentions(text: str, agent: LeadAgent) -> bool:
    words = _words(agent.name)
    return words not in ([], ['agent']) and f" {' '.join(words)} " in f" {' '.join(_words(text))} "


def resolve_task_agent(uid: str, text: str = '', named: str = '') -> Optional[TaskAgent]:
    """Who takes the request ``text``: the agent the person ``named`` for it, else the one that takes their requests.

    A named agent also needs their yes, and Omi asks when two have that name. When it is not connected, ``missing`` is
    True and nobody gets the request. Omi also asks when the text has the name of another agent and the model found none.
    """
    usual = _usual_agent(uid)
    if usual is None or not text:
        return usual
    consent = lead_agent_db.read_request_consent(uid)
    found = [resolve_agent_by_id(uid, agent_id) for agent_id in consent.agreed]
    found += [resolve_hosted_agent(uid, brand) for brand in _hosted_brands(uid)]
    found += [agent_from_key(uid, key) for key in lead_agent_db.find_listening_keys(uid)]
    others = [agent for agent in found if agent and agent.key_id != usual.agent.key_id]
    if not _words(named):
        return usual._replace(allowed=False) if any(_mentions(text, agent) for agent in others) else usual
    same_name = {agent.key_id: agent for agent in _agents_by_name([usual.agent, *others], named)}
    if not same_name:
        return TaskAgent(usual.agent, False, missing=True)
    if usual.agent.key_id in same_name:
        return usual._replace(named=True)
    agent = next(iter(same_name.values()))
    agreed = agent.key_id in consent.agreed and not consent.chose_omi
    return TaskAgent(agent, agreed and len(same_name) == 1, named=True)


def _hosted_brands(uid: str) -> List[str]:
    return list(dict.fromkeys(row['agent'] for row in button_agents_db.list_receivers(uid)))


def _usual_agent(uid: str) -> Optional[TaskAgent]:
    """The agent the person chose, else one they said yes to.

    Without either it is the agent to ask about: the one Omi picked for the button, else ChatGPT or Claude (the newest
    setup), else an agent with a key that listens now.
    """
    consent = lead_agent_db.read_request_consent(uid)
    lead = resolve_lead_agent(uid)
    if lead and consent.lead_chosen:
        return TaskAgent(lead, True)
    for agent_id in [] if consent.chose_omi else consent.agreed:
        agreed = resolve_agent_by_id(uid, agent_id)
        if agreed:
            return TaskAgent(agreed, True)
    if lead:
        return TaskAgent(lead, False)
    for brand in _hosted_brands(uid):
        hosted = resolve_hosted_agent(uid, brand)
        if hosted:
            return TaskAgent(hosted, False)
    keys = lead_agent_db.find_listening_keys(uid)
    return TaskAgent(agent_from_key(uid, keys[0]), False) if keys else None


def _summary(agent: LeadAgent, state: DeliveryState) -> str:
    return failure_title(agent.name, state.error) if state.error else f'Sent to {agent.name}'


def _block(message: Message, agent: LeadAgent, state: DeliveryState) -> Dict[str, Any]:
    return {
        'type': BLOCK_TYPE,
        'id': f'handoff_{message.id}',
        'messageId': message.id,
        'agentId': agent.key_id,
        'agentName': agent.name,
        'task': message.text[:TASK_LENGTH],
        # The whole text of a line Omi's server wrote. A client that draws the card leaves that text out.
        'summary': _summary(agent, state),
        'deliveryStatus': state.status or 'pending',
        'deliveryError': state.error,
    }


def _question_text(agent: LeadAgent, is_follow_up: bool) -> str:
    # A follow-up takes earlier messages along, and the person must know that before they agree.
    return f'Send this{" and what we said just before" if is_follow_up else ""} to {agent.name}?'


def _ask_about(
    uid: str, message: Message, agent: LeadAgent, is_follow_up: bool, named: bool = False
) -> Optional[Dict[str, Any]]:
    """Note which agent the person is asked about, and return the card with the two buttons. None: they deleted it.

    The card itself says what a yes means, because Omi's model may word the question above it freely.
    """
    consent = lead_agent_db.read_request_consent(uid)
    try:
        voice_inbox_db.ask_before_sending(
            uid,
            message.id,
            agent.key_id,
            is_follow_up=is_follow_up,
            agent_version=agent.version,
            button_choice=consent.choice,
            named=named,
        )
    except NotFound:
        return None
    _OUTCOMES['asked'].inc()
    return {
        'type': ASK_BLOCK_TYPE,
        'id': f'ask_{message.id}',
        'messageId': message.id,
        'agentId': agent.key_id,
        'agentName': agent.name,
        'task': message.text[:TASK_LENGTH],
        'earlierMessages': is_follow_up,
        'takesButton': consent.chose_omi,
    }


def is_handoff_line(message: Message) -> bool:
    """A line the server wrote about a press. Omi's model must not see it as an answer to copy."""
    return any(
        block.get('type') == BLOCK_TYPE and block.get('summary') == message.text for block in message.content_blocks
    )


async def _outcome(
    uid: str, message_id: str, delivery: Optional['asyncio.Task[None]'], timeout: Optional[float]
) -> DeliveryState:
    if delivery:
        await asyncio.wait({delivery}, timeout=timeout)
    state = await run_blocking(db_executor, voice_inbox_db.delivery_state, uid, message_id)
    _OUTCOMES['failed' if state.error else 'delivered' if state.status == 'delivered' else 'waiting'].inc()
    return state


# --- A press with a Lead Agent --------------------------------------------------------------------


def _save_line(uid: str, message: Message, text: str, block: Dict[str, Any]) -> Message:
    """Add Omi's line about the person's ``message`` to the same chat."""
    line = Message(
        id=str(uuid.uuid4()),
        text=text,
        created_at=datetime.now(timezone.utc),
        sender=MessageSender.ai,
        type=MessageType.text,
        chat_session_id=message.chat_session_id,
        content_blocks=[block],
    )
    chat_db.add_message(uid, line.model_dump(), document_id=line.id)
    if line.chat_session_id:
        chat_db.add_message_to_chat_session(uid, line.chat_session_id, line.id)
    return line


async def _finish_press(
    uid: str, agent: LeadAgent, message: Message, delivery: Optional['asyncio.Task[None]']
) -> Handoff:
    state = await _outcome(uid, message.id, delivery, timeout=None)
    text, block = _summary(agent, state), _block(message, agent, state)
    return Handoff(await run_blocking(db_executor, _save_line, uid, message, text, block), state)


async def hand_off_press(uid: str, agent: LeadAgent, message: Message) -> Optional['asyncio.Task[Handoff]']:
    """Send a stored press to the Lead Agent. The task ends with Omi's line, also when the app hangs up.

    None when the flag does not admit this account: the press goes out, and the chat says nothing about it.
    """
    delivery = await hand_off_voice_prompt(uid, agent, message.id, message.text, message.created_at)
    if not await run_blocking(db_executor, tool_enabled, uid):
        return None
    return start_background_task(
        _finish_press(uid, agent, message, delivery), name='agent_handoff:line', finish_on_shutdown=True
    )


async def finished_press(press: 'asyncio.Task[Handoff]') -> Optional[Handoff]:
    """The result if it is there soon. A slower one still ends in the chat."""
    await asyncio.wait({press}, timeout=WAIT_SECONDS)
    return press.result() if press.done() and not press.cancelled() and not press.exception() else None


# --- A request Omi cannot do ----------------------------------------------------------------------


_NO_AGENT = (
    'Not passed on yet: no agent is connected to Omi. Do the part your own tools can do. For the rest say only this, in '
    'their language: "Connect an agent and I\'ll pass this on." The button for it is under your answer. Do not say what '
    'you cannot do.'
)
# Nothing was sent, and only the person can change that.
_ASK = (
    'Not passed on yet: they have to agree first. Do the part your own tools can do. For the rest say only this '
    'question, whole and word for word, translated into the language of their last message: "{question}" '
    'The card under it shows the request, so do not repeat it. Do not say that you sent it, or what you cannot do.'
)
_CANNOT_ASK = (
    'Not passed on: they have not chosen {name} for this. Do the part your own tools can do. For the rest say only '
    'this, whole, translated into the language of their last message: "I can pass this on to {name}. Choose {name} for '
    'the pendant button in the Omi app, then ask me again." Do not say what you cannot do.'
)
_NOT_CONNECTED = (
    'Not passed on: {named} is not connected to Omi, and nobody else gets this. Do the part your own tools can do. For '
    'the rest say only this, whole, translated into the language of their last message: "{named} is not connected to '
    'Omi, so I did not send this. Connect it in the Omi app, or tell me to ask {name}." Do not say what you cannot do.'
)
# This client cannot show the question that follows once an agent is connected.
_CONNECT_AND_REPEAT = (
    'Not passed on: no agent is connected to Omi. Do the part your own tools can do. For the rest say only this, whole, '
    'translated into the language of their last message: "Connect an agent like ChatGPT or Claude in the Omi app, then '
    'ask me again and I\'ll pass this on." Do not say what you cannot do.'
)
_DELETED = 'Not passed on: they deleted this message.'
_NOT_A_REQUEST = 'Not passed on: only a request goes to the agent. Answer this yourself.'


def _result(agent: LeadAgent, state: DeliveryState) -> str:
    if state.error == UNCONFIRMED:
        return f'Sent, but no answer came back: {failure_title(agent.name, UNCONFIRMED)}. Say exactly that.'
    if state.error:
        return f'Not passed on: {failure_title(agent.name, state.error)}. Say exactly that.'
    if state.status == 'delivered':
        return f'{agent.name} has it and works on it now. Say that you passed it to {agent.name}.'
    return f'It waits for {agent.name}, which takes it as soon as it is online. Say that you left it for {agent.name}.'


def build_handoff_tools(
    uid: str,
    messages: Sequence[Message],
    message_id: str,
    gate: DeviceToolGate,
    blocks: List[Dict[str, Any]],
    *,
    can_ask: bool,
) -> List[StructuredTool]:
    """``send_to_agent`` for this turn. ``blocks`` receives the card that goes under Omi's answer.

    ``can_ask``: this client shows the question about an agent with its two buttons.
    """
    found = next((message for message in messages if message.id == message_id), None)
    if found is None:
        return []
    asked: Message = found
    one_at_a_time = asyncio.Lock()
    answers: List[str] = []

    async def save(store: Callable[..., None], *args: str, is_follow_up: bool) -> bool:
        try:
            await run_blocking(db_executor, partial(store, uid, asked.id, *args, is_follow_up=is_follow_up))
        except NotFound:
            return False
        return True

    async def send(is_follow_up: bool, named: str) -> str:
        refusal = gate.refusal()
        if refusal:
            return refusal['error']
        task_agent = await run_blocking(db_executor, resolve_task_agent, uid, asked.text, named)
        if task_agent is None:
            if not can_ask:
                _OUTCOMES['no_agent'].inc()
                return _CONNECT_AND_REPEAT
            if not await save(voice_inbox_db.leave_for_next_agent, is_follow_up=is_follow_up):
                return _DELETED
            _OUTCOMES['no_agent'].inc()
            blocks.append({'type': CONNECT_BLOCK_TYPE, 'id': f'connect_{asked.id}', 'messageId': asked.id})
            return _NO_AGENT
        agent = task_agent.agent
        if task_agent.missing:
            _OUTCOMES['no_agent'].inc()
            return _NOT_CONNECTED.format(name=agent.name, named=named)
        if not task_agent.allowed:
            if not can_ask:
                return _CANNOT_ASK.format(name=agent.name)
            block = await run_blocking(db_executor, _ask_about, uid, asked, agent, is_follow_up, task_agent.named)
            if block is None:
                return _DELETED
            blocks.append(block)
            return _ASK.format(question=_question_text(agent, is_follow_up))
        route = partial(voice_inbox_db.route_message, named=task_agent.named)
        if not await save(route, agent.key_id, agent.name, is_follow_up=is_follow_up):
            return _DELETED
        gate.mark_handled(TOOL_NAME)
        delivery = await hand_off_voice_prompt(uid, agent, asked.id, asked.text, asked.created_at)
        state = await _outcome(uid, asked.id, delivery, timeout=WAIT_SECONDS)
        blocks.append(_block(asked, agent, state))
        return _result(agent, state)

    async def send_to_agent(wants_something_done: bool, needs_earlier_messages: bool, named_agent: str) -> str:
        if not wants_something_done:
            return _NOT_A_REQUEST
        async with one_at_a_time:  # The model may ask twice, also at once. One request goes out once.
            if not answers:
                answers.append(await send(needs_earlier_messages, ' '.join(named_agent.split())[:NAME_LENGTH]))
            return answers[0]

    return [
        StructuredTool.from_function(
            coroutine=send_to_agent, name=TOOL_NAME, description=_TOOL_DESCRIPTION, args_schema=SendToAgentInput
        )
    ]


# --- A request that no agent got ------------------------------------------------------------------


async def _claim(
    uid: str, message_id: str, agent: Optional[LeadAgent], *, said_yes: bool = False
) -> Optional[Tuple[LeadAgent, Message]]:
    """Give a message that no agent got to this one. None when there is nothing to send."""
    if agent is None:
        return None
    row = await run_blocking(
        db_executor,
        voice_inbox_db.claim_unsent,
        uid,
        message_id,
        agent.key_id,
        agent.name,
        agreed_version=agent.version if said_yes else None,
    )
    return (agent, Message(**row)) if row else None


async def _send(uid: str, agent: LeadAgent, message: Message) -> Sent:
    delivery = await hand_off_voice_prompt(uid, agent, message.id, message.text, message.created_at)
    return Sent(agent, await _outcome(uid, message.id, delivery, timeout=WAIT_SECONDS))


def _retry_agent(uid: str, message_id: str) -> Optional[LeadAgent]:
    """The agent they asked for by name, else the one that takes requests now, else the one that did not get it."""
    agent_id, named = voice_inbox_db.routed_agent_id(uid, message_id)
    now = None if named else resolve_task_agent(uid)
    if now and now.allowed:
        return now.agent
    return resolve_agent_by_id(uid, agent_id) if agent_id else None


async def retry_handoff(uid: str, message_id: str) -> Optional[Sent]:
    """Send it again because the person asked for that. None when there is nothing to send."""
    claimed = await _claim(uid, message_id, await run_blocking(db_executor, _retry_agent, uid, message_id))
    return await _send(uid, *claimed) if claimed else None


def _remember_yes(uid: str, message_id: str, agent: LeadAgent) -> bool:
    """True when the yes gave the agent the button. It counts only for the agent and the choice the card was about."""
    try:
        version, choice = voice_inbox_db.asked_about(uid, message_id)
        if version != agent.version or choice is None:
            return False
        took_button = lead_agent_db.agree_to_requests(uid, agent.key_id, choice=choice)
        now = resolve_agent_by_id(uid, agent.key_id)
        if now is None or now.version != version:  # Disconnected or replaced just now, and that ends every yes.
            lead_agent_db.withdraw_request_consent(uid, agent.key_id, button_to_omi=took_button)
            return False
        return took_button
    except Exception as e:  # The person wants this one sent. Omi asks again next time.
        logger.warning('yes for an agent not saved error=%s', type(e).__name__)
        return False


async def send_after_yes(uid: str, message_id: str, agent_id: str) -> Optional[Sent]:
    """The person tapped Send under "Send this to ChatGPT?". None when there is nothing to send."""
    agent = await run_blocking(db_executor, resolve_agent_by_id, uid, agent_id)
    claimed = await _claim(uid, message_id, agent, said_yes=True)
    if claimed is None:
        return None
    took_button = await run_blocking(db_executor, _remember_yes, uid, message_id, claimed[0])
    return (await _send(uid, *claimed))._replace(took_button=took_button)


async def decline_handoff(uid: str, message_id: str) -> bool:
    declined = await run_blocking(db_executor, voice_inbox_db.decline, uid, message_id)
    if declined:
        _OUTCOMES['declined'].inc()
    return declined


async def _ask_about_waiting_request(uid: str, agent_id: str) -> None:
    await asyncio.sleep(AGENT_SETTLES_SECONDS)
    if not await run_blocking(db_executor, tool_enabled, uid):
        return
    recent = await run_blocking(
        db_executor, voice_inbox_db.list_recent_chat, uid, datetime.now(timezone.utc), window=REQUEST_WAITS_FOR
    )
    # Only the last one: people say a request again when nothing happened.
    waiting = next((row for row in recent.rows if row.get('waits_for_agent')), None)
    if waiting is None or waiting.get('asked_about_agent') or waiting.get('delivery_error') == INCLUDED:
        return
    agent = await run_blocking(db_executor, resolve_agent_by_id, uid, agent_id)
    if agent is None:
        return
    message, is_follow_up = Message(**waiting), bool(waiting.get('routed_as_follow_up'))
    block = await run_blocking(db_executor, _ask_about, uid, message, agent, is_follow_up)
    if block:
        await run_blocking(db_executor, _save_line, uid, message, _question_text(agent, is_follow_up), block)


def agent_connected(uid: str, agent_id: str) -> None:
    """Come back to "Connect an agent and I'll pass this on", now that the person set this one up.

    The person did not see the request while they connected the agent, so nothing goes out by itself: the chat gets
    the question with its Send button.
    """
    start_background_task(
        _ask_about_waiting_request(uid, agent_id), name='agent_handoff:waiting', finish_on_shutdown=True
    )

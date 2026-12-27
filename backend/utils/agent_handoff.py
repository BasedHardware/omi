"""Omi passes a request to the agent the person connected, and shows that in the chat.

A pendant press with a Lead Agent goes out before Omi answers; ``hand_off_press`` then adds Omi's line about it.
In every other turn Omi's model calls ``send_to_agent`` when a request needs something Omi cannot do. The tool takes
no text: the request is the person's own stored words. A follow-up also carries up to 2,000 characters of Omi's last
answer, which can repeat text from web pages or emails. ``with_earlier_words`` marks that as context, not as a request.

The ``agentHandoff`` block names the person's message. That row holds the delivery state; the block keeps the state it
was written with, for an app that does not know that row by its id yet.
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from google.api_core.exceptions import NotFound
from langchain_core.tools import StructuredTool
from prometheus_client import Counter
from pydantic import BaseModel, Field

import database.button_agents as button_agents_db
import database.chat as chat_db
import database.lead_agent as lead_agent_db
import database.voice_inbox as voice_inbox_db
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
    resolve_hosted_agent,
    resolve_lead_agent,
)

TOOL_NAME = 'send_to_agent'
BLOCK_TYPE = 'agentHandoff'
CONNECT_BLOCK_TYPE = 'connectAgent'
# A webhook answers in a second or two. A slower delivery goes on after the caller stopped waiting.
WAIT_SECONDS = 6.0
TASK_LENGTH = 300
# How long after "Connect an agent and I'll pass this on" a new agent still gets the request, and how long it has to
# finish its own setup first.
REQUEST_WAITS_FOR = timedelta(hours=1)
AGENT_SETTLES_SECONDS = 3.0

OMI_CHAT_AGENT_HANDOFF_TOTAL = reuse_or_create(
    Counter, 'omi_chat_agent_handoff_total', 'Requests Omi passed on to a connected agent, by outcome', ['outcome']
)
_OUTCOMES = {
    outcome: OMI_CHAT_AGENT_HANDOFF_TOTAL.labels(outcome=outcome)
    for outcome in ('delivered', 'waiting', 'failed', 'no_agent')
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


class Handoff(NamedTuple):
    """Omi's line in the chat about one press, and what happened to the press."""

    line: Message
    state: DeliveryState


def resolve_task_agent(uid: str) -> Optional[LeadAgent]:
    """The Lead Agent, else ChatGPT or Claude (the newest setup), else an agent with a key that listens now."""
    lead = resolve_lead_agent(uid)
    if lead:
        return lead
    for brand in dict.fromkeys(row['agent'] for row in button_agents_db.list_receivers(uid)):
        hosted = resolve_hosted_agent(uid, brand)
        if hosted:
            return hosted
    key = lead_agent_db.find_listening_key(uid)
    return agent_from_key(uid, key) if key else None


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


def _save_line(uid: str, agent: LeadAgent, message: Message, state: DeliveryState) -> Message:
    line = Message(
        id=str(uuid.uuid4()),
        text=_summary(agent, state),
        created_at=datetime.now(timezone.utc),
        sender=MessageSender.ai,
        type=MessageType.text,
        chat_session_id=message.chat_session_id,
        content_blocks=[_block(message, agent, state)],
    )
    chat_db.add_message(uid, line.model_dump(), document_id=line.id)
    if line.chat_session_id:
        chat_db.add_message_to_chat_session(uid, line.chat_session_id, line.id)
    return line


async def _finish_press(
    uid: str, agent: LeadAgent, message: Message, delivery: Optional['asyncio.Task[None]']
) -> Handoff:
    state = await _outcome(uid, message.id, delivery, timeout=None)
    return Handoff(await run_blocking(db_executor, _save_line, uid, agent, message, state), state)


async def hand_off_press(uid: str, agent: LeadAgent, message: Message) -> 'asyncio.Task[Handoff]':
    """Send a stored press to the Lead Agent. The task ends with Omi's line, also when the app hangs up."""
    delivery = await hand_off_voice_prompt(uid, agent, message.id, message.text, message.created_at)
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


_NOT_A_REQUEST = 'Not passed on: only a request goes to the agent. Answer this yourself.'


def _result(agent: LeadAgent, state: DeliveryState) -> str:
    if state.error:
        return f'Not passed on: {failure_title(agent.name, state.error)}. Say exactly that.'
    if state.status == 'delivered':
        return f'{agent.name} has it and works on it now. Say that you passed it to {agent.name}.'
    return f'It waits for {agent.name}, which takes it as soon as it is online. Say that you left it for {agent.name}.'


def build_handoff_tools(
    uid: str, messages: Sequence[Message], message_id: str, gate: DeviceToolGate, blocks: List[Dict[str, Any]]
) -> List[StructuredTool]:
    """``send_to_agent`` for this turn. ``blocks`` receives the card that goes under Omi's answer."""
    found = next((message for message in messages if message.id == message_id), None)
    if found is None:
        return []
    asked: Message = found
    one_at_a_time = asyncio.Lock()
    answers: List[str] = []

    async def send(needs_earlier_messages: bool) -> str:
        refusal = gate.refusal()
        if refusal:
            return refusal['error']
        agent = await run_blocking(db_executor, resolve_task_agent, uid)
        store = (
            partial(voice_inbox_db.route_message, uid, asked.id, agent.key_id, agent.name)
            if agent
            else partial(voice_inbox_db.leave_for_next_agent, uid, asked.id)
        )
        try:
            await run_blocking(db_executor, store, is_follow_up=needs_earlier_messages)
        except NotFound:
            return 'Not passed on: they deleted this message.'
        if agent is None:
            _OUTCOMES['no_agent'].inc()
            blocks.append({'type': CONNECT_BLOCK_TYPE, 'id': f'connect_{asked.id}', 'messageId': asked.id})
            return _NO_AGENT
        gate.mark_handled(TOOL_NAME)
        delivery = await hand_off_voice_prompt(uid, agent, asked.id, asked.text, asked.created_at)
        state = await _outcome(uid, asked.id, delivery, timeout=WAIT_SECONDS)
        blocks.append(_block(asked, agent, state))
        return _result(agent, state)

    async def send_to_agent(wants_something_done: bool, needs_earlier_messages: bool) -> str:
        if not wants_something_done:
            return _NOT_A_REQUEST
        async with one_at_a_time:  # The model may ask twice, also at once. One request goes out once.
            if not answers:
                answers.append(await send(needs_earlier_messages))
            return answers[0]

    return [
        StructuredTool.from_function(
            coroutine=send_to_agent, name=TOOL_NAME, description=_TOOL_DESCRIPTION, args_schema=SendToAgentInput
        )
    ]


# --- A request that no agent got ------------------------------------------------------------------


async def _claim(uid: str, message_id: str) -> Optional[Tuple[LeadAgent, Message]]:
    """Give a message that no agent got to the agent that takes requests now. None when there is nothing to send."""
    agent = await run_blocking(db_executor, resolve_task_agent, uid)
    if agent is None:
        return None
    row = await run_blocking(db_executor, voice_inbox_db.claim_unsent, uid, message_id, agent.key_id, agent.name)
    return (agent, Message(**row)) if row else None


async def retry_handoff(uid: str, message_id: str) -> Optional[Tuple[LeadAgent, DeliveryState]]:
    """Send it again because the person asked for that. None when there is nothing to send."""
    claimed = await _claim(uid, message_id)
    if claimed is None:
        return None
    agent, message = claimed
    delivery = await hand_off_voice_prompt(uid, agent, message.id, message.text, message.created_at)
    return agent, await _outcome(uid, message.id, delivery, timeout=WAIT_SECONDS)


async def _send_waiting_request(uid: str) -> None:
    await asyncio.sleep(AGENT_SETTLES_SECONDS)
    recent = await run_blocking(
        db_executor, voice_inbox_db.list_recent_chat, uid, datetime.now(timezone.utc), window=REQUEST_WAITS_FOR
    )
    # Only the last one: people say a request again when nothing happened. One that already went out stays sent.
    waiting = next((row for row in recent if row.get('waits_for_agent')), None)
    if waiting is None or waiting.get('routed_to_agent_key_id'):
        return
    claimed = await _claim(uid, waiting['id'])
    if claimed:
        await (await hand_off_press(uid, *claimed))


def agent_connected(uid: str) -> None:
    """Keep the promise "Connect an agent and I'll pass this on", now that one was set up."""
    start_background_task(_send_waiting_request(uid), name='agent_handoff:waiting', finish_on_shutdown=True)

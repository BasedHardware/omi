"""
Chat routing — dispatches every turn to the agentic path.

Replaces the previous LangGraph state machine with a simple async router.
Claude decides implicitly whether to use tools, eliminating the need for
the requires_context() LLM classification call.
"""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from typing import List, Optional, AsyncGenerator, Tuple, Any, Dict, TYPE_CHECKING
from utils.closing_streaming_response import closing_async_stream

if TYPE_CHECKING:
    from models.conversation import Conversation

from models.app import App
from models.chat import ChatSession, Message, PageContext
from utils.journey_metrics_contract import ClientKind
from utils.llm.shaped_agent import route_for_uid
from utils.messaging.projection import surface_runtime
from utils.messaging.context import preparation_scope
from utils.llm.chat import get_current_datetime_block, get_user_timezone
from utils.executors import db_executor, run_blocking
from utils.retrieval.agentic import (
    AGENT_STREAM_SETUP_TIMEOUT_SECONDS,
    AGENT_STREAM_TIMEOUT_MESSAGE,
    execute_agentic_chat_stream,
    get_mobile_city,
)
import logging

logger = logging.getLogger(__name__)


async def _current_prompt_metadata(
    uid: str, platform: Optional[str], client_tz: Optional[str] = None
) -> tuple[str, str]:
    try:
        tz = client_tz or await run_blocking(db_executor, get_user_timezone, uid)
        city = await get_mobile_city(uid, platform)
        return get_current_datetime_block(uid, tz=tz, location=city), tz
    except Exception as error:
        logger.warning('Prompt metadata unavailable error_type=%s', type(error).__name__)
        return get_current_datetime_block(uid, tz='UTC'), 'UTC'


# ---------------------------------------------------------------------------
# Main router
# ---------------------------------------------------------------------------


async def execute_chat_stream(
    uid: str,
    messages: List[Message],
    app: Optional[App] = None,
    cited: Optional[bool] = False,
    callback_data: Optional[Dict[str, Any]] = None,
    chat_session: Optional[ChatSession] = None,
    context: Optional[PageContext] = None,
    platform: Optional[str] = None,
    client_kind: Optional[ClientKind] = None,
    client_tz: Optional[str] = None,
    device_tool_names: Optional[set] = None,
    shaped_invocation: bool = False,
    voice_message_id: Optional[str] = None,
    typed_message_id: Optional[str] = None,
) -> AsyncGenerator[Optional[str], None]:
    """Route chat requests to the agentic chat handler.

    All selected apps (chat and persona capable) run through the same agentic
    stream; the selected app's personality text is applied inside the shared
    system prompt rather than replacing it.
    """
    if callback_data is None:
        callback_data = {}
    logger.info(f'execute_chat_stream app: {app.id if app else "<none>"}')
    # Start before router metadata and agentic prompt/tools; the model consumes
    # only ready components. Old/shadow routing starts no context IO.
    scope = nullcontext()
    if surface_runtime.get() is not None or (shaped_invocation and route_for_uid(uid) == 'new'):
        scope = preparation_scope(
            uid,
            chat_session.id if chat_session else None,
            [message.id for message in messages if getattr(message, 'id', None)],
        )
    async with scope:
        # One absolute setup deadline covers router metadata and agentic prompt/tool
        # load so the SSE body cannot stay silent for two stacked 25s budgets.
        setup_deadline_at = asyncio.get_running_loop().time() + AGENT_STREAM_SETUP_TIMEOUT_SECONDS
        try:
            async with asyncio.timeout(max(0.0, setup_deadline_at - asyncio.get_running_loop().time())):
                current_datetime_block, tz = await _current_prompt_metadata(uid, platform, client_tz=client_tz)
        except TimeoutError:
            logger.error(
                'chat stream setup timed out route=router uid=%s reason=setup_timeout',
                uid,
            )
            callback_data['error'] = 'setup_timeout'
            callback_data['route'] = 'router'
            callback_data['answer'] = AGENT_STREAM_TIMEOUT_MESSAGE
            yield f'error: {AGENT_STREAM_TIMEOUT_MESSAGE}'
            yield None
            return

        # Persona apps previously took a dedicated LangChain/OpenAI stream; every
        # turn now keeps the shared prompt, history and tools so a selected persona
        # cannot drop tool, memory, or file access.
        producer = execute_agentic_chat_stream(
            uid,
            messages,
            app,
            callback_data=callback_data,
            chat_session=chat_session,
            context=context,
            platform=platform,
            client_kind=client_kind,
            current_datetime_block=current_datetime_block,
            tz=tz,
            setup_deadline_at=setup_deadline_at,
            device_tool_names=device_tool_names,
            shaped_invocation=shaped_invocation,
            voice_message_id=voice_message_id,
            typed_message_id=typed_message_id,
        )
        async with closing_async_stream(producer):
            async for chunk in producer:
                yield chunk


# Backward compatibility aliases
execute_graph_chat_stream = execute_chat_stream


def execute_graph_chat(
    uid: str, messages: List[Message], app: Optional[App] = None, cited: Optional[bool] = False
) -> Tuple[str, bool, List[Conversation]]:
    """Synchronous chat execution (backward compatibility).

    Runs the streaming chat and collects the result.
    """
    callback_data: Dict[str, Any] = {}

    async def _run():
        async for _ in execute_chat_stream(uid, messages, app, cited=cited, callback_data=callback_data):
            pass

    asyncio.run(_run())
    return (
        callback_data.get('answer', ''),
        callback_data.get('ask_for_nps', False),
        callback_data.get('memories_found', []),
    )

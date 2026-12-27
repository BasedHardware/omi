"""Wire formats of the hosted agents that take pendant prompts: ChatGPT (MCP Events) and Claude (routines).

Pure builders. Storage is in ``database/button_agents.py``, sending in ``utils/voice_inbox.py`` and the MCP side
in ``utils/mcp_server/events.py``.
"""

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from typing import Any, Dict, NamedTuple, Optional, Tuple
from urllib.parse import quote

EVENT_NAME = 'button.pressed'

_ROUTINE_ID = re.compile(r'\btrig_[A-Za-z0-9]{8,64}\b')
_ROUTINE_TOKEN = re.compile(r'\bsk-ant-oat\d\d-[A-Za-z0-9_-]{40,200}')
_CLAUDE_HEADERS = {
    'Content-Type': 'application/json',
    'anthropic-version': '2023-06-01',
    'anthropic-beta': 'experimental-cc-routine-2026-04-01',
}

_SETUP_MESSAGES = {
    # Sent by the person in the chat that should answer. ChatGPT then calls events/subscribe.
    'chatgpt': (
        'Use the omi plugin. Subscribe this chat to its "button.pressed" event. From now on, each time an event '
        'arrives, treat the words in it as a message I just said to you, and answer it or do it right here, briefly. '
        'Subscribe now and tell me when it is on.'
    ),
    # The instructions of the person's routine.
    'claude': (
        'I talk to you by pressing the button on my Omi wearable. The text in the routine-fire-payload block is what '
        'I just said out loud, so treat it as my own message to you: answer it or do it now. Keep the answer short.'
    ),
}


def setup_step(agent: str) -> Dict[str, str]:
    """The message the person sends to the agent and the page it goes in.

    ``url`` is for the phone's browser and starts at the agent's login page. Their apps claim the links to a chat and
    to a routine, but not the login page, which opens the next page at once for a signed-in person. Claude shows the
    routine's token on the web only, and ChatGPT lets a signed-out person send the message, and then no plugin gets
    it. ``no_universal_links`` is the mark both sites use to keep an iPhone in the browser.

    ``app_url`` opens the same chat in the ChatGPT app. A chat there takes events as well, and no web login is needed.

    ``surface=work`` with ``prompt`` types the message into a Work chat, which can subscribe with its first message.
    ``q`` would send it to Instant, which cannot subscribe at all.
    """
    message = _SETUP_MESSAGES[agent]
    if agent == 'claude':
        form = quote('/code/routines/new#no_universal_links', safe='')
        return {'message': message, 'url': f'https://claude.ai/login?returnTo={form}#no_universal_links'}
    chat = f"surface=work&prompt={quote(message, safe='')}"
    browser_chat = quote(f'/?no_universal_links=1&{chat}', safe='')
    return {
        'message': message,
        'url': f'https://chatgpt.com/auth/login?no_universal_links=1&next={browser_chat}',
        'app_url': f'https://chatgpt.com/?{chat}',
    }


class RoutineTrigger(NamedTuple):
    routine_id: Optional[str]
    token: Optional[str]


def parse_routine_trigger(pasted: str) -> RoutineTrigger:
    """Find the routine id and token in whatever the person copied from Claude's API trigger."""
    routine_id, token = _ROUTINE_ID.search(pasted), _ROUTINE_TOKEN.search(pasted)
    return RoutineTrigger(routine_id and routine_id.group(), token and token.group())


def routine_url(routine_id: str) -> str:
    return f'https://api.anthropic.com/v1/claude_code/routines/{routine_id}/fire'


def routine_request(token: str, text: str) -> Tuple[bytes, Dict[str, str]]:
    body = json.dumps({'text': text}, ensure_ascii=False).encode()
    return body, {**_CLAUDE_HEADERS, 'Authorization': f'Bearer {token}'}


def event_signing_key(secret: str) -> Optional[bytes]:
    """The key bytes of a Standard Webhooks secret, or None unless it is ``whsec_`` plus 24 to 64 bytes."""
    if not secret.startswith('whsec_'):
        return None
    try:
        key = base64.b64decode(secret.removeprefix('whsec_'), validate=True)
    except (binascii.Error, ValueError):
        return None
    return key if 24 <= len(key) <= 64 else None


def signed_event(
    secret: str, subscription_id: str, event_id: str, payload: Dict[str, Any]
) -> Tuple[bytes, Dict[str, str]]:
    """Body and Standard Webhooks headers of one MCP Events delivery. Each retry signs again with a new time."""
    key = event_signing_key(secret)
    if key is None:
        raise ValueError('MCP Events secret is malformed')
    body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
    timestamp = str(int(time.time()))
    digest = hmac.digest(key, f'{event_id}.{timestamp}.'.encode() + body, hashlib.sha256)
    return body, {
        'Content-Type': 'application/json',
        'webhook-id': event_id,
        'webhook-timestamp': timestamp,
        'webhook-signature': 'v1,' + base64.b64encode(digest).decode(),
        'X-MCP-Subscription-Id': subscription_id,
    }


def button_event(event_id: str, prompt: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'eventId': event_id,
        'name': EVENT_NAME,
        'timestamp': prompt['created_at'],
        'data': {'message_id': event_id, 'text': prompt['text'], 'spoken_at': prompt['created_at']},
        'cursor': None,
    }

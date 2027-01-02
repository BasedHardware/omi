"""The second ``no-server-text`` check: right before a request with sound leaves for a recogniser.

``require`` finds the owner of the sound by ``owner()`` and counts the requests that name none. The list itself, and
the check where sound is admitted, are in ``utils.stt.server_text``.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import json
from typing import Any

from prometheus_client import Counter

from utils.observability.stt_cap_dispatch import DispatchReason
from utils.stt import server_text

REFUSED = Counter('omi_server_text_refused', 'Requests with sound stopped right before they left', ['provider'])
UNNAMED = Counter('omi_server_text_unnamed', 'Requests with sound that name no owner', ['provider'])
_PROVIDERS = ('deepgram', 'modulate', 'soniox', 'parakeet', 'request')  # request: refused at the API, no provider yet
_FILES, _LINKS, _TYPES = ('inlineData', 'inline_data'), ('fileData', 'file_data'), ('mimeType', 'mime_type')
_SILENT_KINDS, _SILENT_FILES = ('image/', 'text/'), ('application/pdf', 'application/json')
for _provider in _PROVIDERS:
    REFUSED.labels(_provider)
    UNNAMED.labels(_provider)


class ServerTextOff(RuntimeError):
    """This owner's sound must not reach a recogniser. Nothing was sent."""


_owner: ContextVar[str | None] = ContextVar('server_text_owner', default=None)


class SourceUnavailable(Exception):
    """Retry the source read separately from provider and quality failures."""


_source: ContextVar[Callable[[], None] | None] = ContextVar('voice_source_check', default=None)


def guarded_source() -> bool:
    return _source.get() is not None


def check_source() -> None:
    check = _source.get()
    if check is not None:
        try:
            check()
        except SourceUnavailable:
            raise
        except Exception as error:
            raise SourceUnavailable() from error


@contextmanager
def sound_of(uid: str | None, *, check: Callable[[], None] | None = None) -> Iterator[None]:
    """Names the owner of the sound that callees send, where no other scope does."""
    token = _owner.set(uid)
    source_token = _source.set(check or _source.get())
    try:
        yield
    finally:
        _source.reset(source_token)
        _owner.reset(token)


def owner() -> str | None:
    from utils.byok import get_byok_uid
    from utils.stt.allowance_session import current
    from utils.stt_cap_dispatch import current_live_admission

    scope, live = current.get(), current_live_admission.get()
    return _owner.get() or (scope.uid if scope else None) or (live.uid if live else None) or get_byok_uid()


def require(provider: str, uid: str | None = None) -> None:
    """The last check before sound leaves for ``provider``."""
    if not server_text.bound():
        server_text.refusal(uid)  # Counts the process that never bound the list.
        return
    label = getattr(provider, 'value', provider)
    label = label if label in _PROVIDERS else 'request'
    uid = uid or owner()
    if uid is None:
        UNNAMED.labels(label).inc()
    elif server_text.refused(uid):
        REFUSED.labels(label).inc()
        raise ServerTextOff(server_text.OFF_MESSAGE)


def _silent(kind: object) -> bool:
    name = str(kind).partition(';')[0].strip().lower()
    return name.startswith(_SILENT_KINDS) or name in _SILENT_FILES


def _each_key_once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) < len(pairs):  # We would read the last one, and the model perhaps another.
        raise ValueError('a key comes twice')
    return found


def _may_hold_sound(payload: Any) -> bool:
    """Whether a Gemini request holds a link to a file, or a file that does not say it is silent, anywhere in it."""
    waiting = [payload]
    while waiting:
        value = waiting.pop()
        if isinstance(value, dict):
            if any(key in value for key in _LINKS):
                return True
            for file in (value[key] for key in _FILES if key in value):
                kinds = [file[key] for key in _TYPES if key in file] if isinstance(file, dict) else []
                if not kinds or not all(map(_silent, kinds)):
                    return True
            waiting.extend(value.values())
        elif isinstance(value, list):
            waiting.extend(value)
    return False


async def request_with_sound_refusal(uid: str, body: bytes) -> DispatchReason | None:
    """For the Gemini proxy, whose models would write down what is said in a file. Pictures and text still pass."""
    listed = server_text.listed_now(uid)
    if listed is False:
        return None
    try:
        holds_sound = _may_hold_sound(json.loads(body, object_pairs_hook=_each_key_once))
    except (RecursionError, ValueError):
        holds_sound = True
    if not holds_sound:
        return None
    reason = DispatchReason.SERVER_TEXT_OFF if listed else await server_text.refusal_async(uid)
    if reason is not None:
        REFUSED.labels('request').inc()
    return reason


# What the app sends. A turn or a part with any other key is not known to be silent, and it would be passed on unread.
_TURN_TEXTS = tuple('role name refusal tool_call_id reasoning reasoning_content reasoning_text'.split())
_TURN_KEYS = frozenset({*_TURN_TEXTS, 'content', 'tool_calls', 'reasoning_details'})
_PART_KEYS = frozenset({'type', 'cache_control', 'prompt_cache_breakpoint'})


def _text_or_picture(part: object) -> bool:
    kind = part.get('type') if isinstance(part, dict) else None
    if not isinstance(part, dict) or kind not in ('text', 'image_url') or part.keys() - _PART_KEYS != {kind}:
        return False
    if kind == 'text':
        return isinstance(part['text'], str)
    link = part['image_url']
    if not isinstance(link, dict) or link.keys() - {'url', 'detail'} or not isinstance(link.get('detail') or '', str):
        return False
    url = link.get('url')
    return isinstance(url, str) and url.lower().startswith('data:image/')


def _chat_may_hold_sound(messages: object) -> bool:
    """Whether any turn of an OpenAI chat holds more than text and pictures that came with it. A link is more."""
    turns = [turn for turn in messages if isinstance(turn, dict)] if isinstance(messages, list) else []
    if any(turn.keys() - _TURN_KEYS for turn in turns):
        return True
    if any(not isinstance(turn.get(key) or '', str) for turn in turns for key in _TURN_TEXTS):
        return True
    contents = [turn.get('content') for turn in turns]
    parts = [part for content in contents for part in (content if isinstance(content, list) else [content])]
    return not all(part is None or isinstance(part, str) or _text_or_picture(part) for part in parts)


async def chat_with_sound_refusal(uid: str, messages: object) -> DispatchReason | None:
    """For the desktop chat, like the Gemini proxy. The list is asked only about a chat that may hold sound."""
    reason = await server_text.refusal_async(uid) if _chat_may_hold_sound(messages) else None
    if reason is not None:
        REFUSED.labels('request').inc()
    return reason


async def require_async(provider: str, uid: str | None = None) -> None:
    if not server_text.bound():
        return require(provider, uid)
    from utils.executors import db_executor, run_blocking

    await run_blocking(db_executor, require, provider, uid or owner())

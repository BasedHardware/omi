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

from utils.stt import server_text

REFUSED = Counter('omi_server_text_refused', 'Requests with sound stopped right before they left', ['provider'])
UNNAMED = Counter('omi_server_text_unnamed', 'Requests with sound that name no owner', ['provider'])
_PROVIDERS = ('deepgram', 'modulate', 'soniox', 'parakeet', 'request')  # request: refused at the API, no provider yet
_FILES, _LINKS, _TYPES = ('inlineData', 'inline_data'), ('fileData', 'file_data'), ('mimeType', 'mime_type')
_SILENT_FILES = ('image/', 'text/', 'application/pdf', 'application/json')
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
                if not kinds or any(not str(kind).strip().lower().startswith(_SILENT_FILES) for kind in kinds):
                    return True
            waiting.extend(value.values())
        elif isinstance(value, list):
            waiting.extend(value)
    return False


async def request_with_sound_refused(uid: str, body: bytes) -> bool:
    """For the Gemini proxy, whose models would write down what is said in a file. Pictures and text still pass."""
    if not await server_text.refused_async(uid):
        return False
    try:
        refused = _may_hold_sound(json.loads(body))
    except (RecursionError, ValueError):
        refused = True
    if refused:
        REFUSED.labels('request').inc()
    return refused


async def require_async(provider: str, uid: str | None = None) -> None:
    if not server_text.bound():
        return require(provider, uid)
    from utils.executors import db_executor, run_blocking

    await run_blocking(db_executor, require, provider, uid or owner())

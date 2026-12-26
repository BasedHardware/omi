"""Time hosted search phases without importing the tool registry from its own handlers.

Only search_conversations dispatch installs a recorder. Shared REST reads never open one.
"""

import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable

from google.api_core.exceptions import DeadlineExceeded
from redis.exceptions import TimeoutError as RedisTimeoutError

from utils.other.list_budget import ListReadBudgetExhausted
from utils.retrieval.lexical_recall import LexicalRecallTimeout


@dataclass
class _SearchTiming:
    record: Callable[[str, str, float], None]
    failure: str = 'ok'


_active: ContextVar[_SearchTiming | None] = ContextVar('mcp_search_timing', default=None)


def _search_error(exc: BaseException) -> str:
    # Keyword lookup wraps SDK timeouts and the plain Typesense cutoff before returning a generic 503.
    for _ in range(8):
        if isinstance(exc, (TimeoutError, RedisTimeoutError, DeadlineExceeded, LexicalRecallTimeout)):
            return 'timeout'
        # Typesense can surface requests subclasses without a direct dependency here.
        if any(cls.__module__ == 'requests.exceptions' and cls.__name__ == 'Timeout' for cls in type(exc).__mro__):
            return 'timeout'
        if isinstance(exc, ListReadBudgetExhausted) and exc.reason == 'deadline':
            return 'timeout'
        if exc.args and isinstance(exc.args[0], str) and exc.args[0] == 'Typesense search timed out in the index':
            return 'timeout'
        if exc.__cause__ is None:
            break
        exc = exc.__cause__
    return 'unavailable'


@contextmanager
def phase(name: str):
    timing = _active.get()
    if timing is None:
        yield
        return
    started = time.monotonic()
    outcome = 'ok'
    try:
        yield
    except Exception as exc:
        outcome = _search_error(exc)
        timing.failure = outcome
        raise
    finally:
        timing.record(name, outcome, time.monotonic() - started)


@contextmanager
def execution(tool_name: str, started: float, record: Callable[[str, str, float], None]):
    if tool_name != 'search_conversations':
        yield nullcontext()
        return
    timing = _SearchTiming(record)
    token = _active.set(timing)
    outcome = 'ok'
    try:
        yield phase('admission')
    except Exception as exc:
        # The handler can translate a caught index timeout into a cause-less ToolExecutionError.
        outcome = 'timeout' if timing.failure == 'timeout' else _search_error(exc)
        raise
    finally:
        _active.reset(token)
        record('total', outcome, time.monotonic() - started)

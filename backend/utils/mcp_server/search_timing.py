"""Time hosted search phases without importing the tool registry from its own handlers.

Only search_conversations dispatch installs a recorder. Shared REST reads never open one.
"""

import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable

# Shared readers also run in images without the hosted search dependencies.
# Match qualified base classes so wrapped SDK subclasses retain their classification.
_TIMEOUT_TYPES = frozenset(
    {
        ('redis.exceptions', 'TimeoutError'),
        ('requests.exceptions', 'Timeout'),
        ('google.api_core.exceptions', 'DeadlineExceeded'),
        ('database.transcript_multipart', 'MultipartReadExpired'),
        ('database.transcript_pointer', 'MultipartPointerReadExpired'),
        ('utils.retrieval.lexical_recall', 'LexicalRecallTimeout'),
    }
)


@dataclass
class _SearchTiming:
    record: Callable[[str, str, float], None]
    record_hydration: Callable[['Hydration', str, float], None]
    failure: str = 'ok'


_active: ContextVar[_SearchTiming | None] = ContextVar('mcp_search_timing', default=None)


def _search_error(exc: BaseException) -> str:
    # Keyword lookup wraps SDK timeouts and the plain Typesense cutoff before returning a generic 503.
    for _ in range(8):
        if isinstance(exc, TimeoutError):
            return 'timeout'
        for cls in type(exc).__mro__:
            key = (cls.__module__, cls.__name__)
            if key in _TIMEOUT_TYPES:
                return 'timeout'
            if (
                key == ('utils.other.list_budget', 'ListReadBudgetExhausted')
                and getattr(exc, 'reason', None) == 'deadline'
            ):
                return 'timeout'
        if exc.args and isinstance(exc.args[0], str) and exc.args[0] == 'Typesense search timed out in the index':
            return 'timeout'
        if exc.__cause__ is None:
            break
        exc = exc.__cause__
    return 'unavailable'


@contextmanager
def _measure(batch, name):
    # Disclosure may load transcripts. Subtract nested steps from its wall time.
    prior = sum(batch.seconds.values())
    started = time.monotonic()
    try:
        yield
    except Exception as exc:
        # A post-read budget charge can fail after snapshots have arrived.
        if name == 'parent_batch_get':
            snapshots = getattr(exc, 'partial_snapshots', None)
            if isinstance(snapshots, list):
                batch.conversations += len(snapshots)
        batch.failures[name] = _search_error(exc)
        raise
    finally:
        elapsed = time.monotonic() - started
        nested = sum(batch.seconds.values()) - prior
        batch.seconds[name] = batch.seconds.get(name, 0.0) + max(0.0, elapsed - nested)


@dataclass
class Hydration:
    conversations: int = 0
    multipart: int = 0
    seconds: dict[str, float] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)


_batch: ContextVar[Hydration | None] = ContextVar('mcp_search_hydration', default=None)
_idle = nullcontext()


def step(name: str):
    batch = _batch.get()
    return _measure(batch, name) if batch is not None else _idle


def count_parents(count: int):
    if (batch := _batch.get()) is not None:
        batch.conversations += count


def count_multipart():
    if (batch := _batch.get()) is not None:
        batch.multipart += 1


def timed_hydration(hydrate):
    """Wrap only hosted searches, once per nonempty batch including any disclosure reload."""
    timing = _active.get()
    if timing is None:
        return hydrate

    def measured(ids):
        if not ids:
            return hydrate(ids)
        batch = Hydration()
        token = _batch.set(batch)
        started = time.monotonic()
        outcome = 'ok'
        try:
            return hydrate(ids)
        except Exception as exc:
            outcome = _search_error(exc)
            raise
        finally:
            _batch.reset(token)
            timing.record_hydration(batch, outcome, time.monotonic() - started)

    return measured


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
def execution(
    tool_name: str,
    started: float,
    record: Callable[[str, str, float], None],
    record_hydration: Callable[[Hydration, str, float], None],
):
    if tool_name != 'search_conversations':
        yield nullcontext()
        return
    timing = _SearchTiming(record, record_hydration)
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

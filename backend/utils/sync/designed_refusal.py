"""Owns the one log record that marks a sync-local-files 503 as a designed refusal.

The Cloud Run rollout guard (``cloud-run-guard.json`` ``designed_refusals``)
excludes a ``POST /v2/sync-local-files`` 503 from its error rate only when one
structured ``sync_upload_refused`` stdout
line names that request's trace id. Every other 503 counts as a failure.

The handler only *marks* a designed refusal, immediately before returning or
raising its 503. The record is written by the outermost wrapper once the final
outcome is known, and only when that outcome is the very response or exception
the handler produced and it is a 503. A wrapper that replaces it (for example
the custody finalizer's own 503) leaves the request unrecorded, so it counts.

The record carries no uid, path, filename or audio: only a bounded reason from a
closed vocabulary, a class, and the request's 32-hex Cloud Trace id. Marks below
the handler (custody waits, coalescing) read the trace bound to the request and
are deliberately limited to *intentional* waits; dependency, platform and
finalizer-replaced responses stay unmarked and count as errors.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import json
import logging
import re
import sys
from collections.abc import Awaitable, Callable
from typing import Any, Optional, ParamSpec, TypeVar

logger = logging.getLogger(__name__)

_CLOUD_TRACE_ID = re.compile(r'([0-9a-fA-F]{32})(?:/|$)')
# Closed-vocabulary guard: a new reason needs its own literal to be readable, and
# anything else folds to ``other`` rather than leaking free text into the record.
_BOUNDED_REASON = re.compile(r'[a-z0-9_]{1,64}')
_REASON_FALLBACK = 'other'
CLASS_DESIGNED = 'designed'
P = ParamSpec('P')
R = TypeVar('R')


@dataclass
class _Request:
    mark: Optional[tuple[str, str]] = None
    outcome: Any = None
    trace: Optional[str] = None


_request: ContextVar[_Request | None] = ContextVar('sync_designed_refusal', default=None)


def bounded_reason(reason: object) -> str:
    return reason if isinstance(reason, str) and _BOUNDED_REASON.fullmatch(reason) else _REASON_FALLBACK


def _trace_id(cloud_trace_context: object) -> Optional[str]:
    match = _CLOUD_TRACE_ID.match(cloud_trace_context) if isinstance(cloud_trace_context, str) else None
    return match.group(1).lower() if match else None


def bind_request(cloud_trace_context: object) -> None:
    """Attach this request's trace id so a mark made below the handler can name it.

    Outside ``records_designed_refusals`` (tests, direct calls) it is a no-op.
    """
    request = _request.get()
    if request is None:
        return
    request.trace = _trace_id(cloud_trace_context)


def mark_designed_refusal(reason: object, cloud_trace_context: object = None) -> None:
    """Mark this request's upcoming 503 as designed. Outside ``records_designed_refusals`` it is a no-op.

    ``reason`` must be a closed-vocabulary token; anything else is recorded as ``other``.
    Pass ``cloud_trace_context`` at the handler, or omit it below the handler to use the
    trace bound by ``bind_request``.
    """
    request = _request.get()
    if request is None:
        return
    trace = _trace_id(cloud_trace_context) if cloud_trace_context is not None else request.trace
    request.mark = (bounded_reason(reason), trace or '-')


def records_designed_refusals(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Outermost runtime wrapper: write the record only for the handler's own final 503."""

    @wraps(fn)
    async def run(*args: P.args, **kwargs: P.kwargs) -> R:
        request = _Request()
        token = _request.set(request)
        try:
            result = await fn(*args, **kwargs)
        except BaseException as error:
            _record(request, error)
            raise
        else:
            _record(request, result)
            return result
        finally:
            _request.reset(token)

    return run


def designed_refusal_outcome(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Innermost wrapper: remember exactly what the handler itself returned or raised."""

    @wraps(fn)
    async def run(*args: P.args, **kwargs: P.kwargs) -> R:
        request = _request.get()
        try:
            result = await fn(*args, **kwargs)
        except BaseException as error:
            if request is not None:
                request.outcome = error
            raise
        if request is not None:
            request.outcome = result
        return result

    return run


def _record(request: _Request, final: Any) -> None:
    if request.mark is None or final is not request.outcome or getattr(final, 'status_code', None) != 503:
        return
    reason, trace = request.mark
    # A formatter prefix would turn this back into sampled textPayload.
    event = {'event': 'sync_upload_refused', 'status': 503, 'class': CLASS_DESIGNED, 'reason': reason, 'trace': trace}
    try:
        sys.stdout.write(json.dumps(event) + '\n')
        sys.stdout.flush()
    except OSError:
        logger.warning('sync_refusal_write_failed')

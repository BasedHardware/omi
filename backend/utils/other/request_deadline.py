"""A request-scoped wall-clock deadline for a synchronous request.

A route that sets it bounds its own waits with it; other callers leave it unset.

The deadline is a contextvar, so it reaches the synchronous auth dependency and
the handler through context copies, and the notes loop inherits it. It is stored
as one absolute monotonic instant, so every step derives its own relative timeout
from the same deadline instead of restarting a fresh budget.
"""

from __future__ import annotations

import asyncio
import contextvars
import time
from concurrent.futures import Future, TimeoutError as FuturesTimeoutError
from contextlib import contextmanager
from typing import Any, Callable, Coroutine, Iterator, TypeVar

# A user reprocess runs the whole summary pipeline synchronously, and the mobile
# client's own request pool gives up at 180 s (``reprocessRequestTimeout`` in
# app/lib/backend/http/api/conversations.dart). Answer the typed retryable error
# before that. The headroom covers the failure-settlement write, attention
# settlement, response serialization and the transport.
REPROCESS_REQUEST_BUDGET_SECONDS = 165.0
# A spent budget must still produce a deadline the notes loop accepts (> 0).
MINIMUM_DEADLINE_SECONDS = 0.05

T = TypeVar('T')

_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar('omi_request_deadline_monotonic', default=None)


class RequestDeadlineExceeded(TimeoutError):
    """The request's own budget expired before the work could finish.

    A ``TimeoutError`` so the existing processing boundary maps it to the
    retryable 503 contract instead of a generic 500. Where no route maps it,
    ``utils.other.account_gate_app`` answers 504.
    """


def deadline_within_request(state: Any, seconds: float, *, reserve: float = 0.0) -> float:
    """The monotonic instant ``seconds`` after the request arrived, ``reserve`` inside the HTTP cutoff.

    ``state`` is ``request.state`` as stamped by ``TimeoutMiddleware``, so time already spent in auth and
    middleware counts. Without the stamps (a direct call) the clock starts now.
    """
    started = getattr(state, 'omi_request_started_monotonic', None)
    cutoff = getattr(state, 'omi_request_deadline_monotonic', float('inf'))
    return min((time.monotonic() if started is None else started) + seconds, cutoff - reserve)


@contextmanager
def request_deadline_at(deadline: float) -> Iterator[None]:
    """Bind the absolute monotonic ``deadline`` for this request; a nested scope only tightens it."""
    outer = _deadline.get()
    token = _deadline.set(deadline if outer is None else min(deadline, outer))
    try:
        yield
    finally:
        _deadline.reset(token)


def set_request_deadline(seconds: float) -> contextvars.Token:
    return _deadline.set(time.monotonic() + max(0.0, seconds))


def reset_request_deadline(token: contextvars.Token) -> None:
    _deadline.reset(token)


def request_deadline_absolute() -> float | None:
    """The absolute monotonic deadline, or ``None`` when no budget is set."""
    return _deadline.get()


def request_deadline_remaining_seconds() -> float | None:
    """Seconds left in the request budget, or ``None`` when no budget is set."""
    deadline = _deadline.get()
    if deadline is None:
        return None
    return max(0.0, deadline - time.monotonic())


def request_deadline_exceeded() -> bool:
    remaining = request_deadline_remaining_seconds()
    return remaining is not None and remaining <= 0.0


def require_request_budget() -> None:
    if request_deadline_exceeded():
        raise RequestDeadlineExceeded('request budget spent before the next step')


def future_result_within_request_deadline(future: Future[T]) -> T:
    """Wait for a worker only while the current request budget remains."""
    remaining = request_deadline_remaining_seconds()
    if remaining is None:
        return future.result()
    if remaining <= 0.0:
        raise RequestDeadlineExceeded('request budget spent while waiting for a worker')

    try:
        return future.result(timeout=remaining)
    except FuturesTimeoutError as error:
        # A worker can itself raise TimeoutError. If it completed at the same
        # instant the wait expired, preserve that result or exception.
        if future.done():
            return future.result()
        raise RequestDeadlineExceeded('request budget spent while waiting for a worker') from error


async def await_within_request_deadline(awaitable_factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Await an async dependency for at most the remaining request budget.

    A factory avoids creating an un-awaited coroutine when the budget is
    already spent. Cancellation stops the wait; any synchronous work already
    running in an executor remains subject to that operation's own timeout.
    """
    remaining = request_deadline_remaining_seconds()
    if remaining is None:
        return await awaitable_factory()
    if remaining <= 0.0:
        raise RequestDeadlineExceeded('request budget spent before the async call started')

    task = asyncio.create_task(awaitable_factory())
    try:
        done, _pending = await asyncio.wait((task,), timeout=remaining)
        if not done:
            raise RequestDeadlineExceeded('request budget spent while awaiting the async call')
    finally:
        if not task.done():
            task.cancel()

    result = task.result()
    if request_deadline_exceeded():
        raise RequestDeadlineExceeded('request budget spent before the async call returned')
    return result


def capped_deadline_seconds(deadline_seconds: float) -> float:
    """Cap *deadline_seconds* to the request budget; unchanged when unset."""
    remaining = request_deadline_remaining_seconds()
    if remaining is None:
        return deadline_seconds
    return max(MINIMUM_DEADLINE_SECONDS, min(deadline_seconds, remaining))


def call_within_request_deadline(fn: Callable[..., T], *args: object, **kwargs: object) -> T:
    """Run *fn* and wait at most the remaining request budget for it.

    A caller with no budget runs *fn* inline, so this is a no-op for the rest of
    the app. A synchronous call
    cannot be interrupted, so a call that outlives the budget is abandoned in
    the dedicated pool and the caller answers the retryable 503; the call itself
    stays bounded by its provider's own deadline. The context is copied so the
    call still sees the request deadline and the request's read scope.
    """
    remaining = request_deadline_remaining_seconds()
    if remaining is None:
        return fn(*args, **kwargs)
    if remaining <= 0.0:
        raise RequestDeadlineExceeded('request budget spent before the call started')

    # Imported lazily: this module is imported by the notes policy, which must
    # not pull the executor/metrics graph in at import time.
    from utils.executors import ExecutorSaturatedError, auth_deadline_executor, bind_privacy_worker

    context = contextvars.copy_context()
    worker = bind_privacy_worker(context)
    try:
        future = auth_deadline_executor.submit(context.run, fn, *args, **kwargs)
    except ExecutorSaturatedError as error:
        raise RequestDeadlineExceeded('auth deadline pool saturated') from error
    if worker is not None:
        worker.track(future)  # an abandoned call keeps the privacy permit's drain count (SCA-3508)
    try:
        return future.result(timeout=remaining)
    except FuturesTimeoutError as error:
        # concurrent.futures re-raises a TimeoutError raised by the function
        # with the same type used for its own wait timeout.
        if future.done() and isinstance(future.exception(), FuturesTimeoutError):
            raise
        future.cancel()
        raise RequestDeadlineExceeded('request budget spent while the call was in flight') from error

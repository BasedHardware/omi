"""The live upload wait has a deadline; its workers can never commit receipts."""

import asyncio
import random
import time
from concurrent.futures import Future
from typing import Callable

from config.gcs_transport import UploadWaitTimeout, transport_cause

from utils.executors import storage_executor, submit_with_context
from utils.observability.held_content import record_publication_retry, record_staging_retry
from utils.sync.live_cap_publication import Publication

UPLOAD_ATTEMPT_SECONDS = 4.0
UPLOAD_SOCKET_SECONDS = 1.5
UPLOAD_ATTEMPTS = 2
UPLOAD_TOTAL_SECONDS = 8.0


def transient(error: BaseException) -> bool:
    """GCS transport and HTTP retry policy; permanent 4xx never retry."""
    code = getattr(error, 'code', None)
    response = getattr(error, 'response', None)
    code = getattr(response, 'status_code', code)
    if isinstance(code, int):
        return code in (408, 429) or 500 <= code <= 599
    return transport_cause(error) is not None or isinstance(error, ConnectionResetError)


def observe_waiter(waiter: asyncio.Future[dict]) -> None:
    """Retrieve the await wrapper's outcome; the retained attempt keeps it.

    `prepare` keeps every executor attempt so a later flush can adopt a late
    result, and a cancelled waiter is not a transport failure. The wrapper
    `asyncio.wrap_future` returns is awaited only once: when the attempt
    deadline fires, its shield future is cancelled and asyncio removes the
    shield's own callback from the wrapper (`shield`'s `_outer_done_callback`),
    so the attempt keeps running and its late failure is read by nobody.
    asyncio's `Future.__del__` reports exactly that at collection
    time — "Future exception was never retrieved" plus the worker's raw
    traceback, with no source, uid or request attached (run 48172584347 printed
    one from a passing resilience test, and CI's log parser turned its last
    frame into the run's error annotation). Retrieving here leaves the outcome
    where `Future.result()` still raises it; it only stops the report from
    being anonymous and unowned.
    """
    if waiter.done() and not waiter.cancelled():
        waiter.exception()


async def prepare(source: Publication, upload: Callable[[], dict]) -> None:
    """Exactly two upload-only attempts for this identity, including later flushes.

    A Requests timeout bounds socket inactivity, not wall time. Bound each wait
    too, including executor queueing, encoding, fences, upload and 412 reload.
    Shield the future: a late put may land, and must keep its scratch and result.
    Workers own neither Publication state nor any Firestore commit. Both puts
    use generation zero, so overlap can only create one immutable object.
    """
    if source.fields:
        return
    last_error: BaseException | None = None
    # A later flush can adopt a completed late upload without starting a third.
    for previous in source.upload_attempts:
        if previous.done():
            try:
                source.fields = previous.result()
            except Exception as error:
                last_error = error
            else:
                return
    if last_error is not None and not transient(last_error):
        raise last_error
    if len(source.upload_attempts) == UPLOAD_ATTEMPTS:
        raise last_error or UploadWaitTimeout('immutable live upload outcome unknown')
    if source.upload_attempts and last_error is None:
        # A cancelled waiter is not a transport failure. Preserve its pending
        # upload; a later flush may adopt its result, but cannot duplicate it.
        raise UploadWaitTimeout('immutable live upload outcome unknown')
    until = time.monotonic() + UPLOAD_TOTAL_SECONDS
    while len(source.upload_attempts) < UPLOAD_ATTEMPTS:
        if source.upload_attempts:
            await asyncio.sleep(min(0.2 * 2 ** (len(source.upload_attempts) - 1), 1.0) * random.uniform(0.5, 1.5))
        source.put_started = True
        future: Future[dict] = submit_with_context(storage_executor, upload)
        source.upload_attempts.append(future)
        waiter = asyncio.wrap_future(future)
        # Both of these outlive the await when the attempt deadline fires, and
        # whichever one the late put lands on is read by nobody: `asyncio.shield`
        # stops observing the wrapper as soon as its outer future is cancelled,
        # and a deadline that fires before the await begins leaves the outer
        # holding the exception instead. See observe_waiter.
        shielded = asyncio.shield(waiter)
        waiter.add_done_callback(observe_waiter)
        shielded.add_done_callback(observe_waiter)
        deadline = asyncio.timeout(max(0, min(UPLOAD_ATTEMPT_SECONDS, until - time.monotonic())))
        try:
            async with deadline:
                await shielded
                # The wrapper owns the wait; the retained future owns the result.
                fields = future.result()
        except asyncio.TimeoutError:
            if not deadline.expired():
                raise  # An operation's bare TimeoutError is not a transport retry.
            last_error = UploadWaitTimeout('immutable live upload wait deadline')
        except Exception as error:
            last_error = error
        else:
            source.fields = fields
            if len(source.upload_attempts) > 1:
                record_publication_retry('retried_ok', transport_cause(last_error) or 'timeout')
                record_staging_retry('retried_ok')
            return
        if not transient(last_error):
            record_staging_retry('permanent')
            raise last_error
    record_publication_retry('exhausted', transport_cause(last_error) or 'timeout')
    record_staging_retry('exhausted')
    raise last_error or UploadWaitTimeout('immutable live upload outcome unknown')

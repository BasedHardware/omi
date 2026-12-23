"""One Firestore deadline for hosted MCP authentication.

Bearer-token lookups gate every MCP request and run synchronously on a shared
thread pool, so they must fail fast rather than wait out a Firestore outage: the
client's default retry deadline for a document read is 300 seconds, and an MCP
client that keeps retrying (connectors do) would pin one pool worker per
in-flight request for five minutes each until the pool is exhausted and every
other Firestore caller in the process stalls behind it.

A few seconds is far beyond a healthy auth read (tens of milliseconds) and far
below that failure mode. Exhausting the bounded retry raises a
``google.api_core`` error, which the MCP router turns into a 503 with
``Retry-After`` — a retryable "come back shortly", never a 401 that would make a
connector discard a perfectly good token over a transient backend problem.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import os
import time
from typing import Any, Iterator

from database import rpc_deadline

MCP_AUTH_DB_TIMEOUT_SECONDS = float(os.getenv("MCP_AUTH_DB_TIMEOUT_SECONDS", "5"))

_retry_policy: Any = None
_deadline: ContextVar[float | None] = ContextVar("mcp_auth_deadline", default=None)


@contextmanager
def mcp_auth_budget() -> Iterator[None]:
    """Reuse the transport deadline when run_blocking propagates it to the worker."""
    if _deadline.get() is not None:
        _remaining()  # A queued worker may start just as the caller times out.
        yield
        return
    token = _deadline.set(time.monotonic() + MCP_AUTH_DB_TIMEOUT_SECONDS)
    try:
        yield
    finally:
        _deadline.reset(token)


def _remaining() -> float:
    deadline = _deadline.get()
    if deadline is None:
        return MCP_AUTH_DB_TIMEOUT_SECONDS
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("MCP authentication deadline exhausted")
    return left


def mcp_auth_rpc_options() -> dict[str, Any]:
    """One attempt for repairs and fences. Leave callers outside hosted auth unchanged."""
    return {} if _deadline.get() is None else {"timeout": _remaining(), "retry": None}


@contextmanager
def mcp_auth_transaction(client: Any) -> Iterator[None]:
    """The SDK exposes no timeout on transaction begin, commit or rollback."""
    deadline = _deadline.get()
    if deadline is None:
        yield
        return
    rpc_deadline.bind_firestore_client(client)
    with rpc_deadline.rpc_deadline(deadline, allow_rollback_grace=False):
        yield


def mcp_auth_db_retry() -> Any:
    """Return the bounded retry policy, built once on first use.

    Built lazily rather than at import time: ``google.api_core.retry`` drags in
    ``google.auth`` and its credential machinery, and this module sits on the
    import path of every MCP router. Keeping production imports cheap is the
    Tier-1 rule in ``docs/test_isolation.md``.
    """
    global _retry_policy
    if _retry_policy is None:
        from google.api_core import exceptions as google_api_exceptions
        from google.api_core import retry as google_api_retry

        _retry_policy = google_api_retry.Retry(
            # Bounding the deadline must not stop transient failures from being
            # retried at all — only cap how long that retrying may take.
            predicate=google_api_retry.if_exception_type(
                google_api_exceptions.ServiceUnavailable,
                google_api_exceptions.InternalServerError,
                google_api_exceptions.DeadlineExceeded,
                google_api_exceptions.ResourceExhausted,
                google_api_exceptions.Aborted,
            ),
            initial=0.2,
            maximum=1.0,
            multiplier=2.0,
            timeout=MCP_AUTH_DB_TIMEOUT_SECONDS,
        )
    return _retry_policy


def mcp_auth_read(reference: Any) -> Any:
    """Read a document on the auth path with the bounded deadline."""
    left = _remaining()
    retry = mcp_auth_db_retry()
    if _deadline.get() is not None:
        retry = retry.with_timeout(left)
    return reference.get(retry=retry, timeout=left)


def mcp_auth_stream(query: Any) -> Any:
    """Retry the limit-one lookup as a unit. SDK stream resumes restart the timeout."""
    retry = mcp_auth_db_retry()
    if _deadline.get() is None:
        return query.stream(retry=retry, timeout=MCP_AUTH_DB_TIMEOUT_SECONDS)

    def no_resume(_error: Exception) -> bool:
        return False

    single_attempt = retry.with_predicate(no_resume)

    @retry.with_timeout(_remaining())
    def lookup() -> list[Any]:
        return list(query.stream(retry=single_attempt, timeout=_remaining()))

    return lookup()

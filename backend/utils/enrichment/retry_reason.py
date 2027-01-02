"""Closed retry classification shared by enrichment HTTP adapters."""

from fastapi import HTTPException
from utils.observability.reasons import RetryReason


class FirstSummaryCallbackPending(RuntimeError):
    """No processing output exists yet. Keep the obligation eligible for retry."""


EXPECTED_RETRIES = {
    # Match the defining module so callers can import the exception through an alias.
    ('utils.enrichment.retry_reason', 'FirstSummaryCallbackPending'): 'callback_pending',
    ('database.conversation_revisions', 'SyncConversationPersistenceFenced'): 'persistence_fenced',
}


def expected_retry_reason(error: BaseException) -> str | None:
    for cls in type(error).__mro__:
        reason = EXPECTED_RETRIES.get((cls.__module__, cls.__qualname__))
        if reason is not None:
            return reason
    if dependency_failure(error):
        return RetryReason.DEPENDENCY_WARMING.value
    return None


def dependency_failure(error: BaseException) -> bool:
    """Conversation processing's HTTP contract for a failed dependency (LLM/provider step or app), not a bug.

    ``process_conversation`` raises 429 (BYOK rate limit or quota), 500 (generic processing failure) or
    502 (selected app failed). Inside a task delivery these are transient dependency outages: answering
    500 would make Cloud Tasks system-throttle the queue (contract (d)). Other 4xx stay unexpected.
    """
    return isinstance(error, HTTPException) and (error.status_code == 429 or error.status_code >= 500)


_TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


def transient_dependency(error: BaseException) -> bool:
    """A Firestore or LLM-gateway transport fault (typed, never message text), anywhere in the cause chain.

    Prod 11-03: Firestore ``Aborted`` on the conversation claim and gateway embedding 503s/read timeouts
    answered 500. A 500 keeps the 120s lease, so the queue's own retry is consumed as BUSY and the
    obligation waits for the maintenance sweep; a 409 releases the lease and the retry claims again.
    """
    import httpx
    from database.firestore_transaction_retry import is_transaction_retry_failure
    from google.api_core import exceptions as google_errors

    transient = (
        google_errors.Aborted,
        google_errors.DeadlineExceeded,
        google_errors.InternalServerError,
        google_errors.ServiceUnavailable,
        google_errors.TooManyRequests,
        httpx.TimeoutException,
        httpx.NetworkError,
    )
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if is_transaction_retry_failure(current) or isinstance(current, transient):
            return True
        if isinstance(current, httpx.HTTPStatusError):
            return current.response.status_code in _TRANSIENT_HTTP_STATUSES
        current = current.__cause__ or current.__context__
    return False

"""The one mapping from typed storage and deadline errors to HTTP (SCA-6490, SCA-12014).

Registered once on the app, so a new route cannot answer 500 for them. ``typed_answer`` is the whole map:

* 409/503: a held account gate or a contended write (``account_busy_response``).
* 409: an owner edit refused because the transcript's edit history is full.
* 503: a conversation whose deletion marker could not be read, a Firestore transport failure, or a
  spent list-read allowance other than time. The client retries.
* 504: the request spent its own wall-clock budget, as when ``TimeoutMiddleware`` cuts it. Part of the
  work may have happened, so it carries no ``Retry-After``.
* Anything else is a bug and stays 500.

A route that answers one of these itself (a truncated page, its own 503) never gets here.
"""

import logging
from typing import Iterator, NamedTuple

from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from google.api_core.exceptions import Aborted, InvalidArgument
from starlette.exceptions import HTTPException

from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_transaction_retry import FirestoreContentionExhausted
from database.rpc_deadline import RpcDeadlineExceeded
from utils.other.firestore_transient import FIRESTORE_TRANSIENT_ERRORS, is_firestore_transient
from database.legal_holds import (
    DestructiveGateTakeover,
    DestructiveOperationInProgress,
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
)
from database.transcript_part_retirement import TranscriptRetirementQueueFull
from utils.agent_capabilities.errors import TRANSCRIPT_EDIT_HTTP_ERRORS
from utils.cloud_tasks import CONVERSATION_BATCH_PURGE_PATH, IMPORT_JOBS_PATH
from utils.multipart import settle_upload_refusal
from utils.observability.reasons import RetryReason
from utils.other.account_gate_http import account_gate_busy_http_exception
from utils.other.firestore_contention import is_contention
from utils.other.list_budget import ListReadBudgetExhausted
from utils.other.request_deadline import RequestDeadlineExceeded
from utils.workers.retry import retry_response

logger = logging.getLogger(__name__)

_GATE_ERRORS = (
    DestructiveGateTakeover,
    DestructiveOperationInProgress,
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
)
_BUDGET_ERRORS = (RequestDeadlineExceeded, RpcDeadlineExceeded, ListReadBudgetExhausted)
REQUEST_DEADLINE_DETAIL = 'request_deadline_exceeded'

# Shipped clients retry these on 409 ``account_gate_busy``. Every other route answers 503,
# which clients treat like the 500 it replaces; several of them read 409 as "stale, give up".
ROUTES_ANSWERING_409 = frozenset(
    {
        ('DELETE', '/v1/conversations/{conversation_id}'),
        ('DELETE', '/v1/import/limitless/conversations'),
        ('DELETE', '/v1/users/people/{person_id}'),
        ('DELETE', '/v3/memories'),
        ('DELETE', '/v3/memories/batch'),
        ('DELETE', '/v3/memories/{memory_id}'),
        ('POST', '/v3/memories/review-queue/{review_id}/resolve'),
    }
)


def _chain(error: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def account_busy_response(method: str, path: str, error: BaseException) -> HTTPException:
    """The answer ``method path`` gives when ``error`` is a held gate or a contended write."""

    if (method, path) in ROUTES_ANSWERING_409:
        return account_gate_busy_http_exception()
    if isinstance(error, _GATE_ERRORS):
        return account_gate_busy_http_exception(status_code=503)
    return _unavailable()


def _unavailable(detail: str = 'Service temporarily unavailable') -> HTTPException:
    return HTTPException(503, detail=detail, headers={'Retry-After': '2'})


# Cloud Tasks throttles queues on fast 503s. Match the mounted POST route,
# never a caller-supplied header. The HTTP tests check TASK_EDGES and scheduler
# jobs against this set without loading deployment scripts on serving hosts.
_FIRESTORE_TASK_PATHS = frozenset(
    {
        CONVERSATION_BATCH_PURGE_PATH,
        IMPORT_JOBS_PATH,
        '/v1/conversation-finalization-jobs/run',
        '/v1/conversations-v3/backfill',
        '/v1/conversations-v3/early-name',
        '/v1/conversations-v3/legacy-users',
        '/v1/conversations-v3/memory',
        '/v1/conversations-v3/reconcile',
        '/v1/conversations-v3/sweep',
        '/v1/conversations-v3/sweep-transcript-parts',
        '/v1/payments/new-owner-offer/last-call-sweep',
        '/v1/speaker-learning-jobs/run',
        '/v1/users/account-deletion-wipes/run',
        '/v1/users/recurring-voice-privacy/sweep',
        '/v2/app-review-config/sweep',
        '/v2/audio-merge-jobs/run',
        '/v2/batch-census/run',
        '/v2/batch-pipeline/provider-stt/run',
        '/v2/batch-pipeline/pull',
        '/v2/batch-pipeline/recover-quarantine',
        '/v2/candidate-integrations/sweep',
        '/v2/cap-hold-recovery/sweep',
        '/v2/dream-agent/canary',
        '/v2/dream-agent/sweep',
        '/v2/enrichment/run',
        '/v2/enrichment/sweep',
        '/v2/error-class-alerts/sweep',
        '/v2/internal/play-billing/reconcile',
        '/v2/internal/superwall/first-report',
        '/v2/summary-auto-retry/sweep',
        '/v2/sync-jobs/run',
    }
)


class TypedAnswer(NamedTuple):
    http: HTTPException
    log: str | None = None
    task_retry: bool = False  # A queue target answers the worker retry shape instead.
    settles_upload: bool = False


def typed_answer(method: str, path: str, error: BaseException) -> TypedAnswer | None:
    """What ``method path`` answers for ``error``, or ``None`` when it is not an expected failure."""

    if isinstance(error, TranscriptRetirementQueueFull):
        status, detail = TRANSCRIPT_EDIT_HTTP_ERRORS['correction_limit']
        return TypedAnswer(HTTPException(status, detail=detail))
    if isinstance(error, ConversationMarkersUnavailable):
        return TypedAnswer(_unavailable('Conversation temporarily unavailable'), 'conversation check unavailable')
    if isinstance(error, _GATE_ERRORS) or is_contention(error):
        busy = account_busy_response(method, path, error)
        return TypedAnswer(busy, 'account write busy', settles_upload=True)
    if isinstance(error, _BUDGET_ERRORS):
        if isinstance(error, ListReadBudgetExhausted) and error.reason != 'deadline':
            return TypedAnswer(_unavailable(), 'read allowance spent', task_retry=True, settles_upload=True)
        expired = HTTPException(504, detail=REQUEST_DEADLINE_DETAIL)
        return TypedAnswer(expired, 'request deadline spent', task_retry=True)
    if is_firestore_transient(error):
        return TypedAnswer(_unavailable(), 'Firestore unavailable', task_retry=True, settles_upload=True)
    return None


async def _typed_error(request: Request, error: Exception) -> Response:
    path = getattr(request.scope.get('route'), 'path', '')
    answer = typed_answer(request.method, path, error)
    if answer is None:
        raise error
    if answer.log:
        logger.warning('%s: %s %s %s', answer.log, request.method, path, type(error).__name__)
    if answer.task_retry and request.method == 'POST' and path in _FIRESTORE_TASK_PATHS:
        return retry_response(RetryReason.DEPENDENCY_WARMING)
    response = await http_exception_handler(request, answer.http)
    # The upload route wrapper has already exited, so it cannot see this answer.
    return settle_upload_refusal(request, path, response) if answer.settles_upload else response


def _swallowed(error: HTTPException) -> BaseException | None:
    """The typed error a route's catch-all turned into its own 500 or 409."""

    if error.status_code == 500:
        for cause in _chain(error):
            if isinstance(cause, (*_GATE_ERRORS, ConversationMarkersUnavailable)) or is_contention(cause):
                return cause
        # Only what the route caught: a bug in code handling a spent budget is still a 500.
        caught = error.__cause__ or error.__context__
        return caught if isinstance(caught, _BUDGET_ERRORS) else None
    # The routes answer 409 for every ValueError; the cause tells a full history from a stale speaker.
    if error.status_code == 409:
        return next((cause for cause in _chain(error) if isinstance(cause, TranscriptRetirementQueueFull)), None)
    return None


async def _http_error(request: Request, error: Exception) -> Response:
    assert isinstance(error, HTTPException)
    cause = _swallowed(error)
    if isinstance(cause, Exception):
        return await _typed_error(request, cause)
    return await http_exception_handler(request, error)


def register_account_gate_handlers(app: FastAPI) -> None:
    for error_type in (
        *_GATE_ERRORS,
        *_BUDGET_ERRORS,
        *FIRESTORE_TRANSIENT_ERRORS,
        FirestoreContentionExhausted,
        Aborted,
        TranscriptRetirementQueueFull,
        ConversationMarkersUnavailable,
        # The raw SDK reports an exhausted or expired transaction as these.
        ValueError,
        InvalidArgument,
    ):
        app.add_exception_handler(error_type, _typed_error)
    app.add_exception_handler(HTTPException, _http_error)

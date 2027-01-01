"""The one mapping from account-gate and transaction-contention errors to HTTP (SCA-6490).

Registered once on the app, so a new route cannot answer 500 for them. Nothing was
written when they are raised before a commit; the client retries. An owner edit refused
because the transcript's edit history is full is mapped here too, for every route, and so is a
conversation whose deletion marker could not be read.
"""

import logging
from typing import Iterator

from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from google.api_core.exceptions import Aborted, InvalidArgument
from starlette.exceptions import HTTPException

from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_transaction_retry import FirestoreContentionExhausted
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
from utils.workers.retry import retry_response

logger = logging.getLogger(__name__)

_GATE_ERRORS = (
    DestructiveGateTakeover,
    DestructiveOperationInProgress,
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
)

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
    return HTTPException(503, detail='Service temporarily unavailable', headers={'Retry-After': '2'})


async def _busy(request: Request, error: BaseException) -> Response:
    path = getattr(request.scope.get('route'), 'path', '')
    logger.warning('account write busy: %s %s %s', request.method, path, type(error).__name__)
    response = await http_exception_handler(request, account_busy_response(request.method, path, error))
    # The upload route wrapper has already exited, so it cannot see this answer.
    return settle_upload_refusal(request, path, response)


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


async def _firestore_unavailable(request: Request, error: Exception) -> Response:
    if not is_firestore_transient(error):
        raise error
    path = getattr(request.scope.get('route'), 'path', '')
    logger.warning('Firestore unavailable: %s %s %s', request.method, path, type(error).__name__)
    if request.method == 'POST' and path in _FIRESTORE_TASK_PATHS:
        return retry_response(RetryReason.DEPENDENCY_WARMING)
    unavailable = HTTPException(503, detail='Service temporarily unavailable', headers={'Retry-After': '2'})
    return settle_upload_refusal(request, path, await http_exception_handler(request, unavailable))


async def _contention_or_reraise(request: Request, error: Exception) -> Response:
    if not is_contention(error):
        raise error
    return await _busy(request, error)


async def _edit_history_full(request: Request, _error: Exception) -> Response:
    status, detail = TRANSCRIPT_EDIT_HTTP_ERRORS['correction_limit']
    return await http_exception_handler(request, HTTPException(status, detail=detail))


async def _deletion_unknown(request: Request, error: BaseException) -> Response:
    path = getattr(request.scope.get('route'), 'path', '')
    logger.warning('conversation check unavailable: %s %s %s', request.method, path, type(error).__name__)
    unavailable = HTTPException(503, detail='Conversation temporarily unavailable', headers={'Retry-After': '2'})
    return await http_exception_handler(request, unavailable)


async def _http_error(request: Request, error: Exception) -> Response:
    assert isinstance(error, HTTPException)
    # A route's catch-all turns these into its own 500; the cause still says "retry".
    if error.status_code == 500:
        for cause in _chain(error):
            if isinstance(cause, _GATE_ERRORS) or is_contention(cause):
                return await _busy(request, cause)
            if isinstance(cause, ConversationMarkersUnavailable):
                return await _deletion_unknown(request, cause)
    # The routes answer 409 for every ValueError; the cause tells a full history from a stale speaker.
    if error.status_code == 409 and any(isinstance(cause, TranscriptRetirementQueueFull) for cause in _chain(error)):
        return await _edit_history_full(request, error)
    return await http_exception_handler(request, error)


def register_account_gate_handlers(app: FastAPI) -> None:
    for transient in FIRESTORE_TRANSIENT_ERRORS:
        app.add_exception_handler(transient, _firestore_unavailable)
    for error_type in (*_GATE_ERRORS, FirestoreContentionExhausted, Aborted):
        app.add_exception_handler(error_type, _busy)
    app.add_exception_handler(TranscriptRetirementQueueFull, _edit_history_full)
    app.add_exception_handler(ConversationMarkersUnavailable, _deletion_unknown)
    # The raw SDK reports an exhausted or expired transaction as these.
    app.add_exception_handler(ValueError, _contention_or_reraise)
    app.add_exception_handler(InvalidArgument, _contention_or_reraise)
    app.add_exception_handler(HTTPException, _http_error)

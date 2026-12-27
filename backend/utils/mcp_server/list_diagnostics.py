"""Aggregate diagnostics for REST conversation list failures, including dependency rejections."""

import json
import sys
import time

from fastapi import Request
from google.api_core.exceptions import DeadlineExceeded

from database.conversation_markers import ConversationMarkersUnavailable, MarkerReadUnavailable, PartialMarkerCheck
from database.transcript_multipart import MultipartReadExpired
from utils.conversations.media_disclosure import SourceBatchReadUnavailable
from utils.other.list_budget import REQUEST_STARTED_MONOTONIC_STATE_KEY, ListReadBudgetExhausted


def _failure_fields(error: BaseException | None) -> dict:
    # Follow only explicit causes, as the external list counter does. Never infer an RPC from latency.
    operation, reason, checked = 'unknown', 'unknown', None
    for _ in range(8):
        if error is None:
            break
        if isinstance(error, MarkerReadUnavailable):
            operation = {
                'probe': 'marker_probe',
                'query': 'marker_query',
                'batch_get': 'marker_batch_get',
            }.get(error.operation, 'marker_unknown')
            checked = len(error.checked) if isinstance(error, PartialMarkerCheck) else 0
        elif isinstance(error, SourceBatchReadUnavailable):
            operation = 'source_batch_get'
        elif isinstance(error, ConversationMarkersUnavailable):
            operation = 'visibility'
        elif isinstance(error, MultipartReadExpired):
            operation = 'multipart'
        elif isinstance(error, ListReadBudgetExhausted):
            reason = {'documents': 'budget_documents', 'deadline': 'budget_deadline'}.get(
                error.reason, 'budget_unknown'
            )
            break
        elif isinstance(error, DeadlineExceeded):
            reason = 'firestore_deadline'
        elif isinstance(error, TimeoutError):
            reason = 'timeout'
        error = error.__cause__
    return {'operation': operation, 'reason': reason, 'checked_before_failure': checked}


def _page_shape(request: Request) -> dict:
    # A dependency can reject the request before FastAPI validates query parameters.
    params = request.query_params
    limit = params.get('limit', '100')
    offset = params.get('offset')
    if 'cursor' in params:
        paging = 'cursor'
    elif offset is None:
        paging = 'first'
    elif offset.isascii() and offset.isdecimal():
        paging = 'offset' if offset.strip('0') else 'offset_zero'
    else:
        paging = 'unknown'
    transcript = params.get('include_transcript', 'false').lower()
    return {
        'limit': int(limit) if len(limit) <= 4 and limit.isascii() and limit.isdecimal() else None,
        'paging': paging,
        'transcript': {'true': True, '1': True, 'false': False, '0': False}.get(transcript),
    }


def record_conversation_list_failure(request: Request, error: BaseException) -> None:
    """Write one structured warning to stdout. The service samples plain text logs."""
    started = getattr(request.state, REQUEST_STARTED_MONOTONIC_STATE_KEY, None)
    event = {
        'event': 'mcp_conversation_list_503',
        'severity': 'WARNING',
        'handler_entered': getattr(request.state, 'mcp_list_entered', False),
        'elapsed_ms': round((time.monotonic() - started) * 1000) if started is not None else None,
        **_page_shape(request),
        **_failure_fields(error),
    }
    try:
        sys.stdout.write(json.dumps(event, separators=(',', ':')) + '\n')
        sys.stdout.flush()
    except (OSError, ValueError):
        pass  # A failed or closed log sink must preserve the retryable HTTP response.

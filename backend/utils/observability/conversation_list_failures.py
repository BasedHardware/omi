"""Structured conversation list diagnostics. Never include request or exception text."""

import json
import sys
import time

from fastapi import Request
from google.api_core.exceptions import DeadlineExceeded

from database.conversation_markers import ConversationMarkersUnavailable, MarkerReadUnavailable, PartialMarkerCheck
from database.transcript_multipart import MultipartReadExpired
from utils.other.list_budget import REQUEST_STARTED_MONOTONIC_STATE_KEY, ListReadBudget, ListReadBudgetExhausted


def failure_fields(error: BaseException | None) -> dict:
    # Follow explicit causes through HTTP and tool wrappers, like the external list counter.
    operation = reason = 'unknown'
    attempt = checked = first_timeout = None
    disclosure = False
    for _ in range(8):
        if error is None:
            break
        if isinstance(error, MarkerReadUnavailable) and attempt is None:
            operation = {
                'probe': 'marker_probe',
                'query': 'marker_query',
                'batch_get': 'marker_batch_get',
            }.get(error.operation, 'marker_unknown')
            attempt = error.attempt
            first_timeout = error.first_timeout_operation
            checked = len(error.checked) if isinstance(error, PartialMarkerCheck) else 0
            disclosure = error.in_disclosure
        elif isinstance(error, ConversationMarkersUnavailable) and operation == 'unknown':
            operation = 'source_batch_get' if error.operation == 'source_batch_get' else 'visibility'
        elif isinstance(error, MultipartReadExpired):
            operation = 'multipart'
        elif isinstance(error, ListReadBudgetExhausted):
            reason = {'deadline': 'budget_deadline', 'documents': 'budget_documents'}.get(error.reason, 'budget_other')
        elif isinstance(error, DeadlineExceeded):
            reason = 'firestore_deadline'
            break
        elif isinstance(error, TimeoutError):
            reason = 'timeout'
        error = error.__cause__
    return {
        'operation': operation,
        'reason': reason,
        'marker_attempt': attempt,
        'first_marker_timeout': first_timeout,
        'checked_before_failure': checked,
        'disclosure_markers': disclosure,
    }


def page_shape(request: Request, default_limit: int) -> dict:
    # Dependencies can fail before query validation. Only retain bounded, typed values.
    params = request.query_params
    limit = params.get('limit', str(default_limit))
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


def record_developer_list_failure(request: Request, error: BaseException) -> None:
    _record_list_failure(
        request,
        error,
        default_limit=25,
        event='developer_conversation_list_503',
        stage=getattr(request.state, 'developer_list_stage', 'dependency'),
        # A truncated scan can consume the original SDK error before the route raises budget exhaustion.
        budget_rpc_deadline=getattr(request.state, 'developer_list_deadline', None),
    )


def _seconds_bucket(seconds: float) -> str:
    for upper in (0.1, 1, 2, 4, 6, 6.5, 7, 12, 20, 22):
        if seconds <= upper:
            return f'le_{upper}'
    return 'gt_22'


def record_mcp_source_read(size: int, attempt: int, remaining: float, budget: ListReadBudget, outcome: str) -> None:
    _write_event(
        {
            'event': 'mcp_conversation_source_batch',
            'severity': 'INFO' if outcome == 'ok' else 'WARNING',
            'outcome': outcome,
            'pairs_le': next(bound for bound in (1, 10, 25, 50, 100) if size <= bound),
            'attempt': attempt,
            'remaining_s': _seconds_bucket(remaining),
            'scan_s': _seconds_bucket(budget.list_scan_ns / 1e9),
        }
    )


def observe_mcp_page(budget: ListReadBudget, has_rows: bool, advances: bool) -> None:
    # A successful marker group alone establishes neither disclosure nor a
    # cursor. Only observe what the normal response path actually assembled.
    if not has_rows:
        budget.first_resumable_prefix_s = 'unavailable' if budget.truncated else 'empty'
    elif advances:
        budget.first_resumable_prefix_s = budget.elapsed_seconds
    else:
        budget.first_resumable_prefix_s = 'unavailable'


def _stage_fields(request: Request, budget: ListReadBudget | None) -> dict:
    stamped = getattr(request.state, REQUEST_STARTED_MONOTONIC_STATE_KEY, None) is not None

    def stage(value: float | str) -> str:
        if isinstance(value, str):
            return value if value in ('empty', 'failed', 'unreached') else 'unavailable'
        return _seconds_bucket(value) if stamped else 'unavailable'

    return {
        'first_candidate_s': stage(budget.first_candidate_s) if budget else 'unreached',
        'first_primary_group_s': stage(budget.first_primary_group_s) if budget else 'unreached',
        'first_resumable_prefix_s': stage(budget.first_resumable_prefix_s) if budget else 'unreached',
    }


def record_mcp_list_page(request: Request, budget: ListReadBudget) -> None:
    shape = page_shape(request, 100)
    if shape['limit'] not in (3, 10, 25, 50, 100, 200, 1000):
        shape['limit'] = 'other'
    _write_event(
        {
            'event': 'mcp_conversation_list_page',
            'severity': 'INFO',
            'truncated': budget.truncated,
            'elapsed_s': (
                _seconds_bucket(budget.elapsed_seconds)
                if getattr(request.state, REQUEST_STARTED_MONOTONIC_STATE_KEY, None) is not None
                else 'unavailable'
            ),
            **_stage_fields(request, budget),
            'scan_s': _seconds_bucket(budget.list_scan_ns / 1e9),
            **shape,
        }
    )


def record_mcp_list_failure(request: Request, error: BaseException) -> None:
    budget = getattr(request.state, 'mcp_list_budget', None)
    _record_list_failure(
        request,
        error,
        default_limit=100,
        event='mcp_conversation_list_503',
        scan_s=_seconds_bucket(budget.list_scan_ns / 1e9) if budget is not None else None,
        handler_entered=getattr(request.state, 'mcp_list_entered', False),
        **_stage_fields(request, budget),
    )


def _record_list_failure(request: Request, error: BaseException, *, default_limit: int, **fields) -> None:
    """Emit one structured event even for dependency failures. Plain text logs are sampled."""
    started = getattr(request.state, REQUEST_STARTED_MONOTONIC_STATE_KEY, None)
    event = {
        **fields,
        'severity': 'WARNING',
        'elapsed_ms': round((time.monotonic() - started) * 1000) if started is not None else None,
        **page_shape(request, default_limit=default_limit),
        **failure_fields(error),
    }
    if event.get('first_resumable_prefix_s') == 'unreached' and (
        event['disclosure_markers'] or event['operation'] == 'source_batch_get'
    ):
        event['first_resumable_prefix_s'] = 'failed'
    _write_event(event)


def _write_event(event: dict) -> None:
    try:
        sys.stdout.write(json.dumps(event, separators=(',', ':')) + '\n')
        sys.stdout.flush()
    except (OSError, ValueError):
        pass  # A closed log sink must preserve the original HTTP response.

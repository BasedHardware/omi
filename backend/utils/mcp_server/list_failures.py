"""One bounded cause per failed or partially verified get_conversations page."""

import logging

from google.api_core.exceptions import DeadlineExceeded, GoogleAPICallError, RetryError
from prometheus_client import Counter

from database import conversation_markers, transcript_multipart
from utils.mcp_server.errors import ToolExecutionError
from utils.metric_collectors import reuse_or_create
from utils.other.list_budget import ListReadBudgetExhausted

logger = logging.getLogger(__name__)

FAILURES = reuse_or_create(
    Counter,
    'omi_mcp_get_conversations_read_failures_total',
    'Hosted conversation list reads that failed or returned a partial page, by final failure',
    ['outcome', 'reason'],
)
for _outcome in ('error', 'partial'):
    for _reason_label in (
        'deadline',
        'budget',
        'rpc_timeout',
        'multipart',
        'marker_read',
        'visibility_read',
        'missing_key',
        'rpc',
        'transcript',
        'other',
    ):
        FAILURES.labels(_outcome, _reason_label)


def _reason(error: BaseException) -> str:
    # Follow explicit wrappers only. Never derive a label from message text or a class name.
    reason = 'other'
    for _ in range(8):
        if isinstance(error, ListReadBudgetExhausted):
            return 'deadline' if error.reason == 'deadline' else 'budget'
        if isinstance(error, (DeadlineExceeded, TimeoutError)):
            return 'rpc_timeout'
        if isinstance(error, transcript_multipart.InvalidMultipartTranscript):
            return 'multipart'
        if isinstance(error, conversation_markers.MarkerReadUnavailable):
            reason = 'marker_read'
        elif isinstance(error, conversation_markers.ConversationMarkersUnavailable) and reason == 'other':
            reason = 'visibility_read'
        elif isinstance(error, KeyError):
            return 'missing_key'
        elif isinstance(error, (GoogleAPICallError, RetryError)) and reason == 'other':
            reason = 'rpc'
        if error.__cause__ is None:
            if isinstance(error, ToolExecutionError) and error.code == -32603 and error.http_status == 503:
                return 'transcript'
            break
        error = error.__cause__
    return reason


def observe(error: BaseException, *, partial: bool = False) -> None:
    try:
        FAILURES.labels('partial' if partial else 'error', _reason(error)).inc()
    except Exception:
        logger.warning('MCP conversation list failure metric unavailable')

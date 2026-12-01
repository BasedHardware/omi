"""Attribute final backend-sync responses without recording request data."""

from contextvars import ContextVar
from dataclasses import dataclass
import logging
import re
from typing import Literal

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from omi_logging import trace_context

logger = logging.getLogger(__name__)

_UPLOAD = '/v2/sync-local-files'
_RECONCILE = '/v1/conversations-v3/reconcile'
_CLOUD_TRACE = re.compile(rb'([0-9a-fA-F]{32})(?:/[0-9]{1,20}(?:;o=[01])?)?')
_METHODS = frozenset({'GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'})
_PHASES = frozenset(
    {
        'upload',
        'intake',
        'custody',
        'receipt_read',
        'ownership_fence',
        'authorization',
        'record_routing',
        'route_selection',
        'artifact_setup',
        'sample_decode',
        'decode',
        'language_probe',
        'freeze_audio',
        'stage_audio',
        'admit',
        'wake',
        'status_read',
        'reconcile',
        'summary',
    }
)
Reason = Literal[
    'custody_unavailable',
    'exception',
    'firestore_contention',
    'invalid_input',
    'language_probe_denied',
    'owner_busy',
    'persistence_fenced',
    'provider_retry',
    'upstream_http',
]


@dataclass
class _RequestFailure:
    phase: str | None = None
    outcome: tuple[int, Reason] | None = None
    designed_upload_refusal: bool = False
    deadline_phase: tuple[str | None] | None = None


_request_failure: ContextVar[_RequestFailure | None] = ContextVar('sync_request_failure', default=None)


def set_sync_failure_phase(phase: str) -> None:
    failure = _request_failure.get()
    if failure is not None:
        failure.phase = phase if phase in _PHASES else None
        failure.outcome = None


def mark_sync_failure(status: int, reason: Reason) -> None:
    failure = _request_failure.get()
    if failure is not None:
        failure.outcome = (status, reason)


def mark_sync_deadline() -> None:
    failure = _request_failure.get()
    if failure is not None:
        # The handler can still unwind or advance after the timeout wins.
        failure.deadline_phase = (failure.phase,)


def mark_sync_designed_upload_refusal() -> None:
    # Called only after the existing refusal wrapper verifies the exact handler outcome.
    failure = _request_failure.get()
    if failure is not None:
        failure.designed_upload_refusal = True


class SyncFinalFailureMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        failure = _RequestFailure()
        token = _request_failure.set(failure)
        response_started = False

        def record(status: int, fallback: str) -> None:
            method = scope['method'] if scope['method'] in _METHODS else 'OTHER'
            route = scope.get('route')
            # The path template comes from FastAPI's registered route, never the request URL.
            # A deadline can expire before routing, so recognize the two static paths as well.
            path = getattr(route, 'path', None)
            if not path:
                path = scope['path'] if scope['path'] in (_UPLOAD, _RECONCILE) else 'unmatched'
            if method == 'POST' and path == _UPLOAD and status == 503 and failure.designed_upload_refusal:
                return
            deadline = failure.deadline_phase if status == 504 else None
            phase = (deadline[0] if deadline else failure.phase) or {_UPLOAD: 'upload', _RECONCILE: 'reconcile'}.get(
                path, 'request'
            )
            reason = failure.outcome[1] if failure.outcome and failure.outcome[0] == status else fallback
            if deadline:
                reason = 'deadline'
            headers = dict(scope.get('headers', ()))
            # Cloud Run request logs use the cloud header. Prefer its trace ID
            # when both tracing protocols are present.
            cloud = _CLOUD_TRACE.fullmatch(headers.get(b'x-cloud-trace-context', b''))
            trace = trace_context(headers)
            trace_id = trace[0] if trace else '-'
            if cloud and int(cloud[1], 16):
                trace_id = cloud[1].decode('ascii').lower()
            logger.warning(
                'event=sync_final_5xx method=%s route=%s phase=%s reason=%s status=%d trace=%s',
                method,
                path,
                phase,
                reason,
                status,
                trace_id,
            )

        async def observed_send(message: Message) -> None:
            nonlocal response_started
            first_start = message['type'] == 'http.response.start' and not response_started
            if first_start:
                response_started = True
            await send(message)
            if first_start and 500 <= message['status'] < 600:
                record(message['status'], 'server_response')

        try:
            await self.app(scope, receive, observed_send)
        except Exception:
            if not response_started:
                # FastAPI's outer ServerErrorMiddleware emits the 500 for a pre-response exception.
                record(500, 'unhandled_exception')
            raise
        finally:
            _request_failure.reset(token)

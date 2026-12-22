"""Per-process cap on in-flight HTTP requests, refused before the body is read.

Cloud Run enforces this as container concurrency; a GKE pod has no such cap. Off
unless HTTP_MAX_IN_FLIGHT is a positive integer (only the backend-sync chart sets it).
A refusal is a 503 with Retry-After, which upload clients already retry while
keeping their local audio.
"""

import os
from typing import Any

from prometheus_client import Counter
from starlette.responses import JSONResponse

_EXEMPT_PATHS = frozenset({'/v1/health', '/v1/ready', '/metrics'})
_REFUSED = Counter('omi_http_admission_refused_total', 'Requests refused because the process was at its in-flight cap')


def max_in_flight() -> int:
    raw = os.environ.get('HTTP_MAX_IN_FLIGHT', '').strip()
    if not raw:
        return 0
    limit = int(raw)  # A typo must fail startup, not silently remove the cap.
    if limit < 0:
        raise ValueError('HTTP_MAX_IN_FLIGHT must not be negative')
    return limit


class AdmissionGateMiddleware:
    """Pure ASGI: a refused request never calls ``receive``, so nothing is buffered."""

    def __init__(self, app: Any, limit: int) -> None:
        self.app = app
        self.limit = limit
        self.in_flight = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope['type'] != 'http' or scope.get('path') in _EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return
        # One event loop: no await between the check and the increment.
        if self.in_flight >= self.limit:
            _REFUSED.inc()
            refusal = JSONResponse(status_code=503, content={'detail': 'Server busy'}, headers={'Retry-After': '30'})
            await refusal(scope, receive, send)
            return
        self.in_flight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.in_flight -= 1

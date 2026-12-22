"""Measure Pusher HTTP responses and the HTTP handshake for Listen upgrades."""

import time
from typing import Any, Awaitable, Callable

from prometheus_client import Counter, Histogram

# Pusher's service-to-service traffic bypasses the internal HTTP load balancer.
OMI_PUSHER_HTTP_REQUESTS_TOTAL = Counter(
    'omi_pusher_http_requests_total',
    'Pusher application HTTP responses and upgrade handshakes by status class',
    ['status_class'],
)
for _status_class in ('1xx', '2xx', '3xx', '4xx', '5xx'):
    OMI_PUSHER_HTTP_REQUESTS_TOTAL.labels(status_class=_status_class)

OMI_PUSHER_HTTP_RESPONSE_SECONDS = Histogram(
    'omi_pusher_http_response_seconds',
    'Pusher time to successful HTTP response headers or WebSocket upgrade',
    buckets=(0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.15, 0.25, 0.5, 1, 2, 5, 10, 30),
)


OPERATIONAL_PATHS = {'/health', '/ready', '/metrics', '/__internal/drain'}


class PusherHTTPMetricsMiddleware:
    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        if scope['type'] not in {'http', 'websocket'} or scope.get('path') in OPERATIONAL_PATHS:
            await self.app(scope, receive, send)
            return

        started = time.monotonic()
        recorded = False

        def record(status: int) -> None:
            nonlocal recorded
            recorded = True
            OMI_PUSHER_HTTP_REQUESTS_TOTAL.labels(status_class=f'{status // 100}xx').inc()
            if 100 <= status < 400:
                OMI_PUSHER_HTTP_RESPONSE_SECONDS.observe(time.monotonic() - started)

        async def send_with_metrics(message: dict[str, Any]) -> None:
            await send(message)
            if recorded:
                return
            event = message['type']
            if event in {'http.response.start', 'websocket.http.response.start'}:
                record(message['status'])
            elif event == 'websocket.accept':
                record(101)
            elif event == 'websocket.close':
                # Uvicorn sends HTTP 403 for a close before an upgrade.
                record(403)

        try:
            await self.app(scope, receive, send_with_metrics)
        except Exception:
            if not recorded:
                record(500)
            raise

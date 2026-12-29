"""Per-route request rate, latency and in-flight count for the diarizer apps.

The live embedding service (prod-omi-diarizer, HOSTED_SPEAKER_EMBEDDING_API_URL for
listen, pusher and parakeet) had no request metric of its own. Its HPA read a
load-balancer histogram that went missing when the Gateway replaced the ILB on
2026-12-06. These series measure the service from inside the pod, so they stay
present whatever fronts it, and they are the baseline for serving live embedding
and the batch final pass from one T4 pool (SCA-6057, L-2 Phase 1).

Only the fixed routes below get labels, so cardinality stays bounded. /health and
/metrics are not counted.
"""

import time

from prometheus_client import Counter, Gauge, Histogram

ROUTES = ('/v1/embedding', '/v2/embedding', '/v1/diarization', '/v2/diarization')

REQUESTS = Counter(
    'omi_diarizer_requests_total',
    'Diarizer requests by route and HTTP status class',
    ['route', 'code'],
)
LATENCY = Histogram(
    'omi_diarizer_request_duration_seconds',
    'Server time from request start to response end, upload included',
    ['route'],
    # 0.15 is the live embedding p95 gate (SCA-5987): the share above it is exact, not interpolated.
    buckets=(0.025, 0.05, 0.1, 0.15, 0.2, 0.3, 0.5, 0.75, 1, 2, 5, 10, 30, 60, 120, 300, 900),
)
INFLIGHT = Gauge('omi_diarizer_inflight_requests', 'Diarizer requests currently being served', ['route'])

# Export every route at zero from the first scrape, so rate() and absence checks
# distinguish "no traffic" from "no target".
for _route in ROUTES:
    INFLIGHT.labels(_route)
    LATENCY.labels(_route)
    for _code in ('2xx', '4xx', '5xx'):
        REQUESTS.labels(_route, _code)


def status_class(status: int) -> str:
    return f'{status // 100}xx'


class RequestMetricsMiddleware:
    """Pure ASGI middleware; it never buffers or reads the body."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        route = scope.get('path') if scope.get('type') == 'http' else None
        if route not in ROUTES:
            await self.app(scope, receive, send)
            return
        status = {'code': 500}

        async def send_with_status(message):
            if message['type'] == 'http.response.start':
                status['code'] = message['status']
            await send(message)

        gauge = INFLIGHT.labels(route)
        gauge.inc()
        started = time.perf_counter()
        try:
            await self.app(scope, receive, send_with_status)
        finally:
            gauge.dec()
            LATENCY.labels(route).observe(time.perf_counter() - started)
            REQUESTS.labels(route, status_class(status['code'])).inc()

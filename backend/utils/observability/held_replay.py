"""Attribute held WAV downloads to releases without collecting job or device IDs."""

from prometheus_client import Counter
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_PREFIX = '/v2/sync-local-files/held-audio/'
# First build containing a118b9d6 and the store build in the first 24-hour readback.
_RELEASES = {'ios': (1868, 1870), 'android': (1869, 1877)}
DOWNLOADS = Counter(
    'omi_held_replay_downloads_total',
    'Completed HTTP 200 held audio downloads',
    ['platform', 'build_band'],
)
BODY_BYTES = Counter(
    'omi_held_replay_download_bytes_total',
    'Completed HTTP 200 held audio response body bytes after content encoding',
    ['platform', 'build_band'],
)


def _cohort(headers: Headers) -> tuple[str, str]:
    platform = headers.get('x-app-platform', '').lower()
    if platform not in _RELEASES:
        return 'unknown', 'unknown'
    raw = headers.get('x-app-build')
    if raw is None:
        # Older Flutter requests carry version+build. A version alone is insufficient.
        raw = headers.get('x-app-version', '').partition('+')[2]
    if not (0 < len(raw) <= 10 and raw.isascii() and raw.isdecimal()):
        return platform, 'unknown'
    first, store = _RELEASES[platform]
    build = int(raw)
    if build == 0:
        return platform, 'unknown'
    if build < first:
        return platform, 'legacy'
    if build == store:
        return platform, str(store)
    return platform, 'backoff_capable'


class HeldReplayMetricsMiddleware:
    """Measure only completed sends outside gzip. Never buffer audio or change admission."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope['type'] != 'http'
            or scope['method'] != 'GET'
            or not scope['path'].startswith(_PREFIX)
            or not scope['path'].endswith('/audio')
        ):
            await self.app(scope, receive, send)
            return

        success = False
        size = 0

        async def measured_send(message: Message) -> None:
            nonlocal success, size
            await send(message)
            if message['type'] == 'http.response.start':
                success = message['status'] == 200
            elif success and message['type'] == 'http.response.body':
                size += len(message.get('body', b''))
                if not message.get('more_body', False):
                    labels = _cohort(Headers(scope=scope))
                    DOWNLOADS.labels(*labels).inc()
                    BODY_BYTES.labels(*labels).inc(size)

        await self.app(scope, receive, measured_send)

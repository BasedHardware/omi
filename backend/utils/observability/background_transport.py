"""Bounded aggregate telemetry for background Omi pendant sockets."""

import time

from prometheus_client import Counter, Histogram

_CONNECTED = Counter(
    'omi_listen_pendant_background_connected_seconds_total',
    'Reported background pendant socket seconds by mobile platform and server policy',
    ['client_platform', 'mode'],
)
_SERVER_CLOSES = Counter(
    'omi_listen_pendant_background_closes_total',
    'Omi pendant listen sockets closed while the last reported state was background',
    ['client_platform', 'outcome'],
)
_EXPOSURE = Counter(
    'omi_listen_client_background_capture_seconds_total',
    'Observed Flutter pendant capture callback seconds reported over listen',
    ['client_platform', 'socket_state'],
)
_GAP = Histogram(
    'omi_listen_client_background_reconnect_gap_seconds',
    'Time from a background pendant socket close to republishing the socket for the same recording',
    ['client_platform'],
    buckets=(1, 5, 15, 30, 60, 120, 300, 900, 3600, 14400),
)
_MAX_MS = 14_400_000


def _platform(host):
    if getattr(getattr(host, 'request', None), 'source', None) != 'omi':
        return None
    platform = getattr(getattr(host, 'client_device_context', None), 'platform', None)
    return platform if platform in ('ios', 'android') else None


def record_teardown(host, *, ended_at):
    platform = _platform(host)
    tracker = getattr(host.state, 'realtime_demand', None)
    if platform is None or tracker is None:
        return
    seconds = tracker.totals(ended_at=ended_at)['background']
    if seconds > 0:
        watched = getattr(getattr(host, 'receiver', None), 'watched_stream', None)
        batch_only = getattr(host, 'server_batch_only', False) is True and not getattr(watched, 'ever_opened', False)
        _CONNECTED.labels(platform, 'server_batch_only' if batch_only else 'other').inc(seconds)
    if tracker.in_background:
        code = getattr(host.state, 'ws_close_code', None)
        if getattr(host.state, 'ws_close_initiator', None) is None:
            code = getattr(host.state, 'close_code', code)
        outcome = 'abnormal' if code in (1006, 1011) else 'other'
        _SERVER_CLOSES.labels(platform, outcome).inc()


def _milliseconds(value):
    return type(value) is int and 0 <= value <= _MAX_MS


def observe_client_report(receiver, payload):
    platform = _platform(receiver.host)
    if platform is None:
        return
    connected, disconnected, gap = (payload.get(key) for key in ('connected_ms', 'disconnected_ms', 'gap_ms'))
    if not (_milliseconds(connected) and _milliseconds(disconnected)) or (gap is not None and not _milliseconds(gap)):
        return
    now = time.monotonic()
    if now - getattr(receiver, '_background_transport_reported_at', float('-inf')) < 30:
        return
    receiver._background_transport_reported_at = now
    _EXPOSURE.labels(platform, 'connected').inc(connected / 1000)
    _EXPOSURE.labels(platform, 'disconnected').inc(disconnected / 1000)
    if gap is not None:
        _GAP.labels(platform).observe(gap / 1000)

"""Pusher HTTP telemetry keeps one bounded status-class denominator."""

import asyncio
from pathlib import Path

import pytest

from utils.observability.pusher_http import (
    OMI_PUSHER_HTTP_REQUESTS_TOTAL,
    OMI_PUSHER_HTTP_RESPONSE_SECONDS,
    PusherHTTPMetricsMiddleware,
)


def _value(status_class: str) -> float:
    return OMI_PUSHER_HTTP_REQUESTS_TOTAL.labels(status_class=status_class)._value.get()


def _invoke(app, *, scope_type: str = 'http', path: str = '/v1/trigger/listen') -> list[dict]:
    messages = []

    async def run() -> None:
        async def receive():
            return {'type': 'http.request'}

        async def send(message):
            messages.append(message)

        await PusherHTTPMetricsMiddleware(app)({'type': scope_type, 'path': path}, receive, send)

    asyncio.run(run())
    return messages


@pytest.mark.parametrize(('status', 'status_class'), [(200, '2xx'), (204, '2xx'), (404, '4xx'), (503, '5xx')])
def test_counts_each_http_response_once(status: int, status_class: str) -> None:
    before = _value(status_class)

    async def app(scope, receive, send):
        await send({'type': 'http.response.start', 'status': status, 'headers': []})
        await send({'type': 'http.response.body', 'body': b''})

    messages = _invoke(app)

    assert _value(status_class) == before + 1
    assert [message['type'] for message in messages] == ['http.response.start', 'http.response.body']


def test_unhandled_exception_counts_as_5xx_and_propagates() -> None:
    before = _value('5xx')

    async def app(scope, receive, send):
        raise RuntimeError('synthetic failure')

    with pytest.raises(RuntimeError, match='synthetic failure'):
        _invoke(app)

    assert _value('5xx') == before + 1


def test_websocket_upgrade_and_following_close_count_one_http_handshake() -> None:
    before = _value('1xx')
    denied_before = _value('4xx')
    latency_samples = OMI_PUSHER_HTTP_RESPONSE_SECONDS._sum.get()

    async def app(scope, receive, send):
        await send({'type': 'websocket.accept'})
        await send({'type': 'websocket.send', 'text': 'hello'})
        await send({'type': 'websocket.close'})

    _invoke(app, scope_type='websocket')

    assert _value('1xx') == before + 1
    assert _value('4xx') == denied_before
    assert OMI_PUSHER_HTTP_RESPONSE_SECONDS._sum.get() > latency_samples


@pytest.mark.parametrize(
    ('event', 'status_class'),
    [
        ({'type': 'websocket.close'}, '4xx'),
        ({'type': 'websocket.http.response.start', 'status': 503}, '5xx'),
    ],
)
def test_websocket_upgrade_denial_counts_http_status(event, status_class) -> None:
    before = _value(status_class)

    async def app(scope, receive, send):
        await send(event)

    _invoke(app, scope_type='websocket')

    assert _value(status_class) == before + 1


@pytest.mark.parametrize('path', ['/health', '/ready', '/metrics', '/__internal/drain'])
def test_probes_and_internal_maintenance_do_not_contribute_to_requests(path) -> None:
    before = _value('2xx')

    async def app(scope, receive, send):
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})

    assert _invoke(app, path=path)
    assert _value('2xx') == before


def test_only_the_five_bounded_status_classes_are_initialized() -> None:
    assert {
        sample.labels['status_class']
        for metric in OMI_PUSHER_HTTP_REQUESTS_TOTAL.collect()
        for sample in metric.samples
        if sample.name == 'omi_pusher_http_requests_total'
    } == {'1xx', '2xx', '3xx', '4xx', '5xx'}


def test_real_pusher_composition_installs_http_metrics() -> None:
    source = (Path(__file__).resolve().parents[2] / 'pusher' / 'main.py').read_text()
    assert 'app.add_middleware(PusherHTTPMetricsMiddleware)' in source

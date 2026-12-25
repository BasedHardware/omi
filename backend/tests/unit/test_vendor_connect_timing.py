"""Opening a connection to Modulate is timed and its failures are named, through the real httpx connection code."""

import asyncio
import json
import time
from types import SimpleNamespace

import httpcore
import httpx
import pytest

from utils.stt import connect_timing, modulate_batch, pre_recorded as stt
from utils.stt.connect_timing import CONNECT_SECONDS

BODY = json.dumps({'text': '', 'duration_ms': 120, 'utterances': []}).encode()
ANSWER = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % len(BODY) + BODY
OUTCOMES = ('ok', 'tcp_timeout', 'tcp_error', 'tls_timeout', 'tls_error')
TCP_SECONDS, TLS_SECONDS = 3, 6
CLOCK = SimpleNamespace(now=1000.0)


class Backend(httpcore.MockBackend):
    """A vendor that answers, or fails the TCP or the TLS step."""

    def __init__(self, tcp: Exception | None = None, tls: Exception | None = None):
        super().__init__([ANSWER, ANSWER])
        self.tcp, self.tls = tcp, tls

    def connect_tcp(self, *args, **kwargs):
        CLOCK.now += TCP_SECONDS
        if self.tcp:
            raise self.tcp
        stream = super().connect_tcp(*args, **kwargs)

        def start_tls(*a, **kw):
            CLOCK.now += TLS_SECONDS
            if self.tls:
                raise self.tls
            return stream

        stream.start_tls = start_tls
        return stream


class AsyncBackend(httpcore.AsyncMockBackend):
    def __init__(self, tcp: Exception | None = None, tls: Exception | None = None):
        super().__init__([ANSWER, ANSWER])
        self.tcp, self.tls = tcp, tls

    async def connect_tcp(self, *args, **kwargs):
        CLOCK.now += TCP_SECONDS
        if self.tcp:
            raise self.tcp
        stream = await super().connect_tcp(*args, **kwargs)

        async def start_tls(*a, **kw):
            CLOCK.now += TLS_SECONDS
            if self.tls:
                raise self.tls
            return stream

        stream.start_tls = start_tls
        return stream


def counts(what='_count'):
    return {
        outcome: sum(
            sample.value
            for metric in CONNECT_SECONDS.labels('modulate', outcome).collect()
            for sample in metric.samples
            if sample.name.endswith(what)
        )
        for outcome in OUTCOMES
    }


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-test-key')
    monkeypatch.setattr(connect_timing, 'time', SimpleNamespace(monotonic=lambda: CLOCK.now))


def through(pool):
    transport = httpx.HTTPTransport()
    transport._pool = pool  # pyright: ignore[reportPrivateUsage]
    return transport


def call_sync(monkeypatch, **failure):
    real = httpx.Client
    pool = httpcore.ConnectionPool(network_backend=Backend(**failure))
    monkeypatch.setattr(stt.httpx, 'Client', lambda **kwargs: real(transport=through(pool), **kwargs))
    return stt.modulate_prerecorded_from_bytes(b'wave', attempts=2)


def call_async(monkeypatch, times=1, **failure):
    async def run():
        transport = httpx.AsyncHTTPTransport()
        pool = httpcore.AsyncConnectionPool(network_backend=AsyncBackend(**failure))
        transport._pool = pool  # pyright: ignore[reportPrivateUsage]
        async with httpx.AsyncClient(transport=transport) as client:
            return [await modulate_batch.modulate_batch_async(b'wave', client=client) for _ in range(times)][0][0]

    return asyncio.run(run())


@pytest.mark.parametrize('call', [call_sync, call_async])
@pytest.mark.parametrize(
    'outcome, failure',
    [
        ('ok', {}),
        ('tcp_timeout', {'tcp': httpcore.ConnectTimeout()}),
        ('tcp_error', {'tcp': httpcore.ConnectError()}),
        ('tls_timeout', {'tls': httpcore.ConnectTimeout()}),
        ('tls_error', {'tls': httpcore.ConnectError()}),
    ],
)
def test_one_connection_is_timed_once_by_how_it_ended(monkeypatch, call, outcome, failure):
    before, seconds = counts(), counts('_sum')
    if failure:
        with pytest.raises(RuntimeError):
            call(monkeypatch, **failure)
    else:
        assert call(monkeypatch) == []
    assert counts() == {**before, outcome: before[outcome] + 1}
    took = TCP_SECONDS if outcome.startswith('tcp') else TCP_SECONDS + TLS_SECONDS
    assert counts('_sum') == {**seconds, outcome: seconds[outcome] + took}


def test_a_reused_connection_is_not_a_new_one(monkeypatch):
    before = counts()
    call_async(monkeypatch, times=2)
    assert counts() == {**before, 'ok': before['ok'] + 1}


def test_a_call_under_a_deadline_has_its_own_limit_and_is_not_timed(monkeypatch):
    before = counts()
    with stt.verification_stt_deadline(time.monotonic() + 60):
        assert call_sync(monkeypatch) == []
    assert counts() == before

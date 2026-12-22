"""Jittered WebSocket drain: readiness first, 20 s deregistration, spread closes.

Time is virtual: the coordinator's sleep advances a counter, so the 240 s window
runs instantly and every close is stamped with the second it would happen.
"""

from __future__ import annotations

import asyncio
import random
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.websockets import WebSocket, WebSocketState

import routers.other as other
import utils.ws_drain as ws_drain
from utils.stt.live_failure import send_live_stt_audio
from utils.stt.live_outcome import LiveLegOutcome
from utils.stt.recovery_state import LiveRecoveryController, RecoveryState
from utils.ws_drain import (
    DEREGISTER_SECONDS,
    LISTEN_DRAIN,
    LISTEN_DRAIN_JITTER_ENV,
    WsDrain,
    jitter_seconds,
)

ENV = 'TEST_WS_DRAIN_JITTER_SECONDS'


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)


def _drain(clock: _Clock, *, seed: int = 7) -> WsDrain:
    return WsDrain(ENV, 240.0, sleep=clock.sleep, uniform=random.Random(seed).uniform)


def _sockets(drain: WsDrain, clock: _Clock, count: int) -> tuple[dict[int, list[float]], list[object]]:
    closed: dict[int, list[float]] = {index: [] for index in range(count)}
    keys = []
    for index in range(count):

        async def close(index: int = index) -> None:
            closed[index].append(clock.now)

        keys.append(drain.register(close))
    return closed, keys


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    LISTEN_DRAIN.reset_for_test()
    yield
    LISTEN_DRAIN.reset_for_test()


async def test_readiness_flips_before_any_wait_and_closes_spread_after_deregistration():
    clock = _Clock()
    drain = _drain(clock)
    closed, _ = _sockets(drain, clock, 200)

    assert drain.draining is False
    task = drain.begin()
    # Readiness is the first effect: it is flipped before the task has run at all.
    assert drain.draining is True and clock.sleeps == []
    assert drain.begin() is task  # idempotent: preStop and a retry share one drain

    await task
    times = [stamps[0] for stamps in closed.values()]
    assert all(len(stamps) == 1 for stamps in closed.values())  # one close, so one reconnect, per socket
    assert clock.sleeps[0] == DEREGISTER_SECONDS
    assert min(times) >= DEREGISTER_SECONDS  # nothing closes before the NEG has deregistered
    assert max(times) <= DEREGISTER_SECONDS + 240.0  # everything is closed by the window end
    # Spread, not a herd: every 30 s slice of the window closes some sockets, none closes most.
    slices = [sum(1 for t in times if start <= t - DEREGISTER_SECONDS < start + 30) for start in range(0, 240, 30)]
    assert min(slices) > 0 and max(slices) < 200 * 0.25
    assert drain.open_sockets == 0


async def test_zero_jitter_is_the_legacy_path(monkeypatch):
    monkeypatch.setenv(ENV, '0')
    clock = _Clock()
    drain = _drain(clock)
    closed, _ = _sockets(drain, clock, 5)

    await drain.begin()
    assert drain.draining is True  # readiness still flips
    assert clock.sleeps == [DEREGISTER_SECONDS]
    assert all(stamps == [] for stamps in closed.values())  # uvicorn closes them at SIGTERM
    assert drain.open_sockets == 5


async def test_sessions_that_ended_are_skipped_and_a_failed_close_does_not_stop_the_rest():
    clock = _Clock()
    drain = _drain(clock)
    closed, keys = _sockets(drain, clock, 10)
    drain.unregister(keys[3])

    async def broken() -> None:
        raise RuntimeError('socket already gone')

    drain.register(broken)
    await drain.begin()
    assert closed[3] == []
    assert all(len(closed[index]) == 1 for index in closed if index != 3)


async def test_late_straggler_closes_by_the_window_end():
    clock = _Clock()
    drain = _drain(clock)
    task = drain.begin()
    late: list[float] = []

    async def close() -> None:
        late.append(clock.now)

    drain.register(close)  # accepted after the drain began
    await task
    assert late and late[0] <= DEREGISTER_SECONDS + 240.0


def test_jitter_env_parsing(monkeypatch):
    for raw, expected in (('', 240.0), ('300', 300.0), ('0', 0.0), ('-5', 0.0), ('nan', 240.0), ('soon', 240.0)):
        monkeypatch.setenv(ENV, raw)
        assert jitter_seconds(ENV, 240.0) == expected


async def test_listen_ready_and_loopback_drain(monkeypatch):
    monkeypatch.setenv(LISTEN_DRAIN_JITTER_ENV, '0')

    class _Request:
        def __init__(self, host: str) -> None:
            self.client = type('Client', (), {'host': host})()

    assert other.ready().status_code == 200
    assert (await other.drain(_Request('203.0.113.9'))).status_code == 403
    assert LISTEN_DRAIN.draining is False
    assert (await other.drain(_Request('127.0.0.1'))).status_code == 200
    assert other.ready().status_code == 503


async def test_flag_socket_holds_the_drain_until_its_loop_acknowledges_the_close():
    clock = _Clock()
    drain = _drain(clock)
    key, requested = drain.register_flag()
    acked: list[bool] = []

    async def socket_loop() -> None:
        await requested.wait()
        await asyncio.sleep(0.01)  # the next frame (a heartbeat) arrives a little later
        acked.append(True)
        drain.unregister(key)  # sent its 1012

    loop = asyncio.ensure_future(socket_loop())
    await drain.begin()
    assert acked == [True]  # the drain did not return (and let SIGTERM through) before the close
    await loop


async def test_listen_drain_does_not_set_the_sigterm_marker(monkeypatch):
    from utils.stt import pod_drain

    monkeypatch.setattr(pod_drain, '_drain_started_at', None)
    clock = _Clock()
    drain = _drain(clock)
    _sockets(drain, clock, 3)
    await drain.begin()
    # Sessions still open in the window keep BYOK finalization and STT recovery.
    assert pod_drain.is_draining() is False


async def test_listen_slow_close_does_not_shift_healthy_deadline(monkeypatch):
    monkeypatch.setattr(ws_drain, 'DEREGISTER_SECONDS', 0)
    monkeypatch.setattr(ws_drain, 'CLOSE_TIMEOUT_SECONDS', 0.2)
    monkeypatch.setenv(LISTEN_DRAIN_JITTER_ENV, '0.02')
    offsets = iter([0.0, 0.01])
    monkeypatch.setattr(LISTEN_DRAIN, '_uniform', lambda low, high: next(offsets))
    stalled = asyncio.Event()
    healthy = asyncio.Event()

    async def slow():
        stalled.set()
        try:
            await asyncio.Event().wait()
        finally:
            stalled.clear()

    async def fast():
        if stalled.is_set():
            healthy.set()

    LISTEN_DRAIN.register(slow)
    LISTEN_DRAIN.register(fast)
    await asyncio.wait_for(LISTEN_DRAIN.begin(), 1)
    assert healthy.is_set()


@pytest.mark.parametrize('path', ['/v4/listen', '/v4/web/listen'])
async def test_provider_death_during_restart_echo_skips_recovery(monkeypatch, path):
    monkeypatch.setattr(ws_drain, 'DEREGISTER_SECONDS', 0)
    monkeypatch.setenv(LISTEN_DRAIN_JITTER_ENV, '1')
    monkeypatch.setattr(LISTEN_DRAIN, '_uniform', lambda low, high: 0)
    closing, echo = asyncio.Event(), asyncio.Event()

    async def send(message):
        if message['type'] == 'websocket.close' and message['code'] == 1012:
            closing.set()
            await echo.wait()

    async def app(scope, receive, write):
        client = WebSocket(scope, receive, write)
        await client.accept()
        session = SimpleNamespace(active=True, shutdown_event=asyncio.Event(), stt_terminal_failure=False)
        host = SimpleNamespace(state=session, request=SimpleNamespace(websocket=client))
        recovery = LiveRecoveryController(host)
        session.receiver = SimpleNamespace(recovery_enabled=True, recovery=recovery)
        outcome = LiveLegOutcome(
            'soniox', 'en', None, None, lambda **kwargs: None, client_has_left=recovery.client_has_left
        )
        leg = SimpleNamespace(is_connection_dead=True, leg_outcome=outcome)
        failover = AsyncMock(return_value=True)

        drain = LISTEN_DRAIN.begin()
        try:
            assert not recovery.client_has_left()
            await closing.wait()
            assert client.application_state == WebSocketState.CONNECTED
            outcome.observe_death()
            assert outcome.claim('connection_lost') == 'normal_close'
            assert recovery.state == RecoveryState.client_leaving
            await send_live_stt_audio(
                client,
                session,
                stt_socket=leg,
                audio=b'ab',
                provider='soniox',
                platform=None,
                attempt_failover=failover,
            )
            failover.assert_not_awaited()
            assert session.active
        finally:
            echo.set()
            await drain

    async with asyncio.timeout(2):
        receive = AsyncMock(return_value={'type': 'websocket.connect'})
        await ws_drain.ListenDrainMiddleware(app)({'type': 'websocket', 'path': path}, receive, send)


async def test_listen_term_reuses_pending_plan_and_serializes_writes(monkeypatch):
    monkeypatch.setattr(ws_drain, 'DEREGISTER_SECONDS', 0)
    monkeypatch.setattr(ws_drain, 'TERM_JITTER_SECONDS', 0)
    monkeypatch.setenv(LISTEN_DRAIN_JITTER_ENV, '500')
    windows = []
    monkeypatch.setattr(LISTEN_DRAIN, '_uniform', lambda _, high: windows.append(high) or high)
    sending, release, closed, exited = (asyncio.Event() for _ in range(4))
    writes = []

    async def send(message):
        if message['type'] == 'websocket.send':
            sending.set()
            await release.wait()
        writes.append(message['type'])
        if message['type'] == 'websocket.close':
            closed.set()

    async def app(scope, receive, write):
        await write({'type': 'websocket.accept'})
        await write({'type': 'websocket.send', 'bytes': b'tail'})
        await closed.wait()
        await write({'type': 'websocket.close', 'code': 1000})

    async with asyncio.timeout(2):
        session = asyncio.create_task(
            ws_drain.ListenDrainMiddleware(app)({'type': 'websocket', 'path': '/v4/listen'}, None, send)
        )
        await sending.wait()
        hook = LISTEN_DRAIN.begin()
        while not windows:
            await asyncio.sleep(0)
        LISTEN_DRAIN.terminate(exited.set)
        assert hook is LISTEN_DRAIN.begin()
        while LISTEN_DRAIN.open_sockets:
            await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not closed.is_set()
        release.set()
        await session
        await exited.wait()
        assert windows == [180, 0]
        assert writes == ['websocket.accept', 'websocket.send', 'websocket.close']


async def test_zero_listen_window_defers_one_close_until_term(monkeypatch):
    monkeypatch.setenv(LISTEN_DRAIN_JITTER_ENV, '0')
    clock = _Clock()
    monkeypatch.setattr(LISTEN_DRAIN, '_sleep', clock.sleep)
    closed, _ = _sockets(LISTEN_DRAIN, clock, 1)
    await LISTEN_DRAIN.begin()
    assert closed[0] == []
    exited = asyncio.Event()
    LISTEN_DRAIN.terminate(exited.set)
    await asyncio.wait_for(exited.wait(), 1)
    assert closed[0] == [DEREGISTER_SECONDS]

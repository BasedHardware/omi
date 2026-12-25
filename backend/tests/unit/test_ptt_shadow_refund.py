"""Refunded PTT streams release shadow holds even when the daily budget failed open."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from utils.stt.live_reason import LOCAL_DELIVERY_REPLAY_SEND_STALLED


@pytest.fixture
def ptt_modules():
    import routers.chat as chat
    from utils.stt.allowance_session import Operation
    from utils.stt.streaming import STTService
    from utils.stt import live_failure

    return chat, Operation, STTService, live_failure


@pytest.mark.asyncio
@pytest.mark.parametrize('reserved_ms', [0, 30_000])
@pytest.mark.parametrize('failure', ['connect', 'drain', 'undelivered_tail'])
async def test_failed_ptt_settles_shadow_zero_after_daily_refund(monkeypatch, ptt_modules, reserved_ms, failure):
    chat, Operation, STTService, live_failure = ptt_modules

    monkeypatch.setattr(chat, 'get_stt_service_for_language', lambda *a, **kw: (STTService.modulate, 'en', 'test'))
    monkeypatch.setattr(chat, 'check_rate_limit', lambda *a: (True, 1, 0))
    monkeypatch.setattr(chat, 'try_reserve_session_budget', lambda *a: (True, reserved_ms, 0, 0))
    refund = Mock()
    monkeypatch.setattr(chat, 'settle_reserved_duration', refund)
    provider = Mock(typed_death_reason=LOCAL_DELIVERY_REPLAY_SEND_STALLED)
    monkeypatch.setattr(
        chat, 'process_audio_modulate', AsyncMock(return_value=None if failure == 'connect' else provider)
    )
    drain_error = RuntimeError('synthetic drain failure') if failure == 'drain' else None
    monkeypatch.setattr(chat, 'drain_stt_socket', AsyncMock(side_effect=drain_error))
    monkeypatch.setattr(live_failure, 'terminate_live_stt_session', AsyncMock())
    billed = Mock()
    monkeypatch.setattr(Operation, 'billed', billed)
    socket = Mock()
    socket.accept = AsyncMock()
    socket.close = AsyncMock()
    socket.receive = AsyncMock(return_value={'type': 'websocket.disconnect'})

    await chat.transcribe_voice_message_stream(socket, uid='synthetic', x_app_platform='desktop')

    if reserved_ms:
        refund.assert_called_once_with('synthetic', reserved_ms, 0)
    else:
        refund.assert_not_called()
    billed.assert_called_once_with(0)
    if failure == 'connect':
        socket.close.assert_awaited_once_with(code=1011, reason='Transcription service unavailable')


@pytest.mark.asyncio
async def test_failed_provider_is_closed_before_cancelled_shadow_refund(monkeypatch, ptt_modules):
    chat, Operation, STTService, live_failure = ptt_modules
    monkeypatch.setattr(chat, 'get_stt_service_for_language', lambda *a, **kw: (STTService.modulate, 'en', 'test'))
    monkeypatch.setattr(chat, 'check_rate_limit', lambda *a: (True, 1, 0))
    monkeypatch.setattr(chat, 'try_reserve_session_budget', lambda *a: (True, 30_000, 0, 0))
    refund = Mock()
    monkeypatch.setattr(chat, 'settle_reserved_duration', refund)
    provider = Mock()
    monkeypatch.setattr(chat, 'process_audio_modulate', AsyncMock(return_value=provider))
    monkeypatch.setattr(chat, 'drain_stt_socket', AsyncMock(side_effect=RuntimeError('synthetic drain failure')))
    monkeypatch.setattr(live_failure, 'terminate_live_stt_session', AsyncMock())
    entered = asyncio.Event()
    original_blocking = chat.run_blocking

    async def blocked_observer(executor, fn, *args, **kwargs):
        if getattr(fn, '__name__', '') == 'billed':
            entered.set()
            await asyncio.Event().wait()
        return await original_blocking(executor, fn, *args, **kwargs)

    monkeypatch.setattr(chat, 'run_blocking', blocked_observer)
    socket = Mock(
        accept=AsyncMock(), close=AsyncMock(), receive=AsyncMock(return_value={'type': 'websocket.disconnect'})
    )
    task = asyncio.create_task(chat.transcribe_voice_message_stream(socket, uid='synthetic', x_app_platform='desktop'))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        provider.finish.assert_called_once_with()
        refund.assert_called_once_with('synthetic', 30_000, 0)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_provider_cleanup_still_refunds_daily_reservation(monkeypatch, ptt_modules):
    chat, Operation, STTService, live_failure = ptt_modules
    monkeypatch.setattr(chat, 'get_stt_service_for_language', lambda *a, **kw: (STTService.modulate, 'en', 'test'))
    monkeypatch.setattr(chat, 'check_rate_limit', lambda *a: (True, 1, 0))
    monkeypatch.setattr(chat, 'try_reserve_session_budget', lambda *a: (True, 30_000, 0, 0))
    # After terminal drain failure, cancellation can interrupt best-effort close.
    provider = Mock()
    monkeypatch.setattr(chat, 'process_audio_modulate', AsyncMock(return_value=provider))
    monkeypatch.setattr(
        chat,
        'drain_stt_socket',
        AsyncMock(side_effect=[RuntimeError('synthetic drain failure'), asyncio.CancelledError()]),
    )
    monkeypatch.setattr(live_failure, 'terminate_live_stt_session', AsyncMock())
    refund, billed = Mock(), Mock()
    monkeypatch.setattr(chat, 'settle_reserved_duration', refund)
    monkeypatch.setattr(Operation, 'billed', billed)
    socket = Mock(
        accept=AsyncMock(), close=AsyncMock(), receive=AsyncMock(return_value={'type': 'websocket.disconnect'})
    )
    with pytest.raises(asyncio.CancelledError):
        await chat.transcribe_voice_message_stream(socket, uid='synthetic', x_app_platform='desktop')
    refund.assert_called_once_with('synthetic', 30_000, 0)
    billed.assert_called_once_with(0)


@pytest.mark.asyncio
@pytest.mark.parametrize('ending', ['disconnect', 'finalize'])
@pytest.mark.parametrize('stalled', ['send', 'done', 'swallowed'])
async def test_a_route_cancelled_during_the_final_drain_refunds_and_drops_the_supplier(
    monkeypatch, ptt_modules, ending, stalled
):
    """The reserved minutes stayed charged, or the cut transcript was billed as finished."""
    chat, Operation, STTService, live_failure = ptt_modules
    from tests.unit.test_quiet_peer_limits import _supplier, fill, silent_peer

    monkeypatch.setattr(chat, 'get_stt_service_for_language', lambda *a, **kw: (STTService.modulate, 'en', 'test'))
    monkeypatch.setattr(chat, 'check_rate_limit', lambda *a: (True, 1, 0))
    monkeypatch.setattr(chat, 'try_reserve_session_budget', lambda *a: (True, 30_000, 0, 0))
    refund, billed = Mock(), Mock()
    monkeypatch.setattr(chat, 'settle_reserved_duration', refund)
    monkeypatch.setattr(Operation, 'billed', billed)
    draining = asyncio.Event()
    drain = chat.drain_stt_socket

    async def observed_drain(socket):
        draining.set()
        if stalled != 'swallowed':
            return await drain(socket)
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return None  # A supplier client that reports a cancelled wait as a finished drain.

    monkeypatch.setattr(chat, 'drain_stt_socket', observed_drain)
    async with silent_peer() as connect:
        ws = await connect()
        if stalled == 'send':
            await fill(ws)
        supplier = _supplier('modulate', ws, [])
        monkeypatch.setattr(chat, 'process_audio_modulate', AsyncMock(return_value=supplier))
        frames = [{'type': 'websocket.receive', 'bytes': b'\1\0' * 1600}]
        frames.append({'type': 'websocket.receive', 'text': 'finalize'} if ending == 'finalize' else {})
        frames.append({'type': 'websocket.disconnect'})
        client = Mock(accept=AsyncMock(), close=AsyncMock(), send_json=AsyncMock())
        client.receive = AsyncMock(side_effect=[frame for frame in frames if frame])
        route = asyncio.create_task(
            chat.transcribe_voice_message_stream(client, uid='synthetic', x_app_platform='desktop')
        )
        try:
            await asyncio.wait_for(draining.wait(), 5)
            await asyncio.sleep(0.1)
            assert not route.done()
            route.cancel()
            done, _ = await asyncio.wait({route}, timeout=8)
            assert done and route.cancelled()
            refund.assert_called_once_with('synthetic', 30_000, 0)
            billed.assert_called_once_with(0)
            assert supplier._send_task.done() and not ws.open
        finally:
            route.cancel()
            await asyncio.gather(route, return_exceptions=True)

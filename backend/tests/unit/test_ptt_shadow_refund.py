"""Refunded PTT streams release shadow holds even when the daily budget failed open."""

import asyncio
import io
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.fixture
def ptt_modules():
    import routers.chat as chat
    from utils.stt.allowance_session import Operation
    from utils.stt.streaming import STTService
    from utils.stt import live_failure

    return chat, Operation, STTService, live_failure


@pytest.mark.asyncio
@pytest.mark.parametrize('reserved_ms', [0, 30_000])
@pytest.mark.parametrize('failure', ['connect', 'drain'])
async def test_failed_ptt_settles_shadow_zero_after_daily_refund(monkeypatch, ptt_modules, reserved_ms, failure):
    chat, Operation, STTService, live_failure = ptt_modules

    monkeypatch.setattr(chat, 'get_stt_service_for_language', lambda *a, **kw: (STTService.modulate, 'en', 'test'))
    monkeypatch.setattr(chat, 'check_rate_limit', lambda *a: (True, 1, 0))
    monkeypatch.setattr(chat, 'try_reserve_session_budget', lambda *a: (True, reserved_ms, 0, 0))
    refund = Mock()
    monkeypatch.setattr(chat, 'settle_reserved_duration', refund)
    monkeypatch.setattr(
        chat, 'process_audio_modulate', AsyncMock(return_value=None if failure == 'connect' else Mock())
    )
    monkeypatch.setattr(chat, 'drain_stt_socket', AsyncMock(side_effect=RuntimeError('synthetic drain failure')))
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
    from tests.unit.test_quiet_peer_limits import LIMIT, _supplier, fill, silent_peer
    from utils.stt import socket as stt_socket

    monkeypatch.setattr(stt_socket, 'SUPPLIER_CLOSE_SECONDS', LIMIT)  # The silent peer spends all of it.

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
        try:
            return await drain(socket)
        except asyncio.CancelledError:
            if stalled != 'swallowed':
                raise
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


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['cancelled_while_recording', 'slow_tail'])
async def test_words_that_arrive_during_the_final_drain_still_reach_the_person(monkeypatch, ptt_modules, case):
    """A route cancelled before its drain still drains, and a tail the supplier did not take in time costs no words."""
    chat, Operation, STTService, _ = ptt_modules
    from utils.stt.live_reason import LOCAL_DELIVERY_REPLAY_SEND_STALLED

    monkeypatch.setattr(chat, 'get_stt_service_for_language', lambda *a, **kw: (STTService.modulate, 'en', 'test'))
    monkeypatch.setattr(chat, 'check_rate_limit', lambda *a: (True, 1, 0))
    monkeypatch.setattr(chat, 'try_reserve_session_budget', lambda *a: (True, 30_000, 0, 0))
    settle = Mock()
    monkeypatch.setattr(chat, 'settle_reserved_duration', settle)
    monkeypatch.setattr(Operation, 'billed', Mock())
    words, recording = [{'text': 'the last words'}], asyncio.Event()
    supplier = Mock(is_connection_dead=False, typed_death_reason=None, send=Mock(return_value=True))
    connect = AsyncMock(return_value=supplier)
    monkeypatch.setattr(chat, 'process_audio_modulate', connect)

    async def drain(socket):
        await asyncio.sleep(0.05)
        connect.await_args.args[0](words)
        if case == 'slow_tail':
            socket.typed_death_reason = LOCAL_DELIVERY_REPLAY_SEND_STALLED

    monkeypatch.setattr(chat, 'drain_stt_socket', drain)
    frames = [{'type': 'websocket.receive', 'bytes': b'\1\0' * 1600}]
    closed = asyncio.Event()

    async def receive():
        if frames:
            return frames.pop(0)
        recording.set()
        if case == 'cancelled_while_recording':
            await asyncio.Event().wait()
        return {'type': 'websocket.disconnect'}

    async def send_json(payload):
        assert not closed.is_set()

    client = Mock(
        accept=AsyncMock(),
        receive=receive,
        close=AsyncMock(side_effect=lambda **kwargs: closed.set()),
        send_json=AsyncMock(side_effect=send_json),
    )
    route = asyncio.create_task(chat.transcribe_voice_message_stream(client, uid='synthetic', x_app_platform='desktop'))
    await asyncio.wait_for(recording.wait(), 5)
    if case == 'cancelled_while_recording':
        route.cancel()
    await asyncio.wait({route}, timeout=5)
    assert route.done() and route.cancelled() is (case == 'cancelled_while_recording')
    client.send_json.assert_any_await(words)
    assert settle.call_args.args[2] > 0


@pytest.mark.asyncio
@pytest.mark.parametrize('failed', [True, False])
@pytest.mark.parametrize('upload', ['linear16', 'multipart'])
async def test_a_sent_recording_that_failed_costs_no_allowance(monkeypatch, ptt_modules, upload, failed):
    """The daily time came back, but the free allowance was still charged for the whole recording."""
    chat, Operation, _, _ = ptt_modules
    monkeypatch.setattr(chat, 'resolve_voice_message_language', lambda *a: 'en')
    monkeypatch.setattr(chat, 'get_prerecorded_service', lambda *a: ('modulate', 'en', 'test'))
    monkeypatch.setattr(chat, 'try_consume_budget', lambda uid, ms: (True, ms, 0))
    monkeypatch.setattr(chat, 'read_wav_duration_ms', lambda path: 2_000)
    settle, billed = Mock(), Mock()
    monkeypatch.setattr(chat, 'settle_reserved_duration', settle)
    monkeypatch.setattr(Operation, 'billed', billed)
    supplier = Mock(side_effect=RuntimeError('synthetic') if failed else None, return_value=('hello', 'en'))
    monkeypatch.setattr(chat, 'transcribe_pcm_bytes', supplier)
    monkeypatch.setattr(chat, 'transcribe_voice_message_segment', supplier)
    clip = Mock(filename='note.wav', file=io.BytesIO(b'invented'))
    form = Mock(getlist=lambda name: [clip], get=lambda name: 'en')
    monkeypatch.setattr(chat, 'parse_multipart_form', AsyncMock(return_value=form))
    kind = 'application/octet-stream' if upload == 'linear16' else 'multipart/form-data'
    request = Mock(headers={'content-type': kind}, query_params={}, body=AsyncMock(return_value=bytes(64_000)))

    route = chat.transcribe_voice_message(request, uid='synthetic', x_app_platform='desktop')
    if failed:
        with pytest.raises(chat.HTTPException):
            await route
        settle.assert_called_once_with('synthetic', 2_000, 0)
    else:
        assert (await route)['transcript'] == 'hello'
        settle.assert_not_called()
    billed.assert_called_once_with(0 if failed else 2.0, daily_ptt=True)

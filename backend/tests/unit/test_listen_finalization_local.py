"""Dark opcode-104 routing, local Python claim, and shutdown behavior."""

import asyncio
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config import listen_finalization
from routers.listen import conversations
from tests.unit.utils.test_listen_pusher_session import FakePusherWebSocket, make_session
from utils import listen_finalization_local as local, pusher_finalization as worker
from utils import pusher
from utils.byok import get_byok_keys, has_validated_byok_keys, set_byok_keys
from utils.cloud_tasks import is_listen_finalization_dispatch_enabled
from utils.stt import pod_drain


@pytest.mark.parametrize('route', ['pusher', 'cloud_tasks', 'queued', 'blocked_byok', 'listen_local'])
@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.asyncio
async def test_finalization_close_notice_is_gated_and_never_enqueues_a_pusher_result(monkeypatch, route, enabled):
    monkeypatch.setenv('LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED', str(enabled).lower())
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED', 'false')
    send = AsyncMock(return_value=True)
    inline = AsyncMock(return_value=True)
    finish = Mock()
    monkeypatch.setattr(conversations, 'start_local_byok_finalization', finish)
    monkeypatch.setattr(
        conversations, 'get_byok_keys', lambda: {'google': 'synthetic-key'} if route == 'listen_local' else {}
    )
    admission = AsyncMock(return_value={'route': route, 'job_id': 'j', 'dispatch_generation': 3})
    host = SimpleNamespace(
        request=SimpleNamespace(uid='user'),
        client_kind='unknown',
        language='en',
        state=SimpleNamespace(shutdown_event=asyncio.Event()),
        persistence=SimpleNamespace(call=admission),
        request_conversation_processing=inline,
        send_external_finalization_notice=send,
    )
    controller = conversations.LiveConversationController(host)
    controller.on_conversation_processing_started = Mock()
    assert await controller.schedule_finalization('c')
    if enabled and route != 'pusher':
        coordinates = ('j', 3) if route in {'cloud_tasks', 'queued'} else (None, None)
        send.assert_awaited_once_with('c', *coordinates)
    else:
        send.assert_not_awaited()
    assert inline.await_count == (route == 'pusher')
    assert finish.call_count == (route == 'listen_local')


@pytest.mark.parametrize('stage', ['lifecycle_rollover', 'timed_out', 'processing', 'stale_in_progress'])
@pytest.mark.asyncio
async def test_only_server_rollovers_send_background_intent_on_the_durable_frame(monkeypatch, stage):
    socket = FakePusherWebSocket()
    session = make_session(ws=socket, current_conversation_id='c', deps_overrides={'get_byok_keys': lambda: {}})
    session.pusher_ws = socket
    session.pusher_connected = True
    monkeypatch.setattr(conversations, 'get_byok_keys', lambda: {})
    host = SimpleNamespace(
        request=SimpleNamespace(uid='user'),
        client_kind='unknown',
        persistence=SimpleNamespace(
            call=AsyncMock(return_value={'route': 'pusher', 'job_id': 'j', 'dispatch_generation': 1})
        ),
        request_conversation_processing=session.request_conversation_processing,
    )
    controller = conversations.LiveConversationController(host)
    controller.on_conversation_processing_started = Mock()
    assert await controller._finalize_isolated(controller.schedule_finalization, 'c', stage=stage)
    assert json.loads(socket.sent[-1][4:]).get('background_rollover', False) == (
        stage in {'lifecycle_rollover', 'timed_out'}
    )
    await controller.schedule_finalization('other')
    assert 'background_rollover' not in json.loads(socket.sent[-1][4:])


@pytest.mark.asyncio
async def test_external_notice_follows_buffered_audio_and_keeps_no_keys_or_pending_request():
    socket = FakePusherWebSocket()
    session = make_session(ws=socket, current_conversation_id='c', config_overrides={'max_audio_buffer_size': 512})
    session.pusher_ws = socket
    session.pusher_connected = True
    session.audio_bytes_send(b'\x01\x00' * 100, received_at=100.0)
    assert await session.send_external_finalization_notice('c', 'job', 4)
    assert [struct.unpack('<I', bytes(frame[:4]))[0] for frame in socket.sent] == [103, 101, 104]
    assert json.loads(socket.sent[-1][4:]) == {
        'conversation_id': 'c',
        'finalization_route': 'external',
        'finalization_job_id': 'job',
        'dispatch_generation': 4,
    }
    assert not session.pending_conversation_requests


@pytest.mark.asyncio
async def test_mixed_version_rollback_inline_restored_with_session_on_python(monkeypatch):
    monkeypatch.setenv('HOSTED_PUSHD_API_URL', 'https://go.invalid')
    monkeypatch.setattr(pusher, 'PusherAPI', 'https://python.invalid')
    monkeypatch.setenv('LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED', 'true')
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'cloud_tasks')
    monkeypatch.setenv('LISTEN_PUSHD_ROUTE_MODE', 'serve')
    monkeypatch.delenv('LISTEN_PUSHD_ROUTE_MODE_SERVE_PERCENT', raising=False)
    monkeypatch.delenv('LISTEN_PUSHD_ROUTE_MODE_SERVE_UID_SHA256S', raising=False)

    def endpoint(byok_enabled=True):
        return listen_finalization.pushd_endpoint(
            'u', cloud_tasks=is_listen_finalization_dispatch_enabled(), listen_local_byok=byok_enabled
        )

    assert endpoint() is None  # The opt-in alone keeps 0% traffic.
    monkeypatch.setenv('LISTEN_PUSHD_ROUTE_MODE_SERVE_PERCENT', '100')
    selected = endpoint()
    assert selected == 'https://go.invalid'
    assert endpoint(byok_enabled=False) is None

    connect = AsyncMock()
    monkeypatch.setattr(pusher.websockets, 'connect', connect)
    monkeypatch.setenv('LISTEN_PUSHD_ROUTE_MODE', 'off')
    assert endpoint() is None
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'inline')
    monkeypatch.setenv('LISTEN_PUSHD_ROUTE_MODE', 'serve')
    assert endpoint() is None

    await pusher.connect_to_trigger_pusher('u', pushd_url=selected)
    await pusher.connect_to_trigger_pusher('u', pushd_url=endpoint())
    assert connect.await_args_list[0].args[0].startswith('wss://go.invalid/')
    assert connect.await_args_list[1].args[0].startswith('wss://python.invalid/')


@pytest.mark.asyncio
async def test_listen_local_byok_claim_survives_session_close_and_drain(monkeypatch):
    monkeypatch.setattr(pod_drain, '_drain_started_at', None)
    entered = asyncio.Event()
    finish = asyncio.Event()
    closed = asyncio.Event()
    success_callback = Mock()
    claim = Mock(return_value={'status': 'claimed', 'lease_epoch': 7, 'attempt_count': 0})
    complete = Mock(return_value=True)

    async def run_inline(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def finalize(*args, **kwargs):
        assert get_byok_keys() == {'google': 'synthetic-key'}
        assert has_validated_byok_keys()
        entered.set()
        await finish.wait()

    monkeypatch.setattr(worker, 'run_blocking', run_inline)
    monkeypatch.setattr(worker.finalization_jobs_db, 'claim_finalization_job', claim)
    monkeypatch.setattr(worker.finalization_jobs_db, 'mark_finalization_completed', complete)
    monkeypatch.setattr(worker, 'finalize_persisted_conversation', finalize)

    def start(job):
        local.start_local_byok_finalization(
            'u', 'c', 'en', {'google': 'synthetic-key'}, job, 1, 'ios', closed, success_callback
        )

    set_byok_keys({'google': 'socket-context'})
    start('job')
    start('job')
    await asyncio.wait_for(entered.wait(), 1)
    assert get_byok_keys() == {'google': 'socket-context'}
    assert not has_validated_byok_keys()
    closed.set()
    draining = asyncio.create_task(local.drain_local_byok_finalizations(timeout=1))
    await asyncio.sleep(0)
    assert not draining.done()
    start('refused-on-drain')
    finish.set()
    await draining
    claim.assert_called_once_with('job', 1, allow_byok=True, expected_uid='u', expected_conversation_id='c')
    complete.assert_called_once_with('job', 1, 7)
    success_callback.assert_not_called()

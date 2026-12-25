"""A client that held minutes of audio through an outage sends it in one burst.

The real receiver, supplier adapter and live archive run over a fake supplier
socket and bucket, on a loop whose clock jumps to the next timer.
"""

import asyncio
import json
import time
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.websockets import WebSocketState

import database.server_batch_audio as server_batch_audio
import routers.listen.receiver as receiver_module
from database import _client, conversation_tombstones
from routers.listen.contracts import ListenSessionState
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_durable_outbox import Bucket
from tests.unit.test_live_cost_router import controls  # noqa: F401 -- autouse isolation of circuits and fleet health
from utils.other import live_audio_archive, storage
from utils.stt import live_session, recovery_state, replay_delivery, resilient_stream, soniox, vad_gate
from utils.stt import streaming as st

RATE = 16000
HELD_SECONDS = 120
LIVE_SECONDS = 60


class VirtualLoop(asyncio.SelectorEventLoop):
    def __init__(self):
        super().__init__()
        self.now = 1000.0
        real_select = self._selector.select

        def select(timeout=None):
            events = real_select(0)
            if not events and timeout and timeout > 0:
                self.now += timeout
            return events

        self._selector.select = select

    def time(self):
        return self.now

    def run_in_executor(self, executor, func, *args):
        future = self.create_future()
        try:
            future.set_result(func(*args))
        except Exception as error:
            future.set_exception(error)
        return future


class Supplier:
    """One word for each second of audio it is sent."""

    def __init__(self):
        self.answers, self.pcm, self.told = asyncio.Queue(), bytearray(), 0
        self.response_headers, self.response = {}, SimpleNamespace(headers={})
        self.close_code = self.close_reason = None

    async def send(self, data):
        if not data:
            self.answers.put_nowait(json.dumps({'tokens': [], 'finished': True}))
        if isinstance(data, str):
            return
        self.pcm += data
        while len(self.pcm) >= (self.told + 1) * RATE * 2:
            start = self.told * 1000
            self.told += 1
            token = {'text': f' w{self.told}.', 'start_ms': start + 10, 'end_ms': start + 990, 'is_final': True}
            progress = {'final_audio_proc_ms': start + 1000, 'total_audio_proc_ms': start + 1000}
            self.answers.put_nowait(json.dumps({'tokens': [token | {'speaker': '1', 'language': 'en'}], **progress}))

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.answers.get()

    recv = __anext__

    async def close(self, *args, **kwargs):
        pass


def second(index):
    return (index + 1).to_bytes(2, 'little') * RATE


@pytest.mark.parametrize('one_message', [False, True], ids=['one-second-frames', 'one-message'])
def test_burst_after_a_long_outage_keeps_the_session_and_stores_every_second(monkeypatch, one_message):
    for name, value in {
        'SONIOX_API_KEY': 'test',
        'STT_FAILOVER_RECOVERY_ENABLED': 'true',
        'AUDIO_DURABLE_OUTBOX_ENABLED': 'true',
        'AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED': 'false',
        'AUDIO_TIMELINE_V2': 'false',
    }.items():
        monkeypatch.setenv(name, value)
    loop = VirtualLoop()
    asyncio.set_event_loop(loop)
    opened = loop.now
    monkeypatch.setattr(time, 'monotonic', lambda: loop.now)
    monkeypatch.setattr(time, 'time', lambda: 1_800_000_000.0 + loop.now)
    for module, name in (
        (replay_delivery, 'clock'),
        (resilient_stream, 'clock'),
        (recovery_state, 'clock'),
        (live_session, '_replay_clock'),
    ):
        monkeypatch.setattr(module, name, lambda: loop.now)
    for module in (vad_gate, live_session, receiver_module):
        monkeypatch.setattr(module, 'VAD_GATE_MODE', 'off')
    monkeypatch.setattr(st, 'stt_service_models', ['soniox'])

    suppliers = []

    async def connect(url, **kwargs):
        await asyncio.sleep(0.3)
        suppliers.append(Supplier())
        return suppliers[-1]

    monkeypatch.setattr(soniox.websockets, 'connect', connect)
    bucket, store = Bucket(), StrictFirestore()
    monkeypatch.setattr(live_audio_archive.record_projection_rebuild, 'mark_due', MagicMock())
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'standard')
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: store)
    monkeypatch.setattr(conversation_tombstones, 'db', store)
    monkeypatch.setattr(server_batch_audio, 'get_firestore_client', lambda: store)

    held = [second(index) for index in range(HELD_SECONDS)]
    frames = [(0.0, b''.join(held))] if one_message else [(0.0, frame) for frame in held]
    for index in range(LIVE_SECONDS):
        frames.append((index + 1.0, second(HELD_SECONDS + index)))
    messages = [(when, {'type': 'websocket.receive', 'bytes': data}) for when, data in frames]
    messages.append((float(LIVE_SECONDS), {'type': 'websocket.disconnect', 'code': 1000}))
    inbound, closes, tasks = iter(messages), [], set()

    async def receive():
        when, message = next(inbound)
        await asyncio.sleep(max(0.0, opened + when - loop.now))
        return message

    async def close(code=1000, reason=None):
        closes.append((code, reason))

    def spawn(coro, name=None, **kwargs):
        task = loop.create_task(coro, name=name)
        tasks.add(task)
        return task

    async def session():
        state = ListenSessionState()
        state.current_conversation_id = 'conversation'
        websocket = SimpleNamespace(
            receive=receive,
            send_json=AsyncMock(),
            close=close,
            headers={},
            query_params={'language': 'multi'},
            client_state=WebSocketState.CONNECTED,
            application_state=WebSocketState.CONNECTED,
        )
        request = SimpleNamespace(
            uid='user',
            codec='pcm16',
            sample_rate=RATE,
            websocket=websocket,
            source='desktop',
            language='multi',
            owner_persistence_blocked=asyncio.Event(),
            listen_edge=False,
            client_device_context=None,
            onboarding_mode=False,
            vad_gate_override=None,
        )
        host = SimpleNamespace(
            request=request,
            state=state,
            spawn=spawn,
            language='multi',
            stt_language='multi',
            multi_lang_enabled=True,
            language_profile=None,
            stt_model='soniox',
            stt_service=st.STTService.soniox,
            vocabulary=[],
            is_multi_channel=False,
            use_custom_stt=False,
            private_cloud_sync_enabled=True,
            client_device_context=SimpleNamespace(platform='macos', client_device_id=None),
            limits=SimpleNamespace(ws_receive_timeout=300.0),
            audio_bytes_send=None,
            pusher_audio_session=None,
            transcripts=SimpleNamespace(enqueue=lambda segments: None),
            send_event=lambda event: None,
            server_batch_only=False,
            conversations=SimpleNamespace(),
        )
        receiver = receiver_module.ListenReceiver(host, [], {})
        host.receiver = receiver
        assert await receiver.initialize_stt()
        await receiver.receive_data()
        state.active = False
        await asyncio.sleep(5)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    try:
        loop.run_until_complete(asyncio.wait_for(session(), 1000))
    finally:
        loop.close()
        asyncio.set_event_loop(None)

    assert closes == []
    stored = sum(
        frame.get('samples', 0)
        for blob in bucket.list_blobs('audio-outbox/user/')
        for frame in json.loads(blob.data)['frames']
    )
    assert stored == (HELD_SECONDS + LIVE_SECONDS) * RATE
    heard = Counter(memoryview(b''.join(bytes(supplier.pcm) for supplier in suppliers)).cast('H').tolist())
    # Whatever the live supplier missed is the oldest held audio, never what follows it.
    assert all(heard[index + 1] == RATE for index in range(HELD_SECONDS - 20, HELD_SECONDS + LIVE_SECONDS - 3))

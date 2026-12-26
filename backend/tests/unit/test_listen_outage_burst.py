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
from utils.audio_timeline import CaptureTimeline, ProviderEpochTranslator
from utils.other import live_audio_archive, storage
from utils.stt import live_session, recovery_state, replay_delivery, resilient_stream, soniox, vad_gate
from utils.stt import streaming as st

RATE = 16000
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
    """One word for each second of audio it is sent, naming the second it heard."""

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
            heard = int.from_bytes(self.pcm[start * RATE // 500 :][:2], 'little')
            token = {'text': f' w{heard}.', 'start_ms': start + 10, 'end_ms': start + 990, 'is_final': True}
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


@pytest.mark.parametrize('own_keys', [False, True], ids=['managed', 'own-keys'])
@pytest.mark.parametrize(
    'one_message, outages, held_seconds, live_lost',
    [
        (False, 1, 10, 0),
        (False, 1, 30, 6),
        (False, 1, 60, 36),
        (False, 1, 120, 96),
        (True, 1, 120, 96),
        (False, 2, 120, 96),
    ],
    ids=['10s', '30s', '60s', '120s', 'one-message', 'two-outages'],
)
def test_burst_after_an_outage_keeps_the_session_and_stores_every_second(
    monkeypatch, one_message, outages, held_seconds, live_lost, own_keys
):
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
    # A person with their own keys takes the receiver's callbacks, everyone else the managed chain's.
    monkeypatch.setattr(receiver_module, 'managed_chain_enabled', lambda host: not own_keys)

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

    frames, words = [], []
    for outage in range(outages):
        first, reconnected = outage * (held_seconds + LIVE_SECONDS), outage * (LIVE_SECONDS + 1.0)
        held = [second(first + index) for index in range(held_seconds)]
        frames += [(reconnected, frame) for frame in ([b''.join(held)] if one_message else held)]
        for index in range(LIVE_SECONDS):
            frames.append((reconnected + index + 1.0, second(first + held_seconds + index)))
    messages = [(when, {'type': 'websocket.receive', 'bytes': data}) for when, data in frames]
    messages.append((frames[-1][0], {'type': 'websocket.disconnect', 'code': 1000}))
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
            transcripts=SimpleNamespace(enqueue=lambda segments: words.extend(segments)),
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
    assert stored == outages * (held_seconds + LIVE_SECONDS) * RATE
    heard = Counter(memoryview(b''.join(bytes(supplier.pcm) for supplier in suppliers)).cast('H').tolist())
    # The live supplier misses the oldest held audio, never what follows it. The first
    # held second is already on its way unless everything came in one message.
    lost = set()
    for outage in range(outages):
        first = outage * (held_seconds + LIVE_SECONDS) + (1 if one_message or outage else 2)
        lost |= set(range(first, first + live_lost))
    assert {value: heard[value] for value in range(1, stored // RATE + 1)} == {
        value: 0 if value in lost else RATE for value in range(1, stored // RATE + 1)
    }
    # Every word shows at the second it was spoken, on both sides of each hole.
    placed = {int(segment['text'].strip(' w.')): segment for segment in words}
    assert sorted(placed) == sorted(value for value, samples in heard.items() if samples == RATE)
    assert (one_message or min(placed) == 1) and max(placed) > outages * (held_seconds + LIVE_SECONDS) - 3
    for value, segment in placed.items():
        assert segment['start'] == pytest.approx(value - 0.99) and segment['end'] == pytest.approx(value - 0.01)


def clock_only_epoch(sent):
    timeline = CaptureTimeline(sample_rate=RATE)
    timeline.accept(bytes(2 * 200 * RATE), 1_800_000_200.0, 200.0)
    epoch = ProviderEpochTranslator(timeline, RATE, project_times=False)
    for first, last in sent:
        epoch.note_accepted(first * RATE, (last - first) * RATE)
    return epoch


@pytest.mark.parametrize('replayed_from, before', [(None, 9.0), (100, 109.0)], ids=['first-leg', 'replayed-leg'])
def test_a_sentence_across_a_drop_starts_where_it_was_spoken_and_claims_no_audio(replayed_from, before):
    base = replayed_from or 0
    epoch = clock_only_epoch([(base, base + 10), (base + 40, base + 60)])
    epoch.replay_origin_sample = None if replayed_from is None else base * RATE
    epoch.note_dropped((base + 10) * RATE, 20 * RATE)
    epoch.note_dropped((base + 30) * RATE, 10 * RATE)
    words = epoch.translate([{'text': 'a', 'start': 9, 'end': 11}, {'text': 'b', 'start': 11, 'end': 12}])
    epoch.place_visible_times(words)
    assert [(word['start'], word['end']) for word in words] == [(before, before + 2), (base + 41, base + 42)]
    assert '_capture_start_sample' not in words[0] and words[1]['_capture_start_sample'] == (base + 41) * RATE


@pytest.mark.parametrize('new_speech_onset', [False, True])
def test_a_wall_anchored_gate_never_counts_a_drop_twice(new_speech_onset):
    """The receiver's own gate anchors each speech onset on arrival time, which
    already lies past the drop; inside one stretch of speech it does not."""
    epoch = clock_only_epoch([(0, 10), (40, 60)])
    epoch.note_dropped(10 * RATE, 30 * RATE)
    gate = vad_gate.WallTimeMapper()
    gate.on_audio_sent(10.0, 0.0)
    if new_speech_onset:
        gate.on_silence_skipped()
    gate.on_audio_sent(20.0, 40.5)

    def remap(segments):
        for segment in segments:
            segment['start'], segment['end'] = (gate.dg_to_wall_rel(segment[key]) for key in ('start', 'end'))

    words = epoch.translate([{'text': 'a', 'start': 5, 'end': 6}, {'text': 'b', 'start': 11, 'end': 12}])
    epoch.place_visible_times(words, remap, wall_anchored=True)
    later = 41.5 if new_speech_onset else 41
    assert [(word['start'], word['end']) for word in words] == [(5, 6), (later, later + 1)]

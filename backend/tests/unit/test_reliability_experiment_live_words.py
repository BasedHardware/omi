"""Experiment ``vendor_recognizer_on_opened_app``: the display-only ``/v4/live-words`` connection.

Off (the default) the endpoint refuses before accepting. On, audio the phone sends is forwarded to
Soniox in order (what arrived during the dial first), the provider's words come back as lines timed in
seconds of audio from the connection's first frame, a second connection from the same app install
replaces the first. Silence closes only the provider stream: the phone's connection stays open and the
next audio dials again; a connection without audio for much longer is closed. Nothing is stored and no
text is logged.
"""

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis import FakeAsyncRedis
from fastapi import WebSocketException

from config import reliability_experiments
from routers.listen import live_words as module
from routers.listen import local_preview
from routers.listen import watched_stream

EXPERIMENT = 'vendor_recognizer_on_opened_app'
SHIPPED_BUILD_FLOOR = local_preview.LIVE_WORDS_FALLBACK_MIN_BUILD
FRAME = b'\x01\x00' * 1600  # 100 ms


class Phone:
    """The phone's end of the connection: a queue of messages to receive, a record of what was sent."""

    def __init__(self, install='abc'):
        self.query_params = {}
        self.headers = {'x-app-platform': 'ios', 'x-device-id-hash': install, 'x-app-version': '9.9.9+9000'}
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.accepted = False
        self.closed: tuple[int, str] | None = None

    async def accept(self):
        self.accepted = True

    async def receive(self):
        return await self.inbox.get()

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    async def close(self, code=1000, reason=''):
        self.closed = (code, reason)

    def audio(self, data=FRAME):
        self.inbox.put_nowait({'type': 'websocket.receive', 'bytes': data})

    def leave(self):
        self.inbox.put_nowait({'type': 'websocket.disconnect'})

    def lines(self):
        return [line for message in self.sent if message['type'] == 'lines' for line in message['lines']]


@pytest.fixture
def h(monkeypatch):
    monkeypatch.setattr(module, 'get_async_redis_client', AsyncMock(return_value=FakeAsyncRedis()))
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    monkeypatch.setattr(module, 'RECEIVE_POLL_SECONDS', 0.02)
    module._sessions.clear()
    raw = SimpleNamespace(send=Mock(return_value=True), finish=Mock(), is_connection_dead=False)
    dial = AsyncMock(return_value=raw)
    monkeypatch.setattr(module, 'process_audio_soniox', dial)
    aborted = AsyncMock()
    monkeypatch.setattr(module, 'abort_replay_socket', aborted)
    return SimpleNamespace(raw=raw, dial=dial, aborted=aborted)


def start(phone, codec='pcm16', language='en', uid='owner'):
    return asyncio.create_task(module.run_live_words(phone, uid, language=language, sample_rate=16000, codec=codec))


async def until(condition, timeout=1.0):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.005)


def word(text, start, end, speaker='SPEAKER_00'):
    return {'text': text, 'start': start, 'end': end, 'speaker': speaker, 'is_user': False}


async def test_off_refuses_before_accepting(monkeypatch, h):
    monkeypatch.setenv('DISPLAY_ONLY_LIVE_WORDS_FALLBACK_ENABLED', 'false')
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    phone = Phone()
    with pytest.raises(WebSocketException) as refused:
        await module.run_live_words(phone, 'owner', language='en', sample_rate=16000, codec='pcm16')
    assert refused.value.code == 1008
    assert not phone.accepted
    h.dial.assert_not_awaited()
    assert module._sessions == {}


async def test_unsupported_format_is_refused_before_accepting(h):
    for codec, rate in (('aac', 16000), ('pcm16', 8000)):
        phone = Phone()
        with pytest.raises(WebSocketException):
            await module.run_live_words(phone, 'owner', language='en', sample_rate=rate, codec=codec)
        assert not phone.accepted
    h.dial.assert_not_awaited()


async def test_audio_during_the_dial_is_sent_first_then_live_audio(h):
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(*args, **kwargs):
        started.set()
        await release.wait()
        return h.raw

    h.dial.side_effect = slow
    phone = Phone()
    task = start(phone)
    first, second, third = b'\x01\x00' * 160, b'\x02\x00' * 160, b'\x03\x00' * 160
    phone.audio(first)
    await asyncio.wait_for(started.wait(), timeout=1)
    phone.audio(second)
    await asyncio.sleep(0.05)
    h.raw.send.assert_not_called()  # The receive loop never waits on the dial.
    release.set()
    await until(lambda: h.raw.send.call_count == 2)
    phone.audio(third)
    await until(lambda: h.raw.send.call_count == 3)
    assert [call.args[0] for call in h.raw.send.call_args_list] == [first, second, third]
    # The dial used the language the phone asked for and nothing of a listening session.
    assert h.dial.call_args.args[1:] == (16000, 'en') and h.dial.call_args.kwargs == {}
    phone.leave()
    await asyncio.wait_for(task, timeout=1)
    h.raw.finish.assert_called_once()
    assert phone.closed == (1000, 'client')
    assert module._sessions == {}


async def test_words_become_lines_with_word_times_and_text_is_never_logged(h, caplog):
    caplog.set_level(logging.INFO)
    phone = Phone()
    task = start(phone)
    phone.audio()
    await until(lambda: h.raw.send.call_count == 1)
    words = h.dial.call_args.args[0]
    words([word('Hello', 0.0, 0.4)])
    await until(lambda: len(phone.lines()) == 1)
    words([word('there.', 0.5, 0.9)])
    await until(lambda: len(phone.lines()) == 2)
    words([word('Hi.', 1.0, 1.3, speaker='SPEAKER_01'), word('Later', 9.0, 9.4, speaker='SPEAKER_01')])
    await until(lambda: len(phone.lines()) == 4)
    lines = phone.lines()
    # One line grows under one id; another speaker, or a long pause, starts a new line.
    assert [line['text'] for line in lines] == ['Hello', 'Hello there.', 'Hi.', 'Later']
    assert lines[0]['id'] == lines[1]['id'] and len({line['id'] for line in lines}) == 3
    assert lines[1]['start'] == 0.0 and lines[1]['end'] == 0.9
    assert lines[1]['words'] == [['Hello', 0.0, 0.4], ['there.', 0.5, 0.9]]
    phone.leave()
    await asyncio.wait_for(task, timeout=1)
    # A late callback from the closing stream reaches nobody.
    words([word('late', 10.0, 10.2)])
    await asyncio.sleep(0.02)
    assert len(phone.lines()) == 4
    logged = '\n'.join(record.getMessage() for record in caplog.records)
    assert 'event=live_words action=close' in logged and 'streams=1' in logged and 'lines=3 words=4' in logged
    for spoken in ('Hello', 'there.', 'Hi.', 'Later'):
        assert spoken not in logged


async def test_the_phone_is_told_how_much_audio_arrived(h, monkeypatch):
    monkeypatch.setattr(module, 'ACK_SECONDS', 0.0)
    phone = Phone()
    task = start(phone)
    phone.audio()
    phone.audio()
    await until(lambda: any(m['type'] == 'ack' and m['frames'] == 2 for m in phone.sent))
    ack = [m for m in phone.sent if m['type'] == 'ack'][-1]
    assert ack == {'type': 'ack', 'frames': 2, 'audio_ms': 200}
    phone.leave()
    await asyncio.wait_for(task, timeout=1)


async def test_opus_frames_are_decoded_and_a_bad_frame_is_skipped(h, monkeypatch):
    decoder = SimpleNamespace(decode=Mock(side_effect=[b'\x05\x00' * 160, ValueError('corrupt'), b'\x06\x00' * 160]))
    monkeypatch.setattr(module, '_opus_decoder', lambda: decoder)
    monkeypatch.setattr(module, 'opuslib', object())
    phone = Phone()
    task = start(phone, codec='opus')
    for packet in (b'a', b'b', b'c'):
        phone.audio(packet)
    await until(lambda: h.raw.send.call_count == 2)
    assert [call.args[0] for call in h.raw.send.call_args_list] == [b'\x05\x00' * 160, b'\x06\x00' * 160]
    phone.leave()
    await asyncio.wait_for(task, timeout=1)


@pytest.mark.parametrize('other_replica', [False, True])
async def test_an_install_can_reconnect_at_the_account_limit_after_cleanup(h, monkeypatch, other_replica):
    monkeypatch.setattr(module, 'SLOT_RENEW_SECONDS', 0.02)
    phones = [Phone(install) for install in ('abc', 'other', 'third')]
    tasks = [start(phone) for phone in phones]
    finishing, cleaned = asyncio.Event(), asyncio.Event()

    async def finish_provider(*args, **kwargs):
        finishing.set()
        await cleaned.wait()

    h.aborted.side_effect = finish_provider
    try:
        await until(lambda: h.dial.await_count == 3)
        if other_replica:
            # Redis is shared, but a different replica has no local incumbent registry.
            monkeypatch.setattr(module, '_sessions', {})
        reconnect = Phone('abc')
        phones.append(reconnect)
        tasks.append(start(reconnect))

        await asyncio.wait_for(finishing.wait(), timeout=1)
        assert not reconnect.accepted and h.dial.await_count == 3
        cleaned.set()
        await until(lambda: reconnect.accepted)
        assert phones[0].closed == (module.CLOSE_REPLACED, 'replaced')
        assert all(phone.closed is None for phone in phones[1:])
        await until(lambda: h.dial.await_count == 4)
    finally:
        cleaned.set()
        for phone in phones:
            phone.leave()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=2)
    assert module._sessions == {}


async def test_device_and_platform_changes_share_one_account_limit(h):
    phones = [Phone(str(i)) for i in range(module.MAX_ACCOUNT_SESSIONS)]
    tasks = [start(phone) for phone in phones]
    try:
        await until(lambda: h.dial.await_count == len(phones))
        for i in range(4):
            extra = Phone(f'new-{i}')
            extra.headers['x-app-platform'] = f'platform-{i}'
            with pytest.raises(WebSocketException, match='Session limit'):
                await asyncio.wait_for(start(extra), timeout=1)
            assert not extra.accepted
        assert len(module._sessions) == h.dial.await_count == len(phones)

        other = Phone('0')
        phones.append(other)
        tasks.append(start(other, uid='other'))
        await until(lambda: ('other', 'ios_0') in module._sessions)
        phones[0].leave()
        await asyncio.wait_for(tasks[0], timeout=1)
        fourth = Phone('four')
        phones.append(fourth)
        tasks.append(start(fourth))
        await until(lambda: fourth.accepted)
    finally:
        for phone in phones:
            phone.leave()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
    assert module._sessions == {}


async def test_reconnect_survives_a_missed_release_within_one_handoff(h, monkeypatch):
    first = Phone()
    with monkeypatch.context() as patch:
        patch.setattr(module, '_release_account_slot', AsyncMock())
        task = start(first)
        try:
            await until(lambda: first.accepted)
        finally:
            first.leave()
            await asyncio.wait_for(task, timeout=1)

    redis = await module.get_async_redis_client()
    (slot,) = await redis.keys('live_words:account_slot:*')
    owner = await redis.get(slot)
    other = Phone('other')
    active = start(other)
    reconnect = Phone()
    task = start(reconnect)
    try:
        await until(lambda: reconnect.accepted or task.done(), timeout=module.SLOT_HANDOFF_SECONDS + 1)
        assert reconnect.accepted
        assert await redis.get(slot) not in (None, owner)
        assert other.accepted and not active.done()
    finally:
        other.leave()
        reconnect.leave()
        await asyncio.wait_for(asyncio.gather(active, task), timeout=1)


async def test_losing_the_slot_closes_the_stream_without_removing_its_new_owner(h, monkeypatch):
    monkeypatch.setattr(module, 'SLOT_RENEW_SECONDS', 0.02)
    phone = Phone()
    task = start(phone)
    try:
        await until(lambda: h.dial.await_count == 1)
        redis = await module.get_async_redis_client()
        (slot,) = await redis.keys('live_words:account_slot:*')
        await redis.set(slot, 'new-owner')
        await asyncio.wait_for(task, timeout=1)
        h.aborted.assert_awaited_once()
        assert await redis.get(slot) == b'new-owner'
    finally:
        phone.leave()
        await asyncio.wait_for(task, timeout=1)


async def test_a_connection_without_audio_for_long_is_closed(h, monkeypatch):
    monkeypatch.setattr(module, 'IDLE_SECONDS', 0.05)
    phone = Phone()
    await asyncio.wait_for(start(phone), timeout=1)
    assert phone.closed == (module.CLOSE_IDLE, 'idle')
    h.raw.finish.assert_called_once()


def streams(h, count):
    """Each dial gets a provider stream of its own."""
    made = [
        SimpleNamespace(send=Mock(return_value=True), finish=Mock(), is_connection_dead=False) for _ in range(count)
    ]
    h.dial.side_effect = made
    return made


async def test_silence_closes_only_the_provider_stream_and_the_next_audio_dials_again(h, monkeypatch):
    monkeypatch.setattr(module, 'PROVIDER_IDLE_SECONDS', 0.1)
    monkeypatch.setattr(module, 'RETIRE_GRACE_SECONDS', 0.05)
    monkeypatch.setattr(module, 'REDIAL_SECONDS', 0.0)
    first, second = streams(h, 2)
    phone = Phone()
    task = start(phone)
    phone.audio()  # 100 ms
    phone.audio()
    await until(lambda: first.send.call_count == 2)
    h.dial.call_args.args[0]([word('before', 0.0, 0.1)])
    await until(lambda: len(phone.lines()) == 1)
    # Quiet: the provider stream is given back, then cut; the phone's connection is still there.
    await until(lambda: first.finish.called)
    await until(lambda: h.aborted.await_count == 1)
    assert phone.closed is None and not task.done()
    assert h.dial.await_count == 1  # Silence alone dials nothing.
    # Audio again: a new stream on the same connection, and that audio is its first.
    later = b'\x07\x00' * 1600
    phone.audio(later)
    await until(lambda: second.send.call_count == 1)
    assert second.send.call_args.args[0] == later
    assert h.dial.await_count == 2
    # The new stream counts from its own first sample; the line is timed from the connection's first frame.
    h.dial.call_args.args[0]([word('after', 0.0, 0.1)])
    await until(lambda: len(phone.lines()) == 2)
    before, after = phone.lines()
    assert (before['start'], after['start'], after['end']) == (0.0, 0.2, 0.3)
    assert before['id'] != after['id']
    phone.leave()
    await asyncio.wait_for(task, timeout=1)
    assert phone.closed == (1000, 'client')
    second.finish.assert_called_once()


async def test_the_last_words_of_a_stream_given_back_still_reach_the_phone(h, monkeypatch):
    monkeypatch.setattr(module, 'PROVIDER_IDLE_SECONDS', 0.05)
    monkeypatch.setattr(module, 'RETIRE_GRACE_SECONDS', 5.0)
    phone = Phone()
    task = start(phone)
    phone.audio()
    await until(lambda: h.raw.send.call_count == 1)
    await until(lambda: h.raw.finish.called)
    h.dial.call_args.args[0]([word('last', 0.0, 0.1)])
    await until(lambda: len(phone.lines()) == 1)
    phone.leave()
    await asyncio.wait_for(task, timeout=1)


async def test_a_dead_provider_stream_is_replaced_on_the_same_connection(h, monkeypatch):
    monkeypatch.setattr(module, 'REDIAL_SECONDS', 0.0)
    first, second = streams(h, 2)
    phone = Phone()
    task = start(phone)
    phone.audio()
    await until(lambda: first.send.call_count == 1)
    first.send.return_value = False
    phone.audio()  # The stream refuses it: it is lost, and the phone is not disconnected.
    await asyncio.sleep(0.05)
    assert phone.closed is None
    phone.audio()
    await until(lambda: second.send.call_count == 1)
    assert h.dial.await_count == 2
    phone.leave()
    await asyncio.wait_for(task, timeout=1)
    assert phone.closed == (1000, 'client')


async def test_a_provider_that_keeps_failing_ends_the_connection(h, monkeypatch):
    monkeypatch.setattr(module, 'REDIAL_SECONDS', 0.0)
    h.dial.side_effect = RuntimeError('no route')
    phone = Phone()
    task = start(phone)
    for _ in range(40):
        if task.done():
            break
        phone.audio()
        await asyncio.sleep(0.01)
    await asyncio.wait_for(task, timeout=1)
    assert phone.closed == (1011, 'provider_unavailable')
    assert h.dial.await_count == module.MAX_PROVIDER_FAILURES
    h.raw.finish.assert_not_called()


async def test_dials_are_spaced_so_a_failing_provider_is_not_hammered(h):
    h.dial.side_effect = RuntimeError('no route')
    phone = Phone()
    task = start(phone)
    for _ in range(20):
        phone.audio()
        await asyncio.sleep(0.005)
    assert h.dial.await_count == 1  # REDIAL_SECONDS has not passed.
    phone.leave()
    await asyncio.wait_for(task, timeout=1)


async def test_audio_that_fell_out_of_the_dial_buffer_moves_the_line_clock_on(h, monkeypatch):
    monkeypatch.setattr(module, 'DIAL_BUFFER_SECONDS', 0.2)
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(*args, **kwargs):
        started.set()
        await release.wait()
        return h.raw

    h.dial.side_effect = slow
    phone = Phone()
    task = start(phone)
    for _ in range(5):  # 500 ms into a 200 ms buffer: the oldest 300 ms fall out.
        phone.audio()
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.sleep(0.05)
    release.set()
    await until(lambda: h.raw.send.call_count == 2)
    h.dial.call_args.args[0]([word('word', 0.0, 0.2)])
    await until(lambda: len(phone.lines()) == 1)
    # The provider's zero is 300 ms after the connection's first frame.
    assert phone.lines()[0]['start'] == 0.3 and phone.lines()[0]['end'] == 0.5
    phone.leave()
    await asyncio.wait_for(task, timeout=1)


def test_the_page_only_stream_stands_down_while_this_experiment_is_on(monkeypatch):
    host = SimpleNamespace(
        request=SimpleNamespace(uid='owner'),
        client_device_context=SimpleNamespace(platform='ios'),
        server_batch_only=True,
        batch_record_capture={'record_lane_owner': 'batch_live_v1', 'server_batch_only': True},
        local_preview_batch=False,
        use_custom_stt=False,
        is_multi_channel=False,
    )
    receiver = SimpleNamespace(host=host)
    monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
    assert watched_stream.admitted(receiver)
    monkeypatch.setenv(reliability_experiments.ENV, f'instant_live_text,{EXPERIMENT}')
    assert not watched_stream.admitted(receiver)


async def test_idle_closed_stream_reopens_before_the_frame_counts_as_sent(monkeypatch, h):
    # STT-IDLE-001: an idle-closed Soniox stream accepts PCM into a local hold; only
    # complete_send reopens it. Without that call the audio is acked and never transcribed.
    from tests.unit.fixtures.idle_stt_socket import IdleSocket

    socket = IdleSocket()
    h.dial.return_value = socket
    phone = Phone()
    task = start(phone)
    first, second = b'\x01\x00' * 160, b'\x02\x00' * 160
    phone.audio(first)
    await until(lambda: socket.sent == [first])
    socket.idle = True
    phone.audio(second)
    await until(lambda: socket.sent == [first, second])
    assert socket.completes >= 2
    phone.leave()
    await asyncio.wait_for(task, timeout=1)


async def test_failed_reopen_returns_held_audio_to_the_next_stream_before_finish(monkeypatch, h):
    from tests.unit.fixtures.idle_stt_socket import IdleSocket

    monkeypatch.setattr(module, 'REDIAL_SECONDS', 0.0)
    old, new = IdleSocket(reopen_ok=False), IdleSocket()
    h.dial.side_effect = [old, new]
    phone = Phone()
    task = start(phone)
    first, second = b'\x01\x00' * 160, b'\x02\x00' * 160
    phone.audio(first)
    await until(lambda: old.sent == [first])
    old.idle = True
    phone.audio(second)
    await until(lambda: new.sent[:1] == [second])
    assert old.held_at_finish == 0  # Taken back before the stream was finished.
    phone.leave()
    await asyncio.wait_for(task, timeout=1)


@pytest.fixture
def fallback(h, monkeypatch):
    monkeypatch.setattr(local_preview, 'LIVE_WORDS_FALLBACK_MIN_BUILD', 9000)
    monkeypatch.setattr(module.reliability_experiments, 'enabled', lambda *args: False)
    monkeypatch.setattr(module, 'check_rate_limit', Mock(return_value=(True, 19, 0)))
    monkeypatch.setattr(module, 'local_preview_batch_owned', lambda uid: True)
    monkeypatch.setattr(module, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(module, 'has_transcription_credits', lambda uid: True)
    monkeypatch.setattr(module, 'is_byok_active', lambda uid: False)
    return h


@pytest.mark.parametrize('refusal', ['batch', 'private', 'credits', 'byok', 'custom', 'rate', 'redis', 'lookup'])
async def test_fallback_refuses_before_dial(fallback, monkeypatch, refusal):
    phone = Phone()
    if refusal == 'batch':
        monkeypatch.setattr(module, 'local_preview_batch_owned', lambda uid: False)
    elif refusal == 'private':
        monkeypatch.setattr(module, 'get_user_private_cloud_sync_enabled', lambda uid: False)
    elif refusal == 'credits':
        monkeypatch.setattr(module, 'has_transcription_credits', lambda uid: False)
    elif refusal == 'byok':
        monkeypatch.setattr(module, 'is_byok_active', lambda uid: True)
    elif refusal == 'custom':
        phone.query_params = {'custom_stt': 'enabled'}
    elif refusal == 'rate':
        module.check_rate_limit.return_value = (False, 0, 10)
    elif refusal == 'redis':
        module.check_rate_limit.side_effect = TimeoutError()
    else:
        monkeypatch.setattr(module, 'has_transcription_credits', Mock(side_effect=TimeoutError()))
    with pytest.raises(WebSocketException) as error:
        await start(phone)
    assert error.value.code == 1008
    module.check_rate_limit.assert_called_once_with('owner', 'live_words:v4', 20, 300)
    assert not phone.accepted
    fallback.dial.assert_not_awaited()


@pytest.mark.parametrize(
    ('floor', 'version'),
    [
        (9000, '1.0.623+2003'),
        (9000, '9.9.9+8999'),
        (9000, '9.9.9'),
        (9000, ''),
        (9000, None),
        (9000, '1.0.623+2003+9001'),
        (9000, '9.9.9+9001+1'),
        (SHIPPED_BUILD_FLOOR, '9.9.9+9000'),
    ],
)
async def test_fallback_refuses_a_build_below_the_floor_before_any_work(fallback, monkeypatch, floor, version):
    monkeypatch.setattr(local_preview, 'LIVE_WORDS_FALLBACK_MIN_BUILD', floor)
    phone = Phone()
    if version is None:
        del phone.headers['x-app-version']
    else:
        phone.headers['x-app-version'] = version
    with pytest.raises(WebSocketException) as error:
        await asyncio.wait_for(start(phone), timeout=1)
    assert error.value.code == 1008
    assert not phone.accepted
    module.check_rate_limit.assert_not_called()
    fallback.dial.assert_not_awaited()


@pytest.mark.parametrize('frame_samples', [320, 320, 160], ids=['opusFS320', 'opus-20ms', 'opus-10ms'])
async def test_header_stripped_opus_round_trip_and_fallback_kill(fallback, monkeypatch, frame_samples):
    import sys

    # Protected macOS hook processes strip DYLD_* before Python starts.
    if module.opuslib is None and sys.platform == 'darwin':
        monkeypatch.setenv('DYLD_FALLBACK_LIBRARY_PATH', '/opt/homebrew/lib:/usr/local/lib:/usr/lib')

    import opuslib

    monkeypatch.setattr(module, 'opuslib', opuslib)
    from database import conversations
    from utils import analytics, webhooks
    from utils.other.live_audio_archive import LiveAudioArchive

    sinks = []
    for target, name in [
        (conversations, 'upsert_conversation_with_lifecycle'),
        (analytics, 'record_usage'),
        (webhooks, 'realtime_transcript_webhook'),
        (LiveAudioArchive, 'append'),
    ]:
        sinks.append(Mock(side_effect=AssertionError(name)))
        monkeypatch.setattr(target, name, sinks[-1])
    phone = Phone()
    encoder = opuslib.Encoder(16000, 1, opuslib.APPLICATION_VOIP)
    packet = b'\x01\x00\x00' + encoder.encode(b'\x01\x10' * frame_samples, frame_samples)
    before = module.DISPLAY_ONLY_CONNECTED._value.get()
    task = start(phone, codec='opus')
    phone.audio(packet[3:])
    await until(lambda: fallback.raw.send.called, timeout=5)
    session = module._sessions[('owner', module.device_key(phone))]
    assert session.undecodable == 0
    assert len(fallback.raw.send.call_args.args[0]) == frame_samples * 2
    session.provider_opened_at -= 11
    await until(lambda: module.DISPLAY_ONLY_CONNECTED._value.get() >= before + 11)
    partial = module.DISPLAY_ONLY_CONNECTED._value.get()
    monkeypatch.setenv('DISPLAY_ONLY_LIVE_WORDS_FALLBACK_ENABLED', 'off')
    await asyncio.wait_for(task, timeout=2)
    assert phone.closed == (1008, 'disabled')
    assert module.DISPLAY_ONLY_CONNECTED._value.get() - before == pytest.approx(session.provider_seconds)
    assert module.DISPLAY_ONLY_CONNECTED._value.get() > partial
    for sink in sinks:
        sink.assert_not_called()


async def test_fallback_daily_limit_closes_active_session_and_refuses_reconnect(fallback, monkeypatch):
    redis = FakeAsyncRedis()
    monkeypatch.setattr(module, 'get_async_redis_client', AsyncMock(return_value=redis))
    monkeypatch.setattr(module, 'FALLBACK_DAILY_MAX_SECONDS', 20)

    phone = Phone()
    task = start(phone)
    phone.audio()
    await until(lambda: fallback.raw.send.called)
    session = module._sessions[('owner', module.device_key(phone))]
    session.provider_opened_at -= 21
    await asyncio.wait_for(task, timeout=2)
    assert phone.closed == (1008, 'daily_limit')

    reconnect = Phone(install='second')
    with pytest.raises(WebSocketException) as error:
        await start(reconnect)
    assert error.value.code == 1008
    assert error.value.reason == 'Daily limit reached'
    assert not reconnect.accepted
    assert fallback.dial.await_count == 1


async def test_fallback_short_sessions_accumulate_daily_budget_on_shutdown(fallback, monkeypatch):
    redis = FakeAsyncRedis()
    monkeypatch.setattr(module, 'get_async_redis_client', AsyncMock(return_value=redis))
    monkeypatch.setattr(module, 'FALLBACK_DAILY_MAX_SECONDS', 20)
    monkeypatch.setattr(module, 'FALLBACK_CONNECT_RESERVE_SECONDS', 10)

    for idx in range(2):
        phone = Phone(install=f'short-{idx}')
        task = start(phone)
        phone.audio()
        await until(lambda: fallback.raw.send.call_count >= idx + 1)
        session = module._sessions[('owner', module.device_key(phone))]
        session.provider_opened_at -= 8
        phone.leave()
        await asyncio.wait_for(task, timeout=2)
        assert phone.closed == (1000, 'client')

    third = Phone(install='third')
    with pytest.raises(WebSocketException) as error:
        await start(third)
    assert error.value.code == 1008
    assert error.value.reason == 'Daily limit reached'
    assert not third.accepted


async def test_fallback_daily_budget_redis_read_error_fails_closed(fallback, monkeypatch):
    redis = FakeAsyncRedis()
    real_eval = redis.eval

    async def broken_eval(script, numkeys, *args):
        if script == module._DAILY_BUDGET_RESERVE:
            raise RuntimeError('redis down')
        return await real_eval(script, numkeys, *args)

    monkeypatch.setattr(redis, 'eval', broken_eval)
    monkeypatch.setattr(module, 'get_async_redis_client', AsyncMock(return_value=redis))

    phone = Phone()
    with pytest.raises(WebSocketException) as error:
        await start(phone)
    assert error.value.code == 1013
    assert not phone.accepted
    fallback.dial.assert_not_awaited()


async def test_fallback_daily_budget_charge_error_stops_session_fail_closed(fallback, monkeypatch):
    redis = FakeAsyncRedis()
    real_eval = redis.eval
    reserve_calls = 0

    async def fail_on_renew(script, numkeys, *args):
        nonlocal reserve_calls
        if script == module._DAILY_BUDGET_RESERVE:
            reserve_calls += 1
            if reserve_calls > 1:
                raise RuntimeError('redis write failed')
        return await real_eval(script, numkeys, *args)

    monkeypatch.setattr(redis, 'eval', fail_on_renew)
    monkeypatch.setattr(module, 'get_async_redis_client', AsyncMock(return_value=redis))

    phone = Phone()
    task = start(phone)
    phone.audio()
    await until(lambda: fallback.raw.send.called)
    session = module._sessions[('owner', module.device_key(phone))]
    session.provider_opened_at -= 12
    await asyncio.wait_for(task, timeout=2)
    assert phone.closed == (1013, 'budget_unavailable')


async def test_fallback_admit_rejects_when_reserve_would_exceed_cap(fallback, monkeypatch):
    redis = FakeAsyncRedis()
    key = module._fallback_daily_key('owner')
    await redis.set(key, '3595')
    monkeypatch.setattr(module, 'get_async_redis_client', AsyncMock(return_value=redis))

    phone = Phone()
    with pytest.raises(WebSocketException) as error:
        await start(phone)
    assert error.value.code == 1008
    assert error.value.reason == 'Daily limit reached'
    assert not phone.accepted
    assert float(await redis.get(key)) == 3595.0
    fallback.dial.assert_not_awaited()


async def test_fallback_short_provider_streams_charge_before_shutdown(fallback, monkeypatch):
    redis = FakeAsyncRedis()
    monkeypatch.setattr(module, 'get_async_redis_client', AsyncMock(return_value=redis))
    monkeypatch.setattr(module, 'FALLBACK_DAILY_MAX_SECONDS', 15)
    monkeypatch.setattr(module, 'FALLBACK_CONNECT_RESERVE_SECONDS', 5)
    monkeypatch.setattr(module, 'REDIAL_SECONDS', 0.01)
    monkeypatch.setattr(module, 'RETIRE_GRACE_SECONDS', 0.01)

    phone = Phone()
    task = start(phone)
    for expected_streams in (1, 2):
        phone.audio()
        await until(lambda: fallback.dial.await_count >= expected_streams)
        session = module._sessions[('owner', module.device_key(phone))]
        await until(lambda: session.provider_opened_at is not None)
        # Each provider stream is <10s and retires via provider_idle while the WebSocket stays open.
        session.provider_opened_at -= 8
        session.last_audio_at -= module.PROVIDER_IDLE_SECONDS + 1
        if expected_streams == 1:
            await until(lambda: session.socket is None and not session.retired)

    await asyncio.wait_for(task, timeout=2)
    assert phone.closed == (1008, 'daily_limit')


async def test_experiment_mode_also_enforces_daily_limit(h, monkeypatch):
    redis = FakeAsyncRedis()
    monkeypatch.setattr(module, 'get_async_redis_client', AsyncMock(return_value=redis))
    monkeypatch.setattr(module, 'FALLBACK_DAILY_MAX_SECONDS', 20)

    phone = Phone()
    task = start(phone)
    phone.audio()
    await until(lambda: h.raw.send.called)
    session = module._sessions[('owner', module.device_key(phone))]
    assert not session.fallback_mode
    session.provider_opened_at -= 21
    await asyncio.wait_for(task, timeout=2)
    assert phone.closed == (1008, 'daily_limit')

    reconnect = Phone(install='exp-second')
    with pytest.raises(WebSocketException) as error:
        await start(reconnect)
    assert error.value.code == 1008
    assert error.value.reason == 'Daily limit reached'
    assert not reconnect.accepted

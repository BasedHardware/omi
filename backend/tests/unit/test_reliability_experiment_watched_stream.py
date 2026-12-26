"""Experiment ``instant_live_text``, part 3: a batch-only phone session streams while it is watched.

Off (the default) a batch-only session opens no provider stream and its decoded audio is dropped after
the archive has it. On, the first ``client_state`` that says the transcript is on screen starts a Soniox
dial at once, the last seconds before it and the audio that arrives during the dial are sent first, and
the first report that is not visible closes the stream. The lines go to the phone only: nothing is
stored, and nothing here can end capture or change who owns the record.
"""

import asyncio
import functools
import importlib.util
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import prometheus_client
import pytest
from fakeredis import FakeAsyncRedis

from config import reliability_experiments
from routers.listen import live_words
from routers.listen import watched_stream as module
from routers.listen.receiver import ListenReceiver
from utils import omi_flags, reliability_flags, stt_cap_dispatch
from utils.stt.streaming import STTService

EXPERIMENT = 'instant_live_text'
FRAME = b'\x01\x00' * 160
VISIBLE = {'foreground': True, 'transcript_visible': True}
HIDDEN = {'foreground': True, 'transcript_visible': False}


def build(monkeypatch, *, experiment=True):
    if experiment:
        monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    else:
        monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    lifetime = []
    websocket = SimpleNamespace(
        send_json=AsyncMock(), headers={'x-app-platform': 'android', 'x-device-id-hash': 'phone'}
    )
    monkeypatch.setattr(live_words, 'get_async_redis_client', AsyncMock(return_value=FakeAsyncRedis()))
    monkeypatch.setattr(module, 'live_words_uses_omi_recognizer', lambda uid: True)
    stored = Mock()
    host = SimpleNamespace(
        request=SimpleNamespace(uid='owner', local_preview=False, sample_rate=16000, websocket=websocket),
        client_device_context=SimpleNamespace(platform='android'),
        server_batch_only=True,
        batch_record_capture={'record_lane_owner': 'batch_live_v1', 'server_batch_only': True},
        use_custom_stt=False,
        private_cloud_sync_enabled=True,
        is_multi_channel=False,
        state=SimpleNamespace(active=True, current_conversation_id='conversation', first_audio_byte_timestamp=None),
        stt_service=STTService.parakeet,
        stt_model='parakeet',
        stt_language='en',
        language_profile=None,
        transcripts=SimpleNamespace(enqueue=stored, cache=SimpleNamespace(get=AsyncMock(return_value=None))),
        spawn=lambda coro, **kwargs: asyncio.create_task(coro),
        wait=AsyncMock(return_value=True),
        task_supervisor=SimpleNamespace(
            create_lifetime_task=lambda coro, **kwargs: (lifetime.append(coro), coro.close())
        ),
    )
    raw = SimpleNamespace(send=Mock(return_value=True), finish=Mock(), is_connection_dead=False)
    dial = AsyncMock(return_value=raw)
    monkeypatch.setattr(module, 'process_audio_soniox', dial)
    aborted = AsyncMock()
    monkeypatch.setattr(module, 'abort_replay_socket', aborted)
    receiver = SimpleNamespace(host=host, stt_socket=None, _stt_buffer_start_sample=None, _enqueue_stt_segments=stored)
    return SimpleNamespace(
        receiver=receiver,
        host=host,
        raw=raw,
        dial=dial,
        aborted=aborted,
        websocket=websocket,
        stored=stored,
        lifetime=lifetime,
    )


@pytest.fixture
def h(monkeypatch):
    built = build(monkeypatch)
    module.attach_watched_stream(built.receiver)
    built.watched = built.receiver.watched_stream
    return built


async def flush(h, data=FRAME):
    buffer = bytearray(data)
    await ListenReceiver._flush_stt_buffer(h.receiver, buffer)
    assert buffer == b''


async def settle(h):
    for name in ('opening', 'sender'):
        task = getattr(h.watched, name)
        if task is not None:
            await asyncio.wait_for(task, timeout=1)


def word(text, start, end, speaker='SPEAKER_00'):
    return {'text': text, 'start': start, 'end': end, 'speaker': speaker, 'is_user': False}


def sent(h):
    """Every line the phone was sent, in order, as (id, text)."""
    return [(line['id'], line['text']) for call in h.websocket.send_json.await_args_list for line in call.args[0]]


async def test_off_attaches_nothing_and_the_buffer_is_only_cleared(monkeypatch):
    h = build(monkeypatch, experiment=False)
    module.attach_watched_stream(h.receiver)
    module.observe_client_state(h.receiver, VISIBLE)
    assert not hasattr(h.receiver, 'watched_stream')
    assert h.lifetime == []
    await flush(h)
    h.dial.assert_not_awaited()


async def test_visible_report_dials_at_once_without_audio_or_dwell(h):
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    h.dial.assert_awaited_once()
    assert h.watched.socket is h.raw
    # The session itself is left as it was: provider selection, custody, and no session-level stream.
    assert h.host.stt_service == STTService.parakeet and h.host.stt_model == 'parakeet'
    assert h.host.server_batch_only is True
    assert h.host.batch_record_capture['record_lane_owner'] == 'batch_live_v1'
    assert h.receiver.stt_socket is None


async def test_audio_during_the_dial_is_sent_first_then_live_audio_and_hide_closes(h):
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(*args, **kwargs):
        started.set()
        await release.wait()
        return h.raw

    h.dial.side_effect = slow
    module.observe_client_state(h.receiver, VISIBLE)
    first, second, third = b'\x01\x00' * 160, b'\x02\x00' * 160, b'\x03\x00' * 160
    # The receive loop never waits on the dial.
    await asyncio.wait_for(flush(h, first), timeout=1)
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.wait_for(flush(h, second), timeout=1)
    h.raw.send.assert_not_called()
    release.set()
    await settle(h)
    await flush(h, third)
    assert [call.args[0] for call in h.raw.send.call_args_list] == [first, second, third]

    words = h.dial.call_args.args[0]
    words([word('synthetic', 0.0, 0.5)])
    await settle(h)
    assert [text for _, text in sent(h)] == ['synthetic']

    module.observe_client_state(h.receiver, HIDDEN)
    h.raw.finish.assert_called_once()
    assert h.watched.socket is None
    words([word('late', 1.0, 1.5)])
    await settle(h)
    assert [text for _, text in sent(h)] == ['synthetic']
    await flush(h)
    assert h.dial.await_count == 1
    assert h.raw.send.call_count == 3


async def test_words_become_lines_sent_to_the_phone_and_are_never_stored(h):
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    words = h.dial.call_args.args[0]
    words([word('Hello', 0.0, 0.4)])
    await settle(h)
    words([word('there.', 0.5, 0.9)])
    await settle(h)
    words([word('Hi.', 1.0, 1.3, speaker='SPEAKER_01'), word('Later', 9.0, 9.4, speaker='SPEAKER_01')])
    await settle(h)
    lines = sent(h)
    # One line grows under one id; another speaker, or a long pause, starts a new line.
    assert [text for _, text in lines] == ['Hello', 'Hello there.', 'Hi.', 'Later']
    assert lines[0][0] == lines[1][0]
    assert len({line_id for line_id, _ in lines}) == 3
    first = h.websocket.send_json.await_args_list[0].args[0][0]
    assert first['stt_provider'] == 'soniox' and first['speaker'] == 'SPEAKER_00' and first['is_user'] is False
    # Display only: neither the transcript processor nor the receiver's stored-segment path sees them.
    h.stored.assert_not_called()


async def test_hide_during_the_dial_wins_and_the_candidate_is_aborted(h):
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(*args, **kwargs):
        started.set()
        await release.wait()
        return h.raw

    h.dial.side_effect = slow
    module.observe_client_state(h.receiver, VISIBLE)
    await asyncio.wait_for(started.wait(), timeout=1)
    module.observe_client_state(h.receiver, HIDDEN)
    release.set()
    await settle(h)
    assert h.watched.socket is None
    h.aborted.assert_awaited_once_with(h.raw, timeout=2)
    h.raw.send.assert_not_called()
    assert h.host.state.active


async def test_the_last_seconds_before_opening_are_sent_first(h):
    module.observe_client_state(h.receiver, HIDDEN)
    for index in range(500):  # Five seconds of audio before anyone looks.
        await flush(h, bytes([index % 250 + 1, 0]) * 160)
    h.dial.assert_not_awaited()
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h, b'\xff\x00' * 160)
    audio = [call.args[0] for call in h.raw.send.call_args_list]
    kept = int(module.PRE_ROLL_SECONDS * 100)
    # Only the newest three seconds were kept, oldest first, then the live buffer.
    assert len(audio) == kept + 1
    assert audio[0] == bytes([(500 - kept) % 250 + 1, 0]) * 160 and audio[-1] == b'\xff\x00' * 160


async def test_lines_are_timed_from_the_conversation_start(h):
    started = time.time() - 60
    h.host.transcripts.cache.get.return_value = {'started_at': datetime.fromtimestamp(started, tz=timezone.utc)}
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)  # The stream's first frame is captured now: 60 s into the conversation.
    words = h.dial.call_args.args[0]
    words([word('synthetic', 0.25, 0.75)])
    await settle(h)
    line = h.websocket.send_json.await_args_list[0].args[0][0]
    assert line['start'] == pytest.approx(60.25, abs=1.0) and line['end'] - line['start'] == pytest.approx(0.5)
    h.host.transcripts.cache.get.assert_awaited_with('conversation')


async def test_a_new_conversation_reopens_the_stream_against_its_own_clock(h):
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    h.host.state.current_conversation_id = 'next-conversation'
    await flush(h)
    h.raw.finish.assert_called_once()
    await settle(h)
    assert h.dial.await_count == 2 and h.watched.conversation_id == 'next-conversation'


async def test_a_session_outside_the_rule_keeps_no_audio(h):
    h.host.local_preview_batch = True
    for _ in range(50):
        await flush(h)
    assert not h.watched.pending and h.watched.pending_bytes == 0


@pytest.mark.parametrize(
    'change',
    [
        lambda host: setattr(host, 'local_preview_batch', True),  # Phone-file session.
        lambda host: setattr(host, 'use_custom_stt', True),
        lambda host: setattr(host, 'is_multi_channel', True),
        lambda host: setattr(host.client_device_context, 'platform', 'macos'),
        lambda host: host.batch_record_capture.update(record_lane_owner=None),
    ],
)
async def test_sessions_outside_the_rule_never_dial(h, change):
    change(h.host)
    module.observe_client_state(h.receiver, VISIBLE)
    await flush(h)
    await settle(h)
    h.dial.assert_not_awaited()
    assert h.watched.socket is None


@pytest.mark.parametrize(
    'report',
    [
        {'foreground': False, 'transcript_visible': True},  # Contradictory: not trusted.
        {'foreground': True},  # Malformed.
        {'foreground': True, 'transcript_visible': False},
    ],
)
async def test_only_a_well_formed_visible_report_opens_the_stream(h, report):
    module.observe_client_state(h.receiver, report)
    await flush(h)
    await settle(h)
    h.dial.assert_not_awaited()


async def test_a_phone_whose_preview_request_was_refused_still_gets_the_stream(h):
    h.host.request.local_preview = True  # Asked for the on-phone preview...
    h.host.local_preview_batch = False  # ...and was not granted it, so its audio is on the socket.
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    h.dial.assert_awaited_once()


async def test_a_stale_visible_report_closes_the_stream(h):
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    assert h.watched.socket is h.raw
    h.watched.reported_at -= module.STALE_REPORT_SECONDS + 1
    await flush(h)
    h.raw.finish.assert_called_once()
    assert h.watched.socket is None


async def test_a_dead_provider_is_redialled_a_few_times_then_waits_for_the_page_to_reopen(h, monkeypatch):
    monkeypatch.setattr(module, 'RETRY_SECONDS', 0.0)
    module.observe_client_state(h.receiver, VISIBLE)
    for attempt in range(module.MAX_FAILURES):
        await flush(h)
        await settle(h)
        assert h.watched.socket is h.raw, attempt
        h.raw.is_connection_dead = True
        await flush(h)
        assert h.watched.socket is None
        h.raw.is_connection_dead = False
    assert h.watched.failed
    await flush(h)
    await settle(h)
    assert h.dial.await_count == module.MAX_FAILURES
    assert h.host.state.active
    # Closing and opening the page starts afresh.
    module.observe_client_state(h.receiver, HIDDEN)
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    assert h.dial.await_count == module.MAX_FAILURES + 1 and h.watched.socket is h.raw


async def test_a_dial_error_never_reaches_the_capture_loop(h):
    h.dial.side_effect = RuntimeError('synthetic dial failure')
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    assert h.watched.socket is None and h.watched.failures >= 1
    assert h.host.state.active


async def test_a_phone_that_has_gone_does_not_break_the_stream_or_capture(h):
    h.websocket.send_json.side_effect = RuntimeError('synthetic send after close')
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    h.dial.call_args.args[0]([word('synthetic', 0.0, 0.5)])
    await settle(h)
    assert h.host.state.active


async def test_a_report_that_arrived_before_the_session_was_batch_only_is_replayed(monkeypatch):
    h = build(monkeypatch)
    module.observe_client_state(h.receiver, VISIBLE)  # No stream object yet.
    module.attach_watched_stream(h.receiver)
    h.watched = h.receiver.watched_stream
    await settle(h)
    h.dial.assert_awaited_once()
    assert len(h.lifetime) == 1


async def test_shutdown_closes_the_stream_and_drains_it(h):
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await h.watched.shutdown()
    h.raw.finish.assert_called_once()
    h.aborted.assert_awaited_once_with(h.raw, timeout=2)
    assert h.watched.socket is None


async def test_idle_closed_stream_reopens_before_the_buffer_counts_as_sent(h):
    # STT-IDLE-001: the watched stream must await complete_send on an idle-closed socket.
    from tests.unit.fixtures.idle_stt_socket import IdleSocket

    socket = IdleSocket()
    h.dial.return_value = socket
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    assert h.watched.socket is socket
    socket.idle = True
    await flush(h)
    assert socket.completes == 1
    assert socket.sent[-1] == FRAME
    assert h.watched.socket is socket


async def test_failed_reopen_keeps_the_buffer_for_the_next_stream(h):
    from tests.unit.fixtures.idle_stt_socket import IdleSocket

    socket = IdleSocket(reopen_ok=False)
    h.dial.return_value = socket
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    socket.idle = True
    await flush(h)
    assert h.watched.socket is None
    assert socket.held_at_finish == 0  # Taken back before close() finished the stream.
    assert [pcm for pcm, _ in h.watched.pending] == [FRAME]


# --- an account this process has not seen: the flag store itself, not the environment override ---------------


class Store:
    """Stands in for the flag store read only; the answers go through the real per-process cache."""

    def __init__(self, monkeypatch, on=(EXPERIMENT,), broken=False):
        self.on, self.broken = set(on), broken
        monkeypatch.delenv(reliability_experiments.ENV, raising=False)
        monkeypatch.setattr(
            reliability_flags.omi_flags,
            'resolve_all',
            lambda keys, uid: {key: omi_flags.Resolved(self._is_on(key)) for key in keys},
        )
        monkeypatch.setattr(omi_flags, 'confirmed_seconds_ago', lambda: 0.0)
        # The rule names no account, so "on for everyone" is the same answer.
        monkeypatch.setattr(reliability_flags, '_everyone_answer', lambda key: (self._is_on(key), None))
        reliability_flags.reset()
        reliability_flags.configure()

    def _is_on(self, key):
        if self.broken:
            raise RuntimeError('store unreadable')
        return key in self.on


@pytest.fixture
def unseen(monkeypatch):
    def make(**store):
        h = build(monkeypatch, experiment=False)
        h.store = Store(monkeypatch, **store)
        return h

    yield make
    reliability_flags.reset()
    reliability_experiments.configure_resolver(None)


async def looked_up(h):
    await asyncio.wait_for(h.receiver._watched_lookup, timeout=2)
    h.watched = getattr(h.receiver, 'watched_stream', None)
    if h.watched is not None:
        await settle(h)


@pytest.mark.parametrize('report_first', [True, False], ids=['report-before-lookup', 'report-after-lookup'])
async def test_an_unseen_account_with_the_switch_on_gets_one_stream(unseen, report_first):
    h = unseen()
    module.attach_watched_stream(h.receiver)
    assert not hasattr(h.receiver, 'watched_stream')  # Session start did not wait for the lookup.
    if report_first:
        module.observe_client_state(h.receiver, VISIBLE)
        await flush(h)
    await looked_up(h)
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    h.dial.assert_awaited_once()
    assert h.watched.socket is h.raw
    assert len(h.lifetime) == 1


async def test_an_unseen_account_with_the_switch_off_gets_none(unseen):
    h = unseen(on=())
    module.attach_watched_stream(h.receiver)
    for _ in range(2):
        module.observe_client_state(h.receiver, VISIBLE)
        await flush(h)
        await looked_up(h)
    assert h.watched is None and h.lifetime == []
    h.dial.assert_not_awaited()


async def test_a_failed_lookup_opens_nothing_and_capture_goes_on_until_a_later_report_finds_the_switch(
    unseen, monkeypatch
):
    h = unseen(broken=True)
    module.attach_watched_stream(h.receiver)
    module.observe_client_state(h.receiver, VISIBLE)
    await looked_up(h)
    await flush(h)  # The receive path takes the audio as before.
    assert h.watched is None and h.host.state.active
    h.dial.assert_not_awaited()
    h.store.broken = False
    monkeypatch.setattr(reliability_flags, 'REFRESH_SECONDS', 0.0)
    module.observe_client_state(h.receiver, VISIBLE)
    await looked_up(h)
    h.dial.assert_awaited_once()


async def test_an_unseen_account_with_its_own_display_stream_gets_no_second_one(unseen):
    h = unseen(on=(EXPERIMENT, module.SUPERSEDED_BY))
    module.attach_watched_stream(h.receiver)
    module.observe_client_state(h.receiver, VISIBLE)
    await looked_up(h)
    await flush(h)
    h.dial.assert_not_awaited()


async def test_a_session_that_ended_during_the_lookup_attaches_nothing(unseen):
    h = unseen()
    module.attach_watched_stream(h.receiver)
    h.host.state.active = False
    await looked_up(h)
    assert h.watched is None and h.lifetime == []


async def test_two_sessions_of_one_account_each_get_their_own_stream(unseen, monkeypatch):
    first = unseen()
    second = build(monkeypatch, experiment=False)
    second.websocket.headers['x-device-id-hash'] = 'other phone'
    for h in (first, second):
        monkeypatch.setattr(module, 'process_audio_soniox', h.dial)
        module.attach_watched_stream(h.receiver)
        module.observe_client_state(h.receiver, VISIBLE)
        await looked_up(h) if h is first else await settle_known(h)
        h.dial.assert_awaited_once()
    assert first.watched is not second.watched
    module.observe_client_state(first.receiver, HIDDEN)
    assert first.watched.socket is None and second.watched.socket is second.raw


async def settle_known(h):
    h.watched = h.receiver.watched_stream  # The second session finds the account already learned.
    await settle(h)


def answer(on):
    reliability_flags._passes['owner'] = (frozenset({EXPERIMENT} if on else ()), time.monotonic())


async def attached(h):
    module.attach_watched_stream(h.receiver)
    await looked_up(h)


async def test_a_page_opened_after_the_answer_was_pushed_out_still_gets_words(unseen):
    h = unseen()
    await attached(h)
    reliability_flags._answers.clear()
    reliability_flags._passes.clear()  # Many other accounts on this server since.
    module.observe_client_state(h.receiver, VISIBLE)
    h.dial.assert_not_awaited()  # Not known again yet: nothing opens on a guess.
    await module.reliability_experiments.warm('owner')
    await flush(h)
    await settle(h)
    h.dial.assert_awaited_once()


async def test_a_page_closed_while_the_switch_reads_off_opens_nothing_when_it_reads_on_again(unseen):
    h = unseen()
    await attached(h)
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    assert h.watched.socket is h.raw
    answer(False)
    module.observe_client_state(h.receiver, HIDDEN)
    assert h.watched.socket is None
    answer(True)
    h.watched.next_open_at = 0.0
    await flush(h)
    await settle(h)
    h.dial.assert_awaited_once()


async def test_a_kept_report_keeps_its_age(monkeypatch):
    h = build(monkeypatch)
    h.host.server_batch_only = False
    module.observe_client_state(h.receiver, VISIBLE)
    h.host.server_batch_only = True
    h.receiver._watched_last_state_at -= module.STALE_REPORT_SECONDS + 1
    module.attach_watched_stream(h.receiver)
    await flush(h)
    assert h.receiver.watched_stream.opening is None


def refuse(monkeypatch, times):
    """The lookup pool refuses this many submissions, then works; returns what was sent to it."""
    sent_to_pool = []
    pool = reliability_flags.executors.get_rollout_executor()

    class Pool:
        def submit(self, *args):
            sent_to_pool.append(args)
            if len(sent_to_pool) <= times:
                raise reliability_flags.executors.ExecutorSaturatedError('full')
            return pool.submit(*args)

    monkeypatch.setattr(reliability_flags.executors, 'get_rollout_executor', Pool)
    return sent_to_pool


async def test_a_session_start_sends_one_lookup(unseen, monkeypatch):
    h = unseen()
    sent_to_pool = refuse(monkeypatch, 0)
    await attached(h)
    assert h.watched is not None and len(sent_to_pool) == 1


async def test_a_refused_lookup_is_sent_again_after_one_second_and_three_more(unseen, monkeypatch):
    h = unseen()
    h.host.wait = AsyncMock(return_value=False)
    refuse(monkeypatch, 5)  # The start's own check, then the lookup and the check after it, twice.
    await attached(h)
    assert [call.args for call in h.host.wait.await_args_list] == [(1.0,), (3.0,)]
    assert h.watched is not None and len(h.lifetime) == 1


async def test_a_refused_lookup_is_not_sent_again_once_the_session_ended(unseen, monkeypatch):
    h = unseen()
    h.host.wait = AsyncMock(return_value=True)
    sent_to_pool = refuse(monkeypatch, 3)
    await attached(h)
    h.host.wait.assert_awaited_once_with(1.0)
    assert h.watched is None and len(sent_to_pool) == 3


# --- counters ----------------------------------------------------------------------------------------------


def outcomes():
    names = ('opened', 'first_line', 'wanted', 'not_attached')
    return {name: module.OMI_LISTEN_WATCHED_STREAM_TOTAL.labels(outcome=name)._value.get() for name in names}


def counted(before):
    return {name: value - before[name] for name, value in outcomes().items() if value != before[name]}


def time_passes(h, *, opened=False):
    """Every wait of the session returns at once, with the page open for that much longer (``opened``: and its
    stream dialled by then)."""

    async def wait(seconds):
        if opened:
            await settle(h)
        if getattr(h.receiver, '_watched_open_since', None) is not None:
            h.receiver._watched_open_since -= seconds
        await asyncio.sleep(0)
        return False

    h.host.wait = wait


async def test_a_page_with_words_counts_one_stream_and_one_first_line(h):
    before = outcomes()
    time_passes(h, opened=True)
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await h.receiver._watched_counting
    module.observe_client_state(h.receiver, VISIBLE)  # The minute's repeat is the same page.
    await flush(h)
    for text in ('synthetic', 'words'):
        h.dial.call_args.args[0]([word(text, 0.0, 0.5)])
        await settle(h)
    assert counted(before) == {'opened': 1, 'first_line': 1, 'wanted': 1}


async def test_a_page_left_without_a_stream_is_counted_even_when_the_accounts_lookup_fails(unseen, monkeypatch):
    h = unseen()
    time_passes(h)
    monkeypatch.setattr(module.reliability_experiments, 'enabled_together', lambda names, uid: None)
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    await looked_up(h)
    await h.receiver._watched_counting
    assert counted(before) == {'wanted': 1, 'not_attached': 1}


@pytest.mark.parametrize('funded', [True, False], ids=['plan has hours', 'plan used up'])
async def test_a_page_opened_before_the_plan_was_read_is_counted_by_what_the_plan_says(unseen, monkeypatch, funded):
    h = unseen()
    time_passes(h)
    allowance = SimpleNamespace(remaining_seconds=None if funded else 0, reason='read', managed=funded)
    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', lambda *args, **kwargs: allowance)
    h.receiver.cap_admission = stt_cap_dispatch.LiveAdmission('owner')
    monkeypatch.setattr(module, 'attach_watched_stream', lambda receiver: None)  # The fault: nothing is attached.
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    await h.receiver._watched_counting
    assert counted(before) == ({'wanted': 1, 'not_attached': 1} if funded else {})


async def test_an_attached_session_whose_stream_did_not_open_counts_as_not_attached(h):
    time_passes(h)
    h.dial.side_effect = RuntimeError('provider down')
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await h.receiver._watched_counting
    assert h.watched.socket is None
    assert counted(before) == {'wanted': 1, 'not_attached': 1}


@pytest.mark.parametrize('case', ['switch off', 'phone shows its own words', 'plan used up', 'page closed', 'ended'])
async def test_a_page_this_stream_does_not_owe_words_is_not_counted(unseen, case):
    h = unseen(on=() if case == 'switch off' else (EXPERIMENT,))
    if case != 'ended':
        time_passes(h)
    h.host.local_preview_batch = case == 'phone shows its own words'
    if case == 'plan used up':
        h.receiver.cap_admission = SimpleNamespace(refresh=AsyncMock(), allowed=Mock(return_value=False))
    module.attach_watched_stream(h.receiver)
    await looked_up(h)
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    counting = h.receiver._watched_counting
    if case == 'page closed':
        module.observe_client_state(h.receiver, HIDDEN)
    await counting
    assert not {'wanted', 'not_attached'} & set(counted(before))


async def test_a_blocked_account_opens_no_stream(h):
    h.host.request.owner_persistence_blocked = asyncio.Event()
    h.host.request.owner_persistence_blocked.set()
    module.observe_client_state(h.receiver, VISIBLE)
    await flush(h)
    h.dial.assert_not_awaited()
    assert not h.watched.pending  # Its audio is not kept for a later stream either.


async def test_blocking_the_account_stops_its_audio_and_its_queued_lines(h):
    blocked = h.host.request.owner_persistence_blocked = asyncio.Event()
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    h.dial.call_args.args[0]([word('synthetic', 0.0, 0.4)])  # Queued: the sender has not run yet.
    blocked.set()
    await settle(h)
    await flush(h)
    assert sent(h) == []
    assert h.raw.send.call_count == 1
    h.raw.finish.assert_called_once()
    assert h.watched.socket is None and not h.watched.pending
    assert h.host.state.active is True  # Only the display stream closes here.


async def test_a_page_closed_and_opened_again_is_counted_only_once_it_stayed_open(h):
    clock = asyncio.Queue()
    h.host.wait = lambda seconds: clock.get()
    h.dial.side_effect = RuntimeError('provider down')
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    counting = h.receiver._watched_counting
    await asyncio.sleep(0)
    h.receiver._watched_open_since -= 4.9
    module.observe_client_state(h.receiver, HIDDEN)
    module.observe_client_state(h.receiver, VISIBLE)
    clock.put_nowait(False)
    await asyncio.sleep(0.01)
    assert not counting.done() and counted(before) == {}  # The second opening has only just begun.
    h.receiver._watched_open_since -= module.WANTED_AFTER_SECONDS
    clock.put_nowait(False)
    await asyncio.wait_for(counting, timeout=1)
    assert counted(before) == {'wanted': 1, 'not_attached': 1}


async def test_a_page_closed_too_soon_leaves_the_count_to_the_next_opening(h):
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    first = h.receiver._watched_counting
    module.observe_client_state(h.receiver, {'foreground': False, 'transcript_visible': True})
    await asyncio.wait_for(first, timeout=1)
    assert h.receiver._watched_counting is None
    time_passes(h)
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await h.receiver._watched_counting
    assert counted(before)['wanted'] == 1


async def test_a_stream_that_arrives_while_the_plan_is_read_still_counts_as_late(h):
    time_passes(h)
    h.dial.side_effect = RuntimeError('provider down')
    reading, release = asyncio.Event(), asyncio.Event()

    class Admission:
        reason, managed = 'allowance_unavailable', True
        refreshes = 0

        async def refresh(self, *, force):
            self.refreshes += 1
            reading.set()
            await release.wait()
            self.reason = 'admitted'

        def allowed(self, provider):
            return self.reason == 'admitted'

    h.receiver.cap_admission = Admission()
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    await reading.wait()
    await asyncio.sleep(0.01)
    h.watched.socket = h.raw
    release.set()
    await h.receiver._watched_counting
    assert counted(before) == {'wanted': 1, 'not_attached': 1}


async def test_a_plan_that_was_read_is_not_read_again_for_the_count(h):
    time_passes(h)
    h.receiver.cap_admission = admission = SimpleNamespace(
        reason='admitted', refresh=AsyncMock(), allowed=Mock(return_value=True)
    )
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await h.receiver._watched_counting
    admission.refresh.assert_not_awaited()


async def test_the_first_page_on_a_new_server_asks_the_real_rule_for_everyone(unseen, monkeypatch):
    answer_for_everyone = reliability_flags._everyone_answer
    h = unseen(on=())  # The account's own lookup finds nothing: the fault.
    monkeypatch.setattr(reliability_flags, '_everyone_answer', answer_for_everyone)
    rule = reliability_flags.omi_flags.FlagRule.from_doc(EXPERIMENT, {'active': True, 'rollout_percentage': 100})
    held = reliability_flags.omi_flags.Snapshot(1, {EXPERIMENT: rule})
    monkeypatch.setattr(reliability_flags.omi_flags, 'snapshot', lambda: held)
    time_passes(h)
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    await h.receiver._watched_counting
    assert counted(before) == {'wanted': 1, 'not_attached': 1}


async def test_every_counter_is_exported_from_zero(monkeypatch):
    registry = prometheus_client.CollectorRegistry()
    counter = functools.partial(prometheus_client.Counter, registry=registry)
    monkeypatch.setattr(prometheus_client, 'Counter', counter)
    spec = importlib.util.spec_from_file_location('watched_stream_at_start', module.__file__)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))  # As a server that has just started.
    for name in ('opened', 'failed', 'first_line', 'wanted', 'not_attached'):
        assert registry.get_sample_value('omi_listen_watched_stream_total', {'outcome': name}) == 0


async def test_each_stream_counts_its_own_first_line(h):
    before = outcomes()
    for _ in range(2):
        module.observe_client_state(h.receiver, VISIBLE)
        h.watched.next_open_at = 0.0
        await flush(h)
        await settle(h)
        await flush(h)
        h.dial.call_args.args[0]([word('synthetic', 0.0, 0.5)])
        await settle(h)
        module.observe_client_state(h.receiver, HIDDEN)
    assert counted(before) == {'opened': 2, 'first_line': 2}


# --- the lookup's own guards --------------------------------------------------------------------------------


async def test_a_second_attach_during_the_lookup_starts_no_second_one(unseen):
    h = unseen()
    module.attach_watched_stream(h.receiver)
    lookup = h.receiver._watched_lookup
    module.attach_watched_stream(h.receiver)
    module.observe_client_state(h.receiver, VISIBLE)
    assert h.receiver._watched_lookup is lookup
    await looked_up(h)
    assert len(h.lifetime) == 1


async def test_a_session_no_longer_batch_only_after_the_lookup_attaches_nothing(unseen):
    h = unseen()
    module.attach_watched_stream(h.receiver)
    h.host.server_batch_only = False
    await looked_up(h)
    assert h.watched is None and h.lifetime == []


@pytest.mark.parametrize('report', [HIDDEN, {'foreground': False, 'transcript_visible': True}])
async def test_only_an_open_page_asks_again_after_a_failed_lookup(unseen, report):
    h = unseen(broken=True)
    await attached(h)
    lookup = h.receiver._watched_lookup
    module.observe_client_state(h.receiver, report)
    assert h.receiver._watched_lookup is lookup
    module.observe_client_state(h.receiver, VISIBLE)
    assert h.receiver._watched_lookup is not lookup
    await looked_up(h)


async def test_one_switch_known_alone_opens_nothing(unseen):
    """A worker thread elsewhere has learned instant_live_text by itself; the account also has its own stream."""
    h = unseen(on=(EXPERIMENT, module.SUPERSEDED_BY))
    reliability_flags._answers[(EXPERIMENT, 'owner')] = (True, time.monotonic())
    module.attach_watched_stream(h.receiver)
    module.observe_client_state(h.receiver, VISIBLE)
    await flush(h)
    await looked_up(h)
    await flush(h)
    h.dial.assert_not_awaited()


# --- the plan ----------------------------------------------------------------------------------------------


def plan(h, monkeypatch, *, hours, reason='admitted'):
    """A session under plan enforcement; ``hours`` can change, and every read of it is counted."""
    state = SimpleNamespace(hours=hours, reads=0)

    def read(*args, **kwargs):
        state.reads += 1
        return SimpleNamespace(remaining_seconds=None if state.hours else 0, reason=reason, managed=state.hours)

    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', read)
    h.receiver.cap_admission = stt_cap_dispatch.LiveAdmission('owner')
    return state


async def test_no_credits_outside_plan_enforcement_opens_no_stream_until_there_are_some(h):
    h.host.user_has_credits = False
    module.observe_client_state(h.receiver, VISIBLE)
    await flush(h)
    await settle(h)
    h.dial.assert_not_awaited()
    assert not h.watched.pending and h.host.state.active
    h.host.user_has_credits = True  # The usage loop's next read.
    await flush(h)
    await settle(h)
    h.dial.assert_awaited_once()


async def test_an_account_the_enforcement_does_not_decide_for_keeps_the_credit_decision(h, monkeypatch):
    plan(h, monkeypatch, hours=True, reason='dispatch_scope_disabled')
    h.host.user_has_credits = False
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    h.dial.assert_not_awaited()


@pytest.mark.parametrize('reason', ['plan_allowance_exhausted', 'allowance_unavailable'])
async def test_a_denied_page_reads_the_plan_once_and_the_usage_loop_brings_words_back(h, monkeypatch, reason):
    monkeypatch.setattr(module, 'RETRY_SECONDS', 0.0)
    state = plan(h, monkeypatch, hours=False, reason=reason)
    module.observe_client_state(h.receiver, VISIBLE)
    for _ in range(34):
        await flush(h)
        await settle(h)
    h.dial.assert_not_awaited()
    assert state.reads == 1
    state.hours = True
    await h.receiver.cap_admission.refresh(force=False)  # What the usage loop does every minute.
    await flush(h)
    await settle(h)
    h.dial.assert_awaited_once()


@pytest.mark.parametrize('enforced', [True, False], ids=['plan enforcement', 'credits'])
async def test_a_plan_used_up_while_watching_stops_the_words_and_not_the_recording(h, monkeypatch, enforced):
    state = plan(h, monkeypatch, hours=True) if enforced else None
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    assert h.raw.send.call_count == 1
    if enforced:
        state.hours = False
        await h.receiver.cap_admission.refresh(force=False)
    else:
        h.host.user_has_credits = False
    await flush(h)
    assert h.raw.send.call_count == 1
    h.raw.finish.assert_called_once()
    assert h.watched.socket is None and h.host.state.active


async def test_a_plan_read_that_fails_opens_nothing_and_is_not_repeated(h, monkeypatch):
    monkeypatch.setattr(module, 'RETRY_SECONDS', 0.0)
    reads = Mock(side_effect=RuntimeError('plan unreadable'))
    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', reads)
    h.receiver.cap_admission = stt_cap_dispatch.LiveAdmission('owner')
    module.observe_client_state(h.receiver, VISIBLE)
    for _ in range(5):
        await flush(h)
        await settle(h)
    h.dial.assert_not_awaited()
    assert reads.call_count == 1 and h.host.state.active

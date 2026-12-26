# LIFECYCLE: permanent
"""What a watched stream may never do: send or show one recording's sound under another, spend past the plan, outlive an
"off" the store cannot tell us about, trust a malformed rule or an unknown recogniser, or run beside another paid stream
of the same phone."""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis import FakeAsyncRedis

from config import reliability_experiments
from routers.listen import live_words, watched_slot
from routers.listen import watched_stream as module
from tests.unit.test_listen_lifecycle_epoch_loop import _Controller, _Host, _row, _steady
from tests.unit.test_omi_flags import FakeStore
from tests.unit.test_reliability_experiment_live_words import Phone, start, until
from tests.unit.test_reliability_experiment_watched_stream import (
    HIDDEN,
    VISIBLE,
    build,
    flush,
    outcomes,
    sent,
    settle,
    word,
)
from utils import omi_flags, reliability_flags, stt_cap_dispatch

ONE, TWO, THREE = (bytes([value, 0]) * 160 for value in (1, 2, 3))
SECOND = b'\x01\x00' * 16000
SWITCH, VENDOR = module.EXPERIMENT, module.SUPERSEDED_BY
ON, OFF = {'active': True, 'rollout_percentage': 100}, {'active': False, 'rollout_percentage': 0}


def attached(monkeypatch, **options):
    h = build(monkeypatch, **options)
    module.attach_watched_stream(h.receiver)
    h.watched = h.receiver.watched_stream
    return h


@pytest.fixture
def h(monkeypatch):
    return attached(monkeypatch)


def provider(h):
    """Which frames the provider was given."""
    return [call.args[0][0] for call in h.raw.send.call_args_list]


async def opened(h):
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    assert h.watched.socket is h.raw


# --- one recording ------------------------------------------------------------------------------------


def lifecycle(h, monkeypatch, row):
    """The real once-a-few-seconds check of the stored recording, over this session's state."""
    monkeypatch.setenv('LISTEN_LIFECYCLE_EPOCH', 'off')
    host = _Host(lambda now: row and _row(now, **row), _steady(), iterations=2)
    host.state, host.receiver = h.host.state, h.receiver
    host.state.last_audio_received_time = None
    host.client_device_context = h.host.client_device_context
    return _Controller(host)


@pytest.mark.parametrize('row', [{'deleted': True}, {'status': 'processing'}, None], ids=['deleted', 'ended', 'gone'])
async def test_a_recording_that_is_over_loses_its_stream_and_its_sound_without_new_audio(h, monkeypatch, row):
    await opened(h)
    await flush(h, ONE)
    late = h.dial.await_args.args[0]
    h.watched.dirty['line'] = {'id': 'line', 'speaker': 'SPEAKER_00', 'start': 0, 'end': 1, 'text': 'synthetic'}
    recording = h.host.state.current_conversation_id
    controller = lifecycle(h, monkeypatch, row)
    controller._rotation_retry_at = controller.clock()
    await controller._lifecycle_iteration(recording)
    assert h.watched.socket is None and not h.watched.pending and not h.watched.dirty
    h.raw.finish.assert_called_once()
    h.host.state.active = True
    late([word('synthetic', 0.0, 0.1)])
    await flush(h, TWO)
    await settle(h)
    assert provider(h) == [1] and sent(h) == [] and not h.watched.pending
    # The next recording starts clean.
    h.host.state.current_conversation_id = 'successor'
    await flush(h, THREE)
    await settle(h)
    await flush(h, THREE)
    assert provider(h) == [1, 3, 3]


async def test_sound_held_for_a_deleted_recording_is_not_sent_for_the_next_one(h, monkeypatch):
    await flush(h, ONE)
    assert h.watched.pending
    controller = lifecycle(h, monkeypatch, None)
    await controller._lifecycle_act('conversation', await controller._lifecycle_plan('conversation', None))
    assert not h.watched.pending
    h.host.state.active = True
    await controller._switch_recording('successor')
    await opened(h)
    await flush(h, TWO)
    assert provider(h) == [2]


async def test_moving_to_another_recording_closes_the_stream_at_once(h, monkeypatch):
    await opened(h)
    await flush(h, ONE)
    await lifecycle(h, monkeypatch, {})._switch_recording('successor')
    assert h.watched.socket is None
    h.raw.finish.assert_called_once()


async def test_words_of_the_previous_recording_never_reach_the_next_ones_page(h):
    await opened(h)
    await flush(h, ONE)
    late = h.dial.await_args.args[0]
    late([word('synthetic', 0.0, 0.1)])  # Queued: its sender has not run yet.
    h.host.state.current_conversation_id = 'successor'  # Nothing told the stream, and no audio has come since.
    await settle(h)
    late([word('words', 0.1, 0.2)])
    await settle(h)
    assert sent(h) == []


async def test_a_stream_dialled_for_the_previous_recording_is_dropped(h):
    arrived, release = asyncio.Event(), asyncio.Event()

    async def slow(*args, **kwargs):
        arrived.set()
        await release.wait()
        return h.raw

    h.dial.side_effect = slow
    module.observe_client_state(h.receiver, VISIBLE)
    await asyncio.wait_for(arrived.wait(), 1)
    h.host.state.current_conversation_id = 'successor'
    release.set()
    await settle(h)
    assert h.watched.socket is None
    h.aborted.assert_awaited_once()


async def test_sound_from_before_the_first_recording_belongs_to_it(monkeypatch):
    h = build(monkeypatch)
    h.host.state.current_conversation_id = None
    module.attach_watched_stream(h.receiver)
    h.watched = h.receiver.watched_stream
    await flush(h, ONE)
    h.host.state.current_conversation_id = 'conversation'
    await opened(h)
    await flush(h, TWO)
    assert provider(h) == [1, 2]


@pytest.mark.parametrize(('setting', 'value'), [('private_cloud_sync_enabled', False), ('server_batch_byok', True)])
async def test_a_setting_that_changes_while_watching_stops_the_sound(h, setting, value):
    await opened(h)
    await flush(h, ONE)
    setattr(h.host, setting, value)
    await flush(h, TWO)
    assert provider(h) == [1] and h.watched.socket is None


# --- the plan -----------------------------------------------------------------------------------------


@pytest.fixture
def retries_at_once(monkeypatch):
    monkeypatch.setattr(module, 'RETRY_SECONDS', 0.0)


def enforce_plan(h, monkeypatch, read):
    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', read)
    h.receiver.cap_admission = stt_cap_dispatch.LiveAdmission('owner')
    return h.receiver.cap_admission


def balance(h, monkeypatch, *answers):
    """Plan enforcement whose reads answer with these seconds, one after another."""
    left = list(answers)

    def read(*args, **kwargs):
        seconds = left.pop(0) if len(left) > 1 else left[0]
        reason = 'admitted' if seconds else 'plan_allowance_exhausted'
        return SimpleNamespace(remaining_seconds=seconds, reason=reason, managed=bool(seconds))

    reads = Mock(side_effect=read)
    enforce_plan(h, monkeypatch, reads)
    return reads


async def test_the_stream_and_the_count_share_one_plan_read(h, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    reads = []

    def slow(*args, **kwargs):
        reads.append(1)
        entered.set()
        assert release.wait(5)
        return SimpleNamespace(remaining_seconds=100, reason='admitted', managed=True)

    enforce_plan(h, monkeypatch, slow)

    async def wait(seconds):
        h.receiver._watched_open_since -= seconds
        return False

    h.host.wait = wait
    module.observe_client_state(h.receiver, VISIBLE)
    await asyncio.to_thread(entered.wait, 2)
    counting = h.receiver._watched_counting
    await asyncio.sleep(0.05)
    assert not counting.done()
    release.set()
    await asyncio.wait_for(counting, 2)
    await settle(h)
    assert len(reads) == 1 and h.watched.socket is h.raw


async def test_an_older_plan_answer_does_not_undo_a_newer_denial(h, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    reads = []

    def read(*args, **kwargs):
        reads.append(1)
        if len(reads) == 1:
            entered.set()
            assert release.wait(5)
            return SimpleNamespace(remaining_seconds=10, reason='admitted', managed=True)
        return SimpleNamespace(remaining_seconds=0, reason='plan_allowance_exhausted', managed=False)

    admission = enforce_plan(h, monkeypatch, read)
    module.observe_client_state(h.receiver, VISIBLE)
    await asyncio.to_thread(entered.wait, 2)
    await admission.refresh(force=False)  # The usage loop's read starts later and answers first.
    release.set()
    await settle(h)
    await flush(h)
    assert admission.reason == 'plan_allowance_exhausted' and not admission.allowed('soniox')
    h.dial.assert_not_awaited()


async def test_one_second_left_on_the_plan_is_one_second_of_words(h, retries_at_once, monkeypatch):
    balance(h, monkeypatch, 1)
    await opened(h)
    for _ in range(34):
        await flush(h, SECOND)
        await settle(h)
    assert h.raw.send.call_count == 1 and h.watched.socket is None
    await h.receiver.cap_admission.refresh()  # Batch has not billed that second yet: the same second is not given twice.
    for _ in range(3):
        await flush(h, SECOND)
        await settle(h)
    assert h.raw.send.call_count == 1 and h.host.state.active


async def test_less_than_one_frame_left_closes_the_stream_and_does_not_dial_again(h, retries_at_once, monkeypatch):
    balance(h, monkeypatch, 1.5)
    await opened(h)
    for _ in range(5):
        await flush(h, SECOND)
        await settle(h)
    assert h.raw.send.call_count == 1 and h.dial.await_count == 1


async def test_seconds_the_plan_has_billed_since_are_not_counted_a_second_time(h, monkeypatch):
    balance(h, monkeypatch, 3, 1)
    await opened(h)
    await flush(h, SECOND)
    await flush(h, SECOND)
    await h.receiver.cap_admission.refresh()  # 3 -> 1: both seconds are billed now, and one is left.
    await flush(h, SECOND)
    assert h.raw.send.call_count == 3 and h.watched.socket is h.raw
    await flush(h, SECOND)
    assert h.raw.send.call_count == 3 and h.watched.socket is None


async def test_held_sound_counts_against_the_plan_too(h, monkeypatch):
    balance(h, monkeypatch, 1)
    await flush(h, SECOND)
    await flush(h, SECOND)
    await opened(h)
    await flush(h, SECOND)
    assert h.raw.send.call_count == 1 and h.watched.socket is None and not h.watched.pending


# --- the switch ---------------------------------------------------------------------------------------


@pytest.fixture
def store(monkeypatch):
    reliability_flags.reset()
    reliability_flags.configure()
    fake = FakeStore(docs={SWITCH: ON, VENDOR: OFF})
    fake.now = 1000.0
    monkeypatch.setattr(omi_flags, 'store', fake)
    monkeypatch.setattr(omi_flags, 'time', SimpleNamespace(monotonic=lambda: fake.now))
    monkeypatch.setattr(omi_flags, '_cache', omi_flags._SnapshotCache())
    monkeypatch.setattr(reliability_flags, '_now', lambda: fake.now)
    yield fake
    reliability_flags.reset()
    reliability_experiments.configure_resolver(None)


async def session(monkeypatch, uid='owner'):
    h = build(monkeypatch, experiment=False)
    h.host.request.uid = uid
    await reliability_experiments.warm(uid)
    module.attach_watched_stream(h.receiver)
    module.observe_client_state(h.receiver, VISIBLE)
    if lookup := getattr(h.receiver, '_watched_lookup', None):
        await asyncio.wait_for(lookup, 2)
    h.watched = getattr(h.receiver, 'watched_stream', None)
    if h.watched is not None:
        await settle(h)
    return h


async def test_a_store_that_stays_unreadable_ends_the_stream_and_opens_no_new_one(store, monkeypatch):
    h = await session(monkeypatch)
    await flush(h, ONE)
    store.fail = True
    store.now += 100
    await reliability_experiments.warm('owner')
    await flush(h, TWO)
    assert provider(h) == [1, 2]  # A short outage does not take the words away.
    store.now += 81
    await flush(h, THREE)
    assert provider(h) == [1, 2] and h.watched.socket is None
    await reliability_experiments.warm('owner')
    await flush(h, THREE)
    late = await session(monkeypatch, 'another')
    assert provider(h) == [1, 2] and late.watched is None
    store.fail = False
    store.now += 61
    await reliability_experiments.warm('owner')
    h.watched.next_open_at = 0.0
    await flush(h, THREE)
    await settle(h)
    assert h.watched.socket is not None


@pytest.mark.parametrize(
    ('key', 'broken'),
    [
        (SWITCH, {'deny_uids': 'owner'}),
        (SWITCH, {'deny_uids': [7]}),
        (SWITCH, {'allow_uids': 'owner'}),
        (SWITCH, {'rollout_percentage': 101}),
        (SWITCH, {'rollout_percentage': -1, 'allow_uids': ['owner']}),
        (SWITCH, {'rollout_percentage': '100'}),
        (SWITCH, {'rollout_percentage': True, 'allow_uids': ['owner']}),
        (VENDOR, {'active': True, 'rollout_percentage': 100, 'platforms': ['invalid']}),
        (VENDOR, {'active': 'true'}),
    ],
)
async def test_a_malformed_rule_in_the_pair_opens_nothing(store, monkeypatch, key, broken):
    store.docs[key] = {**store.docs[key], **broken}
    h = await session(monkeypatch)
    assert h.watched is None
    h.dial.assert_not_awaited()


async def test_a_malformed_rule_elsewhere_changes_nothing(store, monkeypatch):
    store.docs['fast_end_feedback'] = {**ON, 'deny_uids': 'owner'}
    assert (await session(monkeypatch)).watched.socket is not None


# --- whose recogniser ---------------------------------------------------------------------------------


def mark(monkeypatch, answer):
    """What the stored mark says from now on; an exception is raised."""
    read = Mock(side_effect=[answer] * 9)
    monkeypatch.setattr(module, 'live_words_uses_omi_recognizer', read)
    return read


@pytest.mark.parametrize('answer', [False, None, 1 / 3, RuntimeError('unreadable')], ids=str)
async def test_an_account_not_known_to_use_omis_recogniser_gets_no_stream(h, retries_at_once, monkeypatch, answer):
    read = mark(monkeypatch, answer)
    module.observe_client_state(h.receiver, VISIBLE)
    for _ in range(5):
        await settle(h)
        await flush(h)
    h.dial.assert_not_awaited()
    assert read.call_count == 1 and h.watched.failures == 0  # Asked again later, not with every frame.
    h.watched.next_open_at = 0.0
    mark(monkeypatch, True)
    await flush(h)
    await settle(h)
    h.dial.assert_awaited_once()


@pytest.mark.parametrize('answer', [False, RuntimeError('unreadable')], ids=['changed', 'unread'])
async def test_an_open_stream_asks_again_each_minute_and_ends_when_the_mark_is_gone(h, monkeypatch, answer):
    await opened(h)
    await flush(h, ONE)
    checking = running(h)
    read = mark(monkeypatch, answer)
    await asyncio.sleep(0.05)
    read.assert_not_called()
    h.watched.recogniser_check_at = 0.0  # A minute later.
    await until(lambda: h.watched.socket is None)
    await flush(h, TWO)
    assert provider(h) == [1] and read.call_count == 1
    h.host.state.active = False
    await asyncio.wait_for(checking, 2)


@pytest.mark.parametrize(('answer', 'counts'), [(False, 0), (RuntimeError('unreadable'), 1)], ids=['not omi', 'unread'])
async def test_a_page_is_owed_words_unless_the_account_uses_another_recogniser(h, monkeypatch, answer, counts):
    mark(monkeypatch, answer)

    async def wait(seconds):
        await settle(h)
        h.receiver._watched_open_since -= seconds
        return False

    h.host.wait = wait
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    await asyncio.wait_for(h.receiver._watched_counting, 2)
    assert outcomes()['not_attached'] - before['not_attached'] == counts


# --- one paid stream per phone ------------------------------------------------------------------------


@pytest.fixture
def quick_places(monkeypatch):
    monkeypatch.setattr(watched_slot, 'POLL_SECONDS', 0.01)
    monkeypatch.setattr(live_words, 'SLOT_RENEW_SECONDS', 0)


def places_in(monkeypatch, redis):
    monkeypatch.setattr(live_words, 'get_async_redis_client', redis)


@pytest.fixture
def phone(quick_places, monkeypatch):
    """The phone's own ``/v4/live-words`` connection, for the same phone as ``h``."""
    raw = SimpleNamespace(send=Mock(return_value=True), finish=Mock(), is_connection_dead=False)
    monkeypatch.setattr(live_words, 'process_audio_soniox', AsyncMock(return_value=raw))
    monkeypatch.setattr(live_words, 'abort_replay_socket', AsyncMock())
    monkeypatch.setattr(live_words, 'RECEIVE_POLL_SECONDS', 0.02)
    monkeypatch.setattr(live_words, '_admit_fallback', Mock())  # Its rule is off: the display-only fallback.
    phone = Phone('phone')
    phone.headers['x-app-platform'] = 'android'
    phone.raw = raw
    return phone


def running(h):
    """The stream's own once-a-second check, sped up."""

    async def wait(seconds):
        await asyncio.sleep(0.01)
        return not h.host.state.active

    h.host.wait = wait
    h.watched.slot.renew_at = 0.0
    return asyncio.create_task(h.watched.run())


async def test_no_stream_opens_while_the_phones_own_connection_is_there(h, phone):
    task = start(phone)
    phone.audio(ONE)
    await until(lambda: phone.raw.send.call_count == 1)
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h, TWO)
    h.dial.assert_not_awaited()
    assert h.watched.slot.busy
    phone.leave()
    await asyncio.wait_for(task, 2)
    h.watched.next_open_at = 0.0
    await flush(h, TWO)
    await settle(h)
    await flush(h, THREE)
    assert provider(h) == [3]  # What was held meanwhile went to the other connection: it is not paid for twice.


async def test_a_page_whose_words_come_from_the_phones_own_connection_is_not_counted(h, phone):
    task = start(phone)
    await until(lambda: phone.accepted)

    async def wait(seconds):
        await settle(h)
        h.receiver._watched_open_since -= seconds
        return False

    h.host.wait = wait
    before = outcomes()
    module.observe_client_state(h.receiver, VISIBLE)
    await asyncio.wait_for(h.receiver._watched_counting, 2)
    assert outcomes() == before
    phone.leave()
    await asyncio.wait_for(task, 2)


async def test_the_phones_own_connection_waits_until_this_stream_is_cut(h, phone):
    order = []
    h.aborted.side_effect = lambda *args, **kwargs: order.append('cut')
    dial = live_words.process_audio_soniox
    dial.side_effect = lambda *args, **kwargs: order.append('dialled') or phone.raw
    await opened(h)
    await flush(h, ONE)
    checking = running(h)
    task = start(phone)
    phone.audio(TWO)
    await until(lambda: phone.raw.send.call_count == 1, timeout=3)
    await flush(h, THREE)
    assert order == ['cut', 'dialled'] and provider(h) == [1]
    phone.leave()
    await asyncio.wait_for(task, 2)
    h.host.state.active = False
    await asyncio.wait_for(checking, 2)


async def test_a_later_session_of_the_phone_takes_the_words_and_keeps_them(h, quick_places, monkeypatch):
    await opened(h)
    await asyncio.sleep(0.002)
    redis = live_words.get_async_redis_client
    later = attached(monkeypatch)
    places_in(monkeypatch, redis)
    checking = running(h)
    monkeypatch.setattr(module, 'process_audio_soniox', later.dial)
    module.observe_client_state(later.receiver, VISIBLE)
    await settle(later)
    assert h.watched.socket is None and later.watched.socket is later.raw
    h.watched.next_open_at = 0.0
    await flush(h, ONE)
    await settle(h)
    assert h.watched.socket is None and h.watched.slot.busy and later.watched.slot.held()
    h.host.state.active = False
    await asyncio.wait_for(checking, 2)


async def test_another_phone_of_the_account_has_its_own_place(h, monkeypatch):
    await opened(h)
    redis = live_words.get_async_redis_client
    other = build(monkeypatch)
    places_in(monkeypatch, redis)
    other.websocket.headers['x-device-id-hash'] = 'other phone'
    module.attach_watched_stream(other.receiver)
    other.watched = other.receiver.watched_stream
    await opened(other)
    assert h.watched.slot.held() and other.watched.slot.held()


async def test_without_the_shared_store_nothing_opens(h, monkeypatch):
    places_in(monkeypatch, AsyncMock(side_effect=ConnectionError('synthetic')))
    module.observe_client_state(h.receiver, VISIBLE)
    await settle(h)
    await flush(h)
    h.dial.assert_not_awaited()
    assert h.host.state.active


async def test_a_place_that_was_not_renewed_in_time_sends_nothing_more(h):
    await opened(h)
    await flush(h, ONE)
    h.watched.slot.valid_until = 0.0
    await flush(h, TWO)
    assert provider(h) == [1] and h.watched.socket is None


async def test_a_closed_page_gives_the_place_back(h):
    await opened(h)
    checking = running(h)
    module.observe_client_state(h.receiver, HIDDEN)
    await until(lambda: h.watched.slot.key is None)
    redis = await live_words.get_async_redis_client()
    await until(lambda: not h.watched.slot._lock.locked())
    assert await redis.keys('live_words:*') == []
    h.host.state.active = False
    await asyncio.wait_for(checking, 2)

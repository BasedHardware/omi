"""Every live minute is counted once, and a balance that cannot be refreshed still runs down.

A usage write whose reply was lost used to be counted again by the closing flush, a failed closing write was lost and
cut the teardown short, and a failed balance read ended the recording.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from models.users import PlanType
from routers.listen import runtime as listen_runtime, usage_intervals
from routers.listen.contracts import ListenLimits, ListenSessionState
from utils import analytics, stt_cap_dispatch as cap
from utils.stt.streaming import STTService


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture
def session(monkeypatch):
    """A recording that has run since t=1000, over a store that counts each key once."""
    world = SimpleNamespace(now=1000.0, faults=[], counted={}, unkeyed=[], writes=[])

    def record_usage(uid, **usage):
        fault = world.faults.pop(0) if world.faults else None
        world.writes.append(usage)
        if fault == 'refused':
            raise ConnectionError('synthetic')
        key = usage.get('idempotency_key')
        if key is None:
            world.unkeyed.append(usage)
        else:
            world.counted.setdefault(key, usage)
        if fault == 'reply lost':
            raise TimeoutError('synthetic')

    class Persistence:
        async def call(self, function, *args, **kwargs):
            await asyncio.sleep(0)
            return function(*args, **kwargs)

    monkeypatch.setattr(usage_intervals, 'AFTER_CLOSE_RETRY_SECONDS', (0, 0, 60))
    monkeypatch.setattr(listen_runtime, 'record_usage', record_usage)
    monkeypatch.setattr(listen_runtime.time, 'time', lambda: world.now)
    runtime = object.__new__(listen_runtime.ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='synthetic', source='omi')
    runtime.use_custom_stt = False
    runtime.stt_service = STTService.parakeet
    runtime.persistence = Persistence()
    runtime.limits = ListenLimits(credits_refresh_seconds=900)
    runtime.receiver = SimpleNamespace(vad_gate=None, cap_admission=None)
    runtime.user_has_credits = True
    runtime.state = ListenSessionState(last_usage_record_timestamp=1000.0, last_audio_received_time=1000.0)
    world.runtime = runtime

    async def flush(*, final=False, words=0):
        world.now += 60
        runtime.state.last_audio_received_time = world.now
        runtime.state.words_transcribed_since_last_record += words
        return await runtime._flush_usage(final=final)

    world.flush = flush
    world.total = lambda field: sum(row.get(field, 0) for row in [*world.counted.values(), *world.unkeyed])
    return world


@pytest.mark.anyio
@pytest.mark.parametrize('fault', ['reply lost', 'refused'])
async def test_a_minute_whose_write_failed_is_counted_once(session, fault):
    session.faults = [fault]
    try:
        assert await session.flush(words=100) == 60
    except (TimeoutError, ConnectionError):
        pass  # the old flush raised; the recording ended and its closing flush counted the window again
    await session.flush(words=50)
    await session.flush(final=True, words=7)
    assert session.total('transcription_seconds') == 180
    assert session.total('words_transcribed') == 157


@pytest.mark.anyio
async def test_a_late_write_keeps_its_own_hour_and_numbers(session):
    session.faults = ['refused', 'refused']
    await session.flush(words=3)
    await session.flush(words=4)
    await session.flush(words=5)
    first = [usage for usage in session.writes if usage['idempotency_key'].endswith('-1')]
    assert len(first) == 3 and first[0] == first[1] == first[2]
    assert [usage['words_transcribed'] for usage in session.counted.values()] == [3, 4, 5]


@pytest.mark.anyio
async def test_the_last_minute_is_still_written_after_the_session_closed(session, monkeypatch):
    tasks = []
    monkeypatch.setattr(
        listen_runtime, 'start_background_task', lambda coro, *, name: tasks.append(asyncio.ensure_future(coro))
    )
    session.faults = ['refused', 'reply lost']
    assert await session.flush(final=True, words=9) == 60  # teardown goes on
    assert session.counted == {} and len(tasks) == 1
    await tasks[0]
    assert session.total('transcription_seconds') == 60 and session.total('words_transcribed') == 9
    assert session.runtime.live_usage.owed_seconds == 0


@pytest.mark.anyio
async def test_minutes_that_are_given_up_are_reported(session, monkeypatch):
    reported = Mock()
    monkeypatch.setattr(usage_intervals, 'record_fallback', reported)
    session.faults = ['refused'] * 9
    await session.flush()
    retry = asyncio.ensure_future(session.runtime.live_usage.settle_after_close(session.runtime._write_usage))
    await asyncio.sleep(0.05)
    retry.cancel()  # the server stops before the store is back
    await asyncio.gather(retry, return_exceptions=True)
    assert reported.call_args.kwargs['outcome'] == 'exhausted'


@pytest.mark.anyio
async def test_words_that_arrive_during_the_write_belong_to_the_next_interval(session):
    flush = asyncio.ensure_future(session.flush(words=3))
    await asyncio.sleep(0)
    session.runtime.state.words_transcribed_since_last_record += 4
    await flush
    await session.flush()
    assert [usage['words_transcribed'] for usage in session.counted.values()] == [3, 4]


def _allowance(remaining, reason='available'):
    return lambda _uid, source: SimpleNamespace(remaining_seconds=remaining, reason=reason)


def _balance(session, monkeypatch, *, cached, read):
    state = session.runtime.state
    state.remaining_seconds_cache, state.remaining_seconds_cache_initialized = cached, True
    state.remaining_seconds_cache_ts = session.now
    monkeypatch.setattr(listen_runtime.user_db, 'get_user_valid_subscription', read)
    monkeypatch.setattr(listen_runtime, 'check_credits_invalidation', lambda _uid: False)


@pytest.mark.anyio
async def test_a_known_balance_runs_out_even_when_the_plan_cannot_be_read(session, monkeypatch):
    _balance(session, monkeypatch, cached=100, read=Mock(side_effect=ConnectionError('synthetic')))
    seen = []
    for _ in range(3):
        await session.runtime._refresh_credits(transcription_seconds=60)
        seen.append((session.runtime.state.remaining_seconds_cache, session.runtime.user_has_credits))
    assert seen == [(40, True), (0, False), (0, False)]


@pytest.mark.anyio
@pytest.mark.parametrize('had_credits', [True, False])
async def test_an_unknown_balance_is_not_used_up(session, monkeypatch, had_credits):
    _balance(session, monkeypatch, cached=None, read=Mock(side_effect=ConnectionError('synthetic')))
    session.runtime.user_has_credits = had_credits
    await session.runtime._refresh_credits(transcription_seconds=60)
    assert session.runtime.user_has_credits is had_credits


@pytest.mark.anyio
@pytest.mark.parametrize('cached,expected', [(3600, True), (None, True), (0, False)])
async def test_an_allowance_that_quietly_cannot_be_read_is_not_used_up(session, monkeypatch, cached, expected):
    """The resolver does not raise: it answers 0 and says why. Nobody is told that their minutes ran out."""
    from utils import subscription

    _balance(session, monkeypatch, cached=cached, read=lambda _uid: SimpleNamespace(plan=PlanType.plus))
    session.runtime.state.remaining_seconds_cache_ts = 0.0
    session.runtime.asend_event = AsyncMock()
    unreadable = Mock(side_effect=ConnectionError('synthetic'))
    monkeypatch.setattr(subscription, 'users_db', Mock(get_user_valid_subscription=unreadable))
    subscription.users_db.is_byok_active.return_value = False
    await session.runtime._refresh_credits()
    assert unreadable.called
    assert session.runtime.user_has_credits is expected
    session.runtime.asend_event.assert_not_awaited()


@pytest.mark.anyio
async def test_the_balance_is_read_again_as_soon_as_the_store_answers(session, monkeypatch):
    plan = SimpleNamespace(plan=PlanType.unlimited)
    _balance(session, monkeypatch, cached=30, read=Mock(side_effect=[ConnectionError('synthetic'), plan]))
    monkeypatch.setattr(listen_runtime, 'resolve_transcription_allowance', _allowance(5000))
    await session.runtime._refresh_credits(transcription_seconds=60)
    assert session.runtime.user_has_credits is False
    session.now += 60
    await session.runtime._refresh_credits(transcription_seconds=60)
    assert session.runtime.user_has_credits is True
    assert session.runtime.state.remaining_seconds_cache == 5000


@pytest.mark.anyio
@pytest.mark.parametrize('cached,had_credits', [(7200, True), (None, True), (None, False)])
async def test_failed_allowance_reads_wait_longer_until_one_succeeds(session, monkeypatch, cached, had_credits):
    runtime, state = session.runtime, session.runtime.state
    _balance(session, monkeypatch, cached=cached, read=lambda _uid: SimpleNamespace(plan=PlanType.unlimited))
    state.remaining_seconds_cache_ts = 0.0
    state.remaining_seconds_cache_initialized = cached is not None
    runtime.user_has_credits = had_credits
    spread = Mock(side_effect=lambda low, high: high)
    monkeypatch.setattr(listen_runtime, 'random', SimpleNamespace(uniform=spread))
    started, reads, purchases = session.now, [], set()
    outcome = SimpleNamespace(remaining_seconds=0, reason='allowance_unavailable')

    async def call(function, *args, **kwargs):
        minute = (session.now - started) / 60
        if function is listen_runtime.check_credits_invalidation:
            return minute in purchases
        if function is listen_runtime.resolve_transcription_allowance:
            reads.append(minute)
            return outcome
        return function(*args, **kwargs)

    runtime.persistence = SimpleNamespace(call=call)

    async def minutes(count):
        reads.clear()
        for _ in range(count):
            await runtime._refresh_credits(transcription_seconds=60)
            session.now += 60

    await minutes(47)
    assert reads == [0, 1, 3, 7, 15, 30, 45]  # doubles, then stays at the normal 15 minutes
    assert spread.call_args.args == (450, 900)  # sessions that failed together come back spread out
    assert runtime.user_has_credits is had_credits
    assert state.remaining_seconds_cache == (None if cached is None else cached - 47 * 60)

    purchases.add(50)
    await minutes(5)
    assert reads == [50, 51]  # a purchase does not wait, and is still owed when its own read fails

    outcome.remaining_seconds, outcome.reason = 6000, 'available'
    await minutes(2)
    assert reads == [53] and runtime.user_has_credits and state.remaining_seconds_cache == 6000

    outcome.remaining_seconds, outcome.reason = 0, 'allowance_unavailable'
    await minutes(18)
    assert reads == [68, 69, 71]  # the next failure starts again from the short wait
    assert runtime.user_has_credits


@pytest.mark.anyio
@pytest.mark.parametrize(
    'remaining,reason,expected',
    [(0, 'plan_allowance_exhausted', False), (0, 'allowance_unavailable', True), (None, 'available', True)],
)
async def test_the_capped_path_keeps_its_own_count(session, monkeypatch, remaining, reason, expected):
    _balance(session, monkeypatch, cached=None, read=Mock(side_effect=ConnectionError('synthetic')))
    session.runtime.receiver.cap_admission = SimpleNamespace(
        remaining=remaining, reason=reason, managed=True, omi_selected=True, held_seconds_between=None
    )
    await session.runtime._refresh_credits(transcription_seconds=60)
    assert session.runtime.user_has_credits is expected


@pytest.mark.anyio
async def test_a_refreshed_balance_leaves_out_minutes_the_store_does_not_have_yet(session, monkeypatch):
    _balance(session, monkeypatch, cached=30, read=lambda _uid: SimpleNamespace(plan=PlanType.unlimited))
    session.runtime.state.remaining_seconds_cache_ts = 0.0
    monkeypatch.setattr(listen_runtime, 'resolve_transcription_allowance', _allowance(90))
    session.faults = ['refused']
    await session.runtime._refresh_credits(transcription_seconds=await session.flush())
    assert session.runtime.state.remaining_seconds_cache == 30


def _capped(session, monkeypatch, stored):
    runtime = session.runtime
    _balance(session, monkeypatch, cached=stored, read=lambda _uid: SimpleNamespace(plan=PlanType.unlimited))
    allowance = SimpleNamespace(remaining_seconds=stored, managed=True, reason='plan_within_allowance')
    monkeypatch.setattr(cap, 'funded_allowance', lambda *a, **kw: allowance)
    runtime.asend_event = AsyncMock()
    admission = runtime.receiver.cap_admission = cap.LiveAdmission('synthetic')
    admission.managed, admission.omi_selected, admission.remaining = True, True, stored
    return admission, allowance


@pytest.mark.anyio
async def test_repeated_refresh_cannot_replenish_unpaid_audio(session, monkeypatch):
    admission, _ = _capped(session, monkeypatch, 60)
    raw = Mock()
    session.faults = ['refused'] * 6
    for _ in range(6):
        for _ in range(60):
            admission.send(raw, bytes(32000), 'parakeet', 16000)
        await session.runtime._refresh_credits(transcription_seconds=await session.flush())
    assert raw.send.call_count == 60
    assert len(session.writes) == 6
    assert admission.funded_paused and not session.runtime.user_has_credits


@pytest.mark.anyio
async def test_lost_reply_pauses_only_until_the_confirmed_retry(session, monkeypatch):
    admission, stored = _capped(session, monkeypatch, 120)
    session.runtime.client_device_context = SimpleNamespace(platform='macos')
    _balance(session, monkeypatch, cached=120, read=lambda _uid: SimpleNamespace(plan=PlanType.plus))
    monkeypatch.setattr(listen_runtime, 'send_credit_limit_notification', AsyncMock())
    session.faults = ['reply lost']
    seconds = await session.flush()
    stored.remaining_seconds = 60  # The first write reached the store.
    factory = AsyncMock(return_value=Mock())
    socket = cap.CapSocket(admission, 'parakeet', 16000, factory)
    await session.runtime._refresh_credits(transcription_seconds=seconds)
    assert admission.funded_paused and socket.raw is None
    session.runtime.asend_event.assert_not_awaited()
    await session.runtime._settle_usage(final=False)
    await session.runtime._refresh_credits()
    assert admission.remaining == 60 and session.runtime.user_has_credits
    assert socket.raw is factory.return_value
    assert session.total('transcription_seconds') == 60


@pytest.mark.anyio
async def test_refresh_counts_flushed_and_later_packets_once(session, monkeypatch):
    admission, stored = _capped(session, monkeypatch, 120)
    raw = Mock()
    admission.send(raw, bytes(60 * 32000), 'parakeet', 16000)
    session.faults = ['refused']
    seconds = await session.flush()
    admission.send(raw, bytes(32000), 'parakeet', 16000)
    await session.runtime._refresh_credits(transcription_seconds=seconds)
    assert admission.remaining == 59
    await admission.refresh(force=False)  # Reopening a provider also reads the balance.
    assert admission.remaining == 59
    stored.remaining_seconds = None
    await admission.refresh()
    assert admission.remaining is None
    stored.managed, stored.reason = False, 'allowance_unavailable'
    await session.runtime._refresh_credits()
    assert admission.remaining is None and session.runtime.user_has_credits


def test_a_late_interval_uses_the_write_once_path_in_its_own_hour(monkeypatch):
    once = Mock()
    monkeypatch.setattr(analytics.user_usage_db, 'update_hourly_usage_once', once)
    spoken = datetime(2026, 1, 31, 23, 59, tzinfo=timezone.utc)
    analytics.record_usage('synthetic', transcription_seconds=60, idempotency_key='live-1', recorded_at=spoken)
    uid, hour, updates, key = once.call_args.args
    assert (uid, hour, updates['transcription_seconds'], key) == ('synthetic', spoken, 60, 'live-1')
    assert once.call_args.kwargs['marker_expires_at'] == spoken + timedelta(days=2)
    analytics.record_usage('synthetic', transcription_seconds=60, idempotency_key='content')
    assert 'marker_expires_at' not in once.call_args.kwargs


@pytest.mark.anyio
async def test_running_out_wakes_the_mac_once_even_when_the_store_is_down(session, monkeypatch):
    runtime = session.runtime
    runtime.client_device_context = SimpleNamespace(platform='macos')
    admission = runtime.receiver.cap_admission = cap.LiveAdmission('synthetic', 'desktop')
    admission.remaining, admission.managed, admission.omi_selected = 1, True, True
    monkeypatch.setattr(listen_runtime, 'FAIR_USE_ENABLED', False)
    read = Mock(side_effect=ConnectionError('store unavailable'))
    _balance(session, monkeypatch, cached=1, read=read)
    runtime.live_usage.owe(transcription_seconds=1)  # The previous interval is still unpaid.
    session.faults = ['refused'] * 14
    admission.send(Mock(), bytes(32000), 'parakeet', 16000)
    assert admission.remaining == 0 and admission.ran_out

    async def wait(seconds):
        session.now += seconds
        return session.now > 1065

    runtime.wait = wait
    await runtime._record_usage_periodically()
    assert len(session.writes) == 2  # At 5 seconds, then a minute later, retrying the same unpaid second.
    assert session.writes[0] == session.writes[1]
    assert read.call_count == 2

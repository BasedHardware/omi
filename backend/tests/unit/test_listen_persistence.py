"""Tests for the executor-backed listen persistence boundary."""

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

import pytest

from models.users import PlanType
from routers.listen.contracts import ListenLimits, ListenSessionState
from routers.listen.persistence import ListenPersistence
from routers.listen import runtime as listen_runtime


def test_should_emit_plus_meter_warning_is_plus_only():
    from types import SimpleNamespace

    assert listen_runtime.should_emit_plus_meter_warning(None) is False
    assert listen_runtime.should_emit_plus_meter_warning(SimpleNamespace(plan=PlanType.basic)) is False
    assert listen_runtime.should_emit_plus_meter_warning(SimpleNamespace(plan=PlanType.unlimited)) is False
    assert listen_runtime.should_emit_plus_meter_warning(SimpleNamespace()) is False
    assert listen_runtime.should_emit_plus_meter_warning(SimpleNamespace(plan=PlanType.plus)) is True


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.mark.anyio
async def test_listen_persistence_offloads_and_preserves_call_arguments(monkeypatch):
    captured = {}

    def write(uid, *, value):
        return f'{uid}:{value}'

    async def fake_run_blocking(executor, function, *args, **kwargs):
        captured.update(executor=executor, function=function, args=args, kwargs=kwargs)
        return function(*args, **kwargs)

    monkeypatch.setattr('routers.listen.persistence.run_blocking', fake_run_blocking)

    result = await ListenPersistence().call(write, 'user-1', value='stored')

    assert result == 'user-1:stored'
    assert captured['function'] is write
    assert captured['args'] == ('user-1',)
    assert captured['kwargs'] == {'value': 'stored'}


@pytest.mark.anyio
async def test_credit_refresh_decrements_cached_credits_and_preserves_source(monkeypatch):
    from types import SimpleNamespace

    runtime = object.__new__(listen_runtime.ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='user-1', source='desktop')
    runtime.limits = ListenLimits(credits_refresh_seconds=900)
    runtime.state = ListenSessionState(
        remaining_seconds_cache=300,
        remaining_seconds_cache_ts=100.0,
        remaining_seconds_cache_initialized=True,
    )
    runtime.user_has_credits = True
    calls = []

    async def call(function, *args, **kwargs):
        calls.append((function, args, kwargs))
        if function is listen_runtime.check_credits_invalidation:
            return False
        if function is listen_runtime.user_db.get_user_valid_subscription:
            return None
        raise AssertionError(f'unexpected persistence call: {function}')

    runtime.persistence = SimpleNamespace(call=call)
    runtime.asend_event = lambda _event: None
    monkeypatch.setattr(listen_runtime.time, 'time', lambda: 101.0)

    await runtime._refresh_credits(transcription_seconds=15)

    assert runtime.state.remaining_seconds_cache == 285
    assert runtime.user_has_credits is True
    assert not any(function is listen_runtime.resolve_transcription_allowance for function, _, _ in calls)


@pytest.mark.anyio
async def test_credit_refresh_fetches_with_source_and_skips_threshold_for_basic(monkeypatch):
    from types import SimpleNamespace

    runtime = object.__new__(listen_runtime.ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='user-1', source='desktop')
    runtime.limits = ListenLimits(credits_refresh_seconds=900)
    runtime.state = ListenSessionState()
    runtime.user_has_credits = True
    events = []
    calls = []

    async def call(function, *args, **kwargs):
        calls.append((function, args, kwargs))
        if function is listen_runtime.check_credits_invalidation:
            return False
        if function is listen_runtime.resolve_transcription_allowance:
            return SimpleNamespace(remaining_seconds=120, reason='available')
        if function is listen_runtime.user_db.get_user_valid_subscription:
            return None
        raise AssertionError(f'unexpected persistence call: {function}')

    async def asend_event(event):
        events.append(event)

    runtime.persistence = SimpleNamespace(call=call)
    runtime.asend_event = asend_event
    monkeypatch.setattr(listen_runtime, 'send_credit_limit_notification', lambda _uid: _completed())

    await runtime._refresh_credits()

    assert runtime.state.freemium_threshold_sent is False
    assert events == []
    assert (listen_runtime.resolve_transcription_allowance, ('user-1',), {'source': 'desktop'}) in calls


@pytest.mark.anyio
async def test_credit_refresh_emits_threshold_event_for_plus(monkeypatch):
    from types import SimpleNamespace

    from models.users import PlanType

    runtime = object.__new__(listen_runtime.ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='user-1', source='desktop')
    runtime.limits = ListenLimits(credits_refresh_seconds=900)
    runtime.state = ListenSessionState()
    runtime.user_has_credits = True
    events = []
    calls = []

    async def call(function, *args, **kwargs):
        calls.append((function, args, kwargs))
        if function is listen_runtime.check_credits_invalidation:
            return False
        if function is listen_runtime.resolve_transcription_allowance:
            return SimpleNamespace(remaining_seconds=120, reason='available')
        if function is listen_runtime.user_db.get_user_valid_subscription:
            return SimpleNamespace(plan=PlanType.plus)
        raise AssertionError(f'unexpected persistence call: {function}')

    async def asend_event(event):
        events.append(event)

    runtime.persistence = SimpleNamespace(call=call)
    runtime.asend_event = asend_event
    monkeypatch.setattr(listen_runtime, 'send_credit_limit_notification', lambda _uid: _completed())

    await runtime._refresh_credits()

    assert runtime.state.freemium_threshold_sent is True
    assert events[0].remaining_seconds == 120
    assert (listen_runtime.resolve_transcription_allowance, ('user-1',), {'source': 'desktop'}) in calls


@pytest.mark.anyio
@pytest.mark.parametrize(
    ('platform', 'remaining', 'expected'),
    [('macos', 120, []), ('macos', 0, [0]), ('ios', 120, [120]), ('windows', 120, [120]), (None, 120, [120])],
)
async def test_low_minutes_never_reach_a_client_that_stops_recording_on_the_event(
    monkeypatch, platform, remaining, expected
):
    from types import SimpleNamespace

    from models.users import PlanType

    runtime = object.__new__(listen_runtime.ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='user-1', source='desktop')
    runtime.client_device_context = SimpleNamespace(platform=platform)
    runtime.limits = ListenLimits(credits_refresh_seconds=900)
    runtime.state = ListenSessionState()
    runtime.user_has_credits = True
    events = []

    async def call(function, *args, **kwargs):
        if function is listen_runtime.check_credits_invalidation:
            return False
        if function is listen_runtime.resolve_transcription_allowance:
            return SimpleNamespace(remaining_seconds=remaining, reason='available')
        if function is listen_runtime.user_db.get_user_valid_subscription:
            return SimpleNamespace(plan=PlanType.plus)
        raise AssertionError(f'unexpected persistence call: {function}')

    async def asend_event(event):
        events.append(event.remaining_seconds)

    runtime.persistence = SimpleNamespace(call=call)
    runtime.asend_event = asend_event
    monkeypatch.setattr(listen_runtime, 'send_credit_limit_notification', lambda _uid: _completed())

    await runtime._refresh_credits()

    assert events == expected
    assert runtime.user_has_credits is (remaining > 0)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ('platform', 'left', 'reason', 'waits', 'expected'),
    [
        # Two packets spend the last 2 seconds, so the wait after the second one ends early.
        ('macos', 0, 'plan_allowance_exhausted', [5, 5], [0]),
        ('macos', 40, 'plan_within_allowance', [5, 5], []),
        ('macos', 0, 'allowance_unavailable', [5, 5], []),
        # A phone keeps its one early warning and its one check a minute.
        ('ios', 120, 'plan_within_allowance', [60], [120]),
    ],
)
async def test_the_event_goes_out_once_when_live_minutes_run_out(monkeypatch, platform, left, reason, waits, expected):
    from types import SimpleNamespace

    from models.users import PlanType
    from utils import stt_cap_dispatch as cap

    monkeypatch.setattr(cap, 'customer_funded', lambda _provider: False)
    monkeypatch.setattr(cap, 'record_audio', lambda *_args: None)
    monkeypatch.setattr(
        cap,
        'funded_allowance',
        lambda *_args, **_kwargs: SimpleNamespace(remaining_seconds=left, reason=reason, managed=left > 0),
    )
    admission = cap.LiveAdmission('user-1', 'desktop')
    admission.remaining, admission.reason, admission.managed = 2, 'plan_within_allowance', True
    admission.omi_selected = True

    runtime = object.__new__(listen_runtime.ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='user-1', source='desktop')
    runtime.client_device_context = SimpleNamespace(platform=platform)
    runtime.limits = ListenLimits(credits_refresh_seconds=900)
    runtime.state = ListenSessionState()
    runtime.use_custom_stt = False
    runtime.stt_service = 'parakeet'
    runtime.receiver = SimpleNamespace(cap_admission=admission, cap_paused=False)
    waited, events, flushes = [], [], []

    async def wait(seconds):
        waited.append(seconds)
        admission.send(SimpleNamespace(send=lambda _pcm: True), bytes(2 * 16000), 'parakeet', 16000)
        return False

    async def call(function, *_args, **_kwargs):
        if function is listen_runtime.check_credits_invalidation:
            return False
        if function is listen_runtime.user_db.get_user_valid_subscription:
            return SimpleNamespace(plan=PlanType.plus)
        if function is listen_runtime.resolve_transcription_allowance:
            return SimpleNamespace(remaining_seconds=left, reason=reason)
        return 0

    async def flush_usage(*, final):
        flushes.append(final)
        admission.unflushed_seconds = 0.0  # The stub commits the preceding packets.
        return 0

    async def asend_event(event):
        events.append(event.remaining_seconds)

    refresh = runtime._refresh_credits

    async def refresh_twice(**kwargs):
        await refresh(**kwargs)
        await refresh(**kwargs)
        runtime.state.active = False

    runtime.wait = wait
    runtime.persistence = SimpleNamespace(call=call)
    runtime._flush_usage = flush_usage
    runtime._refresh_credits = refresh_twice
    runtime.asend_event = asend_event
    monkeypatch.setattr(listen_runtime, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(listen_runtime, 'send_credit_limit_notification', lambda _uid: _completed())

    await runtime._record_usage_periodically()

    assert waited == waits and flushes == [False]
    assert events == expected


async def _completed():
    return None


@pytest.mark.anyio
async def test_without_funded_admission_keeps_main_long_refresh(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    runtime = object.__new__(listen_runtime.ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='user-1', source='desktop')
    runtime.limits = ListenLimits(credits_refresh_seconds=900)
    runtime.state = ListenSessionState(
        remaining_seconds_cache=None, remaining_seconds_cache_ts=100, remaining_seconds_cache_initialized=True
    )
    runtime.user_has_credits = True
    # Custom STT has no funded socket; it must not scan the ledger each minute.
    runtime.receiver = SimpleNamespace(cap_admission=None)
    reads = Mock(return_value=0)

    async def call(function, *args, **kwargs):
        if function is listen_runtime.check_credits_invalidation:
            return False
        if function is listen_runtime.resolve_transcription_allowance:
            assert kwargs == {'source': 'desktop'}
            return SimpleNamespace(remaining_seconds=reads(), reason='plan_allowance_exhausted')
        if function is listen_runtime.user_db.get_user_valid_subscription:
            return SimpleNamespace(plan=PlanType.operator)
        raise AssertionError(function)

    runtime.persistence = SimpleNamespace(call=call)
    # Budget crosses immediately after the previous read; no chunk performs IO.
    for now in (110, 159, 160):
        monkeypatch.setattr(listen_runtime.time, 'time', lambda: now)
        await runtime._refresh_credits(transcription_seconds=10)
        if now < 160:
            reads.assert_not_called()
    reads.assert_not_called()
    assert runtime.user_has_credits
    monkeypatch.setattr(listen_runtime.time, 'time', lambda: 1000)
    await runtime._refresh_credits(transcription_seconds=10)
    reads.assert_called_once()
    assert not runtime.user_has_credits

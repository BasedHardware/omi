"""Verify that missing fleet data and brief peaks cannot authorize more Flex traffic."""

from unittest.mock import MagicMock

import fakeredis
import pytest

from llm_gateway.gateway import flex_admission as admission


def sample(gate, now, recent=20, recent_errors=0, total=100, errors=4):
    attempts = [recent] + [0] * 5 + [total - recent] + [0] * 83
    failures = [recent_errors] + [0] * 5 + [errors - recent_errors] + [0] * 83
    gate.observe(attempts, failures, now)


@pytest.mark.parametrize(
    'change',
    [
        {'errors': 5},
        {'errors': 6},
        {'recent_errors': 1},
        {'recent_errors': 3},
        {'recent': 19},
        {'total': 99},
    ],
)
def test_trip_and_sustained_recovery(monkeypatch, change):
    gate = admission.Gate()
    clock = MagicMock()
    monkeypatch.setattr(admission, 'time', clock)
    assert not gate.allows()
    for now in range(0, 141, 10):
        clock.monotonic.return_value = now
        sample(gate, now, **(change if now == 70 else {}))
        assert gate.allows() == (now in (60, 140))


def test_stale_refresh_and_missing_attempts_reset_recovery(monkeypatch):
    gate = admission.Gate()
    for now in range(0, 61, 10):
        sample(gate, now)
    clock = MagicMock()
    monkeypatch.setattr(admission, 'time', clock)
    clock.monotonic.return_value = 90
    assert not gate.allows()
    sample(gate, 90)
    assert not gate.allows()
    gate.observe([0, 0, 0, 100] + [0] * 86, [0] * 90, 100)
    assert gate.healthy_since is None


@pytest.fixture
def redis_client(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT', 'prod')
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(admission, 'create_bounded_redis_client', lambda _: client)
    return client


def test_exchange_requires_complete_buckets(redis_client):
    assert admission.exchange('a', 0, 10, 0) == ([], [])
    admission.exchange('b', 0, 2, 1)
    for tick in range(1, 90):
        redis_client.hset(f'gateway:flex:v2:prod:{tick}', mapping={'a': '10 0', 'b': '2 1'})
    assert admission.exchange('a', 90, 10, 0) == ([], [])
    admission.exchange('b', 90, 2, 1)
    # Current reports are incomplete until the next interval.
    assert admission.exchange('a', 91, 5, 1) == ([12] * 90, [1] * 90)
    ttl = redis_client.ttl('gateway:flex:v2:prod:91')
    assert isinstance(ttl, int) and 0 < ttl <= 920
    admission.exchange('b', 91, 7, 2)
    assert admission.exchange('a', 92, 2, 0) == ([12] * 90, [3] + [1] * 89)
    redis_client.delete('gateway:flex:v2:prod:91')
    assert admission.exchange('b', 92, 1, 0) == ([], [])


def test_dev_cannot_fill_prod_gap_or_change_prod_counts(redis_client, monkeypatch):
    for tick in range(90):
        admission.exchange('a', tick, 20, 1)

    monkeypatch.setenv('LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT', 'dev')
    # Even an identical worker ID cannot supply a missing production report.
    admission.exchange('a', 90, 1000, 0)

    monkeypatch.setenv('LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT', 'prod')
    assert admission.exchange('a', 91, 20, 1) == ([], [])
    admission.exchange('a', 90, 20, 1)

    monkeypatch.setenv('LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT', 'dev')
    admission.exchange('dev-worker', 89, 1000, 200)
    monkeypatch.setenv('LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT', 'prod')
    assert admission.exchange('a', 91, 20, 1) == ([20] * 90, [1] * 90)


def test_missing_environment_holds_expansion(redis_client, monkeypatch):
    monkeypatch.delenv('LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT')
    assert admission.exchange('a', 91, 20, 0) == ([], [])
    assert redis_client.dbsize() == 0


@pytest.mark.parametrize('resumes', [True, False])
def test_peer_cannot_mask_failed_worker_refresh(redis_client, monkeypatch, resumes):
    clock = MagicMock()
    monkeypatch.setattr(admission, 'time', clock)
    gate = admission.Gate()
    # Seed the complete history before the first admission check. Exercise
    # both workers through the failure, the full rolling window and recovery.
    for tick in range(91):
        redis_client.hset(f'gateway:flex:v2:prod:{tick}', mapping={'a': '10 0', 'b': '10 0'})
    for tick in range(91, 197):
        clock.monotonic.return_value = tick * 10
        counts, errors = admission.exchange('a', tick, 10, 0)
        # B fails before committing tick 98. A fills every bucket.
        if tick < 98 or (resumes and tick > 98):
            # A checks every tick. Check the returning peer at both ends of
            # the gap and publish its other reports without rereading history.
            if tick in (99, 189):
                assert admission.exchange('restarted', tick, 10, 0) == ([], [])
            else:
                redis_client.hset(f'gateway:flex:v2:prod:{tick}', 'b' if tick < 98 else 'restarted', '10 0')
        gate.observe(counts, errors, tick * 10)
        # With no return, tick 98 is the first stable anchor. A returning
        # worker changes membership again at tick 99. Allow 60s for recovery.
        reopened = 196 if resumes else 195
        assert gate.allows() == (tick in (97, 98) or tick >= reopened)


@pytest.mark.asyncio
async def test_refresh_publishes_once_and_closes_on_redis_error(monkeypatch):
    gate = admission.Gate(attempts=30, fallbacks=1)
    monkeypatch.setattr(admission, 'gate', gate)
    calls = []

    def exchange(worker, tick, attempts, failures):
        calls.append((worker, attempts, failures))
        if len(calls) == 2:
            raise OSError('unavailable')
        return [30] * 90, [1] * 90

    clock = MagicMock()
    clock.time.return_value = 0
    monkeypatch.setattr(admission, 'time', clock)
    ticks = iter(range(4))

    async def tick(delay):
        clock.time.return_value += delay
        index = next(ticks)
        assert len(calls) == index
        if index == 1:
            assert gate.healthy_since is not None
        if index == 2:
            assert gate.healthy_since is None
        if index == 3:
            raise StopAsyncIteration

    monkeypatch.setattr(admission, 'exchange', exchange)
    monkeypatch.setattr(admission, 'asyncio', MagicMock(sleep=tick))
    with pytest.raises(StopAsyncIteration):
        await admission.refresh()
    assert [call[1:] for call in calls] == [(30, 1), (0, 0), (0, 0)]
    assert calls[0][0] == calls[1][0] != calls[2][0]


@pytest.mark.asyncio
@pytest.mark.parametrize('wake', [919.9997, 930.002])
async def test_refresh_preserves_closed_ticks_and_never_backfills(redis_client, monkeypatch, wake):
    # Both workers have reported through tick 91. A timer can fire just
    # before 920, or the event loop can stall through all of tick 92.
    for tick in range(1, 92):
        redis_client.hset(f'gateway:flex:v2:prod:{tick}', mapping={'a': '10 0', 'b': '10 0'})
    gate = admission.Gate(attempts=30, fallbacks=1)
    monkeypatch.setattr(admission, 'gate', gate)
    monkeypatch.setattr(admission, 'uuid4', lambda: MagicMock(hex='a'))
    clock = MagicMock()
    clock.time.return_value = 910.002
    clock.monotonic.return_value = 910.002
    monkeypatch.setattr(admission, 'time', clock)

    async def sleep(delay):
        if gate.updated is not None:
            raise StopAsyncIteration
        if clock.time.return_value == 910.002:
            clock.time.return_value = wake
        else:
            assert 0.0003 <= delay < 0.01
            clock.time.return_value += delay
        clock.monotonic.return_value = clock.time.return_value

    monkeypatch.setattr(admission, 'asyncio', MagicMock(sleep=sleep))
    with pytest.raises(StopAsyncIteration):
        await admission.refresh()
    assert redis_client.hget('gateway:flex:v2:prod:91', 'a') == b'10 0'
    if wake < 920:
        assert redis_client.hget('gateway:flex:v2:prod:92', 'a') == b'30 1'
        assert admission.SAMPLES.labels('60', 'attempt')._value.get() == 120
        assert admission.SAMPLES.labels('900', 'attempt')._value.get() == 1800
        assert gate.healthy_since is not None
    else:
        assert not redis_client.exists('gateway:flex:v2:prod:92')
        assert redis_client.hget('gateway:flex:v2:prod:93', 'a') == b'30 1'
        assert gate.healthy_since is None
    assert not gate.allows()


@pytest.mark.parametrize(
    'tick, field, result',
    [
        (0, None, 'missing_anchor'),
        (0, 'a', 'missing_reporter'),
        (50, None, 'missing_tick'),
        (50, 'b', 'membership_change'),
    ],
)
def test_incomplete_coverage_reports_reason_and_clears_windows(redis_client, tick, field, result):
    for index in range(91):
        redis_client.hset(f'gateway:flex:v2:prod:{index}', mapping={'a': '10 0', 'b': '10 0'})
    gate = admission.Gate()
    gate.observe(*admission.exchange('a', 91, 10, 0), now=910)
    assert gate.healthy_since == 910
    redis_client.hset('gateway:flex:v2:prod:91', 'b', '10 0')
    key = f'gateway:flex:v2:prod:{tick + 1}'
    if field:
        redis_client.hdel(key, field)
    else:
        redis_client.delete(key)
    counter = admission.COVERAGE.labels(result)
    before = counter._value.get()
    gate.observe(*admission.exchange('a', 92, 10, 0), now=920)
    assert counter._value.get() == before + 1
    assert gate.healthy_since is None
    for seconds in ('60', '900'):
        assert admission.SAMPLES.labels(seconds, 'attempt')._value.get() == 0

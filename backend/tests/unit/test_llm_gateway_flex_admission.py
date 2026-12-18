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
    monkeypatch.setattr(admission, 'time', MagicMock())
    assert not gate.allows()
    for now in range(0, 141, 10):
        admission.time.monotonic.return_value = now
        sample(gate, now, **(change if now == 70 else {}))
        assert gate.allows() == (now in (60, 140))


def test_stale_refresh_and_missing_attempts_reset_recovery(monkeypatch):
    gate = admission.Gate()
    for now in range(0, 61, 10):
        sample(gate, now)
    monkeypatch.setattr(admission, 'time', MagicMock())
    admission.time.monotonic.return_value = 90
    assert not gate.allows()
    sample(gate, 90)
    assert not gate.allows()
    gate.observe([0, 0, 0, 100] + [0] * 86, [0] * 90, 100)
    assert gate.healthy_since is None


def test_exchange_requires_complete_buckets(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(admission, 'create_bounded_redis_client', lambda _: client)
    clock = MagicMock()
    monkeypatch.setattr(admission, 'time', clock)
    for tick in range(89):
        clock.time.return_value = tick * 10
        assert admission._exchange(10, 0) == ([], [])
    clock.time.return_value = 890
    admission._exchange(5, 1)
    assert admission._exchange(7, 2) == ([12] + [10] * 89, [3] + [0] * 89)
    assert 0 < client.ttl('gateway:flex:v1:attempt:89') <= 910
    clock.time.return_value = 900
    assert admission._exchange(2, 0) == ([2, 12] + [10] * 88, [0, 3] + [0] * 88)
    client.delete('gateway:flex:v1:http_429:89')
    assert admission._exchange(10, 0) == ([], [])

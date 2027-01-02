"""Cross-process review cache fills, using Redis as the only shared coordination."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import fakeredis
import pytest

from database import redis_db
from utils import apps
from utils.other.request_deadline import request_deadline_at

KEY = 'plugins:app-1:reviews:fill'
REVIEWS = {'uid': {'score': 5}}


@pytest.fixture
def redis(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', client)
    for name in ('_FILL_APP_REVIEWS_LUA', '_RELEASE_NOTIFICATIONS_JOB_RUN_LOCK_LUA'):
        monkeypatch.setattr(redis_db, name, client.register_script(getattr(redis_db, name).script))
    return client


def test_concurrent_batch_misses_stream_once(redis, monkeypatch):
    start = Barrier(2, timeout=5)
    reads = []

    def stream(app_id):
        reads.append(app_id)
        assert 0 < redis.ttl(KEY) <= 30
        time.sleep(0.1)
        return REVIEWS

    def load():
        start.wait()
        return apps.get_apps_reviews(['app-1'])

    monkeypatch.setattr(apps, 'get_app_reviews_from_db', stream)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(load) for _ in range(2)]
        assert [result.result() for result in results] == [{'app-1': REVIEWS}] * 2

    assert redis.get(KEY) is None
    assert apps.get_apps_reviews(['app-1']) == {'app-1': REVIEWS}
    assert reads == ['app-1']


@pytest.fixture
def fake_clock(monkeypatch):
    clock = Mock()
    monkeypatch.setattr(apps, 'time', clock)
    return clock


def test_dead_holder_falls_back_without_releasing_its_claim(redis, monkeypatch, fake_clock):
    redis.set(KEY, 'other', ex=30)
    fake_clock.monotonic.side_effect = [0, 2]
    stream = Mock(return_value=REVIEWS)
    monkeypatch.setattr(apps, 'get_app_reviews_from_db', stream)

    assert apps._load_app_reviews('app-1') == REVIEWS
    fake_clock.sleep.assert_called_once_with(0.05)
    stream.assert_called_once_with('app-1')
    assert redis_db.get_app_reviews_or_none('app-1') == REVIEWS
    assert redis.get(KEY) == b'other'


def test_unavailable_redis_does_not_wait_or_lose_the_snapshot(redis, monkeypatch, fake_clock):
    monkeypatch.setattr(redis, 'set', Mock(side_effect=ConnectionError))
    monkeypatch.setattr(apps, 'fill_app_reviews_cache', Mock(side_effect=ConnectionError))
    monkeypatch.setattr(apps, 'get_app_reviews_from_db', Mock(return_value=REVIEWS))

    assert apps.get_apps_reviews(['app-1']) == {'app-1': REVIEWS}
    fake_clock.sleep.assert_not_called()


def test_completed_empty_fill_between_mget_and_claim_is_a_hit(redis, monkeypatch):
    redis_db.fill_app_reviews_cache('app-1', {})
    monkeypatch.setattr(apps, 'get_app_reviews_from_db', Mock(side_effect=AssertionError))
    assert apps._load_app_reviews('app-1') == {}
    assert redis.get(KEY) is None


def test_batch_wait_shares_one_deadline_across_contended_apps(redis, monkeypatch, fake_clock):
    for app_id in ('app-1', 'app-2', 'app-3'):
        redis.set(f'plugins:{app_id}:reviews:fill', 'dead-holder', ex=30)
    now = [0.0]

    def fake_sleep(seconds):
        now[0] += seconds

    fake_clock.monotonic.side_effect = lambda: now[0]
    fake_clock.sleep.side_effect = fake_sleep
    monkeypatch.setattr(apps, 'get_app_reviews_from_db', lambda app_id: {app_id: {'score': 5}})

    result = apps.get_apps_reviews(['app-1', 'app-2', 'app-3'])
    assert result == {app_id: {app_id: {'score': 5}} for app_id in ('app-1', 'app-2', 'app-3')}
    # Entire batch spends at most one 2.0s budget, never 6.0s.
    assert now[0] <= 2.05


def test_released_without_fill_claim_breaks_poll_immediately(redis, monkeypatch, fake_clock):
    redis.set(KEY, 'holder-1', ex=30)
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        # Holder releases claim without populating cache (e.g. erasure fence or DB failure).
        redis.delete(KEY)

    fake_clock.monotonic.return_value = 0.0
    fake_clock.sleep.side_effect = fake_sleep
    stream = Mock(return_value=REVIEWS)
    monkeypatch.setattr(apps, 'get_app_reviews_from_db', stream)

    assert apps._load_app_reviews('app-1') == REVIEWS
    assert sleeps == [0.05]
    stream.assert_called_once_with('app-1')


def test_request_deadline_exhausted_skips_poll_sleep(redis, monkeypatch, fake_clock):
    redis.set(KEY, 'holder-1', ex=30)
    fake_clock.monotonic.return_value = 0.0
    stream = Mock(return_value=REVIEWS)
    monkeypatch.setattr(apps, 'get_app_reviews_from_db', stream)

    with request_deadline_at(time.monotonic()):
        assert apps._load_app_reviews('app-1') == REVIEWS
    fake_clock.sleep.assert_not_called()
    stream.assert_called_once_with('app-1')

"""The beta client marker: written by beta-channel calls, read by v3 beta admission and the speaker cohort."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import redis_db
from routers import episodes as router_module
from utils.conversations import beta_client_marker as marker
from utils.other import endpoints as auth

KEY = 'episodes:client_seen:{}'


class FakeRedis:
    """The three marker operations, with a settable clock for TTLs."""

    def __init__(self):
        self.now = 0.0
        self.store = {}
        self.sets = []
        self.fail_writes = False

    def _live(self, key):
        item = self.store.get(key)
        if item is None or item[1] <= self.now:
            self.store.pop(key, None)
            return None
        return item

    def exists(self, key):
        return 1 if self._live(key) else 0

    def ttl(self, key):
        item = self._live(key)
        return -2 if item is None else int(item[1] - self.now)

    def set(self, key, value, ex=None):
        if self.fail_writes:
            raise ConnectionError('redis down')
        self.sets.append((key, ex))
        self.store[key] = (value, self.now + ex)
        return True


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_db, 'r', fake)
    marker.reset_for_tests()
    yield fake
    marker.reset_for_tests()


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setattr(router_module, 'conversations_v3_enabled', lambda uid: False)
    app = FastAPI()
    app.include_router(router_module.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    return TestClient(app, headers={'X-Omi-App-Channel': 'beta'})


def test_a_beta_call_sets_the_marker_once_and_polling_does_not_rewrite_it(fake_redis, http):
    assert http.get('/v1/episodes/live').json() == {'enabled': False, 'episode': None}
    assert fake_redis.sets == [(KEY.format('uid-1'), marker.CLIENT_SEEN_TTL_SECONDS)]
    assert marker.client_seen('uid-1') is True
    for _ in range(5):
        http.get('/v1/episodes/live')
    http.get('/v1/episodes/by-conversation/c1')
    assert len(fake_redis.sets) == 1


@pytest.mark.parametrize('channel', ['store', 'nightly', '', None])
def test_non_beta_channels_leave_no_marker(fake_redis, http, channel):
    if channel is None:
        http.headers.pop('X-Omi-App-Channel', None)
    else:
        http.headers['X-Omi-App-Channel'] = channel
    assert http.get('/v1/episodes/live').json() == {'enabled': False, 'episode': None}
    assert fake_redis.sets == []
    assert marker.client_seen('uid-1') is False


def test_retired_episode_routes_answer_disabled_or_404(fake_redis, http):
    listed = http.get('/v1/episodes', params={'from': '2026-11-01T00:00:00Z', 'to': '2026-11-02T00:00:00Z'})
    assert listed.status_code == 200 and listed.json()['enabled'] is False
    assert http.get('/v1/episodes/by-conversation/c1').json() == {'enabled': False, 'episode': None}
    assert http.get('/v1/episodes/e1').status_code == 404
    assert http.post('/v1/episodes/e1/wrap-up', json={}).status_code == 404
    assert http.post('/v1/episodes/e1/items/i1/dismiss').status_code == 404


def test_refresh_is_at_most_hourly_across_replicas(fake_redis):
    assert marker.note_client_seen('u', now=0) is True
    assert marker.note_client_seen('u', now=marker.CLIENT_SEEN_REFRESH_SECONDS - 1) is False
    # Another replica (no memo) within the hour sees a fresh TTL and skips the write.
    marker.reset_for_tests()
    fake_redis.now = 600
    assert marker.note_client_seen('u', now=600) is False
    # An hour after that replica's check, the next call refreshes the 14-day TTL.
    fake_redis.now = 600 + marker.CLIENT_SEEN_REFRESH_SECONDS
    assert marker.note_client_seen('u', now=fake_redis.now) is True
    assert fake_redis.ttl(KEY.format('u')) == marker.CLIENT_SEEN_TTL_SECONDS
    assert len(fake_redis.sets) == 2


def test_the_marker_expires_without_calls(fake_redis):
    marker.note_client_seen('u', now=0)
    fake_redis.now = marker.CLIENT_SEEN_TTL_SECONDS + 1
    assert marker.client_seen('u') is False


def test_a_failed_write_is_retried_on_the_next_call(fake_redis):
    fake_redis.fail_writes = True
    assert marker.note_client_seen('u', now=0) is False
    fake_redis.fail_writes = False
    assert marker.note_client_seen('u', now=30) is True


def test_the_read_is_cached_briefly(fake_redis, monkeypatch):
    reads = []
    real = marker.client_seen
    monkeypatch.setattr(marker, 'client_seen', lambda uid: reads.append(uid) or real(uid))
    assert marker.client_seen_cached('u', now=0) is False
    assert marker.client_seen_cached('u', now=marker.SEEN_CACHE_SECONDS - 1) is False
    assert reads == ['u']
    assert marker.client_seen_cached('u', now=marker.SEEN_CACHE_SECONDS) is False
    assert reads == ['u', 'u']


def test_a_marker_write_is_seen_by_this_process_without_a_read(fake_redis, monkeypatch):
    marker.note_client_seen('u', now=0)
    monkeypatch.setattr(marker, 'client_seen', lambda uid: pytest.fail('must not read'))
    assert marker.client_seen_cached('u', now=1) is True

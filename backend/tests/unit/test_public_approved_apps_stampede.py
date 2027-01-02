"""Cold public catalog reads from independent processes share a Redis fill claim."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import fakeredis
import pytest

from database import apps, redis_db

KEY = 'cache:public_approved_apps:v3:fill'
RAW = [{'id': 'a', 'reviews': [1], 'client_secret': 'private', 'external_integration': {'access_token': 'private'}}]
REDUCED = [{'id': 'a', 'external_integration': {}}]


@pytest.fixture
def redis(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', client)
    name = '_RELEASE_NOTIFICATIONS_JOB_RUN_LOCK_LUA'
    monkeypatch.setattr(redis_db, name, client.register_script(getattr(redis_db, name).script))
    return client


def test_concurrent_catalog_misses_scan_once(redis, monkeypatch):
    start = Barrier(2, timeout=5)
    scans = []

    def scan():
        scans.append(1)
        assert 0 < redis.ttl(KEY) <= 60
        time.sleep(0.1)
        return RAW

    def load():
        start.wait()
        return apps._fetch_public_approved_apps()

    monkeypatch.setattr(apps, 'get_public_approved_apps_db', scan)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(load) for _ in range(2)]
        assert [result.result() for result in results] == [REDUCED] * 2

    assert redis.get(KEY) is None
    assert apps.get_public_approved_apps_cache() == REDUCED
    assert apps._fetch_public_approved_apps() == REDUCED
    assert scans == [1]


def test_dead_holder_falls_back_without_releasing_its_claim(redis, monkeypatch):
    redis.set(KEY, 'other', ex=60)
    clock = Mock()
    clock.monotonic.side_effect = [0, 0, 2]
    monkeypatch.setattr(apps, 'time', clock)
    scan = Mock(return_value=RAW)
    monkeypatch.setattr(apps, 'get_public_approved_apps_db', scan)

    assert apps._fetch_public_approved_apps() == REDUCED
    clock.sleep.assert_called_once_with(0.05)
    scan.assert_called_once_with()
    assert apps.get_public_approved_apps_cache() == REDUCED
    assert redis.get(KEY) == b'other'


def test_unavailable_redis_does_not_wait(redis, monkeypatch):
    monkeypatch.setattr(redis, 'get', Mock(side_effect=ConnectionError))
    monkeypatch.setattr(redis, 'set', Mock(side_effect=ConnectionError))
    monkeypatch.setattr(apps, 'time', Mock())
    monkeypatch.setattr(apps, 'get_public_approved_apps_db', Mock(return_value=RAW))

    assert apps._fetch_public_approved_apps() == REDUCED
    apps.time.sleep.assert_not_called()


def test_failed_scan_releases_only_its_own_claim(redis, monkeypatch):
    def scan():
        redis.set(KEY, 'successor', ex=60)
        raise RuntimeError('scan failed')

    monkeypatch.setattr(apps, 'get_public_approved_apps_db', scan)
    with pytest.raises(RuntimeError, match='scan failed'):
        apps._fetch_public_approved_apps()
    assert redis.get(KEY) == b'successor'

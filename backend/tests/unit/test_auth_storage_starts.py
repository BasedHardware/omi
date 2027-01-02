"""The auth storage counter: two accepted words, one step up, nothing stored about the sender."""

import logging
import threading
from concurrent.futures import wait

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import generate_latest
from redis.exceptions import ConnectionError

from database import auth_storage_starts as store
from routers import auth_storage_starts as route
from utils.executors import critical_executor

PATH = '/v1/telemetry/auth-storage-starts'
CLIENT = '203.0.113.7'
FORWARDED = {'x-forwarded-for': f'{CLIENT}, 34.54.223.100'}


class FakeRedis:
    def __init__(self):
        self.calls = []
        self.totals = {}

    def hincrby(self, *args):
        self.calls.append(args)
        self.totals[args[1]] = self.totals.get(args[1], 0) + args[2]
        return self.totals[args[1]]


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(store, '_redis', lambda: fake)
    return fake


@pytest.fixture
def client(redis, monkeypatch):
    monkeypatch.setattr(route, 'address_limit', route.AddressLimit())
    app = FastAPI()
    app.include_router(route.router)
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize('platform', ['windows', 'other'])
def test_a_known_word_counts_one_without_sign_in(client, redis, platform):
    response = client.post(PATH, content=platform)
    assert (response.status_code, response.content) == (204, b'')
    assert redis.calls == [('auth_storage_starts', platform, 1)]


@pytest.mark.parametrize(
    'body',
    [
        b'',
        b'Windows',
        b'windows\n',
        b'"windows"',
        b'mac',
        b'{"platform":"windows"}',
        b'\xff',
        pytest.param(b'w' * 100_000, id='long'),
    ],
)
def test_any_other_body_is_refused_and_not_counted(client, redis, body):
    response = client.post(PATH, content=body)
    assert response.status_code == 422
    assert not body or body not in response.content
    assert redis.calls == []


def test_a_body_in_pieces_is_bounded(client, redis):
    assert client.post(PATH, content=iter([b'win', b'dows'])).status_code == 204
    assert client.post(PATH, content=iter([b'windows', b'x'])).status_code == 422
    assert len(redis.calls) == 1


def test_one_address_is_limited_and_a_forged_entry_does_not_help(client, redis):
    codes = [
        client.post(PATH, content='windows', headers={'x-forwarded-for': f'10.0.0.{i}, {CLIENT}, 34.54.223.100'})
        for i in range(11)
    ]
    assert [response.status_code for response in codes] == [204] * 10 + [429]
    assert client.post(PATH, content='windows', headers={'x-forwarded-for': '198.51.100.1, 34.54.223.100'}).is_success
    assert len(redis.calls) == 11


def test_the_limit_ends_after_an_hour_and_the_table_is_bounded(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(route.time, 'monotonic', lambda: now[0])
    limit = route.AddressLimit(per_address=1, max_addresses=2)
    assert [limit.admit(address) for address in 'aabcb'] == [True, False, True, False, False]
    now[0] = 3600
    assert limit.admit('a')


def test_the_caller_is_not_kept_or_logged(client, redis, caplog):
    caplog.set_level(logging.DEBUG)
    headers = {**FORWARDED, 'user-agent': 'private-agent', 'authorization': 'Bearer private-token'}
    assert client.post(PATH, content='windows', headers=headers).status_code == 204
    assert client.post(PATH, content='private-word', headers=headers).status_code == 422
    seen = [record for record in caplog.records if record.name not in ('httpx', 'httpcore', 'asyncio')]
    kept = ' '.join([repr(vars(route.address_limit)), repr(list(store.STARTS.collect())), repr(redis.calls)])
    assert seen == []
    assert CLIENT not in kept and 'private' not in kept


def test_a_store_failure_is_a_quiet_503(client, monkeypatch, caplog):
    def fail(_platform):
        raise ConnectionError('down')

    monkeypatch.setattr(route, 'count_start', fail)
    response = client.post(PATH, content='windows', headers=FORWARDED)
    assert response.status_code == 503
    assert [record for record in caplog.records if record.name not in ('httpx', 'httpcore', 'asyncio')] == []


def test_a_full_pool_answers_503_and_leaves_the_sign_in_pool_alone(client, redis):
    pool = route.auth_storage_starts_executor
    assert pool.max_queue_size is not None
    release = threading.Event()
    held = [pool.submit(release.wait, 30) for _ in range(pool._max_workers + pool.max_queue_size)]
    try:
        response = client.post(PATH, content='windows', headers=FORWARDED)
        assert (response.status_code, redis.calls) == (503, [])
        assert critical_executor.submit(int).result(timeout=5) == 0
    finally:
        release.set()
        wait(held, timeout=10)
    assert client.post(PATH, content='windows', headers=FORWARDED).status_code == 204


def test_the_gauge_shows_the_shared_total(redis):
    redis.totals['windows'] = 41
    store.count_start('windows')
    assert 'omi_auth_storage_starts{platform="windows"} 42.0' in generate_latest().decode()

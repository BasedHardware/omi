"""fsr_read_cache scripts run by SHA, and a cache hit costs SCARD + GET + GET only.

Prod, 2026-12-10: `_READ` ran ~5,200/s as raw EVAL, ~31.2k of 34.4k Redis ops/s. Each call sent the
Lua source and ran SCARD, SET NX EX (on every hit), TIME, GET, GET. The hit path needs neither the
SET (the generation already exists) nor TIME (only a miss publishes, and only a publish needs the
Redis-clock deadline anchor). These tests pin the slimmer script op by op, the EVALSHA wire path,
and that a rejected cached value still republishes with a deadline anchored before the durable read.
"""

import json
import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import fakeredis  # noqa: E402
from lupa import lua51  # noqa: E402  # Redis runs Lua 5.1; a second Lua runtime in-process can segfault
import pytest  # noqa: E402

from database import fsr_read_cache as cache  # noqa: E402

FAMILY = 'subscription_cache'


def _run_read_script(store, writers=0, now=(1_700_000_000, 123_456)):
    """Run `_READ` in Lua against a stub `redis.call` that records each command."""
    runtime = lua51.LuaRuntime(unpack_returned_tuples=True)
    calls = []

    def call(command, *args):
        calls.append(command)
        if command == 'SCARD':
            return writers
        if command == 'GET':
            return store.get(args[0])
        if command == 'SET':
            if 'NX' in args and args[0] in store:
                return None
            store[args[0]] = args[1]
            return 'OK'
        if command == 'TIME':
            return runtime.table(*(str(part) for part in now))
        raise AssertionError(command)

    runtime.globals().redis = runtime.table_from({'call': call})
    runtime.execute('KEYS = {"gen", "writers", "data"}; ARGV = {"fresh-gen", "120"}')
    result = runtime.execute(cache._READ)
    return calls, [result[i] for i in range(1, len(result) + 1)]


def test_hit_reads_without_set_or_time():
    calls, result = _run_read_script({'gen': 'g1', 'data': 'payload'})

    assert calls == ['SCARD', 'GET', 'GET']
    assert result == ['g1', 'payload', '']


def test_miss_without_generation_creates_it_and_anchors_time():
    store = {}
    calls, result = _run_read_script(store)

    assert calls == ['SCARD', 'GET', 'SET', 'TIME']
    assert store == {'gen': 'fresh-gen'}
    assert result == ['fresh-gen', '', 1_700_000_000 * 1000 + 123]


def test_miss_with_generation_keeps_it_and_anchors_time():
    store = {'gen': 'g1'}
    calls, result = _run_read_script(store)

    assert calls == ['SCARD', 'GET', 'GET', 'TIME']
    assert store == {'gen': 'g1'}
    assert result == ['g1', '', 1_700_000_000 * 1000 + 123]


def test_active_writer_fences_before_any_other_command():
    calls, result = _run_read_script({'gen': 'g1', 'data': 'payload'}, writers=1)

    assert calls == ['SCARD']
    assert result == []


class _Recording:
    """Real fakeredis server; records which commands Python sends."""

    def __init__(self):
        self.redis = fakeredis.FakeRedis()
        self.sent = []

    def evalsha(self, sha, *args):
        self.sent.append(('evalsha', sha))
        return self.redis.evalsha(sha, *args)

    def eval(self, script, *args):
        self.sent.append(('eval', cache._SHAS[script]))
        return self.redis.eval(script, *args)

    def time(self):
        self.sent.append(('time', None))
        return self.redis.time()


@pytest.fixture
def recording(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({FAMILY: 100}))
    client = _Recording()
    monkeypatch.setattr(cache, '_redis', lambda: client)
    return client


def test_scripts_are_sent_by_sha_after_first_load(recording):
    reads = []

    def fetch():
        reads.append(1)
        return {'plan': 'basic'}

    assert cache.cached_read(FAMILY, 'u', 'v', fetch) == {'plan': 'basic'}
    first = list(recording.sent)
    recording.sent.clear()
    for _ in range(3):
        assert cache.cached_read(FAMILY, 'u', 'v', fetch) == {'plan': 'basic'}

    read_sha, publish_sha = cache._SHAS[cache._READ], cache._SHAS[cache._PUBLISH]
    # First use on an empty script cache: NOSCRIPT, then EVAL once, which caches it server-side.
    assert first == [('evalsha', read_sha), ('eval', read_sha), ('evalsha', publish_sha), ('eval', publish_sha)]
    assert recording.sent == [('evalsha', read_sha)] * 3
    assert len(reads) == 1


def test_writer_invalidation_still_fences_and_bumps_generation(recording):
    durable = {'plan': 'basic'}
    assert cache.cached_read(FAMILY, 'u', 'v', lambda: dict(durable)) == {'plan': 'basic'}

    with cache.writing(FAMILY, 'u'):
        durable['plan'] = 'operator'
        # A read during the write is fenced: it goes to the durable store and publishes nothing.
        assert cache.cached_read(FAMILY, 'u', 'v', lambda: {'plan': 'mid-write'}) == {'plan': 'mid-write'}

    assert cache.cached_read(FAMILY, 'u', 'v', lambda: dict(durable)) == {'plan': 'operator'}
    begin_sha, end_sha = cache._SHAS[cache._BEGIN], cache._SHAS[cache._END]
    assert ('evalsha', begin_sha) in recording.sent and ('evalsha', end_sha) in recording.sent


def test_rejected_cached_value_republishes_with_a_redis_time_anchor(recording):
    """After a write the old data key outlives its generation; the next reader replaces it."""
    durable = {'plan': 'basic'}
    reads = []

    def fetch():
        reads.append(1)
        return dict(durable)

    cache.cached_read(FAMILY, 'u', 'v', fetch)
    with cache.writing(FAMILY, 'u'):
        durable['plan'] = 'operator'
    root = cache._root(FAMILY, 'u')
    assert recording.redis.exists(root + ':data:v')  # stale generation, still present

    recording.sent.clear()
    assert cache.cached_read(FAMILY, 'u', 'v', fetch) == {'plan': 'operator'}
    assert ('time', None) in recording.sent  # the hit path skipped TIME, so the miss takes it here
    assert ('evalsha', cache._SHAS[cache._PUBLISH]) in recording.sent

    recording.sent.clear()
    assert cache.cached_read(FAMILY, 'u', 'v', fetch) == {'plan': 'operator'}
    assert recording.sent == [('evalsha', cache._SHAS[cache._READ])]
    assert len(reads) == 2


def test_publication_deadline_stays_anchored_to_redis_time(recording):
    cache.cached_read(FAMILY, 'u', 'v', lambda: {'plan': 'basic'}, seconds=30)

    assert 0 < recording.redis.pttl(cache._root(FAMILY, 'u') + ':data:v') <= 30_000

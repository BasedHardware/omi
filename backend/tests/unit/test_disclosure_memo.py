"""Synthetic evidence, signed Redis cells and failures at the disclosure boundary."""

from datetime import timedelta
import hmac
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
import fakeredis
import pytest
import redis

from database import disclosure_memo as memo, disclosure_redis
from tests.unit.test_recording_intervals_unknown import AT, PERSON, Client, Doc, card, line, omitted, record
from utils.conversations import recording_intervals as intervals

OWNER = 'synthetic-owner'
SERVE = '{"disclosure_memo":100}'
SHADOW = '{"disclosure_memo_shadow":100,"disclosure_memo":100}'


class Authority(Client):
    _database_string = 'projects/demo/databases/(default)'

    def __init__(self):
        super().__init__([], marker=PERSON)
        self.token = Doc('authority', dict(memo_schema=1, memo_token='a' * 32, generation=3))
        self.read_token = Mock(side_effect=lambda **kw: self.token)

    def collection(self, _) -> Any:
        if _ == 'batch_pipeline_privacy':
            return SimpleNamespace(document=lambda _: SimpleNamespace(get=self.read_token))
        return self

    def stream(self, *, transaction=None, **kwargs):
        return super().stream(**kwargs)


@pytest.fixture
def world(monkeypatch):
    from database import batch_privacy_attempt as authority

    # Exercise the reader with both writer fields present, independent of rollout order.
    monkeypatch.setattr(
        authority,
        'CONVERSATION_AUTHORITY_FIELDS',
        authority.CONVERSATION_AUTHORITY_FIELDS.union(intervals.PROBE_FIELDS),
    )
    cache = fakeredis.FakeRedis()
    monkeypatch.setenv('REDIS_DB_HOST', 'localhost')
    monkeypatch.setenv('ENCRYPTION_SECRET', 's' * 32)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', SERVE)
    monkeypatch.setattr(disclosure_redis, 'client', lambda: cache)
    monkeypatch.setattr(disclosure_redis, '_retry_at', 0.0)
    return Authority(), cache


def read(client, rows=None, **kwargs):
    return intervals.evidence(OWNER, [card()] if rows is None else rows, client=client, **kwargs)


def cut(**kwargs):
    return Doc('private-recording-id', record(owner_uid=OWNER, transcript_segments=[line('socket:0')], **kwargs))


def test_clean_single_cell_and_standalone_probes(world):
    client, cache = world
    assert read(client) == {}
    (key,) = cache.keys()
    assert key.decode() == f'disclosure-memo:v1:{client._database_string}:{memo.privacy_owner_key(OWNER)}'
    assert 0 < cache.ttl(key) <= 60
    data, signature = json.loads(cache.get(key))
    assert data[-1] == {'cuts_clean': True, 'cut_windows': []} and len(signature) == 64
    assert read(client) == {}
    assert not intervals.has_cuts(OWNER, client)
    assert intervals.probe(OWNER, 'deleted_spans', 2.0, client=client) == []
    assert client.reads == 2 and client.read_token.call_count == 4


@pytest.mark.parametrize('size', [1, 5, 64])
def test_disjoint_only_and_no_identifiers(world, size):
    client, cache = world
    client.probe = [Doc(f'recording-{i}', cut().row) for i in range(size)]
    distant = dict(card(), started_at=AT + timedelta(days=4), finished_at=AT + timedelta(days=5))
    assert read(client, [distant]) == {}
    raw = cache.get(cache.keys()[0])
    assert not any(value.encode() in raw for value in (OWNER, 'recording-', 'part', 'Synthetic', 'transcript'))
    assert json.loads(raw)[0][-1] == {
        'cuts_clean': False,
        'cut_windows': [[memo.micros(AT), memo.micros(AT) + 6_000_000]],
    }
    assert read(client, [distant]) == {} and client.reads == 2
    touch = dict(distant, started_at=AT + timedelta(seconds=6) + intervals.sync_repeats.WINDOW)
    read(client, [touch])
    assert client.reads == 4
    read(client, [dict(distant, started_at='bad')])
    assert client.reads == 6
    assert omitted(read(client, [distant, card()]))
    assert client.reads == 8


@pytest.mark.parametrize(
    'invalid', ['private', 'foreign', 'no_owner', 'malformed', 'overflow', 'retryable', 'incomplete']
)
def test_never_publish_ineligible_results(world, invalid):
    client, cache = world
    doc = cut()
    row: dict = doc.row
    client.probe = [doc]
    if invalid == 'private':
        row['data_protection_level'] = 'private'
    elif invalid == 'foreign':
        row['owner_uid'] = 'someone-else'
    elif invalid == 'no_owner':
        del row['owner_uid']
    elif invalid == 'malformed':
        row['deleted_spans'] = [{'start': AT}]
    elif invalid == 'overflow':
        client.probe = [Doc(str(i), doc.row) for i in range(65)]
    elif invalid == 'retryable':
        client.changed = {doc.id}
    elif invalid == 'incomplete':
        row['transcript_segments'] = 'unreadable'
    for _ in range(2):
        read(client)
        assert not cache.keys()
    assert client.reads >= 4


@pytest.mark.parametrize(
    'change',
    ['missing', 'absent', 'no_token', 'schema', 'token', 'revision', 'generation', 'negative', 'bool', 'error'],
)
def test_token_required_even_when_redis_survives(world, change):
    client, cache = world
    read(client)
    assert cache.keys()
    token = client.token
    if change == 'missing':
        token.exists = False
    elif change == 'absent':
        client.token = None
    elif change == 'no_token':
        del token.row['memo_token']
    elif change == 'schema':
        token.row['memo_schema'] = 2
    elif change == 'token':
        token.row['memo_token'] = 'b' * 32
    elif change == 'revision':
        token.update_time = AT + timedelta(microseconds=1)
    elif change == 'error':
        client.read_token.side_effect = TimeoutError
    else:
        token.row['generation'] = {'negative': -1, 'bool': True, 'generation': 4}[change]
    client.probe = [cut()]
    assert omitted(read(client)) and client.reads == 4


@pytest.mark.parametrize(
    'fault',
    [
        'tamper',
        'oversized',
        'expired',
        'future',
        'clock_margin',
        'timeout',
        'redis',
        'short',
        'secret',
        'wrong_db',
        'payload',
        'schema',
    ],
)
def test_corrupt_or_unavailable_cache_goes_live(world, monkeypatch, fault):
    client, cache = world
    read(client)
    (key,) = cache.keys()
    data, _ = json.loads(cache.get(key))
    if fault == 'tamper':
        cache.set(key, json.dumps([data, '0' * 64]))
    elif fault == 'oversized':
        cache.set(key, b' ' * (memo.MAX_BYTES + 1) + cache.get(key))
    elif fault in ('expired', 'future', 'clock_margin'):
        offset = {'expired': 61, 'future': -1, 'clock_margin': 55}[fault]
        monkeypatch.setattr(memo, 'time', SimpleNamespace(time=lambda: data[-2] + offset, monotonic=lambda: 1.0))
    elif fault in ('timeout', 'redis'):
        failure = redis.TimeoutError if fault == 'timeout' else redis.RedisError
        monkeypatch.setattr(cache, 'get', Mock(side_effect=failure))
    elif fault in ('short', 'secret'):
        monkeypatch.setenv('ENCRYPTION_SECRET', 's' * 31 if fault == 'short' else '')
        monkeypatch.setattr(cache, 'get', Mock())
    elif fault == 'wrong_db':
        client._database_string += '-other'
        cache.set(key.replace(b'(default)', b'(default)-other'), cache.get(key))
    else:
        if fault == 'payload':
            data[-1]['cuts_clean'] = 1
        else:
            data[0] = 2
        secret = hmac.digest(b's' * 32, b'omi:disclosure-memo:v1', 'sha256')
        signed = json.dumps([key.decode(), data], separators=(',', ':')).encode()
        cache.set(key, json.dumps([data, hmac.digest(secret, signed, 'sha256').hex()]))
    client.probe = [cut()]
    assert omitted(read(client)) and client.reads == 4
    if fault in ('timeout', 'redis'):
        assert omitted(read(client))
        cache.get.assert_called_once()
    if fault in ('secret', 'short'):
        cache.get.assert_not_called()


def test_fences_and_off_do_not_consult_redis(world, monkeypatch):
    client, cache = world
    read(client)
    monkeypatch.setattr(cache, 'get', Mock())
    read(client, transaction=object())
    read(client, versions={})
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    read(client)
    assert client.read_token.call_count == 1 and client.reads == 8
    cache.get.assert_not_called()


def test_shadow_live_wins_and_counts_false_clean(world, monkeypatch):
    client, _ = world
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', SHADOW)
    parity = Mock()
    monkeypatch.setattr(memo, 'SHADOW', parity)
    read(client)
    parity.labels.assert_called_with('cuts', 'unavailable')
    assert read(client) == {}
    parity.labels.assert_called_with('cuts', 'match')
    client.probe = [cut()]
    assert omitted(read(client))
    parity.labels.assert_called_with('cuts', 'mismatch_false_clean')
    client.probe = []
    assert read(client) == {}
    parity.labels.assert_called_with('cuts', 'mismatch_other')
    assert client.reads == 8


def test_submicrosecond_revision_change_forces_live(world):
    client, _ = world
    client.token.update_time = DatetimeWithNanoseconds.from_rfc3339('2026-01-01T09:00:00.000000001Z')
    read(client)
    client.token.update_time = DatetimeWithNanoseconds.from_rfc3339('2026-01-01T09:00:00.000000002Z')
    client.probe = [cut()]
    assert omitted(read(client)) and client.reads == 4


def test_failed_write_backoff_does_not_change_live_answer(world, monkeypatch):
    client, cache = world
    monkeypatch.setattr(cache, 'set', Mock(side_effect=redis.TimeoutError))
    client.probe = [cut()]
    assert omitted(read(client))
    assert omitted(read(client))
    cache.set.assert_called_once()
    assert client.read_token.call_count == 1 and client.reads == 4


def test_marker_shadow_detects_missing_invalidation(world, monkeypatch):
    client, _ = world
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', SHADOW)
    parity = Mock()
    monkeypatch.setattr(memo, 'SHADOW', parity)
    for present, expected in [(False, 'unavailable'), (False, 'match'), (True, 'mismatch_false_clean')]:
        probes = intervals.Probes(OWNER, client, None, None, markers=True)
        assert not probes.skipped
        probes.update(markers=present, deleted_spans=[], send_blocked_spans=[])
        probes.finish_markers()
        probes.finish_page()
        parity.labels.assert_called_with('markers', expected)


@pytest.mark.parametrize('missing', intervals.PROBE_FIELDS)
@pytest.mark.parametrize('mode', [SERVE, SHADOW])
def test_incomplete_writer_fence_never_uses_memo(world, monkeypatch, missing, mode):
    from database import batch_privacy_attempt as authority

    client, cache = world
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', mode)
    read(client)
    assert cache.keys()
    monkeypatch.setattr(authority, 'CONVERSATION_AUTHORITY_FIELDS', set(intervals.PROBE_FIELDS) - {missing})
    client.read_token.reset_mock()
    client.probe = [cut()]
    for method in ('get', 'set'):
        monkeypatch.setattr(cache, method, Mock(wraps=getattr(cache, method)))
    assert omitted(read(client))
    client.read_token.assert_not_called()
    cache.get.assert_not_called()
    cache.set.assert_not_called()


def test_shadow_post_read_race_cannot_seed_serve(world, monkeypatch):
    client, cache = world
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', SHADOW)
    observed = []

    def concurrent_write(**kwargs):
        observed.append(client.reads)
        client.token.row['memo_token'] = 'b' * 32
        client.probe = [cut()]
        return client.token

    client.read_token.side_effect = concurrent_write
    assert read(client) == {} and cache.keys()
    assert observed == [2]
    client.read_token.assert_called_once_with(timeout=0.25, retry=None)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', SERVE)
    client.read_token.side_effect = lambda **kwargs: client.token
    assert omitted(read(client)) and client.reads == 4
    client.read_token.assert_called_with(timeout=0.5, retry=None)


def test_shadow_failure_cannot_discard_live_evidence(world, monkeypatch):
    from utils.other.list_budget import ListReadBudgetExhausted

    client, _ = world
    client.probe = [cut()]
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', SHADOW)
    lookup = Mock(side_effect=ListReadBudgetExhausted('documents'))
    monkeypatch.setattr(memo, 'lookup', lookup)
    assert omitted(read(client))
    lookup.assert_called_once()


@pytest.mark.parametrize('mode', [SHADOW, SERVE])
def test_low_deadline_skips_optional_lookup(world, monkeypatch, mode):
    from utils.other.list_budget import ListReadBudget

    client, _ = world
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', mode)
    budget = ListReadBudget(deadline_monotonic=10.4, clock=lambda: 10)
    assert read(client, budget=budget) == {}
    assert budget.docs_scanned == 2 and not budget.truncated
    client.read_token.assert_not_called()

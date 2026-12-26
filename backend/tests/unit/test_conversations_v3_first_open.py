"""The first explicit open of a v3 conversation is counted once, by age, with no Firestore read or write."""

from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations.v3 import first_open, metrics

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    'age, bucket',
    [
        (timedelta(0), 'lt1h'),
        (timedelta(minutes=59), 'lt1h'),
        (timedelta(hours=1), '1to24h'),
        (timedelta(hours=23), '1to24h'),
        (timedelta(days=1), '1to7d'),
        (timedelta(days=6), '1to7d'),
        (timedelta(days=7), 'gt7d'),
        (timedelta(seconds=-5), 'lt1h'),
    ],
)
def test_age_buckets(age, bucket):
    assert first_open.age_bucket({'finished_at': NOW - age}, NOW) == bucket
    assert first_open.age_bucket({'started_at': NOW - age}, NOW) == bucket


def test_age_prefers_the_end_and_has_a_bucket_without_a_clock():
    row = {'started_at': NOW - timedelta(days=3), 'finished_at': NOW - timedelta(minutes=5)}
    assert first_open.age_bucket(row, NOW) == 'lt1h'
    assert first_open.age_bucket({}, NOW) == 'gt7d'


def test_every_age_series_starts_at_zero():
    assert metrics.FIRST_OPEN_AGES == ('lt1h', '1to24h', '1to7d', 'gt7d')
    samples = {s.labels['age'] for m in metrics.FIRST_OPENS.collect() for s in m.samples if s.name.endswith('_total')}
    assert samples >= set(metrics.FIRST_OPEN_AGES)


def count(age):
    return metrics.FIRST_OPENS.labels(age)._value.get()


class _Redis:
    def __init__(self, fail=False):
        self.keys, self.calls, self.fail = {}, [], fail

    def set(self, key, value, ex=None, nx=False):
        self.calls.append((key, value, ex, nx))
        if self.fail:
            raise ConnectionError('redis down')
        if key in self.keys:
            return None
        self.keys[key] = value
        return True


@pytest.fixture
def redis(monkeypatch):
    client = _Redis()
    monkeypatch.setattr(first_open.redis_db, 'request_deadline_redis_client', lambda: client)
    return client


def test_record_counts_only_the_first_open(redis):
    row = {'id': 'c', 'v3_derived': True, 'finished_at': NOW - timedelta(hours=2)}
    before = count('1to24h')
    first_open.record('u', row, NOW)
    first_open.record('u', row, NOW)  # the summary stream of the same open
    assert redis.calls == [('v3:first_open:u:c', '1', 30 * 24 * 60 * 60, True)] * 2
    assert count('1to24h') == before + 1
    first_open.record('other', row, NOW)  # another owner's conversation of the same id is its own key
    assert count('1to24h') == before + 2


def test_the_age_is_taken_at_the_open_not_when_the_queue_ran(redis):
    row = {'id': 'c', 'finished_at': NOW - timedelta(minutes=59)}
    before = count('lt1h')
    first_open.record('u', row, NOW)  # opened at NOW, whenever the pool ran it
    assert count('lt1h') == before + 1


def test_redis_down_counts_nothing_and_does_not_raise(redis):
    redis.fail = True
    before = [count(age) for age in metrics.FIRST_OPEN_AGES]
    first_open.record('u', {'id': 'c', 'finished_at': NOW}, NOW)
    assert [count(age) for age in metrics.FIRST_OPEN_AGES] == before


def test_the_feature_has_no_firestore_access():
    source = open(first_open.__file__).read()
    assert 'firestore' not in source.split('"""', 2)[2].lower()


@pytest.mark.parametrize(
    'row, queued',
    [({'id': 'c', 'v3_derived': True}, True), ({'id': 'c'}, False), ({'v3_derived': True}, False)],
)
def test_note_queues_a_v3_conversation_with_the_time_of_the_open(monkeypatch, row, queued):
    submitted = []
    monkeypatch.setattr(first_open, 'submit_with_context', lambda pool, fn, *args: submitted.append((fn, args)))
    before = datetime.now(timezone.utc)
    first_open.note('u', row)
    if not queued:
        assert submitted == []
        return
    [(fn, (uid, noted, opened_at))] = submitted
    assert fn is first_open.record and uid == 'u' and noted is row
    assert before <= opened_at <= datetime.now(timezone.utc)


def test_note_never_raises(monkeypatch):
    def full(*args):
        raise RuntimeError('pool closed')

    monkeypatch.setattr(first_open, 'submit_with_context', full)
    first_open.note('u', {'id': 'c', 'v3_derived': True})
    first_open.note('u', None)

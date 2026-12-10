"""The first explicit open of a v3 conversation is stamped once and counted by age."""

from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3_first_open as store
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


def test_record_counts_only_the_write_that_won(monkeypatch):
    row = {'id': 'c', 'v3_derived': True, 'finished_at': NOW - timedelta(hours=2)}
    seen = []
    outcomes = iter([True, False])
    monkeypatch.setattr(store, 'stamp', lambda uid, cid, at: seen.append((uid, cid, at)) or next(outcomes))
    before = count('1to24h')
    first_open.record('u', row, NOW)
    first_open.record('u', row, NOW)  # the summary stream of the same open
    assert seen == [('u', 'c', NOW), ('u', 'c', NOW)]
    assert count('1to24h') == before + 1


def test_record_swallows_a_failed_write(monkeypatch):
    def fail(*args):
        raise RuntimeError('firestore down')

    monkeypatch.setattr(store, 'stamp', fail)
    before = count('lt1h')
    first_open.record('u', {'id': 'c', 'finished_at': NOW}, NOW)
    assert count('lt1h') == before


@pytest.mark.parametrize(
    'row, queued',
    [
        ({'id': 'c', 'v3_derived': True}, True),
        ({'id': 'c', 'v3_derived': True, store.FIELD: NOW}, False),
        ({'id': 'c'}, False),
        ({'v3_derived': True}, False),
    ],
)
def test_note_queues_only_an_unstamped_v3_conversation(monkeypatch, row, queued):
    submitted = []
    monkeypatch.setattr(first_open, 'submit_with_context', lambda pool, fn, *args: submitted.append((fn, args)))
    first_open.note('u', row)
    assert submitted == ([(first_open.record, ('u', row))] if queued else [])


def test_note_never_raises(monkeypatch):
    def full(*args):
        raise RuntimeError('pool closed')

    monkeypatch.setattr(first_open, 'submit_with_context', full)
    first_open.note('u', {'id': 'c', 'v3_derived': True})
    first_open.note('u', None)


class _Snapshot:
    def __init__(self, data):
        self.exists, self._data = data is not None, data

    def to_dict(self):
        return self._data


class _Ref:
    def __init__(self, rows, path):
        self.rows, self.path = rows, path

    def collection(self, name):
        return _Ref(self.rows, (*self.path, name))

    document = collection

    def get(self, field_paths=None, transaction=None):
        assert field_paths == [store.FIELD] and transaction is not None
        data = self.rows.get(self.path)
        return _Snapshot(None if data is None else {k: v for k, v in data.items() if k in field_paths})


class _Tx:
    _read_only = False
    _max_attempts = 1
    _id = None

    def __init__(self, rows):
        self.rows = rows

    def _begin(self, retry_id=None):
        self._id = b'tx'

    def _commit(self):
        return []

    def _rollback(self):
        pass

    def _clean_up(self):
        self._id = None

    def update(self, ref, data):
        self.rows[ref.path].update(data)


class _Client(_Ref):
    def __init__(self, rows):
        super().__init__(rows, ())

    def transaction(self):
        return _Tx(self.rows)


def test_stamp_writes_once_and_never_creates_a_document():
    path = ('users', 'u', 'conversations', 'c')
    rows = {path: {'v3_derived': True}}
    client = _Client(rows)
    assert store.stamp('u', 'c', NOW, firestore_client=client) is True
    assert rows[path][store.FIELD] == NOW
    later = NOW + timedelta(minutes=1)
    assert store.stamp('u', 'c', later, firestore_client=client) is False
    assert rows[path][store.FIELD] == NOW
    assert store.stamp('u', 'gone', NOW, firestore_client=client) is False
    assert ('users', 'u', 'conversations', 'gone') not in rows

"""SCA-4102: the per-owner Home index cutoff, and writes that must keep the bit right above it."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import AlreadyExists, FailedPrecondition

import database.conversations as conversations_db
from database import home_visibility_index as index

NOW = datetime(2026, 11, 29, 2, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fresh_memo():
    index._cutoffs.clear()
    yield
    index._cutoffs.clear()


class _Doc:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def get(self):
        self.store.reads += 1
        data = self.store.docs.get(self.path)
        return SimpleNamespace(exists=data is not None, to_dict=lambda: deepcopy(data))

    def create(self, data):
        if self.store.race_create is not None:
            self.store.docs[self.path] = self.store.race_create
            self.store.race_create = None
        if self.path in self.store.docs:
            raise AlreadyExists('exists')
        self.store.writes += 1
        self.store.docs[self.path] = dict(data)

    def collection(self, name):
        return _Coll(self.store, self.path + (name,))


class _Query:
    def __init__(self, store, path, order=None, fields=None, size=None):
        self.store, self.path, self.order, self.fields, self.size = store, path, order, fields, size

    def order_by(self, field, direction=None):
        assert field == 'created_at' and direction is not None
        return _Query(self.store, self.path, field, self.fields, self.size)

    def select(self, fields):
        assert list(fields) == ['created_at']
        return _Query(self.store, self.path, self.order, fields, self.size)

    def limit(self, size):
        return _Query(self.store, self.path, self.order, self.fields, size)

    def stream(self):
        rows = [row for row in self.store.conversations if 'created_at' in row]

        def rank(row):
            value = row['created_at']
            # Firestore type order: numbers < timestamps < strings.
            return (0, value.timestamp()) if isinstance(value, datetime) else (1 if isinstance(value, str) else -1, 0)

        rows.sort(key=rank, reverse=True)
        for row in rows[: self.size]:
            self.store.reads += 1
            yield SimpleNamespace(to_dict=lambda row=row: {'created_at': row['created_at']})


class _Coll(_Query):
    def __init__(self, store, path):
        super().__init__(store, path)

    def document(self, name):
        return _Doc(self.store, self.path + (name,))


class _Client:
    def __init__(self, conversations=()):
        self.conversations = list(conversations)
        self.docs = {}
        self.reads = 0
        self.writes = 0
        self.race_create = None

    def collection(self, name):
        return _Coll(self, (name,))


CUTOFF_PATH = ('users', 'u', 'home_list_index', 'cutoff')


def test_certifies_newest_key_across_every_row_once_and_then_reuses_it():
    newest = NOW - timedelta(minutes=3)
    client = _Client(
        [
            {'created_at': NOW - timedelta(days=2), 'status': 'completed'},
            # Discarded and in-progress rows count: only the newest key matters.
            {'created_at': newest, 'status': 'in_progress', 'discarded': True},
            {'status': 'completed'},
        ]
    )
    assert index.cutoff('u', client=client, now=NOW) == newest
    assert client.docs[CUTOFF_PATH]['cutoff'] == newest
    # One stored-doc read, one probe read, one create.
    assert (client.reads, client.writes) == (2, 1)

    assert index.cutoff('u', client=client, now=NOW) == newest
    assert client.reads == 2  # memoized

    index._cutoffs.clear()
    client.conversations.append({'created_at': NOW})  # a later row never moves a stored cutoff
    assert index.cutoff('u', client=client, now=NOW) == newest
    assert (client.reads, client.writes) == (3, 1)


def test_an_owner_with_no_dated_rows_gets_the_epoch():
    client = _Client([{'status': 'completed'}])
    assert index.cutoff('u', client=client, now=NOW) == index._EPOCH


@pytest.mark.parametrize(
    'newest, outcome',
    [
        (NOW + timedelta(hours=2), 'refused_future'),
        ('2026-11-29T00:00:00Z', 'refused_malformed'),
    ],
)
def test_future_or_malformed_newest_key_keeps_the_owner_legacy_and_retries_later(monkeypatch, newest, outcome):
    client = _Client([{'created_at': NOW - timedelta(days=1)}, {'created_at': newest}])
    before = index._CUTOFF[outcome]._value.get()
    assert index.cutoff('u', client=client, now=NOW) is None
    assert CUTOFF_PATH not in client.docs
    assert index._CUTOFF[outcome]._value.get() == before + 1

    reads = client.reads
    assert index.cutoff('u', client=client, now=NOW) is None
    assert client.reads == reads  # the refusal is remembered for a while

    monkeypatch.setattr(index, 'monotonic', lambda: 10**12)
    client.conversations = [{'created_at': NOW - timedelta(days=1)}]
    assert index.cutoff('u', client=client, now=NOW) == NOW - timedelta(days=1)


def test_concurrent_certification_keeps_the_first_stored_cutoff():
    client = _Client([{'created_at': NOW - timedelta(minutes=1)}])
    earlier = NOW - timedelta(hours=1)
    client.race_create = {'cutoff': earlier, 'version': 1}
    assert index.cutoff('u', client=client, now=NOW) == earlier


def test_lookup_errors_serve_legacy():
    class Broken:
        def collection(self, name):
            raise RuntimeError('unavailable')

    assert index.cutoff('u', client=Broken(), now=NOW) is None


def test_cohorts_and_kill_switch(monkeypatch):
    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_OWNERS', 'named')
    monkeypatch.delenv('OMI_HOME_VISIBILITY_INDEX_PERCENT', raising=False)
    assert index.enabled('named') and not index.enabled('other')
    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_PERCENT', '100')
    assert index.enabled('other')
    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_PERCENT', 'garbage')
    assert not index.enabled('other')

    sample = [f'owner-{i}' for i in range(2000)]
    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_PERCENT', '10')
    served = sum(index.enabled(uid) for uid in sample)
    assert 120 < served < 280
    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT', '100')
    # Served owners are not audited: they have no legacy page to check.
    assert not any(index.audit_enabled(uid) for uid in sample if index.enabled(uid))
    assert all(index.audit_enabled(uid) for uid in sample if not index.enabled(uid))

    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_ENABLED', 'off')
    assert not index.enabled('named') and not index.audit_enabled('other')


def test_audit_counts_only_rows_above_the_cutoff():
    cutoff = NOW - timedelta(hours=1)
    rows = [
        {'created_at': NOW, index.FIELD: True},
        {'created_at': NOW},
        {'created_at': NOW, index.FIELD: False},
        {'created_at': cutoff},  # at the cutoff: tail, never served by the index
        {'created_at': cutoff - timedelta(days=1)},
    ]
    assert index.audit(rows, cutoff) == {'ok': 1, 'missing': 1, 'false': 1}


# -- writes that keep the bit right (F2, F4) ----------------------------------

PATH = ('users', 'u', 'conversations', 'c')


class _FencedDoc:
    """A conversation document whose fenced update fails while ``races`` remain."""

    def __init__(self, store):
        self.store = store

    def collection(self, name):
        return _FencedColl(self.store)

    def document(self, name):
        return self

    def get(self):
        self.store.gets += 1
        data = deepcopy(self.store.row)
        return SimpleNamespace(exists=True, to_dict=lambda: deepcopy(data), update_time=self.store.version)

    def update(self, data, option=None):
        if option is not None:
            if option != self.store.version:
                raise FailedPrecondition('stale')
            if self.store.races:
                self.store.races.pop(0)(self.store)
                raise FailedPrecondition('stale')
        self.store.writes.append(deepcopy(data))
        self.store.row.update(data)
        self.store.version += 1


class _FencedColl:
    def __init__(self, store):
        self.store = store

    def document(self, name):
        return _FencedDoc(self.store)


class _FencedStore:
    def __init__(self, row, races=()):
        self.row = dict(row)
        self.races = list(races)
        self.version = 1
        self.gets = 0
        self.writes = []

    def collection(self, name):
        return _FencedColl(self)


@pytest.fixture
def fenced(monkeypatch):
    def make(row, races=()):
        store = _FencedStore({'data_protection_level': 'standard', **row}, races)
        monkeypatch.setattr(conversations_db, 'db', store)
        monkeypatch.setattr(
            conversations_db, 'get_firestore_client', lambda: SimpleNamespace(write_option=lambda **kw: store.version)
        )
        monkeypatch.setattr(conversations_db, 'invalidate_people_stats_cache', lambda uid: None)
        monkeypatch.setattr(conversations_db, '_sync_conversation_search_index', lambda uid, cid: None)
        return store

    return make


def test_visibility_patch_that_loses_a_race_restamps_from_the_new_row(fenced):
    def other_writer_hides_it(store):
        store.row['recording'] = True
        store.version += 1

    store = fenced({'home_hidden': True}, races=[other_writer_hides_it])
    assert conversations_db.update_conversation('u', 'c', {'home_hidden': False}) is True
    # The retry saw the concurrent recording flag, so the bit stays false.
    assert store.writes[-1][index.FIELD] is False
    assert store.row[index.FIELD] is False and store.gets == 2


def test_visibility_patch_gives_up_after_bounded_retries(fenced):
    store = fenced({'home_hidden': True}, races=[lambda s: None] * 5)
    with pytest.raises(FailedPrecondition):
        conversations_db.update_conversation('u', 'c', {'home_hidden': False})
    assert store.gets == conversations_db._VISIBILITY_PATCH_ATTEMPTS
    assert store.writes == []


def test_created_at_move_restamps_under_the_fence(fenced):
    store = fenced({'recording': True})
    assert conversations_db.update_conversation('u', 'c', {'created_at': NOW}) is True
    assert store.writes[-1][index.FIELD] is False


def test_echoed_created_at_keeps_the_plain_write(fenced):
    store = fenced({'recording': True, 'created_at': NOW}, races=[lambda s: None])
    assert conversations_db.update_conversation('u', 'c', {'created_at': NOW, 'language': 'fr'}) is True
    assert index.FIELD not in store.writes[-1]
    assert store.races  # no fenced write was attempted


def test_unrelated_patch_writes_no_bit_and_takes_no_fence(fenced):
    # Write preparation copies the stored created_at into every patch; that alone is not a move.
    store = fenced({'home_hidden': True, 'created_at': NOW}, races=[lambda s: None])
    assert conversations_db.update_conversation('u', 'c', {'language': 'fr'}) is True
    assert index.FIELD not in store.writes[-1]
    assert store.races  # no fenced write was attempted

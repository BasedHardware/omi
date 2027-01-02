"""Failed conversation search-index writes are recorded once per conversation and converge later."""

from datetime import datetime, timezone
import itertools
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import FailedPrecondition, NotFound, ServiceUnavailable
from typesense.exceptions import ObjectNotFound, RequestMalformed, Timeout

from database import conversation_search_index_jobs as store
from database import redis_db
from utils.conversations import search_index_retry as retry
from utils.conversations import typesense_index as index

UID, CID = 'synthetic-owner', 'synthetic-conversation'
START = 1_800_000_000.0


class FakeFirestore:
    """Documents by path, with Firestore's version preconditions and ``merge`` semantics."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.versions: dict[str, int] = {}
        self.clock = itertools.count(1)
        self.fail = False

    def put(self, path, row):
        self.rows[path], self.versions[path] = row, next(self.clock)

    def drop(self, path):
        self.rows.pop(path, None)
        self.versions.pop(path, None)

    def document(self, path):
        return _Doc(self, path)

    def collection(self, name):
        return _Collection(self, name)

    def write_option(self, *, last_update_time):
        return last_update_time


class _Collection:
    def __init__(self, db, path):
        self.db, self.path = db, path
        self.bound, self.size = None, None

    def document(self, key):
        return _Doc(self.db, f'{self.path}/{key}')

    def where(self, *, filter):
        assert (filter.field_path, filter.op_string) == ('due_at', '<=')
        self.bound = filter.value
        return self

    def order_by(self, field):
        assert field == 'due_at'
        return self

    def limit(self, size):
        self.size = size
        return self

    def stream(self, **_kwargs):
        refs = [_Doc(self.db, path) for path in self.db.rows if path.rpartition('/')[0] == self.path]
        found = [ref.get() for ref in refs if self.db.rows[ref.path]['due_at'] <= self.bound]
        return sorted(found, key=lambda snap: snap.to_dict()['due_at'])[: self.size]


class _Doc:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def collection(self, name):
        return _Collection(self.db, f'{self.path}/{name}')

    def get(self, **_kwargs):
        row = self.db.rows.get(self.path)
        copy = dict(row) if row is not None else None
        return SimpleNamespace(
            exists=row is not None,
            to_dict=lambda: copy,
            reference=self,
            update_time=self.db.versions.get(self.path),
        )

    def set(self, data, *, merge, **_kwargs):
        assert merge is True
        if self.db.fail:
            raise ServiceUnavailable('synthetic store fault')
        self.db.put(self.path, {**self.db.rows.get(self.path, {}), **data})

    def _check(self, version):
        if self.path not in self.db.rows:
            raise NotFound('gone')
        if self.db.versions[self.path] != version:
            raise FailedPrecondition('moved')

    def update(self, data, *, option, **_kwargs):
        self._check(option)
        self.db.put(self.path, {**self.db.rows[self.path], **data})
        return SimpleNamespace(update_time=self.db.versions[self.path])

    def delete(self, *, option, **_kwargs):
        self._check(option)
        self.db.drop(self.path)


class FakeIndex:
    """The Typesense documents endpoint. ``fault`` is raised by every write while set."""

    def __init__(self):
        self.entries: dict[str, dict] = {}
        self.fault: Exception | None = None
        self.calls: list[str] = []
        self.after_upsert = lambda: None
        self.collections = {'conversations': SimpleNamespace(documents=self)}

    def upsert(self, document):
        self.calls.append('upsert')
        if self.fault:
            raise self.fault
        self.entries[document['id']] = document
        self.after_upsert()

    def delete(self, params):
        self.calls.append('delete')
        if self.fault:
            raise self.fault
        key = params['filter_by'].split('`')[1]
        self.entries.pop(key, None)


@pytest.fixture
def world(monkeypatch):
    db, search, now = FakeFirestore(), FakeIndex(), [START]
    monkeypatch.setenv('TYPESENSE_HOST', 'localhost')
    monkeypatch.setenv('TYPESENSE_API_KEY', 'synthetic-key')
    monkeypatch.delenv('CONVERSATION_SEARCH_INDEX_RETRY_ENABLED', raising=False)
    monkeypatch.delenv(index.CONVERSATION_INDEX_WRITES_ENV, raising=False)
    monkeypatch.setattr(index, '_typesense_client', lambda: search)
    monkeypatch.setattr(index, '_resolve_default_db_client', lambda: db)
    monkeypatch.setattr(index, '_resolve_firestore_client', lambda: db)
    monkeypatch.setattr(store.firestore_client_module, 'get_firestore_client', lambda: db)
    redis = MagicMock()
    redis.set.return_value = True
    monkeypatch.setattr(redis_db, 'r', redis)
    sleeps: list[float] = []
    clock = SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0], sleep=sleeps.append)
    monkeypatch.setattr(retry, 'time', clock)
    monkeypatch.setattr(index, 'time', clock)
    monkeypatch.setattr(retry.random, 'uniform', lambda low, high: high)
    db.put(f'users/{UID}', {'data_protection_level': 'enhanced'})
    return SimpleNamespace(db=db, search=search, now=now, redis=redis, sleeps=sleeps)


def _conversation(title='Synthetic title'):
    return {'created_at': datetime(2026, 1, 1, tzinfo=timezone.utc), 'structured': {'title': title}}


def _path(cid=CID):
    return f'users/{UID}/conversations/{cid}'


def _jobs(world):
    return [row for path, row in world.db.rows.items() if path.startswith(store.COLLECTION)]


def _later(world, seconds=3600):
    world.now[0] += seconds
    return retry.drain()


def test_job_id_matches_the_go_writer():
    # The literal backend-go/internal/adapters/conversationwritestore/store_test.go pins.
    assert store.job_id('uid-test-writer', 'note') == '6b7abc6fe0bc41df160296433e16bada7916c9af'


def test_failed_delete_is_retried_until_the_index_confirms(world):
    world.search.entries[CID] = {'id': CID}
    world.search.fault = Timeout('timed out')
    assert index.delete_conversation_index_doc(UID, CID) is False
    [job] = _jobs(world)
    assert (job['uid'], job['conversation_id']) == (UID, CID)
    assert job['due_at'].timestamp() > START

    world.search.fault = None
    assert _later(world) == 1
    assert world.search.entries == {} and _jobs(world) == []
    assert 'upsert' not in world.search.calls


def test_a_missing_index_entry_confirms_the_delete(world):
    world.search.fault = Timeout('timed out')
    index.delete_conversation_index_doc(UID, CID)
    world.search.fault = ObjectNotFound('not found')
    assert _later(world) == 1
    assert _jobs(world) == []


def test_failed_update_is_retried_with_the_current_conversation(world):
    world.db.put(_path(), _conversation('First'))
    world.search.fault = Timeout('timed out')
    assert index.sync_conversation_index_after_write(UID, CID) is False
    world.db.put(_path(), _conversation('Second'))
    world.search.fault = None
    assert _later(world) == 1
    assert world.search.entries[CID]['structured']['title'] == 'Second'
    assert _jobs(world) == []


@pytest.mark.parametrize('change', ['gone', 'tombstone', 'e2ee'])
def test_a_failed_update_becomes_a_delete_when_the_conversation_left_the_index(world, change):
    world.db.put(_path(), _conversation())
    world.search.entries[CID] = {'id': CID}
    world.search.fault = Timeout('timed out')
    index.sync_conversation_index_after_write(UID, CID)
    if change == 'gone':
        world.db.drop(_path())
    elif change == 'tombstone':
        world.db.put(_path(), {**_conversation(), 'deleted': True})
    else:
        world.db.put(f'users/{UID}', {'data_protection_level': 'e2ee'})
    world.search.fault, world.search.calls = None, []
    assert _later(world) == 1
    assert world.search.entries == {} and world.search.calls == ['delete']
    assert _jobs(world) == []


def test_a_delete_during_the_retry_still_wins(world):
    world.db.put(_path(), _conversation())
    store.enqueue(UID, CID, due_at=START)
    world.search.after_upsert = lambda: world.db.drop(_path())
    assert _later(world) == 1
    assert world.search.calls == ['upsert', 'delete'] and world.search.entries == {}


def test_pending_deletes_run_while_index_writes_are_off(world, monkeypatch):
    monkeypatch.setenv(index.CONVERSATION_INDEX_WRITES_ENV, 'false')
    world.search.entries[CID] = {'id': CID}
    store.enqueue(UID, CID, due_at=START)
    assert _later(world) == 1
    assert world.search.calls == ['delete']


def test_live_conversations_stay_pending_while_index_writes_are_off(world, monkeypatch):
    monkeypatch.setenv(index.CONVERSATION_INDEX_WRITES_ENV, 'false')
    counted = []
    monkeypatch.setattr(index, 'count_index_event', counted.append)
    live = [f'live-{number}' for number in range(retry.MAX_CONSECUTIVE_FAILURES + 1)]
    for number, cid in enumerate(live):
        world.db.put(_path(cid), _conversation())
        store.enqueue(UID, cid, due_at=START + number)
    world.search.entries[CID] = {'id': CID}
    store.enqueue(UID, CID, due_at=START + 100)

    # The removal is due last, so it runs only if the live rows did not stop the tick.
    assert _later(world) == 1
    assert world.search.calls == ['delete'] and world.search.entries == {}
    assert sorted(job['conversation_id'] for job in _jobs(world)) == live
    assert {job['due_at'].timestamp() - world.now[0] for job in _jobs(world)} == {120}
    assert counted.count('retry_converged') == 1 and counted.count('retry_deferred') == len(live)
    assert _later(world) == 0
    assert {job['due_at'].timestamp() - world.now[0] for job in _jobs(world)} == {240}

    monkeypatch.delenv(index.CONVERSATION_INDEX_WRITES_ENV)
    assert _later(world) == len(live)
    assert sorted(world.search.entries) == live and _jobs(world) == []


def test_deferred_rows_do_not_hide_a_failing_index(world, monkeypatch):
    monkeypatch.setenv(index.CONVERSATION_INDEX_WRITES_ENV, 'false')
    world.search.fault = Timeout('timed out')
    for number in range(6):
        world.db.put(_path(f'live-{number}'), _conversation())
        store.enqueue(UID, f'gone-{number}', due_at=START + 2 * number)
        store.enqueue(UID, f'live-{number}', due_at=START + 2 * number + 1)
    assert _later(world) == 0
    assert world.search.calls == ['delete'] * retry.MAX_CONSECUTIVE_FAILURES


@pytest.mark.parametrize('edits', [1, 2])
def test_an_edit_during_the_retry_is_not_left_overwritten(world, edits):
    world.db.put(_path(), _conversation('A'))
    store.enqueue(UID, CID, due_at=START)
    [snapshot] = store.due(START, 1)
    snapshot.reference.update({'attempts': 6}, option=snapshot.update_time)
    upsert = world.search.upsert
    titles = ['B', 'C'][:edits]

    def edited_first(document):
        # The edit commits and is indexed after the retry read and before the retry writes what it read.
        world.search.upsert = upsert
        world.db.put(_path(), _conversation(titles.pop(0)))
        assert index.sync_conversation_index_after_write(UID, CID) is True
        upsert(document)
        if titles:
            world.search.upsert = edited_first

    world.search.upsert = edited_first
    if edits == 1:
        assert _later(world) == 1
        assert world.search.entries[CID]['structured']['title'] == 'B'
        assert _jobs(world) == []
        return
    assert _later(world) == 0
    assert world.search.entries[CID]['structured']['title'] == 'B'
    [job] = _jobs(world)
    assert job['due_at'].timestamp() - world.now[0] == 120  # the first wait, whatever the attempt count

    assert _later(world, 120) == 1
    assert world.search.entries[CID]['structured']['title'] == 'C'
    assert _jobs(world) == []


def test_repeated_failures_share_one_row(world):
    world.db.put(_path(), _conversation())
    world.search.fault = Timeout('timed out')
    for _ in range(3):
        index.sync_conversation_index_after_write(UID, CID)
        index.delete_conversation_index_doc(UID, CID)
    assert len(_jobs(world)) == 1
    _later(world)
    index.delete_conversation_index_doc(UID, CID)
    [job] = _jobs(world)
    assert job['attempts'] == 1  # a new failure keeps the count


def test_a_failure_recorded_during_a_retry_is_not_lost(world):
    world.db.put(_path(), _conversation())
    store.enqueue(UID, CID, due_at=START)
    world.search.after_upsert = lambda: store.enqueue(UID, CID, due_at=world.now[0] + 60)
    assert _later(world) == 1
    assert len(_jobs(world)) == 1


def test_failed_retries_back_off_to_the_cap(world):
    world.search.fault = Timeout('timed out')
    store.enqueue(UID, CID, due_at=START)
    waits = []
    for _ in range(7):
        assert _later(world) == 0
        [job] = _jobs(world)
        waits.append(job['due_at'].timestamp() - world.now[0])
    assert waits == [120, 240, 480, 960, 1920, 3600, 3600]
    assert _jobs(world)[0]['attempts'] == 7


def test_backoff_is_jittered_between_half_and_all(monkeypatch):
    bounds = []
    monkeypatch.setattr(retry.random, 'uniform', lambda low, high: bounds.append((low, high)) or low)
    assert retry.retry_wait(1) == 60
    assert bounds == [(0.5, 1.0)]


def test_a_tick_paces_attempts_and_bounds_the_batch(world):
    for number in range(retry.BATCH + 5):
        store.enqueue(UID, f'c-{number}', due_at=START + number)
    assert _later(world) == retry.BATCH
    assert len(_jobs(world)) == 5
    assert world.sleeps and set(world.sleeps) == {retry.ATTEMPT_SPACING_SECONDS}
    assert len(world.sleeps) >= retry.BATCH - 1


def test_a_tick_stops_while_the_index_is_failing(world):
    for number in range(10):
        store.enqueue(UID, f'c-{number}', due_at=START + number)
    world.search.fault = Timeout('timed out')
    assert _later(world) == 0
    assert len(world.search.calls) == retry.MAX_CONSECUTIVE_FAILURES
    assert sum('attempts' in job for job in _jobs(world)) == retry.MAX_CONSECUTIVE_FAILURES


def test_a_tick_stops_admitting_at_its_deadline(world):
    for number in range(3):
        store.enqueue(UID, f'c-{number}', due_at=START + number)
    delete = world.search.delete

    def slow(params):
        delete(params)
        world.now[0] += retry.ADMIT_SECONDS + 1

    world.search.delete = slow
    assert _later(world) == 1


def test_only_the_slot_holder_runs_and_a_redis_fault_runs_nothing(world):
    store.enqueue(UID, CID, due_at=START)
    world.redis.set.return_value = None
    assert _later(world) == 0
    world.redis.set.side_effect = ConnectionError('redis down')
    with pytest.raises(ConnectionError):
        _later(world)
    assert world.search.calls == [] and len(_jobs(world)) == 1
    assert world.redis.set.call_args.kwargs == {'nx': True, 'ex': retry.SLOT_SECONDS}


def test_two_workers_cannot_take_the_same_row(world):
    store.enqueue(UID, CID, due_at=START)
    [snapshot] = store.due(START, 1)
    assert store.claim(snapshot, attempts=1, lease_until=START + 300) is not None
    assert store.claim(snapshot, attempts=1, lease_until=START + 300) is None


@pytest.mark.parametrize('value', ['false', '0', 'off', 'no'])
def test_the_kill_switch_stops_retries_and_keeps_rows(world, monkeypatch, value):
    monkeypatch.setenv('CONVERSATION_SEARCH_INDEX_RETRY_ENABLED', value)
    world.search.fault = Timeout('timed out')
    index.delete_conversation_index_doc(UID, CID)
    world.search.fault, world.search.calls = None, []
    assert _later(world) == 0
    assert world.search.calls == [] and len(_jobs(world)) == 1
    world.redis.set.assert_not_called()
    monkeypatch.delenv('CONVERSATION_SEARCH_INDEX_RETRY_ENABLED')
    assert _later(world) == 1


def test_a_refused_document_keeps_its_row(world):
    world.db.put(_path(), _conversation())
    world.search.fault = RequestMalformed('bad field')
    assert index.sync_conversation_index_after_write(UID, CID) is False
    assert len(_jobs(world)) == 1
    _later(world)
    assert len(_jobs(world)) == 1 and world.search.calls == ['upsert', 'upsert']


def test_a_refused_delete_is_kept(world):
    world.search.fault = RequestMalformed('bad filter')
    index.delete_conversation_index_doc(UID, CID)
    assert _later(world) == 0
    assert len(_jobs(world)) == 1


def test_an_unrecordable_failure_never_reaches_the_caller(world):
    world.search.fault = Timeout('timed out')
    world.db.fail = True
    assert index.delete_conversation_index_doc(UID, CID) is False


def test_a_malformed_row_is_removed(world):
    world.db.put(f'{store.COLLECTION}/bad', {'due_at': datetime.fromtimestamp(START, tz=timezone.utc)})
    assert _later(world) == 0
    assert _jobs(world) == [] and world.search.calls == []


def test_logs_carry_no_identifiers(world, caplog):
    caplog.set_level(logging.DEBUG)
    world.db.put(_path(), _conversation())
    world.search.fault = Timeout(f'timed out on {UID} {CID}')
    index.sync_conversation_index_after_write(UID, CID)
    index.delete_conversation_index_doc(UID, CID)
    _later(world)
    world.search.fault = None
    _later(world)
    assert 'retry failed attempts=1' in caplog.text and 'converged=1' in caplog.text
    assert UID not in caplog.text and CID not in caplog.text

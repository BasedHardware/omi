"""A deleted or merged conversation leaves the search index, also after an outage or a restart; a living one stays.

``World`` is one in-memory Firestore plus one in-memory search index. The writers, the retry rows, the
reconciler and the projection are the real ones. The other writers' own suites check that each stages its
retry row in its commit (``fixtures.search_index_rows``).
"""

import copy
import itertools
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import AlreadyExists, FailedPrecondition, ServiceUnavailable
from google.cloud import firestore

from database import conversation_tombstones, from_segments_chunks, go_conversation_purge, legal_holds
from database import owner_data_registry, recording_sessions, search_index_retry
from services.users import account_deletion
from tests.unit.fixtures.search_index_rows import owed
from utils.conversations import search_index_retry as retry
from utils.conversations import typesense_index

UID = 'owner'
AT = datetime(2026, 12, 25, tzinfo=timezone.utc)


class Reference:
    def __init__(self, world, path):
        self.world, self.path, self.id = world, path, path[-1]

    def collection(self, name):
        return Collection(self.world, (*self.path, name))

    def collections(self):
        return []

    def get(self, transaction=None, field_paths=None, **_kwargs):
        if self.path[2:3] and self.path[2] in self.world.unreadable:
            raise ServiceUnavailable('synthetic outage')
        self.world.reads += 1
        data = self.world.rows.get(self.path)
        return SimpleNamespace(
            reference=self,
            id=self.id,
            exists=data is not None,
            update_time=self.world.versions.get(self.path),
            create_time=AT,
            to_dict=lambda: copy.deepcopy(data),
        )

    def _precondition(self, option):
        if option is not None and self.world.versions.get(self.path) != option:
            raise FailedPrecondition('changed since it was read')

    def _write(self, data):
        self.world.rows[self.path] = copy.deepcopy(data)
        self.world.versions[self.path] = next(self.world.clock)

    def create(self, data):
        if self.path in self.world.rows:
            raise AlreadyExists('exists')
        self._write(data)

    def set(self, data, merge=False):
        self._write({**(self.world.rows.get(self.path) or {}), **data} if merge else data)

    def update(self, data, option=None):
        self._precondition(option)
        self._write({**self.world.rows[self.path], **data})

    def delete(self, option=None):
        self._precondition(option)
        self.world.rows.pop(self.path, None)


class Collection:
    def __init__(self, world, path):
        self.world, self.path, self.id = world, path, path[-1]
        self.filters, self.field, self.count_limit = [], None, None

    def document(self, name):
        return Reference(self.world, (*self.path, name))

    def where(self, *, filter):
        self.filters.append(filter)
        return self

    def order_by(self, field):
        self.field = field
        return self

    def limit(self, count):
        self.count_limit = count
        return self

    def select(self, _fields):
        return self

    @staticmethod
    def _matches(row, condition):
        value = row.get(condition.field_path)
        return (
            value == condition.value if condition.op_string == '==' else value is not None and value <= condition.value
        )

    def count(self):
        return SimpleNamespace(get=lambda **_: [[SimpleNamespace(value=len(self.stream()))]])

    def stream(self, **_kwargs):
        rows = [
            (path, row)
            for path, row in self.world.rows.items()
            if path[:-1] == self.path
            and (self.field is None or self.field in row)
            and all(self._matches(row, f) for f in self.filters)
        ]
        rows.sort(key=lambda item: item[1][self.field] if self.field else item[0])
        return [Reference(self.world, path).get() for path, _ in rows[: self.count_limit]]


class Writes:
    """A transaction (written at once) or a batch (written on commit, creates first)."""

    def __init__(self, batch=False):
        self.staged = [] if batch else None

    def _do(self, operation, reference, *args, **kwargs):
        if self.staged is None:
            getattr(reference, operation)(*args, **kwargs)
        else:
            self.staged.append((operation, reference, args, kwargs))

    def __getattr__(self, operation):
        return lambda reference, *args, **kwargs: self._do(operation, reference, *args, **kwargs)

    def commit(self):
        for operation, reference, args, kwargs in sorted(self.staged, key=lambda write: write[0] != 'create'):
            getattr(reference, operation)(*args, **kwargs)


def _clauses(key, row):
    return f'id:=`{key}`', f"userId:=`{row['userId']}`"


class World:
    def __init__(self):
        self.rows, self.versions, self.clock = {}, {}, itertools.count(1)
        self.unreadable, self.reads = set(), 0
        self.index, self.outage, self.calls_before_outage, self.on_removal = {}, None, None, None
        self.collections = {'conversations': SimpleNamespace(documents=self)}

    def collection(self, name):
        return Collection(self, (name,))

    def document(self, path):
        return Reference(self, tuple(path.split('/')))

    def get_all(self, references, **_kwargs):
        return [reference.get() for reference in references]

    def transaction(self, **_kwargs):
        return Writes()

    def batch(self):
        return Writes(batch=True)

    def write_option(self, *, last_update_time):
        return last_update_time

    # The search index.
    def _call(self):
        if self.calls_before_outage is not None:
            self.calls_before_outage -= 1
            if self.calls_before_outage < 0:
                self.outage, self.calls_before_outage = ConnectionError('refused'), None
        if self.outage:
            raise self.outage

    def upsert(self, document):
        self._call()
        self.index[document['id']] = document

    def delete(self, parameters):
        self._call()
        if self.on_removal:
            self.on_removal()
        clauses = parameters['filter_by'].split(' && ')
        gone = [key for key, row in self.index.items() if all(c in _clauses(key, row) for c in clauses)]
        for key in gone:
            self.index.pop(key)
        return {'num_deleted': len(gone)}

    # Steps of a test.
    def row(self, cid, **fields):
        path = ('users', UID, 'conversations', cid)
        self.rows[path] = {'id': cid, 'created_at': AT, 'structured': {'title': f'title of {cid}'}, **fields}
        self.versions[path] = next(self.clock)

    def mark(self, cid):
        self.rows[('users', UID, 'deleted_conversations', cid)] = {'deleted_at': AT}

    def talk(self, cid, **fields):
        self.row(cid, **fields)
        assert typesense_index.sync_conversation_index_after_write(UID, cid) is True and cid in self.index

    def later(self):
        for row in self.rows.values():
            if search_index_retry.DUE_FIELD in row:
                row[search_index_retry.DUE_FIELD] = AT
        return retry.reconcile()

    def hold(self, active=True):
        self.rows[(legal_holds.LEGAL_HOLDS_COLLECTION, UID)] = {
            'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            'issuer': 'legal_hold_service',
            'active': active,
        }


@pytest.fixture
def world(monkeypatch):
    world = World()
    monkeypatch.setenv('TYPESENSE_HOST', 'localhost')
    monkeypatch.setenv('TYPESENSE_API_KEY', 'synthetic')
    monkeypatch.delenv(typesense_index.CONVERSATION_INDEX_WRITES_ENV, raising=False)
    monkeypatch.setattr(typesense_index, '_typesense_client', lambda: world)
    monkeypatch.setattr(typesense_index, '_resolve_firestore_client', lambda: world)
    monkeypatch.setattr(typesense_index, '_resolve_default_db_client', lambda: world)
    monkeypatch.setattr(typesense_index, '_record_index_fallback', lambda error: None)
    monkeypatch.setattr(retry, 'get_firestore_client', lambda: world)
    monkeypatch.setattr(legal_holds, 'account_deletion_firestore_client', lambda firestore_client=None: world)
    monkeypatch.setattr('database._client.get_firestore_client', lambda: world)
    monkeypatch.setattr(firestore, 'transactional', lambda body: body)
    monkeypatch.setattr(conversation_tombstones, 'db', world)
    monkeypatch.setattr(conversation_tombstones, '_in_transaction', lambda client, body: body(client.transaction()))
    monkeypatch.setattr('database._client.run_transactional', lambda client, body, **_: body(client.transaction()))
    monkeypatch.setattr(from_segments_chunks, 'purge_chunks', lambda *args, **kwargs: None)
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda *args, **kwargs: None)
    monkeypatch.setattr(recording_sessions, 'stop_quiet_check_for_conversation', lambda *args, **kwargs: None)
    monkeypatch.setattr(recording_sessions, 'invalidate_people_stats_cache', lambda *args: None)
    return world


def _erase_row(world, cid, **kwargs):
    reference = world.collection('users').document(UID).collection('conversations').document(cid)
    go_conversation_purge.delete_document(world, reference, UID, cid, **kwargs)


def _merge(world):
    _erase_row(world, 'gone', merged_into='living')


def _empty(world):
    world.row('gone', status='in_progress', transcript_segments=[], has_content=False)
    assert recording_sessions.tombstone_and_delete_empty_conversation(UID, 'gone', None, firestore_client=world)


# Each commits its deletion and stops there, as a process killed right after the commit does.
WRITERS = {
    'owner delete, mark': lambda world: conversation_tombstones.record_deletion(UID, 'gone'),
    'owner delete, mark checked against the row': lambda world: conversation_tombstones.record_deletion(
        UID, 'gone', expected_exists=True
    ),
    'owner delete accepted for later erasure': lambda world: conversation_tombstones.accept_deletion(UID, 'gone'),
    'row erased': lambda world: _erase_row(world, 'gone'),
    'manual merge': _merge,
    'empty conversation': _empty,
}


@pytest.mark.parametrize('writer', WRITERS)
def test_a_commit_followed_by_a_crash_still_clears_the_entry(world, writer):
    world.talk('gone')
    world.talk('living')
    WRITERS[writer](world)
    assert set(world.index) == {'gone', 'living'}  # Nothing ran after the commit.

    assert retry.reconcile() == {'settled': 0, 'held': 0, 'failed': 0}  # An index write under way may still land.
    assert world.later()['settled'] >= 1
    assert set(world.index) == {'living'} and owed(world.rows) == []


def test_an_outage_is_retried_until_the_index_answers(world):
    world.talk('gone')
    _erase_row(world, 'gone')
    world.outage = ConnectionError('refused')
    for attempt in (1, 2, 3):
        assert world.later()['failed'] == 1
        [row] = [row for row in world.rows.values() if search_index_retry.DUE_FIELD in row]
        assert row[search_index_retry.ATTEMPTS_FIELD] == attempt
        wait = row[search_index_retry.DUE_FIELD] - datetime.now(timezone.utc)
        assert abs(wait - search_index_retry.SETTLE * 2 ** (attempt - 1)) < timedelta(seconds=30)
    assert 'gone' in world.index and typesense_index.CONVERSATION_TYPESENSE_INDEX_WAITING._value.get() == 1

    world.outage = None
    assert world.later()['settled'] == 1
    assert world.index == {} and owed(world.rows) == []


def test_an_outage_costs_a_pass_three_calls_and_leaves_the_rest_owed(world):
    for number in range(8):
        world.talk(f'c{number}')
        _erase_row(world, f'c{number}')
    world.outage = ConnectionError('refused')
    assert world.later() == {'settled': 0, 'held': 0, 'failed': retry.MAX_FAILURES_IN_A_ROW}
    world.outage = None
    assert world.later()['settled'] == 8 and world.index == {}


@pytest.mark.parametrize('unreadable', ['conversations', 'deleted_conversations'])
def test_an_unreadable_conversation_is_neither_removed_nor_settled(world, unreadable):
    world.talk('c')
    _arm(world, 'c')
    world.unreadable = {unreadable}
    assert world.later()['failed'] == 1 and 'c' in world.index and owed(world.rows) == ['c']
    world.unreadable = set()
    assert world.later()['settled'] == 1 and 'c' in world.index


def _arm(world, *cids):
    search_index_retry.arm(world.transaction(), world, UID, cids)


def test_a_living_conversation_is_never_removed_and_gets_its_missing_entry_back(world):
    world.talk('c')
    _arm(world, 'c')
    world.on_removal = lambda: pytest.fail('a living conversation must not be removed')
    assert world.later()['settled'] == 1 and 'c' in world.index
    world.index.clear()
    _arm(world, 'c')
    assert world.later()['settled'] == 1 and world.index['c']['structured']['title'] == 'title of c'


GONE = {
    'deleted': {'deleted': True},
    'merged': {'sync_merged_into': 'living'},
    'duplicate': {'dream_duplicate_of': 'living'},
}


@pytest.mark.parametrize('fields', GONE.values(), ids=GONE)
def test_a_kept_row_that_is_hidden_leaves_the_index(world, fields):
    world.talk('gone')
    world.row('gone', **fields)
    _arm(world, 'gone')
    assert world.later()['settled'] == 1 and world.index == {}


def test_a_marked_conversation_is_not_written_while_its_row_still_exists(world):
    world.talk('gone')
    world.mark('gone')
    # The late write of a processor that finished after the owner deleted it.
    typesense_index.sync_conversation_index_after_write(UID, 'gone')
    assert world.index == {}
    world.talk('living')
    before = world.reads
    typesense_index.sync_conversation_index_after_write(UID, 'living')
    assert world.reads - before == 4  # Account policy, conversation, mark, and the conversation again after the write.


def test_an_unreadable_mark_writes_and_removes_nothing(world):
    world.talk('c')
    world.row('c', structured={'title': 'new'})
    world.unreadable = {'deleted_conversations'}
    assert typesense_index.sync_conversation_index_after_write(UID, 'c') is False
    assert world.index['c']['structured']['title'] == 'title of c'


def test_a_write_that_lands_after_the_direct_removal_is_cleared(world):
    world.talk('gone')
    late = dict(world.index['gone'])
    _erase_row(world, 'gone')
    typesense_index.delete_conversation_index_doc(UID, 'gone')
    world.upsert(late)  # Read the row before the commit, reached the index after the removal.
    assert world.later()['settled'] == 1 and world.index == {}


def test_an_id_that_is_reused_during_the_removal_stays_searchable(world):
    world.talk('c')
    _erase_row(world, 'c')
    world.on_removal = lambda: world.row('c', structured={'title': 'imported again'})
    assert world.later()['settled'] == 1
    assert world.index['c']['structured']['title'] == 'imported again'


def test_a_delete_that_commits_while_the_row_is_being_settled_is_still_owed(world):
    world.talk('c')
    _arm(world, 'c')
    upsert = world.upsert

    def raced(document):
        upsert(document)
        world.upsert = upsert
        world.mark('c')  # The owner's delete: the row is erased later.
        _arm(world, 'c')

    world.upsert = raced
    world.later()
    assert owed(world.rows) == ['c'] and 'c' in world.index
    world.later()
    assert owed(world.rows) == [] and world.index == {}


@pytest.mark.parametrize('first', ['gone', 'living'])
@pytest.mark.parametrize('fails', [False, True])
def test_a_merge_converges_in_either_order_and_after_a_failure_between_the_two(world, first, fails):
    world.talk('gone')
    world.talk('living')
    _merge(world)
    world.row('living', structured={'title': 'merged'})
    for path, row in world.rows.items():
        if search_index_retry.DUE_FIELD in row:
            row[search_index_retry.DUE_FIELD] = AT - timedelta(minutes=row['conversation_id'] == first)
    if fails:
        world.calls_before_outage = 1
        assert retry.reconcile() == {'settled': 1, 'held': 0, 'failed': 1}
        world.outage = None
    assert world.later()['failed'] == 0
    assert list(world.index) == ['living'] and world.index['living']['structured']['title'] == 'merged'
    assert owed(world.rows) == []


def test_a_hold_keeps_the_entry_with_the_row_until_it_is_released(world):
    world.talk('gone')
    world.hold()
    conversation_tombstones.accept_deletion(UID, 'gone', legal_hold_deferred=True)
    assert world.later() == {'settled': 0, 'held': 1, 'failed': 0}
    assert 'gone' in world.index and owed(world.rows) == ['gone']
    world.hold(active=False)
    assert world.later()['settled'] == 1 and world.index == {}


def test_a_held_entry_stays_when_its_row_goes_during_the_write(world):
    world.talk('a')
    _arm(world, 'a')
    world.hold()
    upsert = world.upsert

    def raced(document):
        upsert(document)
        world.rows.pop(('users', UID, 'conversations', 'a'))

    world.upsert = raced
    assert world.later() == {'settled': 0, 'held': 1, 'failed': 0}
    assert 'a' in world.index and owed(world.rows) == ['a']


def test_an_unreadable_hold_removes_nothing(world, monkeypatch):
    world.talk('gone')
    _erase_row(world, 'gone')
    world.rows[(legal_holds.LEGAL_HOLDS_COLLECTION, UID)] = {'schema_version': 'unknown'}
    assert world.later()['failed'] == 1 and 'gone' in world.index


def test_an_old_entry_nobody_touches_is_left_alone(world):
    """The entries left from before this change wait for their own decision."""
    world.talk('old')
    world.mark('old')
    world.talk('living')
    assert world.later() == {'settled': 0, 'held': 0, 'failed': 0} and set(world.index) == {'old', 'living'}


def test_without_a_search_index_nothing_is_read(world, monkeypatch):
    monkeypatch.delenv('TYPESENSE_HOST')
    _arm(world, 'c')
    before = world.reads
    assert retry.reconcile() == {} and world.reads == before and owed(world.rows) == ['c']


def test_an_account_deletion_fails_while_its_entries_cannot_be_removed(world):
    """The wipe calls this after the account's rows are gone and before it reports completion."""
    world.talk('a')
    world.talk('b')
    world.outage = ConnectionError('refused')
    with pytest.raises(ConnectionError):
        account_deletion.purge_user_conversation_index(UID)
    world.outage = None
    account_deletion.purge_user_conversation_index(UID)
    assert world.index == {}


def test_a_write_that_starts_after_an_account_was_erased_puts_nothing_back(world):
    """No deletion mark either: an erased account keeps none, and older deletions never had one."""
    world.talk('a')
    late = dict(world.index['a'])
    world.rows.clear()
    account_deletion.purge_user_conversation_index(UID)
    typesense_index.sync_conversation_index_after_write(UID, 'a')
    assert world.index == {}
    world.upsert(late)  # One left behind goes with the next look, without a mark.
    typesense_index.sync_conversation_index_after_write(UID, 'a')
    assert world.index == {}


@pytest.mark.parametrize('writer', ['after a write', 'retry'])
@pytest.mark.parametrize('wiped', [True, False])
def test_a_write_that_lands_after_a_wipe_purged_the_index_is_taken_out(world, writer, wiped):
    world.talk('a')
    upsert = world.upsert

    def after_the_purge(document):
        if wiped:
            world.rows.clear()
            account_deletion.purge_user_conversation_index(UID)
        upsert(document)

    world.upsert = after_the_purge
    if writer == 'retry':
        _arm(world, 'a')
        world.later()
    else:
        typesense_index.sync_conversation_index_after_write(UID, 'a')
    assert set(world.index) == (set() if wiped else {'a'})


def test_an_account_wipe_erases_its_own_retry_rows_and_no_other(world):
    batch = world.batch()
    search_index_retry.arm(batch, world, UID, ['a', 'b'])
    search_index_retry.arm(batch, world, 'someone-else', ['a'])
    batch.commit()
    assert owner_data_registry.remaining_owner_records(UID, world) == [search_index_retry.COLLECTION]
    owner_data_registry.erase_owner_records(UID, world, None)
    assert owner_data_registry.remaining_owner_records(UID, world) == []
    assert [row[search_index_retry.OWNER_FIELD] for row in world.rows.values()] == ['someone-else']

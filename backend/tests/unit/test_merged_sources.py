"""Erasing a conversation erases the sources that are still its own. One that has moved on stays whole."""

import copy
from datetime import timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import AlreadyExists, ServiceUnavailable
from google.cloud import firestore

from database import _client, audio_purge, conversation_merge_jobs, conversation_tombstones, go_conversation_purge
from database import merged_sources
from database import review_overlay_merge, session_audio_purge_jobs as later_erasures
from database import conversations as conversations_db
from database.legal_holds import LEGAL_HOLD_SCHEMA_VERSION, LEGAL_HOLDS_COLLECTION, LegalHoldActive
from services import conversation_frame_evidence
from utils.conversations import merge_conversations as merge
from utils.other import lake_wipe

PLACES = ('chunks', 'raw-live', 'audio-outbox', 'record-wal')
# The parts of the service that run erasures again later are set up.
SETTINGS = {
    'GO_BATCH_WORKERD_URL': 'https://workerd.invalid',
    'ACCOUNT_DELETION_DISPATCH_MODE': 'cloud_tasks',
    'ACCOUNT_DELETION_HANDLER_URL': 'https://handler.invalid/run',
    'ACCOUNT_DELETION_TASKS_QUEUE': 'erasures',
    'SYNC_TASKS_INVOKER_SA': 'invoker@invalid',
}


def row_of(cid):
    return ('users', 'u', 'conversations', cid)


def mark_of(cid):
    return ('users', 'u', 'deleted_conversations', cid)


class Ref:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path[-1]

    def collection(self, name):
        return Ref(self.db, (*self.path, name))

    document = collection

    def where(self, *, filter):
        return Rows(self.db, self.path, filter)

    def get(self, field_paths=None, transaction=None, **_):
        assert transaction is None or not transaction.wrote, 'Firestore refuses a read after a write'
        if self.path in self.db.unreadable:
            raise ServiceUnavailable('store')
        row = copy.deepcopy(self.db.rows.get(self.path))
        if row is not None and field_paths is not None:
            row = {key: value for key, value in row.items() if key in field_paths}
        return SimpleNamespace(exists=row is not None, to_dict=lambda: row, reference=self, id=self.id)

    def create(self, row):
        if self.path in self.db.rows:
            raise AlreadyExists('row')
        self.db.rows[self.path] = dict(row)

    def set(self, row, merge=False):
        if not merge:
            self.db.rows[self.path] = {}
        self._patch(self.db.rows.setdefault(self.path, {}), row)

    def update(self, patch):
        self._patch(self.db.rows[self.path], patch)

    def _patch(self, row, patch):
        for key, value in patch.items():
            union = isinstance(value, firestore.ArrayUnion)
            row[key] = list(dict.fromkeys([*(row.get(key) or []), *value.values])) if union else value

    def delete(self):
        self.db.rows.pop(self.path, None)


class Rows:
    """The rows of a collection whose list holds a value, read as Firestore does."""

    def __init__(self, db, path, wanted, page=None):
        self.db, self.path, self.wanted, self.page = db, path, wanted, page
        self.filters = []
        self.cursor = None

    def where(self, *, filter):
        other = Rows(self.db, self.path, self.wanted)
        other.filters = [*self.filters, filter]
        return other

    def select(self, _fields):
        return self

    def limit(self, count):
        self.page = count
        return self

    def start_after(self, snapshot):
        self.cursor = snapshot.reference.path
        return self

    def stream(self, transaction=None):
        assert transaction is None or not transaction.wrote, 'Firestore refuses a read after a write'
        assert self.wanted.op_string == 'array_contains' and self.page
        if self.path in self.db.unreadable:
            raise ServiceUnavailable('store')

        def names(row):
            if any(row.get(f.field_path) != f.value for f in self.filters):
                return False
            for key in self.wanted.field_path.split('.'):
                row = (row or {}).get(key)
            return self.wanted.value in (row or [])

        found = [path for path, row in sorted(self.db.rows.items()) if path[:-1] == self.path and names(row)]
        if self.cursor:
            found = found[found.index(self.cursor) + 1 :]
        return iter([Ref(self.db, path).get() for path in found[: self.page]])


class Writer:
    def __init__(self):
        self.wrote = False

    def __getattr__(self, name):
        def write(ref, *args, **kwargs):
            self.wrote = True
            getattr(ref, name)(*args, **kwargs)

        return write

    def commit(self):
        pass


class World:
    """Rows in memory, and four stored files for each conversation."""

    def __init__(self, **rows):
        self.rows = {row_of(cid): {'id': cid, **row} for cid, row in rows.items()}
        self.unreadable = set()
        self.files = {f'{place}/u/{cid}/0' for place in PLACES for cid in rows}
        self.fenced = []

    def collection(self, name):
        return Ref(self, (name,))

    def batch(self):
        return Writer()

    transaction = batch

    def erase(self, uid, cid, **_):
        self.files = {name for name in self.files if name.split('/')[2] != cid}

    def held(self, cid):
        return sum(name.split('/')[2] == cid for name in self.files)

    def notices(self):
        return sorted(row['conversation_id'] for row in self.rows.values() if 'go_notice_due_at' in row)

    def state(self, cid):
        return copy.deepcopy(self.rows.get(row_of(cid))), mark_of(cid) in self.rows, self.held(cid)


def into(target, bound=True, **fields):
    binding = {go_conversation_purge.GO_SESSION_BINDING: 'session'} if bound else {}
    return {'deleted': True, 'discarded': True, 'sync_merged_into': target, **binding, **fields}


@pytest.fixture
def world(monkeypatch):
    def build(**rows):
        db = World(**rows)
        for name, value in SETTINGS.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(firestore, 'transactional', lambda body: body)
        monkeypatch.setattr(_client, 'run_transactional', lambda client, body, *args, **_: body(Writer(), *args))
        monkeypatch.setattr(_client, 'db', db)
        monkeypatch.setattr(conversation_tombstones, 'db', db)
        monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda *a, **k: 0)
        monkeypatch.setattr('database.from_segments_chunks.purge_chunks', lambda *a, **k: None)
        for name in ('_purge_rederive_priors', 'record_survivor_deleted'):
            monkeypatch.setattr(merge, name, MagicMock())

        def remove_source(uid, cid, merged_into=None, **_):
            db.erase(uid, cid)
            merge._delete_document(uid, cid, merged_into)  # pyright: ignore[reportPrivateUsage]

        # The real one also clears memories, tasks, photos and vectors, before the row as here.
        monkeypatch.setattr(merge, '_delete_conversation_and_related_data', remove_source)
        monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda *a: [])
        for name in ('get_conversation', 'get_conversation_raw_snapshot'):
            monkeypatch.setattr(conversations_db, name, lambda uid, cid, **_: copy.deepcopy(db.rows.get(row_of(cid))))
        monkeypatch.setattr(
            conversations_db,
            'delete_conversation',
            lambda uid, cid, merged_into=None, erase_later=False, **_: go_conversation_purge.delete_document(
                db, Ref(db, row_of(cid)), uid, cid, merged_into, erase_later=erase_later
            ),
        )
        for name in (
            'persist_conversation_frame_deletion_outbox',
            'delete_frame_requests_for_conversation',
        ):
            monkeypatch.setattr(conversation_frame_evidence.frame_requests_db, name, lambda *a: None)
        monkeypatch.setattr(
            conversation_frame_evidence.frame_requests_db, 'list_all_frame_request_storage_ids', lambda *a, **k: []
        )
        monkeypatch.setattr(
            lake_wipe, 'purge_conversation_lake_objects', lambda uid, cid, sources: db.fenced.extend([cid, *sources])
        )
        return db

    return build


def delete(cid):
    """What the app, the developer API and the erasure runner call once they marked the conversation and erased its
    own files."""
    conversation_frame_evidence.delete_conversation_and_frame_evidence('u', cid)


def request_delete(db, cid):
    """The owner's delete from its first commit on: the mark and what it owes, the conversation's files, then the rest."""
    with conversation_tombstones.defer_batch_purges('u'):
        conversation_tombstones.record_deletion('u', cid)
        db.erase('u', cid)
        delete(cid)


def later_pass(db, age):
    """Run every owed later erasure as if its delete were ``age`` old. It erases saved chunks only."""

    def erase(uid, cids):
        db.files -= {name for name in db.files for cid in cids if name.startswith(f'chunks/{uid}/{cid}/')}

    for path in [path for path in db.rows if path[0] == later_erasures.SESSION_AUDIO_COLLECTION]:
        db.rows[path]['armed_at'] = later_erasures._now() - age  # pyright: ignore[reportPrivateUsage]
        later_erasures.run(path[1], 0, erase=erase, firestore_client=db)


def later_list(db, cid='s'):
    """What the later erasures of one conversation's delete still cover."""
    return later_erasures.covered_by_delete(None, db, 'u', cid) or None


def written_down(db, cid):
    return db.rows[mark_of(cid)].get(later_erasures.UNRESOLVED_SOURCES)


def three_kinds(world):
    """``s`` lists a source of its own, one that moved to a living conversation, and one with no row or mark."""
    db = world(s={'sync_merged_from': ['own', 'moved', 'lost']}, own=into('s'), moved=into('l'), lost={}, l={})
    del db.rows[row_of('lost')]
    return db


def counted(outcome, reason):
    return merged_sources.SOURCES.labels(outcome, reason)._value.get()  # pyright: ignore[reportPrivateUsage]


BROKEN = {
    'no_row': (None, {}),
    'no_pointer': ({'deleted': True}, {}),
    'dead_end': (into('gone'), {}),
    'loop': (into('x'), {'x': into('d')}),
}


def broken(world, reason, **rows):
    """``s`` lists ``d``, whose pointers break off."""
    source, others = BROKEN[reason]
    db = world(**{'s': {'sync_merged_from': ['d']}, 'd': source or {}, **others, **rows})
    if source is None:
        del db.rows[row_of('d')]
    return db


@pytest.mark.parametrize('bound', [True, False])
def test_a_source_that_moved_to_a_living_conversation_stays_whole(world, bound):
    db = world(s={'sync_merged_from': ['d', 'e']}, d=into('l', bound), e=into('s'), l={'sync_merged_from': ['d']})
    before, count = db.state('d'), counted('kept', 'moved')
    delete('s')
    assert db.state('d') == before and before[2] == len(PLACES)
    assert db.held('l') == len(PLACES) and db.fenced == ['s', 'e'] and 'd' not in db.notices()
    assert db.state('s')[0] is None and db.state('e') == (None, True, 0)
    assert counted('kept', 'moved') == count + 1
    purge = cast(MagicMock, merge._purge_rederive_priors)  # pyright: ignore[reportPrivateUsage]
    assert [call.args[1] for call in purge.call_args_list] == [['s', 'e']]


def test_a_manual_merge_that_stopped_half_way(world, monkeypatch):
    db = world(s={'sync_merged_from': ['d']}, d=into('s'), l={})
    remove = merge._delete_document  # pyright: ignore[reportPrivateUsage]

    def stop(uid, cid, merged_into, claim=None):
        if cid == 's':
            raise RuntimeError('worker stopped')
        remove(uid, cid, merged_into, claim)

    with monkeypatch.context() as patched, pytest.raises(RuntimeError):
        patched.setattr(merge, '_delete_document', stop)
        merge.delete_conversation_with_sync_sources('u', 's', merged_into='l')
    row, marked, _ = db.state('d')
    assert row['sync_merged_into'] == 'l' and not marked and db.notices() == []

    before = db.state('d')
    delete('s')
    assert db.state('d') == before and db.notices() == [] and db.state('s')[0] is None
    assert db.rows[row_of('l')]['sync_merged_from'] == ['d']


def test_a_merge_still_moves_its_go_source_without_marking_it(world):
    db = world(s={'sync_merged_from': ['d', 'e']}, d=into('s'), e=into('s', bound=False), l={})
    merge.delete_conversation_with_sync_sources('u', 's', merged_into='l')
    assert db.rows[row_of('d')]['sync_merged_into'] == 'l' and not db.state('d')[1]
    assert db.state('e') == (None, True, 0) and db.notices() == []


@pytest.mark.parametrize('reason', BROKEN)
def test_a_source_whose_pointers_break_off_goes_with_the_conversation_that_lists_it(world, reason):
    db = broken(world, reason, l={})
    count = counted('erased', reason)
    request_delete(db, 's')
    assert db.state('d') == (None, True, 0) and db.state('s') == (None, True, 0) and db.held('l') == len(PLACES)
    assert 'd' in db.notices() and counted('erased', reason) == count + 1
    # Its later erasures are its own, and count from the decision.
    assert later_list(db, 'd') == ['d'] and later_list(db) == ['s']
    for age in later_erasures.PASSES:
        db.files.add('chunks/u/d/late')
        later_pass(db, age)
        assert db.held('d') == 0
    assert later_list(db, 'd') is None


@pytest.mark.parametrize(
    'source,others',
    [(into('x'), {'x': into('gone')}), (into('l'), {'l': {'deleted': True}})],
)
def test_pointers_that_break_off_further_on_are_the_same(world, source, others):
    db = world(s={'sync_merged_from': ['d']}, d=source, **others)
    delete('s')
    assert db.state('d') == (None, True, 0)


LISTINGS = [
    {'sync_merged_from': ['d']},
    {later_erasures.UNRESOLVED_SOURCES: ['d']},
    {'v3_recording_ids': ['d']},
    {'external_data': {'merge_metadata': {'source_conversation_ids': ['c', 'd']}}},
    {'external_data': {'merge_metadata': {'earlier_source_ids': ['d']}}},
]


@pytest.mark.parametrize('listing', LISTINGS)
@pytest.mark.parametrize('reason', BROKEN)
def test_a_living_conversation_that_lists_the_source_keeps_it(world, reason, listing):
    db = broken(world, reason, l=listing)
    before, count = db.state('d'), counted('listed', reason)
    request_delete(db, 's')
    assert db.state('d') == before and before[2] == len(PLACES) and 'd' not in db.notices()
    assert db.state('s') == (None, True, 0) and counted('listed', reason) > count
    for age in later_erasures.PASSES:
        later_pass(db, age)
    assert db.state('d') == before


def test_a_hidden_conversation_counts_as_the_living_one_it_moved_to(world):
    db = broken(world, 'no_row', a=into('l', sync_merged_from=['d']), l={})
    request_delete(db, 's')
    assert db.held('d') == len(PLACES)
    db = broken(world, 'no_row', a=into('s', sync_merged_from=['d']), b={'deleted': True, 'sync_merged_from': ['d']})
    request_delete(db, 's')
    assert db.held('d') == 0


def test_a_source_that_is_a_visible_conversation_is_never_erased(world):
    db = world(s={'sync_merged_from': ['d']}, d={'title': 'mine'})
    before = db.state('d')
    request_delete(db, 's')
    assert db.state('d') == before


JOBS = conversation_merge_jobs.COLLECTION


@pytest.mark.parametrize('reason', BROKEN)
@pytest.mark.parametrize('names', ['source', 'listing'])
@pytest.mark.parametrize('status', ['queued', 'leased'])
def test_an_open_merge_is_waited_for(world, reason, names, status):
    listing = {'deleted': True, 'sync_merged_from': ['d'], 'merge_job_id': 'j'}
    db = broken(world, reason, **({'a': listing} if names == 'listing' else {}))
    job = {'uid': 'u', 'kind': conversation_merge_jobs.KIND, 'status': status}
    db.rows[(JOBS, 'j')] = {**job, 'conversation_ids': ['a' if names == 'listing' else 'd', 'b']}
    before, count = db.state('d'), counted('waiting', reason)
    with pytest.raises(conversation_tombstones.SourcesUndecided):
        request_delete(db, 's')
    assert db.state('d') == before and row_of('s') in db.rows and later_list(db, 'd') is None
    assert counted('waiting', reason) == count + 1
    db.rows[(JOBS, 'j')]['status'] = 'completed' if status == 'leased' else 'dead_letter'
    request_delete(db, 's')
    assert db.state('d') == db.state('s') == (None, True, 0)


def test_another_accounts_merge_is_not_waited_for(world):
    db = broken(world, 'no_row')
    job = {'uid': 'v', 'kind': conversation_merge_jobs.KIND, 'status': 'queued', 'conversation_ids': ['d']}
    db.rows[(JOBS, 'j')] = job
    request_delete(db, 's')
    assert db.held('d') == 0


@pytest.mark.parametrize('unreadable', [(JOBS,), ('users', 'u', 'conversations')])
@pytest.mark.parametrize('reason', BROKEN)
def test_a_listing_that_cannot_be_read_is_waited_for(world, reason, unreadable):
    db = broken(world, reason)
    db.unreadable.add(unreadable)
    before = db.state('d')
    with pytest.raises(conversation_tombstones.SourcesUndecided):
        request_delete(db, 's')
    assert db.state('d') == before and row_of('s') in db.rows
    db.unreadable.clear()
    request_delete(db, 's')
    assert db.state('d') == (None, True, 0)


@pytest.mark.parametrize('living', [True, False])
def test_a_living_listing_after_a_full_hidden_page(world, living):
    listings = {f'a{i}': {'deleted': True, 'sync_merged_from': ['d']} for i in range(20)}
    if living:
        listings['z'] = {'sync_merged_from': ['d']}
    db = broken(world, 'no_row', **listings)
    request_delete(db, 's')
    assert db.held('d') == (len(PLACES) if living else 0)


def test_a_bounded_scan_of_full_pages_stays_undecided(world):
    listings = {f'a{i}': {'deleted': True, 'sync_merged_from': ['d']} for i in range(60)}
    db = broken(world, 'no_row', **listings)
    with pytest.raises(conversation_tombstones.SourcesUndecided):
        request_delete(db, 's')
    assert db.held('d') == len(PLACES)


@pytest.mark.parametrize('reason', BROKEN)
def test_a_legal_hold_keeps_the_source(world, reason):
    db = broken(world, reason)
    before = db.state('d')
    db.rows[(LEGAL_HOLDS_COLLECTION, 'u')] = {
        'schema_version': LEGAL_HOLD_SCHEMA_VERSION,
        'issuer': 'admin',
        'active': True,
    }
    with pytest.raises(LegalHoldActive):
        delete('s')
    assert db.state('d') == before


@pytest.mark.parametrize('listing', LISTINGS)
@pytest.mark.parametrize('age', later_erasures.PASSES)
def test_a_later_erasure_stops_once_a_living_conversation_lists_the_source(world, listing, age):
    db = broken(world, 'dead_end')
    request_delete(db, 's')
    db.files.add('chunks/u/d/late')
    db.rows[row_of('l')] = listing
    later_pass(db, age)
    assert db.held('d') == 1


def test_a_source_that_an_earlier_delete_removed_is_erased_again(world):
    db = world(s={'sync_merged_from': ['d']}, d={})
    del db.rows[row_of('d')]
    db.rows[mark_of('d')] = {'conversation_id': 'd'}
    delete('s')
    assert db.held('d') == 0


def test_a_source_whose_mark_names_the_conversation_a_merge_moved_it_to(world):
    for target, left in (('l', len(PLACES)), ('s', 0)):
        db = world(s={'sync_merged_from': ['d']}, d={}, l={})
        del db.rows[row_of('d')]
        db.rows[mark_of('d')] = {'conversation_id': 'd', 'sync_merged_into': target}
        request_delete(db, 's')
        for age in later_erasures.PASSES:
            later_pass(db, age)
        assert db.held('d') == left


def test_a_failed_read_erases_nothing(world):
    db = world(s={'sync_merged_from': ['e', 'd']}, d=into('x'), e=into('s'), x=into('s'))
    db.unreadable.add(row_of('x'))
    files = set(db.files)
    with pytest.raises(ServiceUnavailable):
        delete('s')
    assert db.files == files and db.fenced == [] and row_of('s') in db.rows
    db.unreadable.clear()
    delete('s')
    assert db.state('s')[0] is None and db.held('d') == db.held('e') == 0


@pytest.mark.parametrize('order', [['d', 'x'], ['x', 'd']])
@pytest.mark.parametrize('marked', [True, False])
def test_a_delete_erases_its_whole_chain_even_when_it_stops_and_repeats(world, order, marked):
    db = world(s={'sync_merged_from': order}, d=into('x'), x=into('s'), other={})
    if marked:
        db.rows[mark_of('d')] = {'conversation_id': 'd'}
    erase, seen = db.erase, []

    def stop_at_second(uid, cid, **kwargs):
        seen.append(cid)
        if len(seen) == 2:
            raise SystemExit
        erase(uid, cid, **kwargs)

    db.erase = stop_at_second
    with pytest.raises(SystemExit):
        delete('s')
    assert row_of('s') in db.rows
    db.erase = erase
    delete('s')
    assert [db.state(cid) for cid in ('d', 'x')] == [(None, True, 0)] * 2
    assert db.notices() == ['d', 'x'] and db.held('other') == len(PLACES)


def test_the_mark_of_a_source_says_nothing_about_recordings_it_did_not_read(world):
    db = world(s={'sync_merged_from': ['d']}, d=into('s', status='in_progress'))
    assert merged_sources.claim('u', 's', ['d']) == ['d']
    assert 'open_at_delete' not in db.rows[mark_of('d')]


def test_no_merge_moves_a_source_once_the_delete_has_claimed_it(world):
    db = world(s={'sync_merged_from': ['d']}, d=into('s'), l={})
    assert merged_sources.claim('u', 's', ['d']) == ['d']
    conversations_db.delete_conversation('u', 'd', merged_into='l')
    assert db.rows[row_of('l')].get('sync_merged_from') is None and db.notices() == ['d']


def test_invalid_ids_refuse_the_whole_list_before_a_source_is_claimed(world):
    world(s={}, d=into('s'))
    with pytest.raises(conversation_tombstones.ConversationDeleteTargetChanged):
        merged_sources.claim('u', 's', ['s', '', None, 3, 'a/b', 'd', 'd'])
    assert merged_sources.claim('u', 's', ['s', 'd', 'd']) == ['d']


def test_a_delete_and_its_later_erasures_take_only_its_own_source(world):
    db = three_kinds(world)
    before = db.state('moved')
    request_delete(db, 's')
    assert db.state('s') == db.state('own') == (None, True, 0)
    assert later_list(db) == ['own', 'moved', 's'] and written_down(db, 's') == ['lost']
    assert db.notices() == ['lost', 'own', 's']  # Go is told about no source that stays.
    for age in later_erasures.PASSES:
        db.files |= {'chunks/u/own/late', 'chunks/u/s/late'}
        later_pass(db, age)
        assert db.held('own') == db.held('s') == 0
        assert db.state('moved') == before and db.held('l') == len(PLACES) and db.held('lost') == 0
    assert later_list(db) is None and written_down(db, 's') == ['lost']


def test_a_repeated_delete_adds_to_what_it_wrote_down_and_never_clears_it(world):
    db = three_kinds(world)
    mark, clock = {'conversation_id': 's', 'deleted_at': 'before'}, None
    db.rows[mark_of('s')] = dict(mark)
    for listed in (['lost'], ['own', 'moved', 'other-lost'], ['own']):
        db.rows[row_of('s')]['sync_merged_from'] = listed
        with conversation_tombstones.defer_batch_purges('u'):
            conversation_tombstones.record_deletion('u', 's')
        owed = later_erasures._delete_ref(db, 'u', 's').get().to_dict()  # pyright: ignore[reportPrivateUsage]
        clock = clock or owed['due_at']
        assert owed['due_at'] == clock
    request_delete(db, 's')
    request_delete(db, 's')  # The conversation and its list are gone.
    assert db.rows[mark_of('s')] == {
        **mark,
        'review_history_excluded': True,
        later_erasures.UNRESOLVED_SOURCES: ['lost', 'other-lost'],
    }
    assert later_list(db) == ['own', 'moved', 's'] and db.held('lost') == 0


def test_a_source_with_only_a_mark_stays_on_the_later_list(world):
    db = three_kinds(world)
    db.rows[mark_of('lost')] = {'conversation_id': 'lost'}
    request_delete(db, 's')
    db.files.add('chunks/u/lost/late')
    later_pass(db, later_erasures.PASSES[0])
    assert db.held('lost') == 0 and written_down(db, 's') == ['lost']


@pytest.mark.parametrize('unreadable', [row_of('lost'), mark_of('lost')])
def test_a_failed_read_of_a_source_fails_the_delete_before_it_writes(world, unreadable):
    db = three_kinds(world)
    db.unreadable.add(unreadable)
    before = copy.deepcopy(db.rows), set(db.files)
    with pytest.raises(ServiceUnavailable):
        request_delete(db, 's')
    assert (db.rows, db.files) == before
    db.unreadable.clear()
    request_delete(db, 's')
    assert db.state('own') == (None, True, 0) and written_down(db, 's') == ['lost']


@pytest.fixture
def manual_merge(world):
    """``a`` lists a source with no row or mark. The two real steps of merging ``a`` and ``b`` into ``n``: the commit
    that moves the words, and the clean-up of a source."""

    def build(**a):
        db = world(a={'sync_merged_from': ['lost'], **a}, b={}, n={}, m={}, lost={})
        del db.rows[row_of('lost')]
        return db

    def move(db, sources, target):
        return review_overlay_merge.transfer('u', sources, target, firestore_client=db)

    def clean_up(cid, target):
        merge.delete_conversation_with_sync_sources('u', cid, merged_into=target)

    return SimpleNamespace(build=build, move=move, clean_up=clean_up)


FIELD = later_erasures.UNRESOLVED_SOURCES


@pytest.mark.parametrize('bound', [True, False])
def test_a_source_a_manual_merge_cannot_place_ends_on_the_merged_conversations_deletion_mark(manual_merge, bound):
    db = manual_merge.build(**({go_conversation_purge.GO_SESSION_BINDING: 'session'} if bound else {}))
    manual_merge.move(db, ['a', 'b'], 'n')
    # A worker that stops here has lost nothing: the id is on the conversation that has the words.
    assert db.rows[row_of('n')][FIELD] == ['lost'] and row_of('a') in db.rows
    for cid in ('a', 'b'):
        manual_merge.clean_up(cid, 'n')
    assert later_list(db, 'a') == ['a'] and 'lost' not in db.rows[row_of('n')].get('sync_merged_from', [])
    later_pass(db, later_erasures.PASSES[1])
    request_delete(db, 'n')
    later_pass(db, later_erasures.PASSES[0])
    later_pass(db, later_erasures.PASSES[1])
    assert db.state('n') == (None, True, 0)
    assert written_down(db, 'n') == ['lost'] and db.held('lost') == 0


def test_a_merge_that_fails_to_read_a_source_moves_nothing(manual_merge):
    db = manual_merge.build()
    db.unreadable.add(mark_of('lost'))
    before = copy.deepcopy(db.rows)
    with pytest.raises(ServiceUnavailable):
        manual_merge.move(db, ['a', 'b'], 'n')
    assert db.rows == before


@pytest.mark.parametrize('second', ['manual', 'automatic'])
def test_the_ids_follow_the_words_through_a_second_merge(manual_merge, second):
    db = manual_merge.build()
    manual_merge.move(db, ['a', 'b'], 'n')
    manual_merge.clean_up('a', 'n')
    if second == 'manual':
        manual_merge.move(db, ['n'], 'm')
        manual_merge.clean_up('n', 'm')
    else:  # It keeps the whole row and lists it.
        db.rows[row_of('n')].update(into('m', bound=False))
        db.rows[row_of('m')]['sync_merged_from'] = ['n']
    request_delete(db, 'm')
    assert written_down(db, 'm') == ['lost'] and db.held('lost') == 0


@pytest.mark.parametrize('reason', BROKEN)
def test_a_manual_merge_passes_on_every_source_it_cannot_place(world, reason):
    db = broken(world, reason, b={}, n={})
    before, count = db.state('d'), counted('passed_on', reason)
    review_overlay_merge.transfer('u', ['s', 'b'], 'n', firestore_client=db)
    assert db.rows[row_of('n')][FIELD] == ['d']
    # Until its clean-up is over, the source still lists it and is not hidden, so nothing is erased.
    assert merged_sources.claim('u', 'n', ['d']) == []
    for cid in ('s', 'b'):
        merge.delete_conversation_with_sync_sources('u', cid, merged_into='n')
    assert db.state('d') == before and counted('passed_on', reason) == count + 1
    request_delete(db, 'n')
    assert db.state('d') == (None, True, 0)


@pytest.mark.parametrize('reason', BROKEN)
def test_a_merge_that_is_undone_leaves_the_source_on_its_first_list_only(world, reason):
    db = broken(world, reason, b={}, n={})
    before = copy.deepcopy(db.rows)
    db.rows[row_of('b')]['deleted'] = True  # Deleted meanwhile: the commit that moves the words refuses.
    with pytest.raises(review_overlay_merge.store.ReviewConflict):
        review_overlay_merge.transfer('u', ['s', 'b'], 'n', firestore_client=db)
    conversations_db.delete_conversation('u', 'n', erase_later=True)
    listed = [
        path[-1] for path, row in db.rows.items() if 'd' in [*row.get('sync_merged_from', []), *row.get(FIELD, [])]
    ]
    assert listed == ['s'] and db.rows[row_of('s')] == before[row_of('s')]
    request_delete(db, 's')
    assert db.state('d') == (None, True, 0)


def test_a_delete_that_stops_after_a_source_still_finishes_what_that_source_was_passed(world):
    db = world(m={'sync_merged_from': ['n']}, n=into('m', True, **{FIELD: ['lost']}), lost={})
    del db.rows[row_of('lost')]
    erase = db.erase

    def stop_at_the_passed_one(uid, cid, **_):
        if cid == 'lost':
            raise SystemExit
        erase(uid, cid)

    db.erase = stop_at_the_passed_one
    with pytest.raises(SystemExit):
        request_delete(db, 'm')
    assert row_of('n') not in db.rows and db.held('lost') == len(PLACES)
    db.erase = erase
    request_delete(db, 'm')
    assert db.held('lost') == 0 and db.state('m') == (None, True, 0)


class Originals:
    """The phone's original uploads, by what their labels say. The purge that finds them is the real one."""

    def __init__(self, db, *, keep_shared=False, **labels):
        self.kept = dict(labels)
        files = db.erase

        def erase(uid, cid, **kwargs):
            files(uid, cid, **kwargs)
            audio_purge.delete_linked_originals(self, uid, cid, real_gcs=False, keep_shared=keep_shared)

        db.erase = erase

    def list_blobs(self, prefix, versions):
        if not prefix.startswith('raw-sync/'):
            return []
        return [
            SimpleNamespace(metadata=label, delete=lambda name=name: self.kept.pop(name))
            for name, label in self.kept.items()
        ]


SAYS = {
    'one': {'conversation_id': 'd'},
    'several': {'conversation_id': 'x', 'conversation_ids': '["x", "d"]'},
    'living': {'conversation_id': 'other'},
}


@pytest.mark.parametrize('bound', [True, False])
@pytest.mark.parametrize('order', ['s, l', 'l, s'])
def test_the_originals_of_a_source_that_moved_go_with_the_conversation_it_moved_to(world, bound, order):
    db = world(s={'sync_merged_from': ['d']}, d=into('l', bound), l={'sync_merged_from': ['d']}, other={})
    originals = Originals(db, keep_shared=False, **SAYS)
    first, second = order.split(', ')
    request_delete(db, first)
    assert set(originals.kept) == set(SAYS)
    if first == 'l':
        assert any(row.get('owed_source') == 'd' for row in db.rows.values())
    request_delete(db, second)
    assert set(originals.kept) == {'living'} and db.state('d') == (None, True, 0)


@pytest.mark.parametrize('deleted', ['s, l', 'l, s', 'l'])
def test_the_originals_of_a_source_go_after_a_manual_merge_that_stopped_half_way(world, monkeypatch, deleted):
    db = world(s={'sync_merged_from': ['d']}, d=into('s'), l={}, other={})
    originals = Originals(db, keep_shared=False, **SAYS)
    remove = merge._delete_document  # pyright: ignore[reportPrivateUsage]

    def stop(uid, cid, merged_into, claim=None):
        if cid == 's':
            raise RuntimeError('worker stopped')
        remove(uid, cid, merged_into, claim)

    with monkeypatch.context() as patched, pytest.raises(RuntimeError):
        patched.setattr(merge, '_delete_document', stop)
        merge.delete_conversation_with_sync_sources('u', 's', merged_into='l')
    # The pointer and the list are one commit, and the merge erased the source's uploads before it.
    assert db.rows[row_of('d')]['sync_merged_into'] == 'l' and db.rows[row_of('l')]['sync_merged_from'] == ['d']
    assert set(originals.kept) == {'living'}
    originals.kept['late'] = {'conversation_id': 'd'}
    order = deleted.split(', ')
    for cid in order:
        request_delete(db, cid)
        assert ('late' in originals.kept) == (cid == order[0])
        if cid == order[0] == 'l':
            assert any(row.get('owed_source') == 'd' for row in db.rows.values())
    if deleted == 'l':
        assert set(originals.kept) == {'living', 'late'} and db.state('d')[0] is not None
        return
    assert set(originals.kept) == {'living'} and db.state('d') == (None, True, 0)


@pytest.mark.parametrize('block', ['listed', 'held'])
def test_a_mark_without_a_destination_does_not_decide_the_source(world, block):
    db = world(s={'sync_merged_from': ['d']})
    db.rows[mark_of('d')] = {'kept_by_merge': True}
    if block == 'listed':
        db.rows[row_of('other')] = {'sync_merged_from': ['d']}
        assert merged_sources.claim('u', 's', ['d']) == []
    else:
        db.rows[(JOBS, 'j')] = {
            'uid': 'u',
            'kind': conversation_merge_jobs.KIND,
            'phase': 'held',
            'status': 'dead_letter',
            'conversation_ids': ['d'],
        }
        with pytest.raises(conversation_tombstones.SourcesUndecided):
            merged_sources.claim('u', 's', ['d'])
    assert db.rows[mark_of('d')] == {'kept_by_merge': True}


def test_a_long_chain_waits_without_claiming_a_source(world):
    chain = {f'd{i}': into(f'd{i + 1}') for i in range(go_conversation_purge.MAX_MERGE_HOPS + 1)}
    db = world(s={'sync_merged_from': ['d0']}, **chain)
    before = counted('waiting', 'hop_limit')
    with pytest.raises(conversation_tombstones.SourcesUndecided):
        merged_sources.claim('u', 's', ['d0'])
    assert mark_of('d0') not in db.rows and counted('waiting', 'hop_limit') == before + 1


@pytest.mark.parametrize('bad', ['abc', {'key': True}, [['x']], ['a/b']])
def test_a_bad_inherited_list_is_refused_before_writes(world, bad):
    db = world(s={'sync_merged_from': ['d']}, d=into('s', unresolved_source_ids=bad))
    with pytest.raises(conversation_tombstones.ConversationDeleteTargetChanged):
        request_delete(db, 's')
    assert mark_of('s') not in db.rows


def test_terminal_and_unrelated_jobs_do_not_decide_a_source(world):
    db = world(s={'sync_merged_from': ['d']})
    for index in range(24):
        db.rows[(JOBS, str(index))] = {
            'uid': 'u' if index % 2 else 'v',
            'kind': conversation_merge_jobs.KIND,
            'status': 'completed' if index % 2 else 'leased',
            'conversation_ids': ['d'],
        }
    assert merged_sources.claim('u', 's', ['d']) == ['d']


@pytest.mark.parametrize('block', ['listed', 'held', 'unlisted'])
def test_paused_originals_remain_linked_when_the_parent_is_erased(world, monkeypatch, block):
    from config.conversations_v3 import released_audio_purge_paused

    db = world(s={'sync_merged_from': ['d']})
    monkeypatch.delenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', raising=False)
    if block == 'listed':
        db.rows[row_of('other')] = {'sync_merged_from': ['d']}
    elif block == 'held':
        db.rows[(JOBS, 'j')] = {
            'uid': 'u',
            'kind': conversation_merge_jobs.KIND,
            'phase': 'held',
            'status': 'dead_letter',
            'conversation_ids': ['d'],
        }
    originals = Originals(
        db,
        keep_shared=released_audio_purge_paused(),
        shared={'conversation_id': 's', 'conversation_ids': '["s", "d"]'},
        own={'conversation_id': 's'},
        source={'conversation_id': 'd'},
    )
    if block == 'held':
        with pytest.raises(conversation_tombstones.SourcesUndecided):
            request_delete(db, 's')
    else:
        request_delete(db, 's')
    assert set(originals.kept) == ({'shared'} if block == 'unlisted' else {'shared', 'source'})


def test_merge_cleanup_passes_on_a_long_chain(world):
    chain = {f'd{i}': into(f'd{i + 1}') for i in range(go_conversation_purge.MAX_MERGE_HOPS + 1)}
    db = world(s={'sync_merged_from': ['d0']}, **chain)
    before = counted('passed_on', 'hop_limit')
    assert merged_sources.claim('u', 's', ['d0'], merging='target') == []
    assert mark_of('d0') not in db.rows and counted('passed_on', 'hop_limit') == before + 1


def test_a_long_redirect_does_not_skip_other_late_erasures(world):
    chain = {f'd{i}': into(f'd{i + 1}', v3_audio_erased=True) for i in range(go_conversation_purge.MAX_MERGE_HOPS + 1)}
    db = world(s={}, **chain)
    db.rows[mark_of('s')] = {}
    job = later_erasures._row('u', ['d0', 's'], timedelta())  # pyright: ignore[reportPrivateUsage]
    db.rows[(later_erasures.SESSION_AUDIO_COLLECTION, 'job')] = job
    later_pass(db, timedelta(days=2))
    assert db.held('d0') == len(PLACES) and db.held('s') == len(PLACES) - 1

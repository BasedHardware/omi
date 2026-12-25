"""Erasing a conversation erases the sources that are still its own. One that has moved on stays whole."""

import copy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import AlreadyExists, ServiceUnavailable
from google.cloud import firestore

from database import _client, conversation_tombstones, go_conversation_purge, merged_sources
from database import review_overlay_merge, session_audio_purge_jobs as later_erasures, transcript_pointer
from database import conversations as conversations_db
from services import conversation_frame_evidence
from utils.conversations import merge_conversations as merge
from utils.other import lake_wipe

PLACES = ('chunks', 'raw-live', 'audio-outbox', 'record-wal')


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
        monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://workerd.invalid')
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
            merge._delete_document(uid, cid, merged_into)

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
        db.rows[path]['armed_at'] = later_erasures._now() - age
        later_erasures.run(path[1], 0, erase=erase, firestore_client=db)


def later_list(db):
    lists = [
        row['conversation_ids'] for path, row in db.rows.items() if path[0] == later_erasures.SESSION_AUDIO_COLLECTION
    ]
    return lists[0] if lists else None


def written_down(db, cid):
    return db.rows[mark_of(cid)].get(later_erasures.UNRESOLVED_SOURCES)


def three_kinds(world):
    """``s`` lists a source of its own, one that moved to a living conversation, and one with no row or mark."""
    db = world(s={'sync_merged_from': ['own', 'moved', 'lost']}, own=into('s'), moved=into('l'), lost={}, l={})
    del db.rows[row_of('lost')]
    return db


def kept(reason):
    return merged_sources.SOURCES.labels(reason)._value.get()


@pytest.mark.parametrize('bound', [True, False])
def test_a_source_that_moved_to_a_living_conversation_stays_whole(world, bound):
    db = world(s={'sync_merged_from': ['d', 'e']}, d=into('l', bound), e=into('s'), l={'sync_merged_from': ['d']})
    before, count = db.state('d'), kept('moved')
    delete('s')
    assert db.state('d') == before and before[2] == len(PLACES)
    assert db.held('l') == len(PLACES) and db.fenced == ['s', 'e'] and 'd' not in db.notices()
    assert db.state('s')[0] is None and db.state('e') == (None, True, 0)
    assert kept('moved') == count + 1
    assert [call.args[1] for call in merge._purge_rederive_priors.call_args_list] == [['s', 'e']]


def test_a_manual_merge_that_stopped_half_way(world, monkeypatch):
    db = world(s={'sync_merged_from': ['d']}, d=into('s'), l={})
    remove = merge._delete_document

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


@pytest.mark.parametrize(
    'source,others',
    [
        ({'deleted': True}, {}),
        (into('gone'), {}),
        (into('x'), {'x': into('d')}),
        (into('x'), {'x': into('gone')}),
        (into('l'), {'l': {'deleted': True}}),
    ],
)
def test_a_source_whose_pointers_break_off_stays_and_is_counted(world, source, others):
    db = world(s={'sync_merged_from': ['d']}, d=source, **others)
    before, count = db.state('d'), kept('unproven')
    delete('s')
    assert db.state('d') == before and db.notices() == [] and kept('unproven') > count


def test_a_source_that_is_missing_without_a_mark_keeps_its_files(world):
    db = world(s={'sync_merged_from': ['d']}, d={})
    del db.rows[row_of('d')]
    delete('s')
    assert db.held('d') == len(PLACES) and not db.state('d')[1]


def test_a_source_that_an_earlier_delete_removed_is_erased_again(world):
    db = world(s={'sync_merged_from': ['d']}, d={})
    del db.rows[row_of('d')]
    db.rows[mark_of('d')] = {'conversation_id': 'd'}
    delete('s')
    assert db.held('d') == 0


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


def test_no_merge_moves_a_source_once_the_delete_has_claimed_it(world):
    db = world(s={'sync_merged_from': ['d']}, d=into('s'), l={})
    assert merged_sources.claim('u', 's', ['d']) == ['d']
    conversations_db.delete_conversation('u', 'd', merged_into='l')
    assert db.rows[row_of('l')].get('sync_merged_from') is None and db.notices() == ['d']


def test_ids_that_cannot_name_a_source_are_ignored(world):
    world(s={}, d=into('s'))
    assert merged_sources.claim('u', 's', ['s', '', None, 3, 'a/b', 'd', 'd']) == ['d']


def test_a_delete_and_its_later_erasures_take_only_its_own_source(world):
    db = three_kinds(world)
    before = db.state('moved')
    request_delete(db, 's')
    assert db.state('s') == db.state('own') == (None, True, 0)
    assert later_list(db) == ['own', 'moved', 's'] and written_down(db, 's') == ['lost']
    assert db.notices() == ['own']  # Go is told about no source that stays.
    for age in later_erasures.PASSES:
        db.files |= {'chunks/u/own/late', 'chunks/u/s/late'}
        later_pass(db, age)
        assert db.held('own') == db.held('s') == 0
        assert db.state('moved') == before and db.held('lost') == db.held('l') == len(PLACES)
    assert later_list(db) is None and written_down(db, 's') == ['lost']


def test_a_repeated_delete_adds_to_what_it_wrote_down_and_never_clears_it(world):
    db = three_kinds(world)
    mark, clock = {'conversation_id': 's', 'deleted_at': 'before'}, None
    db.rows[mark_of('s')] = dict(mark)
    for listed in (['lost'], ['own', 'moved', 'other-lost'], ['own']):
        db.rows[row_of('s')]['sync_merged_from'] = listed
        with conversation_tombstones.defer_batch_purges('u'):
            conversation_tombstones.record_deletion('u', 's')
        (owed,) = [row for path, row in db.rows.items() if path[0] == later_erasures.SESSION_AUDIO_COLLECTION]
        clock = clock or owed['due_at']
        assert owed['due_at'] == clock
    request_delete(db, 's')
    request_delete(db, 's')  # The conversation and its list are gone.
    assert db.rows[mark_of('s')] == {**mark, later_erasures.UNRESOLVED_SOURCES: ['lost', 'other-lost']}
    assert later_list(db) == ['own', 'moved', 's'] and db.held('lost') == len(PLACES)


def test_a_source_with_only_a_mark_stays_on_the_later_list(world):
    db = three_kinds(world)
    db.rows[mark_of('lost')] = {'conversation_id': 'lost'}
    request_delete(db, 's')
    db.files.add('chunks/u/lost/late')
    later_pass(db, later_erasures.PASSES[0])
    assert db.held('lost') == 0 and written_down(db, 's') is None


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
def manual_merge(world, monkeypatch):
    """``a`` lists a source with no row or mark. The two real steps of merging ``a`` and ``b`` into ``n``: the commit
    that moves the words, and the clean-up of a source."""
    monkeypatch.setattr(merge, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(transcript_pointer, 'run_preloaded_transactional', lambda client, body: body(Writer()))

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
    assert later_list(db) == ['a'] and 'lost' not in db.rows[row_of('n')].get('sync_merged_from', [])
    later_pass(db, later_erasures.PASSES[1])
    request_delete(db, 'n')
    later_pass(db, later_erasures.PASSES[0])
    later_pass(db, later_erasures.PASSES[1])
    assert db.state('n') == (None, True, 0)
    assert written_down(db, 'n') == ['lost'] and db.held('lost') == len(PLACES)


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
    assert written_down(db, 'm') == ['lost'] and db.held('lost') == len(PLACES)

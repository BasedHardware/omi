"""Erasing a conversation erases the sources that are still its own. One that has moved on stays whole."""

from contextlib import nullcontext
import copy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import AlreadyExists, ServiceUnavailable
from google.cloud import firestore

from database import _client, conversation_tombstones, go_conversation_purge, merged_sources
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
        self.db.rows[self.path] = {**((self.db.rows.get(self.path) or {}) if merge else {}), **row}

    def update(self, patch):
        row = self.db.rows[self.path]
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
        for name in ('_purge_rederive_priors', 'delete_vector', 'MemoryService', 'record_survivor_deleted'):
            monkeypatch.setattr(merge, name, MagicMock())
        monkeypatch.setattr(merge, 'retraction_can_be_skipped', lambda *a, **k: True)
        monkeypatch.setattr(merge, '_erase_later', lambda: {})
        monkeypatch.setattr(merge, 'fence_record_audio_removal', lambda *a, **k: False)
        monkeypatch.setattr(merge, 'delete_conversation_audio_files', db.erase)
        monkeypatch.setattr('database.action_items.get_action_items_by_conversation', lambda *a: [])
        monkeypatch.setattr('database.action_items.delete_action_items_for_conversation', lambda *a: 0)
        monkeypatch.setattr(conversations_db, 'delete_conversation_photos', lambda *a: 0)
        monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda *a: [])
        for name in ('get_conversation', 'get_conversation_raw_snapshot'):
            monkeypatch.setattr(conversations_db, name, lambda uid, cid, **_: copy.deepcopy(db.rows.get(row_of(cid))))
        monkeypatch.setattr(
            conversations_db,
            'delete_conversation',
            lambda uid, cid, merged_into=None, **_: go_conversation_purge.delete_document(
                db, Ref(db, row_of(cid)), uid, cid, merged_into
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

    monkeypatch.setattr(merge, '_delete_document', stop)
    with pytest.raises(RuntimeError):
        merge.delete_conversation_with_sync_sources('u', 's', merged_into='l')
    row, marked, _ = db.state('d')
    assert row['sync_merged_into'] == 'l' and not marked and db.notices() == []
    monkeypatch.setattr(merge, '_delete_document', remove)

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
def test_a_delete_erases_its_whole_chain_even_when_it_stops_and_repeats(world, monkeypatch, order, marked):
    db = world(s={'sync_merged_from': order}, d=into('x'), x=into('s'), other={})
    if marked:
        db.rows[mark_of('d')] = {'conversation_id': 'd'}
    erase, seen = db.erase, []

    def stop_at_second(uid, cid, **kwargs):
        seen.append(cid)
        if len(seen) == 2:
            raise SystemExit
        erase(uid, cid, **kwargs)

    monkeypatch.setattr(merge, 'delete_conversation_audio_files', stop_at_second)
    with pytest.raises(SystemExit):
        delete('s')
    assert row_of('s') in db.rows
    monkeypatch.setattr(merge, 'delete_conversation_audio_files', erase)
    delete('s')
    assert [db.state(cid) for cid in ('d', 'x')] == [(None, True, 0)] * 2
    assert db.notices() == ['d', 'x'] and db.held('other') == len(PLACES)


def test_no_merge_moves_a_source_once_the_delete_has_claimed_it(world):
    db = world(s={'sync_merged_from': ['d']}, d=into('s'), l={})
    assert merged_sources.claim('u', 's', ['d']) == ['d']
    conversations_db.delete_conversation('u', 'd', merged_into='l')
    assert db.rows[row_of('l')].get('sync_merged_from') is None and db.notices() == ['d']


def test_canonical_packs_of_a_source_that_moved_stay(world, monkeypatch):
    from utils.other import storage

    world(s={'sync_merged_from': ['d', 'e']}, d=into('l'), e=into('s'), l={})
    erased = []
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    monkeypatch.setattr(storage, 'audio_purge_gate', lambda uid: nullcontext())
    monkeypatch.setattr(storage, 'delegated_audio_prefixes', lambda uid: nullcontext())
    monkeypatch.setattr(storage, 'get_canonical_audio_bucket', lambda: 'canonical')
    monkeypatch.setattr(storage.audio_packs, 'delete_conversation', lambda bucket, uid, cid: erased.append(cid))
    monkeypatch.setattr(storage, 'delete_conversation_audio_files', lambda *a: None)
    storage.delete_privacy_conversation_audio('u', 's', source_ids=['d', 'e'])
    assert sorted(erased) == ['e', 's']


def test_ids_that_cannot_name_a_source_are_ignored(world):
    world(s={}, d=into('s'))
    assert merged_sources.claim('u', 's', ['s', '', None, 3, 'a/b', 'd', 'd']) == ['d']

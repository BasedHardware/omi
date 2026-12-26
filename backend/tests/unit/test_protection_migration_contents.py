"""Changing a row's protection level covers everything the row stores under that level, and can be repeated."""

import pytest

from database import conversations as conversations_db
from database import memories as memories_db
from testing.e2e.fakes.firestore import setup_fake_firestore, teardown_fake_firestore

UID = 'synthetic-uid'
EVIDENCE = [{'quote': 'synthetic words', 'source_id': 'c1'}]
CORRECTIONS = [{'note': 'synthetic correction'}]


class _Batch:
    """All-or-nothing batch with Firestore's commit size limit."""

    fail = False
    commits = []

    def __init__(self):
        self.writes = []

    def update(self, ref, data):
        self.writes.append((ref, data))

    def commit(self):
        size = sum(len(data.get('base64') or '') for _, data in self.writes)
        if _Batch.fail or size > 10 * 1024 * 1024:
            raise RuntimeError('commit refused')
        _Batch.commits.append(len(self.writes))
        for ref, data in self.writes:
            ref.update(data)


@pytest.fixture
def store(monkeypatch):
    client = setup_fake_firestore()
    collection = type(client.collection('users'))
    monkeypatch.setattr(collection, 'select', lambda self, _fields: self, raising=False)
    monkeypatch.setattr(client, 'get_all', lambda refs, field_paths=None: [ref.get() for ref in refs], raising=False)
    monkeypatch.setattr(client, 'batch', _Batch, raising=False)
    monkeypatch.setattr(_Batch, 'fail', False)
    monkeypatch.setattr(_Batch, 'commits', [])
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(
        conversations_db, 'run_preloaded_transactional', lambda db, fn: fn.to_wrap(_Direct()), raising=True
    )
    monkeypatch.setattr(conversations_db.conversations_v3_backfill_runs, 'purge_conversation_priors', lambda *a, **k: 0)
    yield client
    teardown_fake_firestore()


class _Direct:
    def update(self, ref, data):
        ref.update(data)


def _conversation(store, photos, **fields):
    ref = store.collection('users').document(UID).collection('conversations').document('c1')
    row = {'id': 'c1', 'visibility': 'private', 'user_corrections': CORRECTIONS, **fields}
    ref.set(
        {**conversations_db._prepare_conversation_for_write(row, UID, 'standard'), 'data_protection_level': 'standard'}
    )
    for photo_id, body in photos.items():
        ref.collection('photos').document(photo_id).set(
            {'id': photo_id, 'base64': body, 'data_protection_level': 'standard'}
        )
    return ref


def _photos(ref):
    return {doc.id: doc.to_dict() for doc in ref.collection('photos').stream()}


def _migrate():
    conversations_db.migrate_conversations_level_batch(UID, ['c1'], 'enhanced')


def test_a_failed_photo_leaves_the_conversation_for_another_try(store, monkeypatch):
    ref = _conversation(store, {'p1': 'one', 'p2': 'two'})
    monkeypatch.setattr(_Batch, 'fail', True)
    with pytest.raises(RuntimeError):
        _migrate()
    assert ref.get().to_dict()['data_protection_level'] == 'standard'
    assert {row['base64'] for row in _photos(ref).values()} == {'one', 'two'}

    monkeypatch.setattr(_Batch, 'fail', False)
    _migrate()
    once = (ref.get().to_dict(), _photos(ref))
    _migrate()
    assert (ref.get().to_dict(), _photos(ref)) == once

    row, photos = once
    assert row['data_protection_level'] == 'enhanced'
    assert isinstance(row['user_corrections'], str)
    assert conversations_db.prepare_conversation_for_read(row, UID)['user_corrections'] == CORRECTIONS
    for photo_id, body in {'p1': 'one', 'p2': 'two'}.items():
        assert photos[photo_id]['data_protection_level'] == 'enhanced' and photos[photo_id]['base64'] != body
        assert conversations_db.prepare_photo_for_read(photos[photo_id], UID)['base64'] == body


def test_large_photos_are_split_into_commits_firestore_accepts(store):
    ref = _conversation(store, {f'p{i}': str(i) * 900_000 for i in range(9)})
    _migrate()
    assert sum(_Batch.commits) == 9 and len(_Batch.commits) > 1
    assert {row['data_protection_level'] for row in _photos(ref).values()} == {'enhanced'}


@pytest.mark.parametrize('fields', [{'visibility': 'shared'}, {'visibility': 'public'}, {'deleted': True}])
def test_a_shared_or_deleted_conversation_is_left_as_it_is(store, fields):
    ref = _conversation(store, {'p1': 'one'}, **fields)
    before = (ref.get().to_dict(), _photos(ref))
    _migrate()
    assert (ref.get().to_dict(), _photos(ref)) == before


@pytest.mark.parametrize('evidence', [EVIDENCE, None])
def test_a_memory_migrates_its_evidence_with_its_text(store, evidence):
    ref = store.collection('users').document(UID).collection('memories').document('m1')
    row = {'id': 'm1', 'content': 'synthetic memory', 'data_protection_level': 'standard'}
    ref.set({**row, 'evidence': evidence} if evidence else row)

    memories_db.migrate_memories_level_batch(UID, ['m1'], 'enhanced', firestore_client=store)
    once = ref.get().to_dict()
    memories_db.migrate_memories_level_batch(UID, ['m1'], 'enhanced', firestore_client=store)
    assert ref.get().to_dict() == once

    assert 'synthetic' not in str({key: value for key, value in once.items()})
    read = memories_db.prepare_memory_for_read(once, UID)
    assert (read['content'], read.get('evidence')) == ('synthetic memory', evidence)

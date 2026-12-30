"""PATCH /v1/conversations/{id}/folder must survive a conversation whose old folder was deleted.

Prod signature (2026-08-18, image c5b0b5d): three 500s on that route, all from
database/folders.py:update_folder_conversation_count ->
`google.api_core.exceptions.NotFound: 404 No document to update: .../folders/852e33fd-...`.

Two defects made that reachable:

1. delete_folder repointed its conversations only `if target_folder_id` — and
   target_folder_id is None for every account created after the 'Other' system
   folder was removed (no folder carries is_default; see
   test_conversation_folder_assignment). Those conversations kept the deleted
   folder's id.
2. The next move of such a conversation wrote the new folder_id, then refreshed
   the *old* folder's count. The router validates only the target folder, so the
   refresh hit a tombstone and raised. The move had already committed, so the
   user saw a permanent 500 on a write that actually succeeded, and every retry
   500'd the same way.

The fake below models the one server behavior that matters here: `update()` on a
missing document raises NotFound.
"""

from database.ports.folders import FolderUpdate

from unittest.mock import patch

from google.api_core.exceptions import NotFound

import database.folders as folders
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


class _FakeSnapshot:
    def __init__(self, doc_id, data, reference=None):
        self.id = doc_id
        self._data = data
        self.exists = data is not None
        self.reference = reference

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeDocRef:
    def __init__(self, store, doc_id):
        self._store = store
        self.id = doc_id

    def get(self, transaction=None):
        if isinstance(transaction, _FakeBatch) and transaction._writes:
            raise AssertionError('Transaction reads must precede writes')
        return _FakeSnapshot(self.id, self._store.get(self.id), reference=self)

    def set(self, values):
        self._store[self.id] = dict(values)

    def update(self, values):
        if self.id not in self._store:
            raise NotFound(f"404 No document to update: {self.id}")
        self._store[self.id].update(values)

    def delete(self):
        self._store.pop(self.id, None)


class _FakeAggregate:
    def __init__(self, total):
        self._total = total

    def get(self, transaction=None):
        if isinstance(transaction, _FakeBatch) and transaction._writes:
            raise AssertionError('Transaction reads must precede writes')
        return [[type('AggregationResult', (), {'value': self._total})()]]


class _FakeQuery:
    def __init__(self, store, predicates):
        self._store = store
        self._predicates = predicates

    def where(self, filter=None):
        return _FakeQuery(self._store, self._predicates + [(filter.field_path, filter.value)])

    def order_by(self, _field, direction=None):
        return self

    def select(self, _fields):
        return self

    def offset(self, _n):
        return self

    def limit(self, _n):
        return self

    def _matching(self):
        return [
            (doc_id, data)
            for doc_id, data in self._store.items()
            if all(data.get(field) == value for field, value in self._predicates)
        ]

    def stream(self, transaction=None):
        if isinstance(transaction, _FakeBatch) and transaction._writes:
            raise AssertionError('Transaction reads must precede writes')
        for doc_id, data in self._matching():
            yield _FakeSnapshot(doc_id, data, reference=_FakeDocRef(self._store, doc_id))

    def count(self):
        return _FakeAggregate(len(self._matching()))


class _FakeCollection(_FakeQuery):
    def __init__(self, store):
        super().__init__(store, [])

    def document(self, doc_id):
        return _FakeDocRef(self._store, doc_id)


class _FakeUserRef:
    def __init__(self, collections):
        self._collections = collections

    def collection(self, name):
        return _FakeCollection(self._collections.setdefault(name, {}))


class _FakeUsersCollection:
    def __init__(self, collections):
        self._collections = collections

    def document(self, _uid):
        return _FakeUserRef(self._collections)


class _FakeBatch:
    def __init__(self):
        self._writes = []

    def update(self, reference, values):
        self._writes.append((reference, values))

    def commit(self):
        for reference, values in self._writes:
            reference.update(values)
        self._writes = []


class _FakeDb:
    def __init__(self, conversations, folders_store):
        self._collections = {'conversations': conversations, 'folders': folders_store}
        # Reuse the shared ordering guard for the converted deletion primitive;
        # legacy query/count doubles still own these policy tests. Commit/retry
        # behavior is proven separately against the real emulator.
        self._strict = StrictFirestore()
        for doc_id, data in conversations.items():
            self._strict.rows[('conversations', doc_id)] = data

    def collection(self, _name):
        return _FakeUsersCollection(self._collections)

    def batch(self):
        return _FakeBatch()

    def transaction(self):
        return self._strict.transaction()

    def get_all(self, references, *, field_paths=None, transaction=None):
        if isinstance(transaction, _FakeBatch):
            return [ref.get(transaction=transaction) for ref in references]
        if transaction is not None:
            strict_refs = [self._strict.document(f'conversations/{reference.id}') for reference in references]
            return self._strict.get_all(strict_refs, field_paths=field_paths, transaction=transaction)
        return [reference.get() for reference in references]


def _move_transaction(client, body):
    tx = client.batch()
    result = body.to_wrap(tx)
    tx.commit()
    return result


@patch.object(folders, 'run_transactional', _move_transaction)
def test_move_off_a_deleted_folder_does_not_500():
    conversations = {'conv-1': {'folder_id': 'deleted-folder', 'discarded': False}}
    folders_store = {'work': {'conversation_count': 0}}

    fake = _FakeDb(conversations, folders_store)
    with patch.object(folders, 'get_firestore_client', return_value=fake):
        # Pre-fix this raised NotFound from the old folder's count refresh.
        assert folders.move_conversation_to_folder('u1', 'conv-1', 'work') is True

    assert conversations['conv-1']['folder_id'] == 'work'
    assert conversations['conv-1']['folder_user_set'] is True
    assert folders_store['work']['conversation_count'] == 1


@patch.object(folders, 'run_transactional', _move_transaction)
def test_bulk_move_off_a_deleted_folder_does_not_500():
    conversations = {
        'conv-1': {'folder_id': 'deleted-folder', 'discarded': False},
        'conv-2': {'folder_id': 'deleted-folder', 'discarded': False},
    }
    folders_store = {'work': {'conversation_count': 0}}

    fake = _FakeDb(conversations, folders_store)
    with patch.object(folders, 'get_firestore_client', return_value=fake):
        assert folders.bulk_move_conversations_to_folder('u1', ['conv-1', 'conv-2'], 'work') == 2

    assert folders_store['work']['conversation_count'] == 2


@patch.object(folders, 'run_transactional', _move_transaction)
def test_a_folder_count_leaves_early_recordings_out():
    conversations = {
        'conv-1': {'folder_id': 'work', 'discarded': False},
        'flag': {'folder_id': 'work', 'discarded': False, 'pre_pairing_quarantined': True},
        'reason': {'folder_id': 'work', 'discarded': False, 'home_hidden_reason': 'pre_account_untrusted_capture'},
        'conv-2': {'folder_id': None, 'discarded': False},
    }
    folders_store = {'work': {'conversation_count': 0}}

    fake = _FakeDb(conversations, folders_store)
    with patch.object(folders, 'get_firestore_client', return_value=fake):
        assert folders.move_conversation_to_folder('u1', 'conv-2', 'work') is True

    assert folders_store['work']['conversation_count'] == 2
    assert [cid for cid, row in conversations.items() if folders.counts_in_folder(row)] == ['conv-1', 'conv-2']


def test_delete_folder_without_a_default_target_unfiles_instead_of_orphaning():
    conversations = {'conv-1': {'folder_id': 'doomed', 'discarded': False}}
    # No folder carries is_default — the post-'Other' account shape.
    folders_store = {'doomed': {'conversation_count': 1, 'order': 0}}

    fake = _FakeDb(conversations, folders_store)
    with patch.object(folders, 'get_firestore_client', return_value=fake):
        assert folders.delete_folder('u1', 'doomed') is True

    assert 'doomed' not in folders_store
    # Pre-fix this stayed 'doomed' and poisoned every later move.
    assert conversations['conv-1']['folder_id'] is None


def test_delete_folder_still_moves_conversations_to_the_default_folder():
    conversations = {'conv-1': {'folder_id': 'doomed', 'discarded': False}}
    folders_store = {
        'doomed': {'conversation_count': 1, 'order': 0},
        'other': {'is_default': True, 'conversation_count': 0, 'order': 1},
    }

    fake = _FakeDb(conversations, folders_store)
    with patch.object(folders, 'get_firestore_client', return_value=fake):
        assert folders.delete_folder('u1', 'doomed') is True

    assert conversations['conv-1']['folder_id'] == 'other'
    assert folders_store['other']['conversation_count'] == 1


def test_delete_default_folder_excludes_self_and_unfiles_conversations():
    conversations = {'conv-1': {'folder_id': 'legacy-other', 'discarded': False}}
    folders_store = {
        'legacy-other': {'is_default': True, 'is_system': False, 'conversation_count': 1, 'order': 0},
        'work': {'is_default': False, 'is_system': True, 'conversation_count': 0, 'order': 1},
    }

    fake = _FakeDb(conversations, folders_store)
    with patch.object(folders, 'get_firestore_client', return_value=fake):
        assert folders.delete_folder('u1', 'legacy-other') is True

    assert 'legacy-other' not in folders_store
    assert conversations['conv-1']['folder_id'] is None


def test_create_folder_tolerates_null_order_in_existing_folder():
    conversations = {}
    folders_store = {
        'corrupted': {'name': 'Corrupted', 'order': None},
    }

    with patch.object(folders, 'get_firestore_client', return_value=_FakeDb(conversations, folders_store)):
        created = folders.create_folder('u1', name='New Folder')

    assert created.order == 1
    assert folders_store[created.id]['order'] == 1


def test_update_folder_db_ignores_null_non_nullable_fields_and_allows_null_description():
    conversations = {}
    folders_store = {
        'f1': {
            'id': 'f1',
            'name': 'Work',
            'description': 'Meetings',
            'color': '#3B82F6',
            'icon': '💼',
            'order': 2,
        }
    }

    with patch.object(folders, 'get_firestore_client', return_value=_FakeDb(conversations, folders_store)):
        assert (
            folders.update_folder(
                'u1',
                'f1',
                FolderUpdate(name=None, color=None, icon=None, order=None, description=None),
            )
            is not None
        )

    assert folders_store['f1']['name'] == 'Work'
    assert folders_store['f1']['color'] == '#3B82F6'
    assert folders_store['f1']['icon'] == '💼'
    assert folders_store['f1']['order'] == 2
    assert folders_store['f1']['description'] is None

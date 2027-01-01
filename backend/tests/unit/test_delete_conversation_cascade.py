"""Regression test: deleting a conversation must purge every subcollection under it.

``delete_conversation`` used to purge only the ``photos`` subcollection before
deleting the document. A conversation owns more children than that — the
per-provider post-processing transcripts (``deepgram_streaming``,
``soniox_streaming``, ``speechmatics_streaming``, ``fal_whisperx``, ``prerecorded``, which store
verbatim ``TranscriptSegment`` text), the Hume emotion predictions, and the
``analytics_markers`` marker written by the memory-extraction telemetry. Firestore
does not cascade, so those survived the delete as documents no query can reach:
the account-deletion wipe walks *existing* documents, and the deleted conversation
is not one, so its orphans could never be removed either.
"""

from __future__ import annotations

import pytest

from database import conversations as conversations_db
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreTransaction,
)


@pytest.fixture(scope="module", autouse=True)
def warm_merge_cleanup():
    from utils.conversations import merge_conversations


class _FakeBatch:
    def __init__(self, store: "_FakeFirestore"):
        self._store = store
        self._pending: list[_FakeDocumentReference] = []

    def delete(self, doc_ref: "_FakeDocumentReference") -> None:
        self._pending.append(doc_ref)

    def commit(self) -> None:
        for doc_ref in self._pending:
            doc_ref.delete()
        self._pending = []


class _FakeQuery:
    def __init__(self, collection: "_FakeCollectionReference", limit: int | None = None, *, conversation_id=None):
        self._collection = collection
        self._limit = limit
        self._conversation_id = conversation_id

    def select(self, fields):
        assert fields == [] and self._conversation_id is not None
        return self

    def limit(self, count: int) -> "_FakeQuery":
        return _FakeQuery(self._collection, count, conversation_id=self._conversation_id)

    def stream(self, transaction=None):
        docs = [doc for doc in self._collection.documents.values() if doc.exists]
        if self._conversation_id is not None:
            transaction._assert_read_allowed()
            docs = [doc for doc in docs if doc.data.get('conversation_id') == self._conversation_id]
        return docs if self._limit is None else docs[: self._limit]


class _FakeDocumentReference(StrictFirestoreDocument):
    def __init__(self, path: str, store: "_FakeFirestore"):
        super().__init__(store, tuple(path.split('/')))
        self.path = path
        self._store = store
        self.exists = True
        self.data = {}
        self.subcollections: dict[str, _FakeCollectionReference] = {}

    @property
    def data(self):
        return self._store.rows[self.path]

    @data.setter
    def data(self, value):
        self._store.rows[self.path] = value

    @property
    def id(self):
        return self.path.rsplit('/', 1)[-1]

    # Snapshots streamed out of a query carry `.reference`; the fake document is
    # its own snapshot so the production loop reads the same attribute it does
    # against the real SDK.
    @property
    def reference(self) -> "_FakeDocumentReference":
        return self

    @property
    def parent(self) -> "_FakeCollectionReference":
        user_id = self.path.split('/')[1]
        return self._store.collection('users').document(user_id).collection('conversations')

    def collection(self, name: str) -> "_FakeCollectionReference":
        if name not in self.subcollections:
            self.subcollections[name] = _FakeCollectionReference(f"{self.path}/{name}", self._store)
        return self.subcollections[name]

    def collections(self):
        # Firestore only lists subcollections that still hold documents (existing or phantom parents).
        return [
            sub
            for sub in self.subcollections.values()
            if any(d.exists or bool(d.collections()) for d in sub.documents.values())
        ]

    def get(self, transaction=None, *, field_paths=None):
        assert field_paths in (None, ['sync_batch_session_id'])
        if transaction is not None:
            transaction._assert_reference_belongs(self)
            transaction._assert_read_allowed()
        return self

    def to_dict(self):
        return self.data if self.exists else None

    def delete(self) -> None:
        self.exists = False
        self._store.deleted.append(self.path)

    def create(self, data: dict) -> None:
        # Real SDK semantics: succeed only when the document does not exist yet.
        if self.exists:
            from google.api_core.exceptions import AlreadyExists

            raise AlreadyExists(f'{self.path} already exists')
        self.data = data
        self.exists = True

    def update(self, data: dict) -> None:
        assert self.exists
        self.data = {**self.data, **data}


class _FakeCollectionReference:
    def __init__(self, path: str, store: "_FakeFirestore"):
        self.path = path
        self._store = store
        self.documents: dict[str, _FakeDocumentReference] = {}

    def document(self, doc_id: str) -> _FakeDocumentReference:
        if doc_id not in self.documents:
            self.documents[doc_id] = _FakeDocumentReference(f"{self.path}/{doc_id}", self._store)
        return self.documents[doc_id]

    @property
    def id(self) -> str:
        return self.path.rsplit('/', 1)[-1]

    def limit(self, count: int) -> _FakeQuery:
        return _FakeQuery(self, count)

    def select(self, field_paths) -> _FakeQuery:
        assert field_paths == []  # Names only: the parts themselves can be large.
        return _FakeQuery(self)

    def where(self, *, filter):
        if self.id == 'recording_facts':
            assert filter.field_path == 'conversation_id' and filter.op_string == '=='
            return _FakeQuery(self, conversation_id=filter.value)
        assert filter.field_path == 'source_id' and filter.op_string == '=='
        # This cascade fixture has no proactive items; the live query is covered
        # by the proactivity emulator proof, including matching-item purges.
        assert self.path.endswith('/proactivity_items') and not self.documents
        return _FakeQuery(self)

    def stream(self):
        return _FakeQuery(self).stream()

    def list_documents(self, page_size: int | None = None):
        return (doc for doc in list(self.documents.values()) if doc.exists or bool(doc.collections()))


class _CascadeTransaction(StrictFirestoreTransaction):
    def delete(self, ref):
        super().delete(ref)
        ref.delete()


class _FakeFirestore(StrictFirestore):
    def __init__(self):
        # Reuse strict transaction ordering while retaining this fixture's
        # recursive subcollection and batch-delete surfaces.
        super().__init__()
        self.root: dict[str, _FakeCollectionReference] = {}
        self.deleted: list[str] = []

    def collection(self, name: str) -> _FakeCollectionReference:
        if name not in self.root:
            self.root[name] = _FakeCollectionReference(name, self)
        return self.root[name]

    def transaction(self, max_attempts=None):
        assert max_attempts is None
        transaction = _CascadeTransaction(self)
        self.transactions.append(transaction)
        return transaction

    def batch(self) -> _FakeBatch:
        return _FakeBatch(self)


def _seed_conversation(store: _FakeFirestore) -> _FakeDocumentReference:
    conversation = store.collection('users').document('uid-1').collection('conversations').document('conv-1')
    conversation.collection('photos').document('photo-1')
    conversation.collection('deepgram_streaming').document('seg-1')
    conversation.collection('deepgram_streaming').document('seg-2')
    conversation.collection('fal_whisperx').document('seg-1')
    conversation.collection('prerecorded').document('seg-1')
    conversation.collection('analytics_markers').document('conversation_memories_extracted')
    return conversation


@pytest.fixture
def store(monkeypatch) -> _FakeFirestore:
    from database import batch_pipeline_purge

    fake = _FakeFirestore()
    monkeypatch.setattr(conversations_db, 'db', fake)

    def purge_batch(uid, *, conversation_id):
        owner = fake.collection('users').document(uid)
        assert owner.collection('deleted_conversations').document(conversation_id).exists

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', purge_batch)
    return fake


def test_delete_conversation_purges_every_subcollection(store):
    """Before the fix only `photos` was purged; the transcript segments and the
    analytics marker survived as unreachable documents."""
    conversation = _seed_conversation(store)
    facts = store.collection('users').document('uid-1').collection('recording_facts')
    facts.document('target').data = {'conversation_id': 'conv-1'}
    facts.document('sibling').data = {'conversation_id': 'conv-2'}

    conversations_db.delete_conversation('uid-1', 'conv-1')

    assert not facts.document('target').exists
    assert facts.document('sibling').exists
    assert not conversation.exists
    survivors = [
        doc.path for sub in conversation.subcollections.values() for doc in sub.documents.values() if doc.exists
    ]
    assert survivors == []


def test_delete_conversation_descends_into_nested_subcollections(store):
    """A child document with its own children is purged depth-first, so nothing is
    left dangling under a document that is itself about to be deleted."""
    conversation = _seed_conversation(store)
    nested = conversation.collection('photos').document('photo-1').collection('ocr').document('line-1')

    conversations_db.delete_conversation('uid-1', 'conv-1')

    assert not nested.exists
    # Depth-first: the nested document goes before the parent that owns it.
    assert store.deleted.index(nested.path) < store.deleted.index('users/uid-1/conversations/conv-1/photos/photo-1')


def test_delete_conversation_removes_go_written_transcript_parts(store):
    """The Go session writer stores a long transcript as parts under the conversation: live
    parts, parts queued for retirement and the retirement marker. A delete leaves none."""
    import json
    from pathlib import Path

    from database import transcript_multipart

    vector = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / 'backend-go/internal/platform/transcriptparts/testdata/go_written_vectors.json'
        ).read_text()
    )
    conversation = store.collection('users').document('uid-1').collection('conversations').document('conv-1')
    conversation.data = {'transcript_parts_present': True, 'sync_batch_session_id': 'session'}
    parts = conversation.collection(transcript_multipart.COLLECTION)
    for key in [*vector['manifest']['parts'], 'f' * 64, '_retirement']:
        parts.document(key)

    conversations_db.delete_conversation('uid-1', 'conv-1')

    assert not conversation.exists
    assert [doc.path for doc in parts.documents.values() if doc.exists] == []


def _merge_source_in_parts(store):
    conversation = _seed_conversation(store)
    conversation.data = {'transcript_parts_present': True}
    parts = conversation.collection('transcript_parts')
    for key in ['a' * 64, 'f' * 64, '_retirement']:
        parts.document(key)
    return conversation, lambda: sorted(doc.id for doc in parts.documents.values() if doc.exists)


def test_a_refused_merge_delete_keeps_every_transcript_part(store):
    conversation, parts = _merge_source_in_parts(store)

    class Refused:
        def check(self, *_):
            raise RuntimeError('claim changed')

    with pytest.raises(RuntimeError, match='claim changed'):
        conversations_db.delete_conversation('uid-1', 'conv-1', merged_into='target', merge_claim=Refused())

    assert conversation.exists and parts() == ['_retirement', 'a' * 64, 'f' * 64]


def test_an_accepted_merge_delete_takes_the_parts_in_the_same_commit(store, monkeypatch):
    conversation, parts = _merge_source_in_parts(store)

    class Accepted:
        def check(self, *_):
            assert parts()

    def interrupted(*_args, **_kwargs):
        raise RuntimeError('stopped after the commit')

    monkeypatch.setattr(conversations_db, 'stop_quiet_check_for_conversation', interrupted)
    with pytest.raises(RuntimeError, match='stopped after the commit'):
        conversations_db.delete_conversation('uid-1', 'conv-1', merged_into='target', merge_claim=Accepted())

    assert not conversation.exists and parts() == []


def test_merged_source_cleanup_does_not_need_its_transcript(monkeypatch):
    from database.transcript_pointer import MultipartTranscriptUnreadable
    from utils.conversations import merge_conversations

    def unreadable(*_args, **_kwargs):
        raise MultipartTranscriptUnreadable('synthetic')

    removed = []
    monkeypatch.setattr(merge_conversations, '_purge_rederive_priors', lambda *a: None)
    monkeypatch.setattr(conversations_db, 'get_conversation', unreadable)
    monkeypatch.setattr(conversations_db, 'get_conversation_raw_snapshot', lambda uid, cid: {'id': cid})
    monkeypatch.setattr(conversations_db, 'delete_conversation', lambda uid, cid, **kwargs: removed.append(cid))
    merge_conversations.delete_conversation_with_sync_sources('uid-1', 'conv-1', merged_into='target')
    assert removed == ['conv-1']


def test_delete_conversation_without_children_still_deletes_the_document(store):
    conversation = store.collection('users').document('uid-1').collection('conversations').document('conv-1')

    conversations_db.delete_conversation('uid-1', 'conv-1')

    assert not conversation.exists
    # The sibling lifecycle-ledger row goes with its conversation.
    assert store.deleted == [
        'users/uid-1/conversations/conv-1',
        'users/uid-1/transcript_corrections/conv-1',
        'users/uid-1/summary_auto_retry/conv-1',
        'users/uid-1/pipeline_ledger/conv-1',
    ]


def test_a_failed_ledger_row_delete_fails_the_conversation_delete(store, monkeypatch):
    _seed_conversation(store)
    original = _FakeDocumentReference.delete

    def delete(self):
        if '/pipeline_ledger/' in self.path:
            raise RuntimeError('synthetic ledger delete failure')
        original(self)

    monkeypatch.setattr(_FakeDocumentReference, 'delete', delete)
    with pytest.raises(RuntimeError, match='ledger delete failure'):
        conversations_db.delete_conversation('uid-1', 'conv-1')
    assert 'users/uid-1/pipeline_ledger/conv-1' not in store.deleted
    # The delete is idempotent: the retry removes the row.
    monkeypatch.setattr(_FakeDocumentReference, 'delete', original)
    conversations_db.delete_conversation('uid-1', 'conv-1')
    assert 'users/uid-1/pipeline_ledger/conv-1' in store.deleted


def test_delete_conversation_purges_only_its_owner_scoped_correction_overlay(store):
    user = store.collection('users').document('uid-1')
    own = user.collection('transcript_corrections').document('conv-1')
    other = user.collection('transcript_corrections').document('conv-2')
    another_owner = store.collection('users').document('uid-2').collection('transcript_corrections').document('conv-1')
    _seed_conversation(store)
    conversations_db.delete_conversation('uid-1', 'conv-1')
    assert not own.exists and other.exists and another_owner.exists


def test_delete_capture_cascades_retained_bridge_sources(store, monkeypatch):
    from utils.conversations import merge_conversations

    conversation = _seed_conversation(store)
    conversation.data['sync_merged_from'] = ['donor-a', 'donor-b']
    removed = []
    # The donor intent write goes through its own module-level client; bind it
    # to the same fake store so the purge stays hermetic.
    monkeypatch.setattr(merge_conversations, '_purge_rederive_priors', lambda *a: None)
    monkeypatch.setattr(merge_conversations.merged_sources, 'claim', lambda uid, cid, listed, **_: list(listed))
    monkeypatch.setattr(merge_conversations, 'delete_voice_samples_taught_from', lambda *_a, **_k: None)
    monkeypatch.setattr(merge_conversations.conversation_tombstones, 'db', store)
    monkeypatch.setattr(
        merge_conversations, '_delete_conversation_and_related_data', lambda uid, cid, **kw: removed.append(cid)
    )
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, cid: conversation.data)
    merge_conversations.delete_conversation_with_sync_sources('uid-1', 'conv-1')
    assert removed == ['donor-a', 'donor-b']
    assert not conversation.exists


def test_database_hard_delete_does_not_read_or_orchestrate_ancestors(store):
    conversation = _seed_conversation(store)
    conversation.data['sync_merged_from'] = ['donor']
    donor = store.collection('users').document('uid-1').collection('conversations').document('donor')

    def unexpected_read(*args, **kwargs):
        raise AssertionError('DB hard delete must not read or purge ancestor documents')

    donor.get = unexpected_read
    conversations_db.delete_conversation('uid-1', 'conv-1')
    assert not conversation.exists
    assert donor.exists


def test_failed_ancestor_purge_keeps_survivor_for_retry(store, monkeypatch):
    from utils.conversations import merge_conversations

    conversation = _seed_conversation(store)
    # The donor intent write goes through its own module-level client; bind it
    # to the same fake store so the purge stays hermetic.
    monkeypatch.setattr(merge_conversations, '_purge_rederive_priors', lambda *a: None)
    monkeypatch.setattr(merge_conversations.merged_sources, 'claim', lambda uid, cid, listed, **_: list(listed))
    monkeypatch.setattr(merge_conversations.conversation_tombstones, 'db', store)
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *a: {'sync_merged_from': ['donor']})

    def fail(*a, **kw):
        raise RuntimeError('retraction unavailable')

    monkeypatch.setattr(merge_conversations, '_delete_conversation_and_related_data', fail)
    with pytest.raises(RuntimeError, match='retraction unavailable'):
        merge_conversations.delete_conversation_with_sync_sources('uid-1', 'conv-1')
    assert conversation.exists

"""Tests for pre-pairing quarantine exclusion across search indexes and account deletion."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from database import user_data_deletion
from models.conversation import Conversation
from models.pre_pairing_quarantine import QUARANTINE_EXPIRES_FIELD, QUARANTINE_FIELD, QUARANTINE_REASON, RETENTION_DAYS
from utils import review_projection
from utils.conversations import process_conversation, typesense_index


def _quarantined_doc(cid: str = 'conv-q-1') -> dict:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    words = ' '.join(['conversation'] * 40)
    return {
        'id': cid,
        'uid': 'owner-synth',
        'v3_derived': True,
        'created_at': now - timedelta(hours=6),
        'started_at': now - timedelta(hours=6),
        'finished_at': now - timedelta(hours=6) + timedelta(minutes=2),
        'status': 'completed',
        'tile_state': 'done',
        'source': 'omi',
        'language': 'en',
        'discarded': False,
        'deleted': False,
        'visibility': 'private',
        'home_hidden': True,
        'home_hidden_reason': QUARANTINE_REASON,
        QUARANTINE_FIELD: True,
        QUARANTINE_EXPIRES_FIELD: now + timedelta(days=RETENTION_DAYS),
        'terminal_no_derived_effects': True,
        'capture_time_trust': 'untrusted',
        'clock': 'imported',
        'data_protection_level': 'standard',
        'transcript_segments': [{'id': 's-0.0', 'text': words, 'start': 0.0, 'end': 60.0, 'is_user': True}],
        'structured': {
            'title': 'Pre-pairing conversation',
            'overview': 'Factory test audio',
            'category': 'other',
            'emoji': '💬',
            'action_items': [{'description': 'Secret task', 'completed': False}],
        },
        'v3_recording_ids': ['rec-q-1'],
    }


class _FakeTx:
    def __init__(self):
        self._read_only = False
        self._max_attempts = 1
        self._id = b'fake-tx'
        self.in_progress = True

    def _begin(self, retry_id=None):
        self.in_progress = True

    def _commit(self):
        self.in_progress = False
        return []

    def _rollback(self):
        self.in_progress = False

    def _clean_up(self):
        self.in_progress = False

    def create(self, doc_ref, data):
        doc_ref.set(data, merge=False)

    def update(self, doc_ref, updates):
        doc_ref.update(updates)

    def set(self, doc_ref, data, merge=False):
        doc_ref.set(data, merge=merge)

    def delete(self, doc_ref):
        doc_ref.delete()


class _Parent:
    def __init__(self, parent_id: str, parent_doc=None):
        self.id = parent_id
        self.parent = parent_doc


class _Snap:
    def __init__(self, doc_id: str, data: dict | None):
        self.id = doc_id
        self._data = dict(data) if data is not None else None
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _DocRef:
    def __init__(
        self,
        store: dict[str, dict],
        doc_id: str,
        subcollections: dict[str, dict[str, dict]] | None = None,
        parent_id: str = 'users',
    ):
        self._store = store
        self.id = doc_id
        self.parent = _Parent(parent_id)
        self.path = f'{parent_id}/{doc_id}'
        self._subcollections = subcollections if subcollections is not None else {}

    def collection(self, name: str):
        return _CollRef(self._subcollections.setdefault(name, {}), name=name)

    def collections(self):
        return [self.collection(name) for name in list(self._subcollections)]

    def get(self, transaction=None, field_paths=None, timeout=None, retry=None):
        return _Snap(self.id, self._store.get(self.id))

    def set(self, data: dict, merge: bool = False):
        if merge and self.id in self._store:
            self._store[self.id] = {**self._store[self.id], **data}
        else:
            self._store[self.id] = dict(data)

    def update(self, updates: dict):
        self._store[self.id] = {**self._store.get(self.id, {}), **updates}

    def delete(self):
        self._store.pop(self.id, None)


class _CollRef:
    def __init__(self, store: dict[str, dict], name: str = 'conversations', parent_doc=None):
        self._store = store
        self.id = name
        self.parent = parent_doc

    def document(self, doc_id: str):
        return _DocRef(self._store, doc_id, parent_id=self.id)

    def where(self, *args, **kwargs):
        return self

    def select(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def stream(self, transaction=None):
        return [_Snap(doc_id, data) for doc_id, data in list(self._store.items())]

    def list_documents(self):
        return iter([self.document(k) for k in list(self._store)])


class _FakeDb:
    def __init__(self, conversations: dict[str, dict]):
        self.users = {'owner-synth': {'uid': 'owner-synth'}}
        self.subcollections = {'owner-synth': {'conversations': dict(conversations)}}
        self._extra: dict[str, dict[str, dict]] = {}
        self._extra_subs: dict[str, dict[str, dict[str, dict[str, dict]]]] = {}

    def collection(self, name: str):
        outer = self
        if name == 'users':

            class _Users:
                id = 'users'
                parent = None

                def document(self, uid: str):
                    return _DocRef(outer.users, uid, outer.subcollections.setdefault(uid, {}))

            return _Users()
        store = outer._extra.setdefault(name, {})
        subs = outer._extra_subs.setdefault(name, {})

        class _ExtraColl(_CollRef):
            def document(self, doc_id: str):
                return _DocRef(store, doc_id, subs.setdefault(doc_id, {}), parent_id=name)

        return _ExtraColl(store, name=name)

    def collection_group(self, name: str):
        if name != 'reviews':
            raise NotImplementedError(name)
        return _CollRef({}, name=name)

    def document(self, path: str):
        return _DocRef({}, path.rsplit('/', 1)[-1])

    def get_all(self, refs, field_paths=None):
        return [ref.get() for ref in refs]

    def transaction(self):
        return _FakeTx()

    def batch(self):
        class _Batch:
            def delete(self, ref):
                ref.delete()

            def commit(self):
                pass

        return _Batch()


def test_surface_5_pinecone_typesense_and_transcript_search_excluded(monkeypatch):
    q_doc = _quarantined_doc()
    conv_model = Conversation(**{k: v for k, v in q_doc.items() if k in Conversation.model_fields})

    with patch.object(process_conversation, 'generate_embedding', side_effect=AssertionError('must not embed')):
        assert process_conversation.save_structured_vector('owner-synth', conv_model) is False

    assert typesense_index.build_conversation_index_document('owner-synth', q_doc) is None
    delete_mock = MagicMock(return_value=True)
    monkeypatch.setattr(typesense_index, 'typesense_configured', lambda: True)
    monkeypatch.setattr(typesense_index, 'user_allows_conversation_index', lambda uid, **kw: True)
    monkeypatch.setattr(typesense_index, 'conversation_index_writes_enabled', lambda: True)
    monkeypatch.setattr(typesense_index, '_fetch_index_projection', lambda uid, cid, **kw: q_doc)
    monkeypatch.setattr(typesense_index, 'delete_conversation_index_doc', delete_mock)
    assert typesense_index.sync_conversation_index_after_write('owner-synth', q_doc['id']) is True
    delete_mock.assert_called_once_with('owner-synth', q_doc['id'], firestore_client=None, record_retry=True)

    from database import vector_db

    monkeypatch.setattr(vector_db, 'index', object())
    upsert_chunks = MagicMock()
    monkeypatch.setattr(vector_db, 'upsert_transcript_chunk_vectors', upsert_chunks)
    db = _FakeDb({q_doc['id']: q_doc})
    review_projection.sync_transcript_chunks('owner-synth', q_doc['id'], firestore_client=db)
    upsert_chunks.assert_not_called()


def test_surface_8_account_deletion_unconditionally_purges_quarantined_conversations(monkeypatch):
    db = _FakeDb({'conv-q-1': _quarantined_doc('conv-q-1')})
    deleted_collections = []

    def _delete_collection(coll_ref, **_kw):
        deleted_collections.append((coll_ref.id, len(coll_ref._store)))
        coll_ref._store.clear()

    from database import batch_pipeline_purge

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda uid: None)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    monkeypatch.setattr(user_data_deletion, '_creator_owned_apps', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda _key: None)
    monkeypatch.setattr(user_data_deletion, 'purge_finalization_jobs', lambda *_a, **_kw: None)
    result = user_data_deletion.purge_user_subtree('owner-synth', db, _delete_collection)
    assert result['status'] == 'ok'
    assert ('conversations', 1) in deleted_collections
    assert db.subcollections['owner-synth']['conversations'] == {}
    assert db.users.get('owner-synth') is None

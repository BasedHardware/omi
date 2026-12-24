"""Tests for optional cascade memory retraction on DELETE /v1/dev/user/conversations/{id}."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

from database import conversations as conversations_db
from database.legal_holds import LegalHoldActive
from models.memories import MemoryCategory
from models.memory_apply import MemoryControlState
from routers import developer as dev_routes
from tests.unit.universal_memory_test_helpers import reset_universal_memory_fixture
from utils.memory.canonical_memory_adapter import (
    ConversationReplacementConflictError,
    extraction_memory_id,
    write_canonical_extraction_memory,
)
from utils.memory.memory_service import MemoryService
from utils.model_text import DisplayClock

UID = 'uid-dev-delete-cascade'
FACT_A = 'Project Mercury meets on Tuesdays'
FACT_B = 'Project Neptune meets on Fridays'


class _Snapshot:
    def __init__(self, data=None, *, exists=True, doc_id=None, reference=None):
        self._data = data
        self.exists = exists
        self.id = doc_id
        self.reference = reference

    def to_dict(self):
        return self._data


class _FakeTransaction:
    def __init__(self, db):
        self._db = db
        self.sets = []
        self.deletes = []
        self._read_only = False
        self._max_attempts = 1
        self._id = None

    def set(self, ref, data):
        self.sets.append((ref.path, data))

    def delete(self, ref):
        self.deletes.append(ref.path)

    def _clean_up(self):
        self._id = None

    def _begin(self, retry_id=None):
        self.sets = []
        self.deletes = []
        self._id = retry_id or 'txn-1'

    def _commit(self):
        for path, data in self.sets:
            self._db.docs[path] = data
        for path in self.deletes:
            self._db.docs.pop(path, None)

    def _rollback(self):
        self._id = None
        self.sets = []
        self.deletes = []


class _DocRef:
    def __init__(self, db, path):
        self._db = db
        self.path = path

    def get(self, transaction=None, **_kwargs):
        if self.path not in self._db.docs:
            return _Snapshot(None, exists=False, doc_id=self.path.rsplit('/', 1)[-1], reference=self)
        return _Snapshot(
            self._db.docs[self.path],
            exists=True,
            doc_id=self.path.rsplit('/', 1)[-1],
            reference=self,
        )

    def set(self, data, merge=False):
        if merge and isinstance(self._db.docs.get(self.path), dict):
            self._db.docs[self.path].update(data)
            return
        self._db.docs[self.path] = data

    def update(self, data):
        self._db.docs[self.path].update(data)

    def delete(self):
        self._db.docs.pop(self.path, None)

    def collection(self, name):
        return _CollectionRef(self._db, f'{self.path}/{name}')


class _CollectionRef:
    def __init__(self, db, path, *, filters=(), order_fields=(), limit_count=None, offset_count=0, cursor=None):
        self._db = db
        self.path = path
        self._filters = tuple(filters)
        self._order_fields = tuple(order_fields)
        self._limit_count = limit_count
        self._offset_count = offset_count
        self._cursor = cursor

    def document(self, doc_id):
        return _DocRef(self._db, f'{self.path}/{doc_id}')

    def where(self, field_path=None, op_string=None, value=None, *, filter=None):
        if filter is not None:
            field_path = filter.field_path
            op_string = filter.op_string
            value = filter.value
        return _CollectionRef(
            self._db,
            self.path,
            filters=(*self._filters, (field_path, op_string, value)),
            order_fields=self._order_fields,
            limit_count=self._limit_count,
            offset_count=self._offset_count,
            cursor=self._cursor,
        )

    def order_by(self, field_path, direction=None):
        return _CollectionRef(
            self._db,
            self.path,
            filters=self._filters,
            order_fields=(*self._order_fields, field_path),
            limit_count=self._limit_count,
            offset_count=self._offset_count,
            cursor=self._cursor,
        )

    def limit(self, limit_count):
        return _CollectionRef(
            self._db,
            self.path,
            filters=self._filters,
            order_fields=self._order_fields,
            limit_count=limit_count,
            offset_count=self._offset_count,
            cursor=self._cursor,
        )

    def offset(self, offset_count):
        return _CollectionRef(
            self._db,
            self.path,
            filters=self._filters,
            order_fields=self._order_fields,
            limit_count=self._limit_count,
            offset_count=offset_count,
            cursor=self._cursor,
        )

    def start_after(self, snapshot):
        return _CollectionRef(
            self._db,
            self.path,
            filters=self._filters,
            order_fields=self._order_fields,
            limit_count=self._limit_count,
            offset_count=self._offset_count,
            cursor=snapshot,
        )

    def stream(self):
        prefix = f'{self.path}/'
        rows = []
        for path, data in sorted(self._db.docs.items()):
            if not path.startswith(prefix) or '/' in path[len(prefix) :]:
                continue
            if not all(self._matches(data, field, operator, expected) for field, operator, expected in self._filters):
                continue
            doc_id = path[len(prefix) :]
            rows.append((self._sort_key(data, doc_id), path, data))
        rows.sort(key=lambda row: row[0])
        if self._cursor is not None:
            cursor_data = self._cursor.to_dict() or {}
            cursor_key = self._sort_key(cursor_data, self._cursor.id)
            rows = [row for row in rows if row[0] > cursor_key]
        if self._offset_count:
            rows = rows[self._offset_count :]
        if self._limit_count is not None:
            rows = rows[: self._limit_count]
        return [
            _Snapshot(
                data,
                exists=True,
                doc_id=path[len(prefix) :],
                reference=_DocRef(self._db, path),
            )
            for _sort_key, path, data in rows
        ]

    @staticmethod
    def _nested_value(data, field_path):
        current = data
        for part in str(field_path).split('.'):
            if not isinstance(current, dict):
                return None
            current = current.get(part)
        return current

    @classmethod
    def _matches(cls, data, field, operator, expected):
        actual = cls._nested_value(data, field)
        if operator == '==':
            return actual == expected
        if operator == 'in':
            return actual in expected
        if operator == 'array_contains_any':
            return isinstance(actual, list) and bool(set(actual).intersection(expected))
        if operator == 'array_contains':
            return isinstance(actual, list) and expected in actual
        if operator == '<=':
            return actual is not None and actual <= expected
        raise AssertionError(f'unsupported fake Firestore operator {operator}')

    def _sort_key(self, data, doc_id):
        values = [
            doc_id if field_path == '__name__' else self._nested_value(data, field_path)
            for field_path in self._order_fields
        ]
        return tuple([*values, doc_id] if '__name__' not in self._order_fields else values)


class _FakeDb:
    def __init__(self, docs=None):
        self.docs = dict(docs or {})
        self.transaction_obj = _FakeTransaction(self)

    def transaction(self, *, max_attempts=5):
        return self.transaction_obj

    def document(self, path):
        return _DocRef(self, path)

    def collection(self, path):
        return _CollectionRef(self, path)


def _memory_payload(conversation_id: str, content: str) -> dict:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    evidence_id = 'ev_dev_del_' + extraction_memory_id(uid=UID, source_id=conversation_id, content='ev')[4:20]
    memory_id = extraction_memory_id(uid=UID, source_id=conversation_id, content=content)
    return {
        'id': memory_id,
        'uid': UID,
        'content': content,
        'conversation_id': conversation_id,
        'category': MemoryCategory.interesting.value,
        'created_at': now,
        'updated_at': now,
        'tags': [],
        'manually_added': False,
        'reviewed': False,
        'visibility': 'private',
        'evidence': [
            {
                'evidence_id': evidence_id,
                'source_id': conversation_id,
                'source_type': 'conversation',
                'source_signal': 'transcription',
                'extractor_id': 'new_memories_extractor',
                'extractor_version': 'v1',
                'artifact_ref': {},
                'capture_confidence': 0.5,
                'independence_group': conversation_id,
                'redaction_status': 'active',
                'created_at': now,
            }
        ],
    }


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(dev_routes.router)
    app.dependency_overrides[dev_routes.get_uid_with_conversations_write] = lambda: UID
    return TestClient(app)


def _bind_attrs(monkeypatch, bindings):
    for entry in bindings:
        monkeypatch.setattr(*entry)


def _seed_two_conversations(monkeypatch):
    import database._client as db_client_module
    import utils.memory.atom_keyword_index as atom_keyword_index
    from utils.memory import memory_service as memory_service_module
    from utils.retrieval.tool_services import memories as memories_tool

    reset_universal_memory_fixture(monkeypatch)
    _bind_attrs(
        monkeypatch,
        [
            (atom_keyword_index, 'delete_atom_keyword_doc', lambda *_args, **_kwargs: True),
            (
                'utils.memory.canonical_memory_adapter.read_memory_v3_trusted_account_generation',
                lambda **_: SimpleNamespace(account_generation=1, head_commit_id='head0', read_error_reason=None),
            ),
        ],
    )

    db = _FakeDb(
        {
            f'users/{UID}/memory_state/apply_control': MemoryControlState(
                uid=UID,
                head_commit_id='head0',
                account_generation=1,
                source_generation=1,
            ).model_dump(mode='json'),
            f'users/{UID}/conversations/conv-a': {'id': 'conv-a'},
            f'users/{UID}/conversations/conv-b': {'id': 'conv-b'},
        }
    )
    write_canonical_extraction_memory(UID, _memory_payload('conv-a', FACT_A), db_client=db)
    write_canonical_extraction_memory(UID, _memory_payload('conv-b', FACT_B), db_client=db)

    _bind_attrs(
        monkeypatch,
        [
            (db_client_module, 'db', db),
            (memory_service_module, 'destructive_operation_gate', lambda *a, **k: nullcontext('tok')),
            ('utils.memory.retraction_scope.canonical_intake_is_fenced', lambda: False),
            ('database.memory_source_index.retraction_historical_ids', lambda *_a, **_kw: []),
            (
                conversations_db,
                'get_conversation',
                lambda uid, cid, **kw: db.docs.get(f'users/{uid}/conversations/{cid}'),
            ),
            (
                conversations_db,
                'get_conversation_raw_snapshot',
                lambda uid, cid, **kw: db.docs.get(f'users/{uid}/conversations/{cid}'),
            ),
            (
                dev_routes.conversation_tombstones,
                'is_deleted',
                lambda uid, cid: f'users/{uid}/deleted_conversations/{cid}' in db.docs,
            ),
            (
                dev_routes.conversation_tombstones,
                'record_deletion',
                lambda uid, cid: db.docs.__setitem__(f'users/{uid}/deleted_conversations/{cid}', {'id': cid}),
            ),
            ('utils.conversations.deletion_batch_purge.deferred_batch_purges', lambda uid: nullcontext()),
            ('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock()),
            ('utils.other.storage.delete_privacy_conversation_audio', MagicMock()),
            ('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock()),
            (
                'services.conversation_frame_evidence.delete_conversation_and_frame_evidence',
                lambda uid, cid: db.docs.pop(f'users/{uid}/conversations/{cid}', None),
            ),
            (dev_routes.vector_db, 'delete_vector', MagicMock()),
            (dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock()),
        ],
    )

    monkeypatch.setitem(sys.modules, 'utils.user_clock', SimpleNamespace(clock_for_uid=lambda uid: DisplayClock.utc()))
    monkeypatch.setitem(
        sys.modules, 'utils.retrieval.tool_services.conversations', SimpleNamespace(parse_iso_date=None)
    )
    _bind_attrs(monkeypatch, [(memories_tool, 'firestore_db', db)])

    def make_reader_service(db_client):
        svc = MemoryService(db_client=db_client)
        svc.history.read = lambda *a, **kw: []
        return svc

    _bind_attrs(monkeypatch, [(memories_tool, 'MemoryService', make_reader_service)])

    def read_facts() -> list[str]:
        text = memories_tool.get_memories_text(UID, now=datetime(2026, 6, 2, tzinfo=timezone.utc))
        assert 'Error retrieving' not in text
        return [fact for fact in (FACT_A, FACT_B) if fact in text]

    return db, read_facts


@pytest.mark.parametrize('query', ['', '?cascade=false'])
def test_dev_delete_default_keeps_derived_memories(monkeypatch, query):
    db, read_facts = _seed_two_conversations(monkeypatch)
    _bind_attrs(monkeypatch, [('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())])
    assert read_facts() == [FACT_A, FACT_B]

    with _client() as client:
        resp = client.delete(f'/v1/dev/user/conversations/conv-a{query}')

    assert resp.status_code == 200
    assert resp.json() == {'success': True}
    assert f'users/{UID}/deleted_conversations/conv-a' in db.docs
    assert f'users/{UID}/conversations/conv-a' not in db.docs
    assert f'users/{UID}/conversations/conv-b' in db.docs
    assert read_facts() == [FACT_A, FACT_B]


def test_dev_delete_cascade_retracts_only_deleted_conversation_memory(monkeypatch):
    db, read_facts = _seed_two_conversations(monkeypatch)
    gate_events = []
    active_gate = []

    @contextmanager
    def track_gate(uid, *, kind='explicit_memory_deletion', **kwargs):
        if active_gate:
            assert active_gate[-1] == (uid, kind), f'nested gate conflict: {active_gate[-1]} -> {(uid, kind)}'
        active_gate.append((uid, kind))
        gate_events.append(('enter', kind))
        try:
            yield 'tok'
        finally:
            gate_events.append(('exit', kind))
            active_gate.pop()

    _bind_attrs(monkeypatch, [('database.legal_holds.destructive_operation_gate', track_gate)])
    assert read_facts() == [FACT_A, FACT_B]

    with _client() as client:
        resp = client.delete('/v1/dev/user/conversations/conv-a?cascade=true')

    assert resp.status_code == 200
    assert resp.json() == {'success': True}
    assert f'users/{UID}/deleted_conversations/conv-a' in db.docs
    assert f'users/{UID}/conversations/conv-a' not in db.docs
    assert f'users/{UID}/conversations/conv-b' in db.docs
    assert read_facts() == [FACT_B]
    assert gate_events == [
        ('enter', 'explicit_memory_deletion'),
        ('exit', 'explicit_memory_deletion'),
        ('enter', 'audio_conversation_deletion'),
        ('exit', 'audio_conversation_deletion'),
    ]


def test_dev_delete_cascade_conflict_returns_503_before_media_or_doc_delete(monkeypatch):
    _bind_attrs(
        monkeypatch,
        [
            (conversations_db, 'get_conversation', lambda uid, cid, **kw: {'id': cid}),
            (dev_routes.conversation_tombstones, 'record_deletion', MagicMock()),
            ('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext()),
            ('utils.conversations.deletion_batch_purge.deferred_batch_purges', lambda uid: nullcontext()),
            ('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock()),
            ('utils.memory.retraction_scope.retraction_can_be_skipped', lambda *a, **kw: False),
            (
                MemoryService,
                'retract_conversation_memories',
                MagicMock(side_effect=ConversationReplacementConflictError('cas conflict')),
            ),
        ],
    )
    mock_audio = MagicMock()
    mock_frames = MagicMock()
    mock_evidence = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            ('utils.other.storage.delete_privacy_conversation_audio', mock_audio),
            ('utils.screen_frames.store.delete_conversation_screen_frames', mock_frames),
            ('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence),
        ],
    )

    with _client() as client:
        resp = client.delete('/v1/dev/user/conversations/conv-1?cascade=true')

    assert resp.status_code == 503
    assert resp.json()['detail'] == 'Conversation memory retraction is busy, please retry'
    mock_audio.assert_not_called()
    mock_frames.assert_not_called()
    mock_evidence.assert_not_called()


def test_dev_delete_cascade_legal_hold_returns_409_without_tombstone_or_retraction(monkeypatch):
    @contextmanager
    def held_gate(*args, **kwargs):
        raise LegalHoldActive('active hold')
        yield

    _bind_attrs(monkeypatch, [(conversations_db, 'get_conversation', lambda uid, cid, **kw: {'id': cid})])
    mock_record = MagicMock()
    mock_retract = MagicMock()
    mock_evidence = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            (dev_routes.conversation_tombstones, 'record_deletion', mock_record),
            ('database.legal_holds.destructive_operation_gate', held_gate),
            ('utils.conversations.deletion_batch_purge.deferred_batch_purges', lambda uid: nullcontext()),
            (MemoryService, 'retract_conversation_memories', mock_retract),
            ('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence),
        ],
    )

    with _client() as client:
        resp = client.delete('/v1/dev/user/conversations/conv-1?cascade=true')

    assert resp.status_code == 409
    assert resp.json()['detail'] == 'account_gate_busy'
    mock_record.assert_not_called()
    mock_retract.assert_not_called()
    mock_evidence.assert_not_called()


def test_dev_delete_cascade_skips_retraction_when_scope_empty(monkeypatch):
    _bind_attrs(monkeypatch, [(conversations_db, 'get_conversation', lambda uid, cid, **kw: {'id': cid})])
    mock_record = MagicMock()
    mock_retract = MagicMock()
    mock_evidence = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            (dev_routes.conversation_tombstones, 'record_deletion', mock_record),
            ('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext()),
            ('utils.conversations.deletion_batch_purge.deferred_batch_purges', lambda uid: nullcontext()),
            ('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock()),
            ('utils.other.storage.delete_privacy_conversation_audio', MagicMock()),
            ('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock()),
            ('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence),
            ('utils.memory.retraction_scope.retraction_can_be_skipped', lambda *a, **kw: True),
            (MemoryService, 'retract_conversation_memories', mock_retract),
            (dev_routes.vector_db, 'delete_vector', MagicMock()),
            (dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock()),
        ],
    )

    with _client() as client:
        resp = client.delete('/v1/dev/user/conversations/conv-1?cascade=true')

    assert resp.status_code == 200
    assert resp.json() == {'success': True}
    mock_record.assert_called_once_with(UID, 'conv-1')
    mock_retract.assert_not_called()
    mock_evidence.assert_called_once_with(UID, 'conv-1')

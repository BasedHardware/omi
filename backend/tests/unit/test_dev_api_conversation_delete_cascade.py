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
from google.api_core.exceptions import AlreadyExists
import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

from database import conversations as conversations_db
from database.conversation_tombstones import DeleteScope
from database.legal_holds import LegalHoldActive
from database.memory_app_key_grants import build_app_key_scope_grant_contract_state
import dependencies
from models.memories import MemoryCategory
from models.memory_apply import MemoryControlState
from routers import developer as dev_routes
from tests.unit.universal_memory_test_helpers import reset_universal_memory_fixture
from utils.memory import memory_service as memory_service_module
from utils.memory import read_resilience
from utils.memory.canonical_memory_adapter import (
    ConversationReplacementConflictError,
    extraction_memory_id,
    write_canonical_extraction_memory,
)
from utils.memory.memory_service import MemoryService
from utils.model_text import DisplayClock

UID = 'uid-dev-delete-cascade'
APP_ID = 'dev-app-1'
KEY_ID = 'dev-key-1'
FACT_A = 'Project Mercury meets on Tuesdays'
FACT_B = 'Project Neptune meets on Fridays'


class _Snapshot:
    def __init__(self, data=None, *, exists=True, doc_id=None, reference=None):
        self._data = data
        self.exists = bool(exists)
        self.id = doc_id
        self.reference = reference

    def to_dict(self):
        return self._data


class _FakeTransaction:
    def __init__(self, db):
        self._db = db
        self.ops = []
        self._read_only = False
        self._max_attempts = 1
        self._id = None

    def create(self, ref, data):
        if ref.path in self._db.docs:
            raise AlreadyExists(ref.path)
        self.ops.append(('create', ref.path, data))

    def set(self, ref, data, merge=False):
        self.ops.append(('merge' if merge else 'set', ref.path, data))

    def update(self, ref, data):
        self.ops.append(('update', ref.path, data))

    def delete(self, ref):
        self.ops.append(('delete', ref.path, None))

    def _clean_up(self):
        self._id = None

    def _begin(self, retry_id=None):
        self.ops = []
        self._id = retry_id or 'txn-1'

    def _commit(self):
        for kind, path, data in self.ops:
            if kind == 'create':
                if path in self._db.docs:
                    raise AlreadyExists(path)
                self._db.docs[path] = data
            elif kind == 'set':
                self._db.docs[path] = data
            elif kind == 'merge':
                existing = self._db.docs.get(path)
                if isinstance(existing, dict):
                    existing.update(data)
                else:
                    self._db.docs[path] = dict(data)
            elif kind == 'update':
                self._db.docs[path].update(data)
            elif kind == 'delete':
                self._db.docs.pop(path, None)

    def _rollback(self):
        self._id = None
        self.ops = []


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

    def create(self, data):
        if self.path in self._db.docs:
            raise AlreadyExists(self.path)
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

    def select(self, fields):
        return self

    def stream(self, **_kwargs):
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

    def get_all(self, refs, **_kwargs):
        return [ref.get() for ref in refs]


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


def _write_auth(*, scopes=None, app_id=APP_ID, key_id=KEY_ID):
    if scopes is None:
        scopes = ['conversations:write', 'memories:write']
    return dev_routes.ApiKeyAuth(uid=UID, scopes=list(scopes), app_id=app_id, key_id=key_id)


def _client(auth=None) -> TestClient:
    app = FastAPI()
    app.include_router(dev_routes.router)
    resolved = _write_auth() if auth is None else auth
    app.dependency_overrides[dev_routes.get_api_key_auth] = lambda: resolved
    return TestClient(app)


def _bind_attrs(monkeypatch, bindings):
    for entry in bindings:
        monkeypatch.setattr(*entry)


def _run_fake_txn(_client, body):
    txn = _FakeTransaction(_client)
    txn._begin()
    result = body(txn)
    txn._commit()
    return result


def _seed_two_conversations(monkeypatch, *, grant_write: bool = True, grant_present: bool = True):
    import database._client as db_client_module
    import utils.memory.atom_keyword_index as atom_keyword_index
    from utils.retrieval.tool_services import memories as memories_tool

    reset_universal_memory_fixture(monkeypatch)
    # test_action_item_source_answers_emulator.py runs the real look at the tasks.
    monkeypatch.setattr(dev_routes, 'cancel_unsourced_reminders', lambda *_args: None)
    monkeypatch.setattr(read_resilience, "_retry_allowance", read_resilience.RetryAllowance())
    rate_policies = []
    _bind_attrs(
        monkeypatch,
        [
            (atom_keyword_index, 'delete_atom_keyword_doc', lambda *_args, **_kwargs: True),
            (
                'utils.memory.canonical_memory_adapter.read_memory_v3_trusted_account_generation',
                lambda **_: SimpleNamespace(account_generation=1, head_commit_id='head0', read_error_reason=None),
            ),
            (
                dependencies,
                'check_api_key_rate_limit',
                lambda **kwargs: rate_policies.append(kwargs.get('policy_name')),
            ),
        ],
    )

    docs = {
        f'users/{UID}/memory_state/apply_control': MemoryControlState(
            uid=UID,
            head_commit_id='head0',
            account_generation=1,
            source_generation=1,
        ).model_dump(mode='json'),
        f'users/{UID}/conversations/conv-a': {'id': 'conv-a'},
        f'users/{UID}/conversations/conv-b': {'id': 'conv-b'},
    }
    if grant_present:
        docs[f'users/{UID}/memory_control/app_key_memory_grants'] = build_app_key_scope_grant_contract_state(
            consumer='developer_api',
            app_id=APP_ID,
            key_id=KEY_ID,
            scopes=['memories.write'],
            write=grant_write,
        )
    db = _FakeDb(docs)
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
            (dev_routes.conversation_tombstones, 'db', db),
            (dev_routes.conversation_tombstones, '_in_transaction', _run_fake_txn),
            ('database.from_segments_chunks.purge_chunks', lambda *a, **kw: None),
            ('database.batch_pipeline_purge.purge_batch_owner', lambda *a, **kw: None),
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

    def stored_active_facts() -> list[str]:
        prefix = f'users/{UID}/memory_items/'
        active = [
            data.get('content')
            for path, data in sorted(db.docs.items())
            if path.startswith(prefix) and data.get('status') == 'active'
        ]
        return [fact for fact in (FACT_A, FACT_B) if fact in active]

    def read_facts() -> list[str]:
        text = memories_tool.get_memories_text(UID, now=datetime(2026, 6, 2, tzinfo=timezone.utc))
        assert 'Error retrieving' not in text
        return [fact for fact in (FACT_A, FACT_B) if fact in text]

    return db, stored_active_facts, read_facts, rate_policies


@pytest.mark.parametrize('query', ['', '?cascade=false'])
def test_dev_delete_default_keeps_derived_memories(monkeypatch, query):
    db, stored_active_facts, read_facts, rate_policies = _seed_two_conversations(monkeypatch, grant_present=False)
    _bind_attrs(monkeypatch, [('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())])
    assert stored_active_facts() == [FACT_A, FACT_B]
    assert read_facts() == [FACT_A, FACT_B]

    conv_only_auth = _write_auth(scopes=['conversations:write'], app_id=None, key_id=None)
    with _client(conv_only_auth) as client:
        resp = client.delete(f'/v1/dev/user/conversations/conv-a{query}')

    assert resp.status_code == 200
    assert resp.json() == {'success': True}
    assert f'users/{UID}/deleted_conversations/conv-a' in db.docs
    assert f'users/{UID}/conversations/conv-a' not in db.docs
    assert f'users/{UID}/conversations/conv-b' in db.docs
    assert rate_policies == ['dev:conversations']
    # Non-cascade keeps the stored memory row; readers with #30002 source visibility still hide it.
    assert stored_active_facts() == [FACT_A, FACT_B]
    expected_visible = [FACT_B] if hasattr(memory_service_module, 'visible_records') else [FACT_A, FACT_B]
    assert read_facts() == expected_visible


@pytest.mark.parametrize('failure', ['delete_vector', 'delete_transcript_chunk_vectors'])
def test_dev_delete_search_failure_keeps_the_tombstoned_parent(monkeypatch, failure):
    db, *_ = _seed_two_conversations(monkeypatch)
    _bind_attrs(monkeypatch, [('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())])
    getattr(dev_routes.vector_db, failure).side_effect = TimeoutError()
    with _client() as client, pytest.raises(TimeoutError):
        client.delete('/v1/dev/user/conversations/conv-a')
    assert f'users/{UID}/deleted_conversations/conv-a' in db.docs
    assert f'users/{UID}/conversations/conv-a' in db.docs


def test_dev_delete_cascade_retracts_only_deleted_conversation_memory(monkeypatch):
    db, stored_active_facts, read_facts, rate_policies = _seed_two_conversations(monkeypatch)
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

    db.docs[f'users/{UID}/conversations/conv-a']['sync_merged_from'] = ['joined']

    def finish(uid, cid, sources):
        assert sources == {'conv-a', 'joined'}
        assert active_gate == [(UID, 'explicit_memory_deletion')]
        assert gate_events[-2] == ('exit', 'audio_conversation_deletion')
        assert f'users/{uid}/conversations/{cid}' in db.docs

    monkeypatch.setattr(MemoryService, 'retract_inactive_conversation_memories', staticmethod(finish))
    _bind_attrs(monkeypatch, [('database.legal_holds.destructive_operation_gate', track_gate)])
    assert stored_active_facts() == [FACT_A, FACT_B]

    with _client() as client:
        resp = client.delete('/v1/dev/user/conversations/conv-a?cascade=true')

    assert resp.status_code == 200
    assert resp.json() == {'success': True}
    assert f'users/{UID}/deleted_conversations/conv-a' in db.docs
    assert f'users/{UID}/conversations/conv-a' not in db.docs
    assert f'users/{UID}/conversations/conv-b' in db.docs
    assert stored_active_facts() == [FACT_B]
    assert read_facts() == [FACT_B]
    assert rate_policies == ['dev:conversations', 'dev:memories']
    assert gate_events == [
        ('enter', 'explicit_memory_deletion'),
        ('exit', 'explicit_memory_deletion'),
        ('enter', 'audio_conversation_deletion'),
        ('exit', 'audio_conversation_deletion'),
        ('enter', 'explicit_memory_deletion'),
        ('exit', 'explicit_memory_deletion'),
    ]


@pytest.mark.parametrize(
    ('scopes', 'app_id', 'key_id', 'grant_present', 'grant_write'),
    [
        (['conversations:write'], APP_ID, KEY_ID, True, True),
        (['conversations:write', 'memories:write'], None, KEY_ID, True, True),
        (['conversations:write', 'memories:write'], APP_ID, KEY_ID, False, False),
        (['conversations:write', 'memories:write'], APP_ID, KEY_ID, True, False),
    ],
)
def test_dev_delete_cascade_requires_developer_memory_write_authorization(
    monkeypatch, scopes, app_id, key_id, grant_present, grant_write
):
    db, stored_active_facts, _read_facts, _rate_policies = _seed_two_conversations(
        monkeypatch, grant_present=grant_present, grant_write=grant_write
    )
    mock_gate = MagicMock(side_effect=AssertionError('gate must not run before auth'))
    mock_audio = MagicMock()
    mock_frames = MagicMock()
    mock_evidence = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            ('database.legal_holds.destructive_operation_gate', mock_gate),
            ('utils.other.storage.delete_privacy_conversation_audio', mock_audio),
            ('utils.screen_frames.store.delete_conversation_screen_frames', mock_frames),
            ('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence),
        ],
    )

    auth = _write_auth(scopes=scopes, app_id=app_id, key_id=key_id)
    with _client(auth) as client:
        resp = client.delete('/v1/dev/user/conversations/conv-a?cascade=true')

    assert resp.status_code == 403
    assert f'users/{UID}/deleted_conversations/conv-a' not in db.docs
    assert f'users/{UID}/conversations/conv-a' in db.docs
    assert stored_active_facts() == [FACT_A, FACT_B]
    mock_gate.assert_not_called()
    mock_audio.assert_not_called()
    mock_frames.assert_not_called()
    mock_evidence.assert_not_called()


@pytest.mark.parametrize('cascade', [False, True])
def test_dev_delete_returns_409_when_target_becomes_merge_donor_before_tombstone(monkeypatch, cascade):
    db, stored_active_facts, _read_facts, _rate_policies = _seed_two_conversations(monkeypatch)
    _bind_attrs(monkeypatch, [('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())])

    def observe_then_merge(uid, cid, **kw):
        row = dict(db.docs[f'users/{uid}/conversations/{cid}'])
        db.docs[f'users/{uid}/conversations/{cid}']['sync_merged_into'] = 'conv-b'
        return row

    mock_audio = MagicMock()
    mock_frames = MagicMock()
    mock_evidence = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            (conversations_db, 'get_conversation', observe_then_merge),
            ('utils.other.storage.delete_privacy_conversation_audio', mock_audio),
            ('utils.screen_frames.store.delete_conversation_screen_frames', mock_frames),
            ('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence),
        ],
    )

    query = '?cascade=true' if cascade else '?cascade=false'
    with _client() as client:
        resp = client.delete(f'/v1/dev/user/conversations/conv-a{query}')

    assert resp.status_code == 409
    assert resp.json()['detail'] == 'Conversation changed during deletion; refresh and retry'
    assert f'users/{UID}/deleted_conversations/conv-a' not in db.docs
    assert stored_active_facts() == [FACT_A, FACT_B]
    mock_audio.assert_not_called()
    mock_frames.assert_not_called()
    mock_evidence.assert_not_called()


def test_dev_delete_cascade_hold_between_gates_and_retry_after_release(monkeypatch):
    db, stored_active_facts, read_facts, _rate_policies = _seed_two_conversations(monkeypatch)
    hold_audio = [True]

    @contextmanager
    def gate_with_hold(uid, *, kind='explicit_memory_deletion', **kwargs):
        if kind == 'audio_conversation_deletion' and hold_audio[0]:
            raise LegalHoldActive('hold placed between gates')
        yield 'tok'

    def visible_get_conversation(uid, cid, **kw):
        if f'users/{uid}/deleted_conversations/{cid}' in db.docs:
            return None
        return db.docs.get(f'users/{uid}/conversations/{cid}')

    mock_audio = MagicMock()
    mock_frames = MagicMock()
    mock_evidence = MagicMock(side_effect=lambda uid, cid: db.docs.pop(f'users/{uid}/conversations/{cid}', None))
    mock_vector = MagicMock()
    mock_chunk_vector = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            (conversations_db, 'get_conversation', visible_get_conversation),
            ('utils.conversations.wider_delete.adds', lambda *args: False),
            ('database.legal_holds.destructive_operation_gate', gate_with_hold),
            ('utils.other.storage.delete_privacy_conversation_audio', mock_audio),
            ('utils.screen_frames.store.delete_conversation_screen_frames', mock_frames),
            ('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence),
            (dev_routes.vector_db, 'delete_vector', mock_vector),
            (dev_routes.vector_db, 'delete_transcript_chunk_vectors', mock_chunk_vector),
        ],
    )

    with _client() as client:
        first = client.delete('/v1/dev/user/conversations/conv-a?cascade=true')

    assert first.status_code == 409
    assert first.json()['detail'] == 'account_gate_busy'
    assert 'memory_cascade' not in db.docs[f'users/{UID}/deleted_conversations/conv-a']
    assert stored_active_facts() == [FACT_B]
    assert f'users/{UID}/conversations/conv-a' in db.docs
    mock_audio.assert_not_called()
    mock_frames.assert_not_called()
    mock_evidence.assert_not_called()
    mock_vector.assert_not_called()
    mock_chunk_vector.assert_not_called()

    hold_audio[0] = False
    with _client() as client:
        retry = client.delete('/v1/dev/user/conversations/conv-a?cascade=true')

    assert retry.status_code == 200
    assert retry.json() == {'success': True}
    assert f'users/{UID}/conversations/conv-a' not in db.docs
    assert f'users/{UID}/conversations/conv-b' in db.docs
    assert stored_active_facts() == [FACT_B]
    assert read_facts() == [FACT_B]
    mock_audio.assert_called_once()
    mock_frames.assert_called_once_with(UID, 'conv-a')
    mock_evidence.assert_called_once_with(UID, 'conv-a')
    mock_vector.assert_called_once_with(UID, 'conv-a')
    mock_chunk_vector.assert_called_once_with(UID, 'conv-a', raise_on_failure=True)


def test_dev_delete_cascade_conflict_returns_503_before_media_or_doc_delete(monkeypatch):
    import database._client as db_client_module

    db = _FakeDb(
        {
            f'users/{UID}/memory_control/app_key_memory_grants': build_app_key_scope_grant_contract_state(
                consumer='developer_api',
                app_id=APP_ID,
                key_id=KEY_ID,
                scopes=['memories.write'],
                write=True,
            ),
        }
    )
    mock_retract = MagicMock(side_effect=ConversationReplacementConflictError('cas conflict'))
    mock_record = MagicMock(return_value=frozenset({'conv-1', 'joined'}))
    mock_audio = MagicMock()
    mock_frames = MagicMock()
    mock_evidence = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            (db_client_module, 'db', db),
            (dependencies, 'check_api_key_rate_limit', lambda **_kw: None),
            (conversations_db, 'get_conversation', lambda uid, cid, **kw: {'id': cid}),
            (dev_routes.conversation_tombstones, 'record_deletion', mock_record),
            ('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext()),
            ('utils.conversations.deletion_batch_purge.deferred_batch_purges', lambda uid: nullcontext()),
            ('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock()),
            ('utils.memory.retraction_scope.retraction_can_be_skipped', lambda *a, **kw: False),
            (MemoryService, 'retract_conversation_memories', mock_retract),
            ('utils.other.storage.delete_privacy_conversation_audio', mock_audio),
            ('utils.screen_frames.store.delete_conversation_screen_frames', mock_frames),
            ('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence),
        ],
    )

    with _client() as client:
        resp = client.delete('/v1/dev/user/conversations/conv-1?cascade=true')

    assert resp.status_code == 503
    assert resp.json()['detail'] == 'Conversation memory retraction is busy, please retry'
    mock_record.assert_called_once_with(
        UID, 'conv-1', expected_exists=True, seen_open=False, owes=DeleteScope.WITH_MEMORIES
    )
    mock_retract.assert_called_once_with(UID, 'conv-1')
    mock_audio.assert_not_called()
    mock_frames.assert_not_called()
    mock_evidence.assert_not_called()


def test_dev_delete_cascade_legal_hold_returns_409_without_tombstone_or_retraction(monkeypatch):
    import database._client as db_client_module

    @contextmanager
    def held_gate(*args, **kwargs):
        raise LegalHoldActive('active hold')
        yield

    db = _FakeDb(
        {
            f'users/{UID}/memory_control/app_key_memory_grants': build_app_key_scope_grant_contract_state(
                consumer='developer_api',
                app_id=APP_ID,
                key_id=KEY_ID,
                scopes=['memories.write'],
                write=True,
            ),
        }
    )
    mock_record = MagicMock()
    mock_retract = MagicMock()
    mock_evidence = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            (db_client_module, 'db', db),
            (dependencies, 'check_api_key_rate_limit', lambda **_kw: None),
            (conversations_db, 'get_conversation', lambda uid, cid, **kw: {'id': cid}),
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
    monkeypatch.setattr(dev_routes, 'cancel_unsourced_reminders', lambda *_args: None)
    import database._client as db_client_module

    db = _FakeDb(
        {
            f'users/{UID}/memory_control/app_key_memory_grants': build_app_key_scope_grant_contract_state(
                consumer='developer_api',
                app_id=APP_ID,
                key_id=KEY_ID,
                scopes=['memories.write'],
                write=True,
            ),
        }
    )
    mock_record = MagicMock()
    mock_retract = MagicMock()
    mock_evidence = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            (db_client_module, 'db', db),
            (dependencies, 'check_api_key_rate_limit', lambda **_kw: None),
            (conversations_db, 'get_conversation', lambda uid, cid, **kw: {'id': cid}),
            (dev_routes.conversation_tombstones, 'record_deletion', mock_record),
            ('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext()),
            ('utils.conversations.deletion_batch_purge.deferred_batch_purges', lambda uid: nullcontext()),
            ('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock()),
            ('utils.other.storage.delete_privacy_conversation_audio', MagicMock()),
            ('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock()),
            ('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence),
            ('utils.memory.retraction_scope.retraction_can_be_skipped', lambda *a, **kw: True),
            (MemoryService, 'retract_inactive_conversation_memories', MagicMock()),
            (MemoryService, 'retract_conversation_memories', mock_retract),
            (dev_routes.vector_db, 'delete_vector', MagicMock()),
            (dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock()),
        ],
    )

    with _client() as client:
        resp = client.delete('/v1/dev/user/conversations/conv-1?cascade=true')

    assert resp.status_code == 200
    assert resp.json() == {'success': True}
    mock_record.assert_called_once_with(
        UID, 'conv-1', expected_exists=True, seen_open=False, owes=DeleteScope.WITH_MEMORIES
    )
    mock_retract.assert_not_called()
    mock_evidence.assert_called_once_with(UID, 'conv-1')

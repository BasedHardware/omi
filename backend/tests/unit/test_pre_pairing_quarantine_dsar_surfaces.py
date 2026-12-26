"""Regression tests for pre-pairing quarantine exclusion on memories, action items, and DSAR exports."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from database import action_items as action_items_db
from database import memory_list_index
from models.memories import MemoryCategory, MemoryDB
from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
from models.pre_pairing_quarantine import QUARANTINE_FIELD
from models.product_memory import (
    MemoryAccessPolicy,
    MemoryItem,
    MemoryItemStatus,
    MemoryTier,
    ProcessingState,
    is_default_access_eligible,
)
from services.users import data_export
from utils.conversations import pre_pairing_quarantine
from utils.memory.memory_service import HistoricalMemoryAdapter, HistoricalMemoryRecord, MemoryLocator, MemoryService


class _Snap:
    def __init__(self, doc_id: str, data: dict | None, path: str | None = None):
        self.id = doc_id
        self._data = dict(data) if data is not None else None
        self.exists = data is not None
        self.reference = SimpleNamespace(path=path or f'doc/{doc_id}', id=doc_id)

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _DocRef:
    def __init__(
        self,
        store: dict[str, dict],
        doc_id: str,
        subcollections: dict[str, dict[str, dict]] | None = None,
        path: str | None = None,
    ):
        self._store = store
        self.id = doc_id
        self.path = path or f'doc/{doc_id}'
        self._subcollections = subcollections if subcollections is not None else {}

    def collection(self, name: str):
        return _CollRef(self._subcollections.setdefault(name, {}), name=name, prefix=f'{self.path}/{name}')

    def get(self, transaction=None, field_paths=None, timeout=None, retry=None):
        return _Snap(self.id, self._store.get(self.id), path=self.path)


class _CollRef:
    def __init__(self, store: dict[str, dict], name: str, prefix: str | None = None):
        self._store = store
        self.id = name
        self._prefix = prefix or name
        self._limit: int | None = None

    def document(self, doc_id: str):
        return _DocRef(self._store, doc_id, path=f'{self._prefix}/{doc_id}')

    def where(self, *args, **kwargs):
        return self

    def select(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, n: int):
        clone = _CollRef(self._store, self.id, prefix=self._prefix)
        clone._limit = n
        return clone

    def stream(self, transaction=None):
        items = list(self._store.items())
        if self._limit is not None:
            items = items[: self._limit]
        return [_Snap(doc_id, data, path=f'{self._prefix}/{doc_id}') for doc_id, data in items]


class _FakeDb:
    def __init__(self, users: dict[str, dict] | None = None, subs: dict[str, dict[str, dict[str, dict]]] | None = None):
        self.users = dict(users or {})
        self.subs = subs or {}

    def collection(self, name: str):
        outer = self
        if name != 'users':
            return _CollRef({}, name, prefix=name)

        class _Users:
            def document(self, uid: str):
                user_subs = outer.subs.setdefault(uid, {})

                class _UserDoc(_DocRef):
                    def collection(self, sub_name: str):
                        return _CollRef(
                            user_subs.setdefault(sub_name, {}),
                            sub_name,
                            prefix=f'users/{uid}/{sub_name}',
                        )

                return _UserDoc(outer.users, uid, user_subs, path=f'users/{uid}')

        return _Users()

    def get_all(self, refs, field_paths=None):
        return [ref.get() for ref in refs]


def test_memories_action_items_and_dsar_export_exclude_quarantined_and_suppressed(monkeypatch):
    # Memory visibility + product_memory
    assert memory_list_index.memory_passes_list_visibility({QUARANTINE_FIELD: True}, include_invalidated=True) is False
    assert memory_list_index.memory_passes_list_visibility({'hidden': True}, include_invalidated=True) is False
    assert memory_list_index.memory_passes_list_visibility({'suppressed': True}, include_invalidated=True) is False
    assert memory_list_index.memory_passes_list_visibility({'id': 'ok'}, include_invalidated=False) is True

    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    policy = MemoryAccessPolicy.for_omi_chat(archive_capability=True)

    def _item(memory_id: str, **overrides) -> MemoryItem:
        evidence = MemoryEvidence(
            evidence_id=f'ev-{memory_id}',
            source_type='conversation',
            source_id=f'conv-{memory_id}',
            source_version='v1',
            artifact_preservation=ArtifactPreservationState.preserved,
        )
        base = dict(
            memory_id=memory_id,
            uid='owner-synth',
            version=1,
            content=f'content-{memory_id}',
            evidence=[evidence],
            captured_at=now,
            updated_at=now,
            status=MemoryItemStatus.active,
            source_state=SourceState.active,
            processing_state=ProcessingState.processed,
            tier=MemoryTier.short_term,
            expires_at=now + timedelta(days=2),
            sensitivity_labels=[],
            visibility='private',
            user_asserted=False,
            ledger_commit_id=f'commit-{memory_id}',
            ledger_sequence=1,
            content_hash=f'hash-{memory_id}',
            kind='fact',
            subject_scope='primary_user',
            valid_from=now,
            intent_backed=True,
            write_reason='agent_reusable_conclusion',
        )
        base.update(overrides)
        return MemoryItem(**base)

    q_item = _item('m-q', content='secret pre-pairing phrase', promotion={QUARANTINE_FIELD: True})
    assert is_default_access_eligible(q_item, policy, now=now).allowed is False

    hidden_ledger_item = _item(
        'm-ledger-hidden',
        content='merged duplicate',
        status=MemoryItemStatus.hidden,
        tier=MemoryTier.long_term,
        ledger_schema_version='knowledge_ledger.v1',
        canonical_memory_id='m-ok',
    )
    suppressed_item = _item('m-suppressed', promotion={'suppressed': True})
    ok_item = _item('m-ok', content='real user memory', tier=MemoryTier.long_term)
    monkeypatch.setattr(
        'utils.memory.memory_service.iter_authoritative_product_memory_items',
        lambda **_kw: iter([q_item, suppressed_item, hidden_ledger_item, ok_item]),
    )
    svc = MemoryService(db_client=MagicMock())
    assert (
        HistoricalMemoryAdapter._adapt(
            'owner-synth',
            {
                'id': 'm-hist-raw-q',
                'content': 'hist',
                'category': 'interesting',
                'created_at': now,
                'updated_at': now,
                QUARANTINE_FIELD: True,
            },
        )
        is None
    )
    q_hist = MemoryDB(
        id='m-hist-q',
        uid='owner-synth',
        content='hist',
        category=MemoryCategory.interesting,
        created_at=now,
        updated_at=now,
    )
    object.__setattr__(q_hist, QUARANTINE_FIELD, True)
    svc.history.iter_all_live = MagicMock(
        return_value=iter(
            [HistoricalMemoryRecord(memory=q_hist, locator=MemoryLocator('owner-synth', 'legacy', 'm-hist-q'))]
        )
    )
    svc.canonical_statuses = MagicMock(return_value={})
    exported_mem_ids = [m.id for m in svc.iter_portability_export_memories('owner-synth')]
    assert exported_mem_ids == ['m-ledger-hidden', 'm-ok']

    # Action items DB filters
    ai_db = _FakeDb(
        subs={
            'owner-synth': {
                'action_items': {
                    'ai-q': {'id': 'ai-q', 'description': 'q', QUARANTINE_FIELD: True},
                    'ai-s': {'id': 'ai-s', 'description': 's', 'suppressed': True},
                    'ai-ok': {'id': 'ai-ok', 'description': 'ok'},
                }
            }
        }
    )
    monkeypatch.setattr(action_items_db, 'db', ai_db)
    assert action_items_db.get_action_item('owner-synth', 'ai-q') is None
    assert [i['id'] for i in action_items_db.get_action_items_by_ids('owner-synth', ['ai-q', 'ai-s', 'ai-ok'])] == [
        'ai-ok'
    ]
    assert [i['id'] for i in action_items_db.iter_all_action_items('owner-synth', firestore_client=ai_db)] == ['ai-ok']

    # DSAR export: excludes non-V3 untrusted bss_* predating first_pairing_seen_at + quarantined review/sweep/photos
    seen_at = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    export_db = _FakeDb(
        users={'owner-synth': {'created_at': seen_at - timedelta(days=5), 'first_pairing_seen_at': seen_at}}
    )
    monkeypatch.setattr(pre_pairing_quarantine, 'get_firestore_client', lambda: export_db)
    monkeypatch.setattr(data_export, 'get_user_profile', lambda uid: {'uid': uid})
    monkeypatch.setattr(data_export, 'get_people', lambda uid, include_dismissed=True: [])
    monkeypatch.setattr(data_export, 'export_plugin_user_state', lambda uid: {})
    monkeypatch.setattr(data_export, 'iter_all_action_items', lambda uid: iter(()))
    monkeypatch.setattr(data_export.chat_db, 'iter_all_messages', lambda uid: iter(()))
    monkeypatch.setattr(
        data_export.conversations_db,
        'iter_all_conversation_photos',
        lambda uid: iter([('bss_pre', {'id': 'p1', 'storage_id': 's1'})]),
    )
    monkeypatch.setattr(
        data_export.conversations_db,
        'iter_all_conversations',
        lambda uid, include_discarded=True, include_recordings=True, on_read=None: iter(
            [
                {
                    'id': 'bss_pre',
                    'capture_time_trust': 'untrusted',
                    'started_at': seen_at - timedelta(hours=2),
                    'finished_at': seen_at - timedelta(hours=1, minutes=50),
                },
                {
                    'id': 'bss_post',
                    'capture_time_trust': 'untrusted',
                    'started_at': seen_at + timedelta(minutes=5),
                    'finished_at': seen_at + timedelta(minutes=10),
                },
            ]
        ),
    )
    monkeypatch.setattr(
        data_export,
        '_iter_user_subcollection',
        lambda uid, coll, *, marker_after=None: iter(
            [{'id': f'{coll}-q', QUARANTINE_FIELD: True}, {'id': f'{coll}-ok'}]
        ),
    )
    monkeypatch.setattr(data_export, '_iter_user_nested_subcollection', lambda uid, p, c: iter(()))
    monkeypatch.setattr(data_export, '_list_user_collections', lambda _uid: [])
    monkeypatch.setattr(data_export, '_iter_user_child_collections', lambda *_args, **_kwargs: iter(()))
    monkeypatch.setattr(
        MemoryService, 'iter_portability_export_memories', lambda self, uid, include_archive=True: iter(())
    )

    archive = json.loads(''.join(data_export.iter_user_data_export('owner-synth')))
    assert [c['id'] for c in archive['conversations']] == ['bss_post']
    assert 'conversation_photo_manifest' not in archive
    assert [r['id'] for r in archive['memory_review_data']['memory_review_queue']] == ['memory_review_queue-ok']
    assert [r['id'] for r in archive['task_data']['daily_memory_sweep_sources']] == ['daily_memory_sweep_sources-ok']

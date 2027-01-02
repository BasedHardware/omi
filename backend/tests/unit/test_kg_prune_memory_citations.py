"""Tests for KG citation pruning and dangling-edge cleanup."""

from __future__ import annotations

import os
import sys
from google.api_core.exceptions import FailedPrecondition

import pytest

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)


from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
)


def _path(value: str) -> tuple[str, ...]:
    return tuple(value.split('/'))


class _DocRef(StrictFirestoreDocument):
    def collection(self, name):
        return _CollectionRef(self._database, (*self.path, name))

    def get(self, *, transaction):
        self._database.transaction_reads += 1
        return super().get(transaction=transaction)


class _StreamDoc(StrictFirestoreSnapshot):
    def __init__(self, db, path):
        super().__init__(db.rows.get(path))
        self.reference = _DocRef(db, path)
        self._db = db
        self._path = path

    def to_dict(self):
        row = super().to_dict()
        if self._db.after_snapshot is not None:
            self._db.after_snapshot('/'.join(self._path))
        return row


class _CollectionRef:
    """Discovery-only query seam; every transaction uses StrictFirestore."""

    def __init__(self, db, path):
        self._db = db
        self.path = path

    def document(self, doc_id):
        return _DocRef(self._db, (*self.path, doc_id))

    def select(self, fields):
        self._db.masks.append((self.path[-1], fields))
        return self

    def where(self, *, filter):
        return _Query(self._db, self.path, filter)

    def stream(self):
        for path in sorted(self._db.rows):
            if path[:-1] == self.path:
                self._db.reads += 1
                yield _StreamDoc(self._db, path)


class _Query(_CollectionRef):
    def __init__(self, db, path, filter):
        super().__init__(db, path)
        self.filter = filter

    def stream(self):
        self._db.query_count += 1
        if self._db.fail_query_at == self._db.query_count:
            raise FailedPrecondition('query requires an index')
        assert self.filter.field_path == 'memory_ids'
        assert self.filter.op_string == 'array_contains_any'
        assert len(self.filter.value) <= 30
        for path, row in sorted(self._db.rows.items()):
            if path[:-1] == self.path and set(row.get('memory_ids') or []).intersection(self.filter.value):
                self._db.reads += 1
                yield _StreamDoc(self._db, path)


class _KgFakeDb(StrictFirestore):
    def __init__(self, rows=None):
        super().__init__(rows, require_begun=True)
        self.reads = 0
        self.transaction_reads = 0
        self.query_count = 0
        self.masks = []
        self.fail_query_at = None
        self.after_snapshot = None

    def collection(self, name):
        return _CollectionRef(self, (name,))


@pytest.fixture
def kg_module(monkeypatch):
    from database import knowledge_graph

    monkeypatch.delenv('OMI_KG_PRUNE_ENABLED', raising=False)
    return knowledge_graph, _KgFakeDb()


def test_kill_switch_pauses_the_prune_without_reading(kg_module, monkeypatch):
    kg_mod, fake_db = kg_module
    monkeypatch.setenv('OMI_KG_PRUNE_ENABLED', 'false')
    uid = 'uid-kg-paused'
    node_path = f'users/{uid}/knowledge_nodes/node_a'
    fake_db.rows[_path(node_path)] = {'id': 'node_a', 'label': 'Entity A', 'memory_ids': ['mem_old']}

    assert kg_mod.prune_memory_citations_from_kg(uid, ['mem_old'], db_client=fake_db) == 0
    assert fake_db.reads == 0 and fake_db.query_count == 0
    assert _path(node_path) in fake_db.rows


def test_prune_memory_citations_removes_dangling_edges_when_node_deleted(kg_module):
    kg_mod, fake_db = kg_module
    uid = "uid-kg-prune"
    node_path = f"users/{uid}/knowledge_nodes/node_a"
    edge_path = f"users/{uid}/knowledge_edges/edge_ab"
    fake_db.rows.update(
        {
            _path(node_path): {
                "id": "node_a",
                "label": "Entity A",
                "memory_ids": ["mem_old"],
            },
            _path(edge_path): {
                "id": "edge_ab",
                "source_id": "node_a",
                "target_id": "node_b",
                "label": "related_to",
                "memory_ids": ["mem_old", "mem_other"],
            },
        }
    )

    pruned = kg_mod.prune_memory_citations_from_kg(uid, ["mem_old"], db_client=fake_db)

    assert _path(node_path) not in fake_db.rows
    assert _path(edge_path) not in fake_db.rows
    assert pruned >= 2


@pytest.mark.parametrize('kind', ['knowledge_nodes', 'knowledge_edges'])
@pytest.mark.parametrize('account_erased', [True, False])
def test_prune_rechecks_old_snapshot_before_mutating(kind, account_erased, kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg-race'
    prefix = f'users/{uid}'
    path = f'{prefix}/{kind}/candidate'
    store.rows[_path(f'{prefix}/knowledge_nodes/source')] = {'id': 'source', 'memory_ids': ['keep']}
    store.rows[_path(f'{prefix}/knowledge_nodes/target')] = {'id': 'target', 'memory_ids': ['keep']}
    original = {
        'id': 'candidate',
        'label': 'Original label',
        'memory_ids': ['old', 'keep'],
        **({'source_id': 'source', 'target_id': 'target'} if kind == 'knowledge_edges' else {}),
    }
    store.rows[_path(path)] = original

    def interleave(candidate_path):
        if candidate_path != path:
            return
        store.after_snapshot = None
        if account_erased:
            store.rows.clear()
            store.rows[_path(f'account_deletions/{uid}')] = {'wipe_status': 'completed'}
        else:
            store.rows[_path(path)] = {**original, 'label': 'New label', 'memory_ids': ['old', 'keep', 'new']}

    store.after_snapshot = interleave
    pruned = kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=store)

    if account_erased:
        assert _path(path) not in store.rows
        assert pruned == 0
    else:
        assert store.rows[_path(path)]['memory_ids'] == ['keep', 'new']
        assert store.rows[_path(path)]['label'] == 'New label'
        assert pruned == 1


def test_prune_preserves_citations_during_deletion_grace(kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg-grace'
    path = f'users/{uid}/knowledge_nodes/candidate'
    store.rows[_path(f'account_deletions/{uid}')] = {'wipe_status': 'pending_deletion'}
    store.rows[_path(path)] = {'memory_ids': ['old', 'keep']}

    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=store) == 0
    assert store.rows[_path(path)]['memory_ids'] == ['old', 'keep']


def test_prune_keeps_apparently_orphaned_edge_after_new_reference(kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg-relinked'
    prefix = f'users/{uid}'
    path = f'{prefix}/knowledge_edges/edge'
    for node_id in ['source', 'target']:
        store.rows[_path(f'{prefix}/knowledge_nodes/{node_id}')] = {'memory_ids': ['keep']}
    row = {'source_id': 'missing', 'target_id': 'target', 'memory_ids': ['keep']}
    store.rows[_path(path)] = row

    def relink(candidate_path):
        if candidate_path == path:
            store.after_snapshot = None
            store.rows[_path(path)] = {**row, 'source_id': 'source'}

    store.after_snapshot = relink
    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=store) == 0
    assert store.rows[_path(path)] == {**row, 'source_id': 'source'}


def test_reverse_index_reduces_reads_and_preserves_global_orphan_cleanup(kg_module, monkeypatch):
    kg_mod, indexed = kg_module
    uid = 'synthetic-kg'
    prefix = f'users/{uid}'
    indexed.rows.update(
        {_path(f'{prefix}/knowledge_nodes/node-{i}'): {'id': f'node-{i}', 'memory_ids': ['keep']} for i in range(100)}
    )
    indexed.rows[_path(f'{prefix}/knowledge_nodes/removed')] = {'id': 'removed', 'memory_ids': ['old']}
    indexed.rows[_path(f'{prefix}/knowledge_nodes/partial')] = {'id': 'partial', 'memory_ids': ['old', 'keep']}
    indexed.rows[_path(f'{prefix}/knowledge_edges/incident')] = {
        'source_id': 'removed',
        'target_id': 'node-1',
        'memory_ids': ['keep'],
    }
    indexed.rows[_path(f'{prefix}/knowledge_edges/unrelated-orphan')] = {
        'source_id': 'never-existed',
        'target_id': 'node-1',
        'memory_ids': ['keep'],
    }
    indexed.rows[_path(f'{prefix}/knowledge_edges/survives')] = {
        'source_id': 'node-1',
        'target_id': 'node-2',
        'memory_ids': ['keep', 'old'],
    }
    legacy = _KgFakeDb({path: dict(row) for path, row in indexed.rows.items()})
    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=indexed) == 5
    monkeypatch.setenv('FSR_KG_CITATION_INDEX', 'off')
    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=legacy) == 5
    # updated_at is intentionally current in each call.
    for store in (indexed, legacy):
        for row in store.rows.values():
            row.pop('updated_at', None)
    assert (
        indexed.masks
        == legacy.masks
        == [
            ('knowledge_nodes', ['memory_ids']),
            ('knowledge_nodes', []),
            ('knowledge_edges', ['source_id', 'target_id', 'memory_ids']),
        ]
    )
    assert indexed.rows == legacy.rows
    assert indexed.reads == 106
    assert legacy.reads == 206
    assert indexed.transaction_reads == legacy.transaction_reads == 14


def test_bulk_citations_retain_legacy_scan_without_read_amplification(kg_module, monkeypatch):
    kg_mod, store = kg_module
    uid = 'synthetic-kg'
    prefix = f'users/{uid}/knowledge_nodes'
    path = f'{prefix}/node'
    ids = [f'memory-{i:02d}' for i in range(65)]
    store.rows[_path(path)] = {'id': 'node', 'memory_ids': ids + ['keep']}
    store.rows[_path(f'{prefix}/unrelated')] = {'id': 'unrelated', 'memory_ids': ['keep']}
    legacy = _KgFakeDb({path: dict(row) for path, row in store.rows.items()})
    assert kg_mod.prune_memory_citations_from_kg(uid, ids, db_client=store) == 1
    monkeypatch.setenv('FSR_KG_CITATION_INDEX', 'off')
    assert kg_mod.prune_memory_citations_from_kg(uid, ids, db_client=legacy) == 1
    for db in (store, legacy):
        for row in db.rows.values():
            row.pop('updated_at', None)
    assert store.rows == legacy.rows
    assert store.query_count == 0
    assert store.reads == legacy.reads == 4
    assert store.transaction_reads == legacy.transaction_reads == 2


def test_thirty_distinct_citations_use_one_query_even_with_duplicate_inputs(kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg'
    path = f'users/{uid}/knowledge_nodes/node'
    ids = [f'memory-{i:02d}' for i in range(30)]
    store.rows[_path(path)] = {'id': 'node', 'memory_ids': ids + ['keep']}
    assert kg_mod.prune_memory_citations_from_kg(uid, ids + ids, db_client=store) == 1
    assert store.query_count == 1
    assert store.rows[_path(path)]['memory_ids'] == ['keep']


def test_missing_native_index_falls_back_before_writes(kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg'
    path = f'users/{uid}/knowledge_nodes/node'
    store.rows[_path(path)] = {'id': 'node', 'memory_ids': ['old']}
    store.fail_query_at = 1
    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=store) == 1
    assert store.query_count == 1
    assert _path(path) not in store.rows
    assert store.masks[:2] == [('knowledge_nodes', ['memory_ids'])] * 2


@pytest.mark.parametrize('memory_id', ['a' * 1501, '\u00e9' * 751])
def test_oversized_citation_id_retains_legacy_pruning_without_index_truncation(kg_module, memory_id):
    kg_mod, store = kg_module
    uid = 'synthetic-kg'
    path = f'users/{uid}/knowledge_nodes/node'
    store.rows[_path(path)] = {'id': 'node', 'memory_ids': [memory_id, 'keep']}
    assert kg_mod.prune_memory_citations_from_kg(uid, [memory_id], db_client=store) == 1
    assert store.query_count == 0
    assert store.rows[_path(path)]['memory_ids'] == ['keep']


@pytest.mark.parametrize('held', [False, True])
def test_citation_cleanup_checks_the_hold_and_gate_inside_the_transaction(kg_module, monkeypatch, held):
    from database import legal_holds

    kg, store = kg_module
    uid = 'test-owner'
    node = ('users', uid, 'knowledge_nodes', 'n')
    store.rows[node] = {'id': 'n', 'memory_ids': ['old']}
    monkeypatch.setattr(legal_holds, 'destructive_gate_active', lambda *a, **kw: True)
    monkeypatch.setattr(legal_holds, 'current_destructive_operation_token', lambda *a, **kw: 'lost')
    if held:
        store.rows[('legal_holds', uid)] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
    with pytest.raises(legal_holds.LegalHoldActive if held else legal_holds.LegalHoldAuthorityUnavailable):
        kg.prune_memory_citations_from_kg(uid, ['old'], db_client=store)
    assert store.rows[node]['memory_ids'] == ['old']

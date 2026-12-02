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


class _DocRef:
    def __init__(self, db, path: str):
        self._db = db
        self.path = path
        self.id = path.rsplit("/", 1)[-1]

    def set(self, data, merge=False):
        if merge and self.path in self._db.docs:
            self._db.docs[self.path] = {**self._db.docs[self.path], **data}
        else:
            self._db.docs[self.path] = data

    def delete(self):
        self._db.docs.pop(self.path, None)

    def collection(self, name: str):
        return _CollectionRef(self._db, f"{self.path}/{name}")

    def get(self, *, transaction):
        assert transaction is not None
        self._db.transaction_reads += 1
        return _StreamDoc(self._db, self.path)


class _StreamDoc:
    def __init__(self, db, path: str):
        self.id = path.rsplit("/", 1)[-1]
        self._db = db
        self._path = path
        self.reference = _DocRef(db, path)
        self.exists = path in db.docs

    def to_dict(self):
        row = self._db.docs.get(self._path)
        if self._db.after_snapshot is not None:
            self._db.after_snapshot(self._path)
        return row


class _CollectionRef:
    def __init__(self, db, path: str):
        self._db = db
        self.path = path

    def document(self, doc_id: str):
        return _DocRef(self._db, f"{self.path}/{doc_id}")

    def where(self, *, filter):
        return _Query(self._db, self.path, filter)

    def stream(self):
        prefix = f"{self.path}/"
        depth = self.path.count("/")
        for path in sorted(self._db.docs):
            if not path.startswith(prefix):
                continue
            if path.count("/") != depth + 1:
                continue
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
        for path, row in sorted(self._db.docs.items()):
            if path.startswith(self.path + '/') and path.count('/') == self.path.count('/') + 1:
                if set(row.get('memory_ids') or []).intersection(self.filter.value):
                    self._db.reads += 1
                    yield _StreamDoc(self._db, path)


class _Transaction:
    _max_attempts = 1
    _read_only = False

    def __init__(self):
        self._clean_up()

    def _begin(self, retry_id=None):
        self._id = retry_id or b'kg-test'

    def update(self, ref, patch):
        self._writes.append(lambda: ref.set(patch, merge=True))

    def delete(self, ref):
        self._writes.append(ref.delete)

    def _commit(self):
        for write in self._writes:
            write()

    def _rollback(self):
        self._clean_up()

    def _clean_up(self):
        self._writes = []
        self._id = None


class _KgFakeDb:
    def __init__(self, docs=None):
        self.docs = dict(docs or {})
        self.reads = 0
        self.transaction_reads = 0
        self.query_count = 0
        self.fail_query_at = None
        self.after_snapshot = None

    def collection(self, name: str):
        return _CollectionRef(self, name)

    def transaction(self):
        return _Transaction()


@pytest.fixture
def kg_module():
    from database import knowledge_graph

    return knowledge_graph, _KgFakeDb()


def test_prune_memory_citations_removes_dangling_edges_when_node_deleted(kg_module):
    kg_mod, fake_db = kg_module
    uid = "uid-kg-prune"
    node_path = f"users/{uid}/knowledge_nodes/node_a"
    edge_path = f"users/{uid}/knowledge_edges/edge_ab"
    fake_db.docs.update(
        {
            node_path: {
                "id": "node_a",
                "label": "Entity A",
                "memory_ids": ["mem_old"],
            },
            edge_path: {
                "id": "edge_ab",
                "source_id": "node_a",
                "target_id": "node_b",
                "label": "related_to",
                "memory_ids": ["mem_old", "mem_other"],
            },
        }
    )

    pruned = kg_mod.prune_memory_citations_from_kg(uid, ["mem_old"], db_client=fake_db)

    assert node_path not in fake_db.docs
    assert edge_path not in fake_db.docs
    assert pruned >= 2


@pytest.mark.parametrize('kind', ['knowledge_nodes', 'knowledge_edges'])
@pytest.mark.parametrize('account_erased', [True, False])
def test_prune_rechecks_old_snapshot_before_mutating(kind, account_erased, kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg-race'
    prefix = f'users/{uid}'
    path = f'{prefix}/{kind}/candidate'
    store.docs[f'{prefix}/knowledge_nodes/source'] = {'id': 'source', 'memory_ids': ['keep']}
    store.docs[f'{prefix}/knowledge_nodes/target'] = {'id': 'target', 'memory_ids': ['keep']}
    original = {
        'id': 'candidate',
        'label': 'Original label',
        'memory_ids': ['old', 'keep'],
        **({'source_id': 'source', 'target_id': 'target'} if kind == 'knowledge_edges' else {}),
    }
    store.docs[path] = original

    def interleave(candidate_path):
        if candidate_path != path:
            return
        store.after_snapshot = None
        if account_erased:
            store.docs.clear()
            store.docs[f'account_deletions/{uid}'] = {'wipe_status': 'completed'}
        else:
            store.docs[path] = {**original, 'label': 'New label', 'memory_ids': ['old', 'keep', 'new']}

    store.after_snapshot = interleave
    pruned = kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=store)

    if account_erased:
        assert path not in store.docs
        assert pruned == 0
    else:
        assert store.docs[path]['memory_ids'] == ['keep', 'new']
        assert store.docs[path]['label'] == 'New label'
        assert pruned == 1


def test_prune_preserves_citations_during_deletion_grace(kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg-grace'
    path = f'users/{uid}/knowledge_nodes/candidate'
    store.docs[f'account_deletions/{uid}'] = {'wipe_status': 'pending_deletion'}
    store.docs[path] = {'memory_ids': ['old', 'keep']}

    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=store) == 0
    assert store.docs[path]['memory_ids'] == ['old', 'keep']


def test_prune_keeps_apparently_orphaned_edge_after_new_reference(kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg-relinked'
    prefix = f'users/{uid}'
    path = f'{prefix}/knowledge_edges/edge'
    for node_id in ['source', 'target']:
        store.docs[f'{prefix}/knowledge_nodes/{node_id}'] = {'memory_ids': ['keep']}
    row = {'source_id': 'missing', 'target_id': 'target', 'memory_ids': ['keep']}
    store.docs[path] = row

    def relink(candidate_path):
        if candidate_path == path:
            store.after_snapshot = None
            store.docs[path] = {**row, 'source_id': 'source'}

    store.after_snapshot = relink
    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=store) == 0
    assert store.docs[path] == {**row, 'source_id': 'source'}


def test_reverse_index_reduces_reads_and_preserves_global_orphan_cleanup(kg_module, monkeypatch):
    kg_mod, indexed = kg_module
    uid = 'synthetic-kg'
    prefix = f'users/{uid}'
    indexed.docs.update(
        {f'{prefix}/knowledge_nodes/node-{i}': {'id': f'node-{i}', 'memory_ids': ['keep']} for i in range(100)}
    )
    indexed.docs[f'{prefix}/knowledge_nodes/removed'] = {'id': 'removed', 'memory_ids': ['old']}
    indexed.docs[f'{prefix}/knowledge_nodes/partial'] = {'id': 'partial', 'memory_ids': ['old', 'keep']}
    indexed.docs[f'{prefix}/knowledge_edges/incident'] = {
        'source_id': 'removed',
        'target_id': 'node-1',
        'memory_ids': ['keep'],
    }
    indexed.docs[f'{prefix}/knowledge_edges/unrelated-orphan'] = {
        'source_id': 'never-existed',
        'target_id': 'node-1',
        'memory_ids': ['keep'],
    }
    indexed.docs[f'{prefix}/knowledge_edges/survives'] = {
        'source_id': 'node-1',
        'target_id': 'node-2',
        'memory_ids': ['keep', 'old'],
    }
    legacy = _KgFakeDb({path: dict(row) for path, row in indexed.docs.items()})
    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=indexed) == 5
    monkeypatch.setenv('FSR_KG_CITATION_INDEX', 'off')
    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=legacy) == 5
    # updated_at is intentionally current in each call.
    for store in (indexed, legacy):
        for row in store.docs.values():
            row.pop('updated_at', None)
    assert indexed.docs == legacy.docs
    assert indexed.reads == 106
    assert legacy.reads == 206
    assert indexed.transaction_reads == legacy.transaction_reads == 14


def test_bulk_citations_retain_legacy_scan_without_read_amplification(kg_module, monkeypatch):
    kg_mod, store = kg_module
    uid = 'synthetic-kg'
    prefix = f'users/{uid}/knowledge_nodes'
    path = f'{prefix}/node'
    ids = [f'memory-{i:02d}' for i in range(65)]
    store.docs[path] = {'id': 'node', 'memory_ids': ids + ['keep']}
    store.docs[f'{prefix}/unrelated'] = {'id': 'unrelated', 'memory_ids': ['keep']}
    legacy = _KgFakeDb({path: dict(row) for path, row in store.docs.items()})
    assert kg_mod.prune_memory_citations_from_kg(uid, ids, db_client=store) == 1
    monkeypatch.setenv('FSR_KG_CITATION_INDEX', 'off')
    assert kg_mod.prune_memory_citations_from_kg(uid, ids, db_client=legacy) == 1
    for db in (store, legacy):
        for row in db.docs.values():
            row.pop('updated_at', None)
    assert store.docs == legacy.docs
    assert store.query_count == 0
    assert store.reads == legacy.reads == 4
    assert store.transaction_reads == legacy.transaction_reads == 2


def test_thirty_distinct_citations_use_one_query_even_with_duplicate_inputs(kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg'
    path = f'users/{uid}/knowledge_nodes/node'
    ids = [f'memory-{i:02d}' for i in range(30)]
    store.docs[path] = {'id': 'node', 'memory_ids': ids + ['keep']}
    assert kg_mod.prune_memory_citations_from_kg(uid, ids + ids, db_client=store) == 1
    assert store.query_count == 1
    assert store.docs[path]['memory_ids'] == ['keep']


def test_missing_native_index_falls_back_before_writes(kg_module):
    kg_mod, store = kg_module
    uid = 'synthetic-kg'
    path = f'users/{uid}/knowledge_nodes/node'
    store.docs[path] = {'id': 'node', 'memory_ids': ['old']}
    store.fail_query_at = 1
    assert kg_mod.prune_memory_citations_from_kg(uid, ['old'], db_client=store) == 1
    assert store.query_count == 1
    assert path not in store.docs


@pytest.mark.parametrize('memory_id', ['a' * 1501, '\u00e9' * 751])
def test_oversized_citation_id_retains_legacy_pruning_without_index_truncation(kg_module, memory_id):
    kg_mod, store = kg_module
    uid = 'synthetic-kg'
    path = f'users/{uid}/knowledge_nodes/node'
    store.docs[path] = {'id': 'node', 'memory_ids': [memory_id, 'keep']}
    assert kg_mod.prune_memory_citations_from_kg(uid, [memory_id], db_client=store) == 1
    assert store.query_count == 0
    assert store.docs[path]['memory_ids'] == ['keep']

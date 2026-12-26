"""A delivery that is older than a memory must not delete the memory's newer pending review.

The worker, the cleanup and the review purge are the real ones; only Firestore, the keyword
index and the knowledge graph are stand-ins.
"""

import copy

import pytest

from database.memory_collections import MemoryCollections
from database.memory_outbox_worker import run_canonical_memory_outbox_worker_tick
from database.read_boundary import MalformedDocError
from models.memory_review import build_memory_review_conflict
from models.product_memory import MemoryItemStatus, MemoryTier
from tests.unit import test_memory_outbox_worker as outbox
from utils.memory import short_term_promotion

UID = outbox.UID
PATHS = MemoryCollections(uid=UID)


class _Query(outbox._FakeQuery):
    """Adds the ordered, array-membership pages the review purge reads."""

    def _next(self, **changes):
        clone = copy.copy(self)
        vars(clone).update(changes)
        return clone

    def where(self, *, filter):
        return self._next(_filters=[*self._filters, (filter.field_path, filter.op_string, filter.value)])

    def order_by(self, _field):
        return self

    def limit(self, count):
        return self._next(_limit_count=count)

    def document(self, document_id):
        return _Reference(f'{self._collection_path}/{document_id}', self._db)

    def stream(self):
        before = self._db.before_review_read
        if before is not None and self._collection_path == PATHS.memory_review_queue:
            self._db.before_review_read = None
            before()
        rows = super().stream()
        for row in rows:
            row.reference = _Reference(row.reference.path, self._db)
        return rows

    @staticmethod
    def _matches(data, field, operation, value):
        if operation == 'in':
            return data.get(field) in value
        if operation == 'array_contains_any':
            return bool(set(data.get(field) or ()) & set(value))
        return outbox._FakeQuery._matches(data, field, operation, value)


class _Reference(outbox._FakeDocumentReference):
    def collection(self, name):
        return _Query(self._db, f'{self.path}/{name}')


class _Store(outbox._FakeFirestore):
    before_review_read = None

    def collection(self, path):
        return _Query(self, path)

    def get_all(self, refs):
        return [ref.get() for ref in refs]


@pytest.fixture(autouse=True)
def _offline_providers(monkeypatch):
    monkeypatch.setattr(short_term_promotion, 'delete_atom_keyword_doc', lambda *a, **k: True)
    monkeypatch.setattr(short_term_promotion.kg_db, 'prune_memory_citations_from_kg', lambda *a, **k: 0)


def _in_review(memory_id, revision, target):
    """A memory waiting for its owner's decision, and the review canonical apply writes with it."""
    item = outbox._item(
        memory_id,
        tier=MemoryTier.archive,
        item_revision=revision,
        content_hash=f'hash-{memory_id}-{revision}',
        ledger_commit_id=f'commit-{memory_id}-{revision}',
        promotion={'route': 'review', 'target_memory_id': target},
    )
    review = build_memory_review_conflict(
        fact={'id': memory_id, 'content': 'invented'},
        conflict_with=[target],
        authority='canonical_memory',
        source_commit_id=item['ledger_commit_id'],
        source_item_revision=revision,
        source_content_hash=item['content_hash'],
        source_short_term_id=memory_id,
    )
    return item, review


def _review_path(review):
    return f"{PATHS.memory_review_queue}/{review['review_id']}"


def _store(items, reviews=(), corrections=()):
    docs = {f'{PATHS.memory_items}/{memory_id}': item for memory_id, item in items.items()}
    docs.update({_review_path(review): review for review in reviews})
    docs.update({f'{PATHS.user_root}/memory_corrections/{key}': {'fact_id': key} for key in corrections})
    return _Store(docs)


def _clean(store, memory_id='mem-1'):
    return short_term_promotion._delete_atom_projection_and_citations(UID, memory_id, db_client=store)


def test_an_old_delivery_does_not_delete_a_review_committed_while_it_runs():
    old = outbox._item(status=MemoryItemStatus.hidden)
    store = _Store(outbox._db(outbox._event('old-delete', action='delete'), items={'mem-1': old}).docs)
    item, review = _in_review('mem-1', 5, 'mem-2')

    def owner_decision_needed():
        store.docs[f'{PATHS.memory_items}/mem-1'] = item
        store.docs[_review_path(review)] = review

    store.before_review_read = owner_decision_needed
    result = run_canonical_memory_outbox_worker_tick(
        db_client=store,
        uid=UID,
        config=outbox._config(),
        side_effects=short_term_promotion._canonical_outbox_side_effects(db_client=store),
        now=outbox.NOW,
    )

    assert result['delivered_count'] == 1
    assert store.docs[_review_path(review)] == review


def test_only_overtaken_reviews_go():
    item, current = _in_review('mem-1', 5, 'mem-2')
    _, overtaken = _in_review('mem-1', 4, 'mem-3')
    legacy = {'review_id': 'legacy', 'fact_id': 'mem-1', 'status': 'pending', 'referenced_memory_ids': ['mem-1']}
    store = _store({'mem-1': item}, [current, overtaken, legacy], corrections=['mem-1'])

    assert _clean(store)

    assert _review_path(current) in store.docs
    assert _review_path(overtaken) not in store.docs and _review_path(legacy) not in store.docs
    assert f'{PATHS.user_root}/memory_corrections/mem-1' in store.docs


@pytest.mark.parametrize('target_status, kept', [('superseded', True), ('tombstoned', False), (None, False)])
def test_another_memorys_live_review_goes_only_with_a_deleted_target(target_status, kept):
    asking, review = _in_review('mem-asking', 3, 'mem-1')
    items = {'mem-asking': asking}
    if target_status:
        items['mem-1'] = outbox._item(status=MemoryItemStatus(target_status))
    store = _store(items, [review], corrections=['mem-1'])

    assert _clean(store)

    assert (_review_path(review) in store.docs) is kept
    assert (f'{PATHS.user_root}/memory_corrections/mem-1' in store.docs) is kept


def test_an_unreadable_memory_is_not_taken_for_a_deleted_one():
    _, review = _in_review('mem-1', 5, 'mem-2')
    store = _store({'mem-1': {'memory_id': 'mem-1'}}, [review])

    with pytest.raises(MalformedDocError):
        _clean(store)

    assert _review_path(review) in store.docs


def test_an_explicit_deletion_still_purges_a_live_review():
    item, review = _in_review('mem-1', 5, 'mem-2')
    store = _store({'mem-1': item}, [review], corrections=['mem-1'])

    from database.review_queue import purge_stale_review_conflicts_for_memories

    assert purge_stale_review_conflicts_for_memories(UID, ['mem-1'], db_client=store) == [review['review_id']]
    assert not any('memory_review_queue' in path or 'memory_corrections' in path for path in store.docs)

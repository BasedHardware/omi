"""Unit tests for ``database._client.delete_collection_recursive``."""

from __future__ import annotations

from typing import Any

import pytest

from database import rpc_deadline
from database._client import delete_collection_recursive


class _FakeBatch:
    def __init__(self, store: _FakeFirestore) -> None:
        self._store = store
        self._ops: list[tuple[str, Any, Any]] = []

    def delete(self, doc_ref: _FakeDocRef) -> None:
        self._ops.append(('delete', doc_ref.path, None))

    def set(self, doc_ref: _FakeDocRef, data: dict[str, Any], merge: bool = False) -> None:
        self._ops.append(('set', doc_ref.path, (dict(data), merge)))

    def commit(self) -> None:
        self._store.commits.append(list(self._ops))
        for op, path, payload in self._ops:
            if op == 'delete':
                self._store.existing_docs.discard(path)
                self._store.deleted_paths.append(path)
            elif op == 'set':
                self._store.existing_docs.add(path)
                self._store.sets.append((path, payload))


class _FakeDocRef:
    def __init__(self, store: _FakeFirestore, parent: _FakeCollectionRef, doc_id: str) -> None:
        self._store = store
        self.parent = parent
        self.id = doc_id
        self.path = f'{parent.path}/{doc_id}'

    def collection(self, name: str) -> _FakeCollectionRef:
        return _FakeCollectionRef(self._store, self, name)

    def collections(self) -> list[_FakeCollectionRef]:
        prefix = f'{self.path}/'
        names = sorted(
            {
                doc_path[len(prefix) :].split('/', 1)[0]
                for doc_path in self._store.existing_docs
                if doc_path.startswith(prefix)
            }
        )
        return [_FakeCollectionRef(self._store, self, name) for name in names]


class _FakeCollectionRef:
    def __init__(self, store: _FakeFirestore, parent: _FakeDocRef | None, col_id: str) -> None:
        self._store = store
        self.parent = parent
        self.id = col_id
        self.path = f'{parent.path}/{col_id}' if parent is not None else col_id

    def document(self, doc_id: str) -> _FakeDocRef:
        return _FakeDocRef(self._store, self, doc_id)

    def stream(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError('delete_collection_recursive must use list_documents, not stream')

    def limit(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError('delete_collection_recursive must use list_documents(page_size=...), not limit')

    def list_documents(self, page_size: int | None = None):
        self._store.list_calls.append((self.path, page_size))
        if self._store._firestore_api is not None:
            # Mirrors the real GAPIC entrypoint so rpc_deadline.bind_firestore_client can gate each page call.
            self._store._firestore_api.list_documents(self.path, page_size=page_size)
        prefix = f'{self.path}/'
        doc_ids = sorted(
            {
                doc_path[len(prefix) :].split('/', 1)[0]
                for doc_path in self._store.existing_docs
                if doc_path.startswith(prefix)
            }
        )
        if page_size is not None:
            doc_ids = doc_ids[:page_size]
        for doc_id in doc_ids:
            yield _FakeDocRef(self._store, self, doc_id)


class _FakeFirestore:
    def __init__(self, existing_docs: set[str] | None = None, *, firestore_api: Any = None) -> None:
        self.existing_docs: set[str] = set(existing_docs or ())
        self.deleted_paths: list[str] = []
        self.commits: list[list[tuple[str, Any, Any]]] = []
        self.sets: list[tuple[str, Any]] = []
        self.list_calls: list[tuple[str, int | None]] = []
        self._firestore_api = firestore_api

    def collection(self, name: str) -> _FakeCollectionRef:
        return _FakeCollectionRef(self, None, name)

    def batch(self) -> _FakeBatch:
        return _FakeBatch(self)


def test_deletes_missing_phantom_parent_and_nested_subcollections() -> None:
    store = _FakeFirestore(
        {
            # Missing parent: users/u1/goals/deleted-goal does NOT exist itself,
            # only its goal_history and events subcollection docs survive.
            'users/u1/goals/deleted-goal/goal_history/2026-01-01',
            'users/u1/goals/deleted-goal/goal_history/2026-01-02',
            'users/u1/goals/deleted-goal/events/evt-1',
            # Existing sibling goal with its own nested history.
            'users/u1/goals/live-goal',
            'users/u1/goals/live-goal/goal_history/2026-01-03',
        }
    )

    goals = store.collection('users').document('u1').collection('goals')
    delete_collection_recursive(goals, client=store, batch_size=450)

    assert store.existing_docs == set()
    # Children must be deleted before their parent references are batch-deleted.
    assert store.deleted_paths.index('users/u1/goals/deleted-goal/goal_history/2026-01-01') < store.deleted_paths.index(
        'users/u1/goals/deleted-goal'
    )
    assert store.deleted_paths.index('users/u1/goals/deleted-goal/events/evt-1') < store.deleted_paths.index(
        'users/u1/goals/deleted-goal'
    )
    assert ('users/u1/goals', 450) in store.list_calls


def test_deletes_deep_multi_level_phantom_parent_chain() -> None:
    store = _FakeFirestore(
        {
            # Both conv-1 and photo-1 are missing/phantom parents.
            'users/u1/conversations/conv-1/photos/photo-1/thumbs/thumb-1',
        }
    )

    convs = store.collection('users').document('u1').collection('conversations')
    delete_collection_recursive(convs, client=store, batch_size=10)

    assert store.existing_docs == set()
    assert store.deleted_paths == [
        'users/u1/conversations/conv-1/photos/photo-1/thumbs/thumb-1',
        'users/u1/conversations/conv-1/photos/photo-1',
        'users/u1/conversations/conv-1',
    ]


def test_paginates_across_multiple_batches_relisting_after_each_commit() -> None:
    store = _FakeFirestore(
        {
            'users/u1/goals/g1',
            'users/u1/goals/g2/goal_history/h1',
            'users/u1/goals/g3',
            'users/u1/goals/g4/goal_history/h2',
            'users/u1/goals/g5',
        }
    )

    goals = store.collection('users').document('u1').collection('goals')
    delete_collection_recursive(goals, client=store, batch_size=2)

    assert store.existing_docs == set()
    # Top-level collection must be re-listed fresh for each of the 3 batches ([g1, g2], [g3, g4], [g5]).
    assert store.list_calls.count(('users/u1/goals', 2)) == 3
    top_level_delete_batches = [
        [path for op, path, _ in commit if op == 'delete' and path.count('/') == 3]
        for commit in store.commits
        if any(op == 'delete' and path.count('/') == 3 for op, path, _ in commit)
    ]
    assert top_level_delete_batches == [
        ['users/u1/goals/g1', 'users/u1/goals/g2'],
        ['users/u1/goals/g3', 'users/u1/goals/g4'],
        ['users/u1/goals/g5'],
    ]
    assert store.sets == []


def test_exact_multiple_of_batch_size_terminates_cleanly() -> None:
    store = _FakeFirestore(
        {
            'users/u1/goals/g1',
            'users/u1/goals/g2/goal_history/h1',
            'users/u1/goals/g3',
            'users/u1/goals/g4/goal_history/h2',
        }
    )

    goals = store.collection('users').document('u1').collection('goals')
    delete_collection_recursive(goals, client=store, batch_size=2)

    assert store.existing_docs == set()
    # Two full batches plus one trailing empty list_documents call.
    assert store.list_calls.count(('users/u1/goals', 2)) == 3


def test_people_collection_bumps_people_generation_per_batch_including_phantom_only() -> None:
    store = _FakeFirestore(
        {
            # Phantom-only people collection: doc_refs[0] itself is a missing parent carrying a nested subcollection.
            'users/u1/people/p1/notes/n1',
            'users/u1/people/p2/notes/n2',
            'users/u1/people/p3/notes/n3',
        }
    )

    people = store.collection('users').document('u1').collection('people')
    delete_collection_recursive(people, client=store, batch_size=2)

    assert store.existing_docs == {'users/u1/people_meta/generation'}
    generation_bumps = [path for path, _ in store.sets if path == 'users/u1/people_meta/generation']
    # Two batches ([p1, p2] and [p3]) -> two atomic generation bumps.
    assert len(generation_bumps) == 2


def test_list_returning_fake_does_not_infinite_loop() -> None:
    class _ListReturningCollection:
        id = 'goals'
        parent = None

        def __init__(self) -> None:
            self.calls = 0

        def list_documents(self, page_size: int | None = None):
            self.calls += 1
            store = _FakeFirestore()
            return [_FakeDocRef(store, _FakeCollectionRef(store, None, 'goals'), 'g1')]

    store = _FakeFirestore()
    col = _ListReturningCollection()
    delete_collection_recursive(col, client=store, batch_size=10)

    assert col.calls == 1
    assert store.deleted_paths == ['goals/g1']


def test_rpc_deadline_enforced_before_each_subsequent_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]
    monkeypatch.setattr(rpc_deadline, 'now', lambda: clock[0])

    class _FakeGapicApi:
        def __init__(self) -> None:
            self.timeouts: list[float | None] = []

        def list_documents(self, path: str, *, page_size: int | None = None, retry: Any = None, timeout: Any = None):
            self.timeouts.append(timeout)
            # Simulate a slow batch-1 walk exhausting the deadline before batch 2 starts.
            clock[0] += 10.0

    api = _FakeGapicApi()
    store = _FakeFirestore({'users/u1/goals/g1', 'users/u1/goals/g2', 'users/u1/goals/g3'}, firestore_api=api)
    rpc_deadline.bind_firestore_client(store)

    goals = store.collection('users').document('u1').collection('goals')
    with rpc_deadline.rpc_deadline(clock[0] + 5.0):
        with pytest.raises(rpc_deadline.RpcDeadlineExceeded):
            delete_collection_recursive(goals, client=store, batch_size=2)

    # Batch 1 committed [g1, g2] with a 5s timeout; batch 2 tripped the expired deadline before sending.
    assert api.timeouts == [5.0]
    assert store.existing_docs == {'users/u1/goals/g3'}


def test_empty_collection_commits_nothing() -> None:
    store = _FakeFirestore()
    delete_collection_recursive(store.collection('users').document('u1').collection('goals'), client=store)
    assert store.commits == []


@pytest.mark.parametrize('bad_size', [0, -1, -50])
def test_non_positive_batch_size_raises(bad_size: int) -> None:
    store = _FakeFirestore()
    with pytest.raises(ValueError, match='batch_size must be positive'):
        delete_collection_recursive(
            store.collection('users').document('u1').collection('goals'), client=store, batch_size=bad_size
        )

"""Staged-task storage primitives and universal compatibility review controls."""

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

import fakeredis
import pytest
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from database import staged_promote_cache, s5_candidates_cache
from fastapi import HTTPException

from database import action_items as action_items_db
from database import staged_tasks as staged_tasks_db
from models.candidate import CandidateAction, CandidateCreate, CandidateRecord, CandidateStatus
from models.task_intelligence import TaskWorkflowControl
import routers.staged_tasks as router
from utils.task_intelligence.staged_migration import proposal_from_legacy_staged

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')
os.environ.setdefault('OPENAI_API_KEY', 'sk-test')

NOW = datetime(2026, 8, 11, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def universal_control(monkeypatch):
    monkeypatch.setattr(
        router.task_control_db,
        'get_task_workflow_control',
        lambda uid: TaskWorkflowControl(workflow_mode='read', account_generation=7),
    )


def _make_doc(doc_id, data):
    doc = MagicMock()
    doc.id = doc_id
    doc.to_dict.return_value = data
    return doc


def _stub_staged_by_id(monkeypatch, task_id, data):
    snapshot = MagicMock()
    snapshot.exists = data is not None
    snapshot.id = task_id
    snapshot.to_dict.return_value = data
    updates = {}
    ref = MagicMock()
    ref.get.return_value = snapshot
    ref.update.side_effect = lambda payload: updates.update(payload)
    collection = MagicMock()
    collection.document.return_value = ref
    monkeypatch.setattr(staged_tasks_db, '_user_col', lambda uid, name: collection)
    return collection, updates


def _candidate(candidate_id: str, *, row_id: str = 'compat-1', description: str = 'Task') -> CandidateRecord:
    proposal = proposal_from_legacy_staged({'id': row_id, 'description': description})
    return CandidateRecord(
        **proposal.model_dump(mode='python'),
        candidate_id=candidate_id,
        account_generation=7,
        idempotency_key=f'idem-{candidate_id}',
        created_at=NOW,
    )


def test_storage_promotes_exact_historical_row(monkeypatch):
    collection, updates = _stub_staged_by_id(
        monkeypatch,
        'staged-x',
        {'id': 'staged-x', 'description': 'Unique task', 'completed': False},
    )
    monkeypatch.setattr(action_items_db, 'get_active_action_item_by_description', lambda uid, desc: None)
    monkeypatch.setattr(action_items_db, 'create_action_item', lambda uid, data: 'fresh-1')
    monkeypatch.setattr(
        action_items_db,
        'get_action_item',
        lambda uid, task_id: {'id': task_id, 'description': 'Unique task'},
    )

    result = staged_tasks_db.promote_staged_task('uid', task_id='staged-x')

    assert result == {'id': 'fresh-1', 'description': 'Unique task'}
    collection.document.assert_any_call('staged-x')
    assert updates['completed'] is True
    assert updates['promoted_to'] == 'fresh-1'


def test_storage_clear_deletes_only_active_rows(monkeypatch):
    query = MagicMock()
    query.select.return_value = query
    query.stream.return_value = iter([_make_doc('a', {}), _make_doc('b', {})])
    collection = MagicMock()
    collection.where.return_value = query
    batch = MagicMock()
    monkeypatch.setattr(staged_tasks_db, '_user_col', lambda uid, name: collection)
    monkeypatch.setattr(staged_tasks_db, 'db', MagicMock(batch=MagicMock(return_value=batch)))

    assert staged_tasks_db.clear_staged_tasks('uid') == 2
    assert batch.delete.call_count == 2
    batch.commit.assert_called_once()
    collection.where.assert_called_once()


def test_historical_projection_reads_every_row_and_includes_pre_completed_schema(monkeypatch):
    snapshots = [
        _make_doc('old-1', {'description': 'Old task'}),
        _make_doc('closed-1', {'description': 'Closed task', 'completed': True}),
    ]
    collection = MagicMock()
    collection.order_by.return_value = collection
    collection.stream.return_value = snapshots
    monkeypatch.setattr(staged_tasks_db, '_user_col', lambda uid, name: collection)

    rows = staged_tasks_db.get_active_staged_tasks_for_compatibility('user-1')

    assert rows == [{'id': 'old-1', 'description': 'Old task'}]
    collection.order_by.assert_called_once_with('__name__')
    collection.limit.assert_not_called()


def test_historical_point_lookup_includes_missing_completed_and_hides_terminal(monkeypatch):
    snapshots = {
        'active': _make_doc('active', {'description': 'Old task'}),
        'closed': _make_doc('closed', {'description': 'Closed task', 'completed': True}),
    }
    for snapshot in snapshots.values():
        snapshot.exists = True
    missing = MagicMock(exists=False)
    collection = MagicMock()
    collection.document.side_effect = lambda staged_id: MagicMock(
        get=MagicMock(return_value=snapshots.get(staged_id, missing))
    )
    monkeypatch.setattr(staged_tasks_db, '_user_col', lambda uid, name: collection)

    assert staged_tasks_db.get_staged_task_for_compatibility('user-1', 'active') == {
        'id': 'active',
        'description': 'Old task',
    }
    assert staged_tasks_db.get_staged_task_for_compatibility('user-1', 'closed') is None
    assert staged_tasks_db.get_staged_task_for_compatibility('user-1', 'missing') is None


def test_candidate_by_id_promotion_never_calls_historical_promoter(monkeypatch):
    candidate = _candidate('candidate-1')
    monkeypatch.setattr(router.candidates_db, 'get_candidate', lambda uid, candidate_id: candidate)
    monkeypatch.setattr(
        router.staged_tasks_db,
        'get_staged_task_for_compatibility',
        lambda uid, staged_id: pytest.fail('canonical id must not read historical rows'),
    )
    monkeypatch.setattr(
        router.staged_tasks_db,
        'promote_staged_task',
        lambda *args, **kwargs: pytest.fail('router must not use historical action-item authority'),
    )
    retired = []
    monkeypatch.setattr(
        router.staged_tasks_db,
        'delete_staged_task',
        lambda uid, row_id: retired.append(row_id) or False,
    )
    monkeypatch.setattr(
        router.candidate_service,
        'accept_candidate',
        lambda *args, **kwargs: type('Receipt', (), {'task_id': 'task-1'})(),
    )
    monkeypatch.setattr(router.action_items_db, 'get_action_item', lambda uid, task_id: {'id': task_id})

    result = router.promote_staged_task_by_id('candidate-1', uid='user-1')

    assert result == {'promoted': True, 'reason': None, 'promoted_task': {'id': 'task-1'}}
    assert retired == ['compat-1']


@pytest.mark.parametrize(('unavailable_field', 'http_status'), [('is_locked', 402), ('deleted', 404)])
def test_promotion_replay_applies_action_item_access(monkeypatch, unavailable_field, http_status):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = lambda: 'user-1'
    candidate = _candidate('candidate-1').model_copy(
        update={'status': CandidateStatus.accepted, 'result_task_id': 'task-1', 'resolved_at': NOW}
    )
    monkeypatch.setattr(router.candidates_db, 'get_candidate', lambda uid, candidate_id: candidate)
    monkeypatch.setattr(
        router.action_items_db,
        'get_action_item',
        lambda uid, task_id: {'id': task_id, 'description': 'private marker', unavailable_field: True},
    )
    monkeypatch.setattr(
        router.candidate_service, 'accept_candidate', lambda *a, **kw: pytest.fail('terminal candidate resolved again')
    )
    monkeypatch.setattr(
        router.staged_tasks_db, 'delete_staged_task', lambda *a: pytest.fail('retired row for unavailable item')
    )

    with TestClient(app) as client:
        response = client.post('/v1/staged-tasks/candidate-1/promote')
    assert response.status_code == http_status
    assert 'private marker' not in response.text


def test_batch_scores_rejects_non_document_id_before_storage(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = lambda: 'user-1'
    monkeypatch.setattr(router, '_control', lambda *args: pytest.fail('entered storage path'))

    with TestClient(app) as client:
        response = client.patch(
            '/v1/staged-tasks/batch-scores', json={'scores': [{'id': 'a/b/c', 'relevance_score': 1}]}
        )
    assert response.status_code == 422


def test_non_staged_candidate_is_not_mutable_through_compatibility_route(monkeypatch):
    proposal = CandidateCreate.model_validate(
        {
            'subject_kind': 'task',
            'proposed_action': CandidateAction.update,
            'task_id': 'task-1',
            'task_change': {'description': 'Update'},
            'capture_confidence': 0.8,
            'ownership_confidence': 0.8,
            'evidence_refs': [{'kind': 'external', 'id': 'agent-1', 'scope': 'canonical'}],
            'source_surface': 'agent',
        }
    )
    candidate = CandidateRecord(
        **proposal.model_dump(mode='python'),
        candidate_id='candidate-update',
        account_generation=7,
        idempotency_key='idem',
        created_at=NOW,
    )
    monkeypatch.setattr(router.candidates_db, 'get_candidate', lambda uid, candidate_id: candidate)
    monkeypatch.setattr(router.staged_tasks_db, 'get_staged_task_for_compatibility', lambda uid, staged_id: None)

    assert router.delete_staged_task('candidate-update', uid='user-1') == {'status': 'ok'}
    with pytest.raises(HTTPException) as error:
        router.promote_staged_task_by_id('candidate-update', uid='user-1')
    assert error.value.status_code == 404


@pytest.fixture
def staged_store(monkeypatch):
    store = StrictFirestore()
    redis = fakeredis.FakeRedis()
    for module in (router.candidates_db, staged_tasks_db):
        monkeypatch.setattr(module, 'db', store)
        monkeypatch.setattr(module, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(router.candidates_db.firestore, 'transactional', lambda function: function)
    monkeypatch.setattr(staged_tasks_db, '_clear_redis', lambda: redis)
    for module in (staged_promote_cache, s5_candidates_cache):
        monkeypatch.setattr(module, '_redis', lambda: redis)
    monkeypatch.setattr(StrictFirestoreDocument, 'delete', lambda ref: store.rows.pop(ref.path))
    store.rows[('users', 'u', 'task_intelligence_control', 'state')] = {'account_generation': 7}

    def page(uid, collection, after, limit):
        prefix = ('users', uid, collection)
        keys = sorted(key[-1] for key in store.rows if key[:-1] == prefix and key[-1] > after)
        rows = store.collection('users').document(uid).collection(collection)
        return list(reversed(store.get_all([rows.document(key) for key in keys[:limit]])))

    monkeypatch.setattr(staged_tasks_db, 'clear_page', page)
    return store


def test_clear_resumes_after_first_page_and_failed_retirement(staged_store, monkeypatch):
    monkeypatch.setattr(router, '_CLEAR_PAGE_SIZE', 2)
    rows = staged_store.rows
    legacy = ('users', 'u', 'staged_tasks')
    canonical = ('users', 'u', 'candidates')
    for key in ('a', 'b', 'c'):
        rows[canonical + (key,)] = _candidate(key, row_id='shared').model_dump()
    rows[legacy + ('shared',)] = {'description': 'represented'}
    rows[legacy + ('closed',)] = {'completed': True}
    for key in ('one', 'two'):
        rows[legacy + (key,)] = {'description': key}

    assert router.clear_staged_tasks('u') == {'status': 'ok', 'deleted_count': 2, 'has_more': True}
    assert legacy + ('shared',) not in rows
    assert rows[canonical + ('c',)]['status'] == 'pending'
    assert router.clear_staged_tasks('u')['has_more']
    with monkeypatch.context() as patch:
        patch.setattr(staged_tasks_db, 'delete_staged_task', MagicMock(side_effect=RuntimeError('interrupted')))
        with pytest.raises(RuntimeError, match='interrupted'):
            router.clear_staged_tasks('u')
    for _ in range(6):
        if not router.clear_staged_tasks('u')['has_more']:
            break
    else:
        pytest.fail('clear did not finish')
    assert [key[-1] for key in rows if key[:-1] == legacy] == ['closed']
    records = [value for key, value in rows.items() if key[:-1] == canonical]
    assert len(records) == 5
    assert all(record['status'] == 'rejected' for record in records)
    assert router.clear_staged_tasks('u')['deleted_count'] == 0


def test_clear_resumes_inside_evidence_and_skips_completed_rows(staged_store, monkeypatch):
    monkeypatch.setattr(router, '_CLEAR_PAGE_SIZE', 2)
    candidate = _candidate('many', row_id='a')
    legacy = ('users', 'u', 'staged_tasks')
    for key in ('a', 'b', 'c', 'd', 'e'):
        staged_store.rows[legacy + (key,)] = {'description': key, 'completed': key == 'b'}
        candidate.evidence_refs.extend(_candidate('many', row_id=key).evidence_refs)
    staged_store.rows[('users', 'u', 'candidates', 'many')] = candidate.model_dump()
    assert router.clear_staged_tasks('u') == {'status': 'ok', 'deleted_count': 1, 'has_more': True}
    assert legacy + ('c',) in staged_store.rows
    assert router.clear_staged_tasks('u')['has_more']
    assert router.clear_staged_tasks('u') == {'status': 'ok', 'deleted_count': 0, 'has_more': False}
    assert [key[-1] for key in staged_store.rows if key[:-1] == legacy] == ['b']


def test_batch_scores_generation_change_aborts_writes(staged_store):
    staged_store.rows[('users', 'u', 'task_intelligence_control', 'state')] = {'account_generation': 8}
    request = router.BatchUpdateScoresRequest(scores=[{'id': 'a', 'relevance_score': 50}])
    with pytest.raises(HTTPException) as exc:
        router.batch_update_staged_scores(request, 'u')
    assert exc.value.status_code == 409
    assert not staged_store.transactions[0].updates


def test_clear_page_uses_document_cursor_and_limit():
    client = MagicMock()
    collection = client.collection.return_value.document.return_value.collection.return_value
    query = collection.order_by.return_value
    staged_tasks_db.clear_page('u', 'candidates', 'last', 25, firestore_client=client)
    collection.order_by.assert_called_once_with('__name__')
    query.start_after.assert_called_once_with({'__name__': collection.document.return_value})
    query.start_after.return_value.limit.assert_called_once_with(25)


def test_batch_scores_match_by_id_and_skip_terminal(staged_store):
    rows = staged_store.rows
    prefix = ('users', 'u', 'candidates')
    for key in ('a', 'b', 'done'):
        rows[prefix + (key,)] = _candidate(key).model_dump()
    rows[prefix + ('done',)].update(status='rejected', resolved_at=NOW, resolution_reason='reject')
    request = router.BatchUpdateScoresRequest(
        scores=[{'id': key, 'relevance_score': score} for key, score in [('a', 2), ('b', 3), ('done', 4), ('a', 5)]]
    )
    assert router.batch_update_staged_scores(request, 'u') == {'status': 'ok'}
    assert len(staged_store.transactions) == 1
    assert rows[prefix + ('a',)]['compatibility']['relevance_score'] == 5
    assert rows[prefix + ('b',)]['compatibility']['relevance_score'] == 3
    assert len(staged_store.transactions[0].updates) == 2


def test_batch_scores_materialize_once_and_respect_alias_order(staged_store):
    staged_store.rows[('users', 'u', 'staged_tasks', 'old')] = {'description': 'old'}
    request = router.BatchUpdateScoresRequest(scores=[{'id': 'old', 'relevance_score': i} for i in range(500)])
    assert router.batch_update_staged_scores(request, 'u') == {'status': 'ok'}
    assert len(staged_store.transactions) == 3
    (key,) = [key for key in staged_store.rows if key[-2] == 'candidates']
    assert staged_store.rows[key]['compatibility']['relevance_score'] == 499
    for ids in [('old', key[-1]), (key[-1], 'old')]:
        request = router.BatchUpdateScoresRequest(
            scores=[{'id': ident, 'relevance_score': i + 1} for i, ident in enumerate(ids)]
        )
        router.batch_update_staged_scores(request, 'u')
        assert staged_store.rows[key]['compatibility']['relevance_score'] == 2


def test_create_preserves_staged_annotations_and_uses_them_in_identity(monkeypatch):
    rows = []

    def materialize(uid, row, *, account_generation):
        rows.append(row)
        proposal = proposal_from_legacy_staged(row)
        return CandidateRecord(
            **proposal.model_dump(mode='python'),
            candidate_id=row['id'],
            account_generation=account_generation,
            idempotency_key=row['id'],
            created_at=NOW,
        )

    monkeypatch.setattr(router, '_materialize_historical_candidate', materialize)

    first = router.create_staged_task(
        router.CreateStagedTaskRequest(
            description='Send the budget',
            metadata='from-agent',
            category='finance',
            relevance_score=10,
        ),
        uid='user-1',
    )
    second = router.create_staged_task(
        router.CreateStagedTaskRequest(
            description='Send the budget',
            metadata='from-agent',
            category='finance',
            relevance_score=20,
        ),
        uid='user-1',
    )

    assert rows[0]['metadata'] == 'from-agent'
    assert rows[0]['category'] == 'finance'
    assert rows[0]['relevance_score'] == 10
    assert rows[0]['id'] != rows[1]['id']
    assert first['metadata'] == 'from-agent'
    assert first['category'] == 'finance'
    assert first['relevance_score'] == 10
    assert second['relevance_score'] == 20


def test_top_promotion_uses_deterministic_merged_first_item(monkeypatch):
    monkeypatch.setattr(
        router,
        '_merged_staged_projection',
        lambda uid, *, account_generation: [
            {'id': 'first', 'description': 'First'},
            {'id': 'second', 'description': 'Second'},
        ],
    )
    monkeypatch.setattr(
        router,
        'promote_staged_task_by_id',
        lambda task_id, uid: {'promoted': True, 'reason': None, 'promoted_task': {'id': task_id}},
    )

    assert router.promote_staged_task(uid='user-1')['promoted_task']['id'] == 'first'


def test_locked_staged_task_teasers_match_action_items_for_legacy_deduplication(monkeypatch):
    monkeypatch.setattr(router, 'load_compatibility_candidates', lambda *args: [])
    rows = [
        {'id': 'long', 'is_locked': True, 'description': 'a' * 70 + 'hidden'},
        {'id': 'exact', 'is_locked': True, 'description': 'b' * 70},
        {'id': 'open', 'description': 'c' * 70 + 'visible'},
    ]
    monkeypatch.setattr(staged_tasks_db, 'get_active_staged_tasks_for_compatibility', lambda uid: rows)

    response = router.get_staged_tasks(uid='owner', limit=10, offset=0)
    assert {item['id']: item['description'] for item in response['items']} == {
        'long': 'a' * 70 + '...',
        'exact': 'b' * 70,
        'open': 'c' * 70 + 'visible',
    }

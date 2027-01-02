"""Regression tests for transactional goal update/delete and abandoned-goal guards.

Verifies that:
1. ``FirestoreGoals.update_document`` runs read-modify-write inside a Firestore
   transaction when ``self.transaction is None``, so concurrent progress events
   cause a retry rather than being overwritten.
2. Updating an ``abandoned`` goal (including after a concurrent delete/abandon
   race) raises ``GoalConflictError`` and performs no writes, and both
   ``routers.goals.update_goal`` and ``routers.developer.update_goal`` translate
   ``GoalStoreError`` subtypes to the expected HTTP status codes (404/409/422).
3. ``FirestoreGoals.delete_document`` runs inside a Firestore transaction when
   ``self.transaction is None`` and preserves concurrent updates on retry.
"""

import os
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from google.api_core.exceptions import Aborted

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')
os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')

import database.goals as goals_db
from models.goal import (
    GoalMetric,
    GoalProgressEventCreate,
    GoalProgressEventKind,
    GoalRelationshipDisposition,
    GoalStatus,
    GoalType,
    GoalUpdate,
)
import routers.developer as developer
import routers.goals as goals_router
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument

GOAL_PATH = ('users', 'u1', 'goals', 'g1')


def _make_store(goal_row=None):
    base_row = (
        goal_row
        if goal_row is not None
        else {
            'id': 'g1',
            'goal_id': 'g1',
            'title': 'Run 100km',
            'desired_outcome': 'Run 100km',
            'status': GoalStatus.background.value,
            'is_active': True,
            'latest_progress_sequence': 1,
            'metric': {
                'type': GoalType.numeric.value,
                'current': 10.0,
                'target': 100.0,
                'min': 0.0,
                'max': 100.0,
                'unit': 'km',
            },
            'goal_type': GoalType.numeric.value,
            'current_value': 10.0,
            'target_value': 100.0,
            'min_value': 0.0,
            'max_value': 100.0,
            'unit': 'km',
            'created_at': datetime(2026, 9, 1, tzinfo=timezone.utc),
            'updated_at': datetime(2026, 9, 1, tzinfo=timezone.utc),
        }
    )
    return StrictFirestore(
        {
            ('users', 'u1'): {'time_zone': 'UTC'},
            GOAL_PATH: base_row,
        }
    )


@pytest.fixture(autouse=True)
def _strict_doc_identity(monkeypatch):
    original_get = StrictFirestoreDocument.get

    def get_with_identity(reference, *args, **kwargs):
        snapshot = original_get(reference, *args, **kwargs)
        snapshot.id = reference.path[-1]
        snapshot.reference = reference
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get_with_identity)


def _install_first_commit_race(store, on_first_commit_abort):
    """Force the first transaction created via ``store.transaction()`` to abort at commit,
    roll back its staged mutations, run ``on_first_commit_abort()``, and let @transactional retry.
    """
    original_factory = store.transaction
    armed = {'used': False}

    def transaction_with_race(max_attempts=None):
        tx = original_factory(max_attempts=5 if max_attempts is None else max_attempts)
        if armed['used']:
            return tx
        armed['used'] = True
        baseline = deepcopy(store.rows)
        original_commit = tx._commit
        original_rollback = tx._rollback

        def rollback():
            store.rows = deepcopy(baseline)
            tx.creates.clear()
            tx.sets.clear()
            tx.updates.clear()
            tx.deletes.clear()
            tx.has_written = False
            return original_rollback()

        def commit():
            if not getattr(tx, '_aborted_once', False):
                tx._aborted_once = True
                store.rows = deepcopy(baseline)
                tx.creates.clear()
                tx.sets.clear()
                tx.updates.clear()
                tx.deletes.clear()
                tx.has_written = False
                on_first_commit_abort()
                baseline.clear()
                baseline.update(deepcopy(store.rows))
                raise Aborted('simulated concurrent commit')
            return original_commit()

        tx._rollback = rollback
        tx._commit = commit
        return tx

    store.transaction = transaction_with_race


def test_update_goal_retries_on_contention_without_losing_progress():
    store = _make_store()

    def concurrent_progress():
        goals_db.append_goal_progress_event(
            'u1',
            'g1',
            GoalProgressEventCreate(
                kind=GoalProgressEventKind.metric_update,
                summary='Ran 15km',
                metric=GoalMetric(type=GoalType.numeric, current=25.0, target=100.0, min=0.0, max=100.0, unit='km'),
            ),
            idempotency_key='evt-1',
            account_generation=0,
            firestore_client=store,
        )

    _install_first_commit_race(store, concurrent_progress)

    updated = goals_db.update_goal('u1', 'g1', {'target_value': 200.0}, firestore_client=store)

    assert updated is not None
    assert updated['target_value'] == 200.0
    assert updated['current_value'] == 25.0
    assert updated['metric']['target'] == 200.0
    assert updated['metric']['current'] == 25.0
    assert updated['latest_progress_sequence'] == 2
    assert store.rows[GOAL_PATH]['current_value'] == 25.0
    assert store.rows[GOAL_PATH]['target_value'] == 200.0
    # Both the concurrent progress event and the retried update wrote inside transactions.
    assert len(store.transactions) >= 2
    assert store.transactions[0].updates


def test_update_goal_rejects_abandoned_goal_without_writing():
    store = _make_store(
        {
            'id': 'g1',
            'goal_id': 'g1',
            'title': 'Old goal',
            'status': GoalStatus.abandoned.value,
            'is_active': False,
        }
    )
    before = deepcopy(store.rows)

    with pytest.raises(goals_db.GoalConflictError, match='abandoned'):
        goals_db.update_goal('u1', 'g1', {'title': 'Revived'}, firestore_client=store)

    assert store.rows == before
    assert store.transactions[-1].updates == []


def test_update_goal_rejects_legacy_inactive_goal_without_writing():
    store = _make_store(
        {
            'id': 'g1',
            'goal_id': 'g1',
            'title': 'Legacy deleted goal',
            'is_active': False,
        }
    )
    before = deepcopy(store.rows)

    with pytest.raises(goals_db.GoalConflictError, match='abandoned'):
        goals_db.update_goal('u1', 'g1', {'title': 'Revived'}, firestore_client=store)

    assert store.rows == before
    assert store.transactions[-1].updates == []


def test_update_goal_rejects_after_concurrent_delete_abandon():
    store = _make_store()

    def concurrent_delete():
        assert goals_db.delete_goal('u1', 'g1', firestore_client=store) is True

    _install_first_commit_race(store, concurrent_delete)

    with pytest.raises(goals_db.GoalConflictError, match='abandoned'):
        goals_db.update_goal('u1', 'g1', {'title': 'Should fail'}, firestore_client=store)

    assert store.rows[GOAL_PATH]['status'] == GoalStatus.abandoned.value
    assert store.rows[GOAL_PATH]['is_active'] is False
    assert store.rows[GOAL_PATH]['title'] == 'Run 100km'


def test_delete_goal_runs_in_transaction_and_preserves_concurrent_update_on_retry():
    store = _make_store()

    def concurrent_title_update():
        goals_db.update_goal('u1', 'g1', {'title': 'Renamed before delete'}, firestore_client=store)

    _install_first_commit_race(store, concurrent_title_update)

    assert goals_db.delete_goal('u1', 'g1', firestore_client=store) is True
    assert store.rows[GOAL_PATH]['title'] == 'Renamed before delete'
    assert store.rows[GOAL_PATH]['status'] == GoalStatus.abandoned.value
    assert store.rows[GOAL_PATH]['is_active'] is False
    assert store.rows[GOAL_PATH]['focus_rank'] is None
    assert store.rows[GOAL_PATH]['relationship_disposition'] == GoalRelationshipDisposition.retain.value
    assert store.rows[GOAL_PATH]['ended_at'] is not None
    assert store.transactions[0].updates


def test_delete_goal_missing_returns_false_without_writing():
    store = _make_store()
    del store.rows[GOAL_PATH]

    assert goals_db.delete_goal('u1', 'g1', firestore_client=store) is False
    assert store.transactions[-1].updates == []


def test_delete_document_reuses_existing_transaction():
    store = _make_store()
    tx = store.transaction()
    repo = goals_db.FirestoreGoals('u1', firestore_client=store, transaction=tx)

    assert repo.delete_document('g1') is True
    assert len(store.transactions) == 1
    assert len(tx.updates) == 1
    assert store.rows[GOAL_PATH]['status'] == GoalStatus.abandoned.value


@pytest.mark.parametrize(
    'exc,expected_status',
    [
        (goals_db.GoalConflictError('abandoned goals cannot be updated'), 409),
        (goals_db.GoalValidationError('min must not exceed max'), 422),
        (goals_db.GoalNotFoundError('g1'), 404),
    ],
)
def test_routers_map_goal_store_errors_consistently(exc, expected_status):
    with patch.object(goals_router.goals_db, 'update_goal', side_effect=exc):
        with pytest.raises(HTTPException) as goals_exc:
            goals_router.update_goal(goal_id='g1', updates=GoalUpdate(title='x'), uid='u1')
    assert goals_exc.value.status_code == expected_status

    with patch.object(developer.goals_db, 'update_goal', side_effect=exc):
        with pytest.raises(HTTPException) as dev_exc:
            developer.update_goal(goal_id='g1', request=developer.UpdateGoalRequest(title='x'), uid='u1')
    assert dev_exc.value.status_code == expected_status

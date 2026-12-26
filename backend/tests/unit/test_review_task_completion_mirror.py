"""A task closed by an accepted suggestion is closed in its conversation's own list too, and undone there."""

from datetime import datetime, timezone

import pytest

from database import action_items, memory_ledger, review_changes, review_store, task_intelligence_control
from models.review import ReviewChange
from tests.support.dream_firestore import DreamFirestore

UID = 'synthetic-mirror-owner'
NOW = datetime.now(timezone.utc)


@pytest.fixture
def mirrored(monkeypatch):
    db = DreamFirestore()
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(review_store, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(task_intelligence_control, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(memory_ledger, 'transactional', lambda fn: fn)
    db.rows[('users', UID)] = {}
    db.rows[('users', UID, 'task_intelligence_control', 'state')] = {'account_generation': 0}
    db.rows[('users', UID, 'action_items', 't')] = {'description': 'Buy water', 'status': 'active', 'completed': False}
    calls = []
    monkeypatch.setattr(action_items, 'mirror_completion_to_conversation', lambda *args: calls.append(args))
    return calls


def _apply(patch):
    change = ReviewChange(change_id='c1', kind='close_task', title='t', reason='r', confidence='high', created_at=NOW)
    edit = review_changes.AgentEdit(collection='action_items', document_id='t', patch=patch)
    review_changes.record_agent_change(UID, change, [edit], edit_key='k1')


def test_closing_undoing_and_redoing_reach_the_conversation_once_each(mirrored):
    done = {'status': 'completed', 'completed': True}
    _apply(done)
    assert mirrored == [(UID, 't', True)]
    _apply(done)  # a retry must not tick a task reopened since
    assert mirrored == [(UID, 't', True)]
    review_changes.set_undone(UID, 'c1', True)
    review_changes.set_undone(UID, 'c1', True)
    assert mirrored[1:] == [(UID, 't', False)]
    review_changes.set_undone(UID, 'c1', False)
    assert mirrored[2:] == [(UID, 't', True)]


def test_retiring_a_task_never_ticks_it(mirrored):
    _apply({'status': 'cancelled', 'completed': False})
    assert mirrored == [(UID, 't', False)]


def test_an_edit_that_leaves_completion_alone_is_not_mirrored(mirrored):
    _apply({'superseded_by': 'other'})
    assert mirrored == []

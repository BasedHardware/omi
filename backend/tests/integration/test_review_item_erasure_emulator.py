"""New owner deletions, encrypted Review documents and the real hold/transaction gates."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Aborted
from google.cloud import firestore

from database import (
    action_items,
    legal_holds,
    review_changes,
    review_erasure,
    review_item_erasure as erasure,
    review_store,
    users,
)
from models.review import ReviewChange
from tests.integration.test_card_delete_atomic_firestore import _hold
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def synthetic(monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(action_items, '_purge_proactivity_source', Mock())
    monkeypatch.setattr(action_items, 'bump_action_items_list_version', Mock())


def _save(plane, name, data, collection='review_changes'):
    ref = review_store.user(plane.uid).collection(collection).document(name)
    ref.set(review_store.encode_doc(plane.uid, data))
    return ref


def _pending(plane):
    return [s for s in plane.client.collection(erasure.COLLECTION).stream() if 'review_due_at' in s.to_dict()]


def _retry(plane):
    [notice] = _pending(plane)
    notice.reference.update({'review_due_at': firestore.SERVER_TIMESTAMP})
    assert erasure.reconcile() == 1
    assert not _pending(plane)


def test_memory_revisions_and_merges_are_removed_only_for_the_owner_and_type(plane):
    rows = [
        {'before': {'memory_id': 'fact', 'content': 'before'}, 'change': {'after': 'after'}},
        {'before': [{'memory_id': 'kept'}, {'memory_id': 'fact'}]},
        {'memory_hygiene': {'before': {'fact': {'content': 'previous'}}, 'after': {}}},
        {'memory_hygiene': {'after': {'fact': {'content': 'updated'}}}},
        {'memory_edit': {'duplicate_memory_id': 'fact'}},
        {'source': [{'memory_id': 'fact'}]},
        {'active_memory_ids': ['kept', 'fact']},
        {'active_memory_id': 'fact'},
        {'after_memory_id': 'fact'},
        {'change': {'refs': [{'type': 'memory', 'id': 'fact', 'label': 'label'}]}},
    ]
    removed = [_save(plane, str(i), row) for i, row in enumerate(rows)]
    controls = [
        _save(plane, 'different', {'change': {'before': 'fact', 'after': 'memory_items/fact'}}),
        _save(plane, 'other-kind', {'edits': [{'collection': 'action_items', 'document_id': 'fact'}]}),
        _save(plane, 'other-memory', {'before': {'memory_id': 'facts'}}),
        review_store.user('other-owner').collection('review_changes').document('same'),
    ]
    controls[-1].set(rows[0])
    assert erasure.reconcile() == 0
    assert all(ref.get().exists for ref in removed)
    erasure.schedule(plane.uid, 'memory', ['fact', 'fact'], plane.client)
    [job] = _pending(plane)
    assert len(job.to_dict()['review_targets']) == 1
    assert 'fact' not in str(job.to_dict())
    controls.append(_save(plane, 'new', {**rows[0], 'created_at': job.create_time + timedelta(seconds=1)}))
    before = [ref.get().to_dict() for ref in controls]
    assert erasure.reconcile() == 1
    assert not any(ref.get().exists for ref in removed)
    assert [ref.get().to_dict() for ref in controls] == before
    assert erasure.reconcile() == 0


@pytest.mark.parametrize('preserve', [True, False])
@pytest.mark.parametrize('batch', [True, False])
def test_task_delete_only_erases_the_edited_task_and_skips_missing_keys(plane, monkeypatch, preserve, batch):
    monkeypatch.setattr(action_items, 'action_item_refresh_preserve_enabled', lambda: preserve)
    task = review_store.user(plane.uid).collection('action_items').document('task')
    task.set({'id': 'task', 'description': 'Old wording', 'status': 'active', 'completed': False})
    change = ReviewChange(change_id='test', kind='other', title='Old wording', created_at=datetime.now(timezone.utc))
    review_changes.record_agent_change(
        plane.uid,
        change,
        [
            review_changes.AgentEdit(
                collection='action_items', document_id='task', patch={'status': 'completed', 'completed': True}
            )
        ],
        edit_key='test',
    )
    journal = review_store.user(plane.uid).collection('review_changes').document(review_store.safe_id('test'))
    assert 'review_encrypted_v1' in journal.get().to_dict()['edits']
    old = _save(plane, 'old', {'edits': [{'collection': 'action_items', 'document_id': 'missing'}]})
    if batch:
        assert action_items.delete_action_items_batch(plane.uid, ['task', 'missing']) == ['task', 'missing']
    else:
        assert action_items.delete_action_item(plane.uid, 'task')
        assert not action_items.delete_action_item(plane.uid, 'missing')
    assert not task.get().exists
    assert erasure.reconcile() == 1
    assert not journal.get().exists
    assert old.get().exists


def test_person_delete_matches_page_and_graph_without_matching_a_project(plane):
    person = review_store.user(plane.uid).collection('people').document('p')
    person.set({'name': 'Synthetic'})
    page = review_store.user(plane.uid).collection('entity_pages').document('person:p')
    page.set({'summary': 'Old summary'})
    review_changes.record_agent_change(
        plane.uid,
        ReviewChange(change_id='page', kind='other', title='Rewrite', created_at=datetime.now(timezone.utc)),
        [review_changes.AgentEdit(collection='entity_pages', document_id='person:p', patch={'summary': 'Revised'})],
        edit_key='page',
    )
    removed = [
        _save(plane, 'name', {'edits': [{'collection': 'people', 'document_id': 'p'}]}),
        review_store.user(plane.uid).collection('review_changes').document(review_store.safe_id('page')),
        _save(plane, 'node', {'reversal_fences': [{'collection': 'knowledge_nodes', 'document_id': 'person:p'}]}),
        _save(plane, 'merge', {'entity_merge': ['person:other', 'person:p']}),
    ]
    assert all(ref.get().exists for ref in removed)
    project = _save(plane, 'project', {'edits': [{'collection': 'entity_pages', 'document_id': 'project:p'}]})
    users.delete_person(plane.uid, 'p')
    users.delete_person(plane.uid, 'p')
    assert not person.get().exists
    assert erasure.reconcile() == 1
    assert all(not ref.get().exists for ref in removed)
    assert project.get().exists
    assert page.get().to_dict() == {'summary': 'Revised'}  # Separate cache outside Review.


def test_unavailable_hold_check_does_not_erase_or_acknowledge(plane, monkeypatch):
    journal = _save(plane, 'memory', {'before': {'memory_id': 'm'}})
    erasure.schedule(plane.uid, 'memory', ['m'], plane.client)
    with monkeypatch.context() as scope:
        scope.setattr(
            legal_holds, 'background_erase_gate', Mock(side_effect=legal_holds.LegalHoldAuthorityUnavailable())
        )
        assert erasure.reconcile() == 0
    assert journal.get().exists
    _retry(plane)
    assert not journal.get().exists


def test_held_and_failed_erases_remain_due_and_answers_keep_only_receipts(plane, monkeypatch):
    change = _save(plane, 'edit', {'witness_fences': {'action_items/t': {'description': 'old'}}})
    source = {'source': {'records': {'action_items/t': {'description': 'old'}}}}
    proposal = _save(plane, 'ask', {**source, 'status': 'pending'}, 'review_proposals')
    item = {'item': {'agent_proposal': {'edit': {'target': 'action_items/t'}, 'target_label': 'old'}}}
    answer = _save(plane, 'answer', {**item, 'state': 'answered'}, 'review_answers')
    offer = _save(plane, 'open', {**item, 'state': 'offered'}, 'review_answers')
    erasure.schedule(plane.uid, 'task', ['t'], plane.client)
    _hold(plane)
    assert erasure.reconcile() == 0
    assert change.get().exists and proposal.get().to_dict()['status'] == 'pending'
    _hold(plane, active=False)
    _pending(plane)[0].reference.update({'review_due_at': firestore.SERVER_TIMESTAMP})
    rewrite = review_erasure._rewrite

    def fail_after_one(uid, ref, patch, client):
        if ref == proposal:
            raise RuntimeError('interrupted')
        rewrite(uid, ref, patch, client)

    with monkeypatch.context() as scope:
        scope.setattr(review_erasure, '_rewrite', fail_after_one)
        assert erasure.reconcile() == 0
    assert not change.get().exists
    assert offer.get().exists
    # An unanswered erase keeps the lease until expiry. Even a forced early retry must wait.
    lease = plane.client.collection(legal_holds.GO_SESSION_ERASE_GATES_COLLECTION).document(plane.uid)
    assert lease.get().exists
    lease.update({'expires_at': datetime.now(timezone.utc) - timedelta(seconds=1)})
    _retry(plane)
    assert not offer.get().exists
    decoded = review_store.require_doc(plane.uid, proposal.get().to_dict())
    assert decoded == {'status': 'resolved', 'resolution': 'source_deleted', 'item': {}, 'source': {}}
    assert review_store.require_doc(plane.uid, answer.get().to_dict()) == {
        'state': 'answered',
        'item': {},
        'source': {},
    }


def test_changed_row_rechecked_inside_rewrite(plane, monkeypatch):
    ref = _save(plane, 'edit', {'before': {'memory_id': 'gone'}})
    erasure.schedule(plane.uid, 'memory', ['gone'], plane.client)
    rewrite = review_erasure._rewrite

    def replace(*args):
        ref.set({'before': {'memory_id': 'different'}})
        rewrite(*args)

    monkeypatch.setattr(review_erasure, '_rewrite', replace)
    assert erasure.reconcile() == 1
    assert ref.get().to_dict() == {'before': {'memory_id': 'different'}}


def test_task_delete_lost_acknowledgement_keeps_the_original_ids(plane, monkeypatch):
    task = review_store.user(plane.uid).collection('action_items').document('task')
    task.set({'description': 'Old wording'})
    change = _save(plane, 'old', {'edits': [{'collection': 'action_items', 'document_id': 'task'}]})
    commit = firestore.Transaction._commit
    attempts = []

    def lost_reply(tx):
        result = commit(tx)
        attempts.append(True)
        if len(attempts) == 1:
            raise Aborted('reply lost')
        return result

    with monkeypatch.context() as scope:
        scope.setattr(firestore.Transaction, '_commit', lost_reply)
        assert action_items.delete_action_item(plane.uid, 'task')
    assert len(attempts) == 2 and not task.get().exists
    assert erasure.reconcile() == 1
    assert not change.get().exists


def test_notice_write_failure_cannot_refuse_a_delete(plane, monkeypatch, caplog):
    task = review_store.user(plane.uid).collection('action_items').document('task')
    task.set({'description': 'Old wording'})
    original = firestore.DocumentReference.set

    def failing(ref, *args, **kwargs):
        if ref.parent.id == erasure.COLLECTION:
            raise RuntimeError('private error detail')
        return original(ref, *args, **kwargs)

    monkeypatch.setattr(firestore.DocumentReference, 'set', failing)
    assert action_items.delete_action_item(plane.uid, 'task')
    assert not task.get().exists
    assert 'notice_failed' in caplog.text and 'private error detail' not in caplog.text


@pytest.mark.parametrize('owner_deleted', [False, True])
def test_only_owner_cascade_clears_task_history(plane, owner_deleted):
    task = review_store.user(plane.uid).collection('action_items').document('task')
    task.set({'conversation_id': 'c'})
    edit = _save(plane, 'edit', {'edits': [{'collection': 'action_items', 'document_id': 'task'}]})
    store = action_items.FirestoreActionItems(plane.uid, firestore_client=plane.client)
    assert store.delete_conversation_documents('c', owner_deleted=owner_deleted) == 1
    assert not task.get().exists
    assert erasure.reconcile() == int(owner_deleted)
    assert edit.get().exists is not owner_deleted

"""New owner deletions, encrypted Review documents and the real hold/transaction gates."""

from datetime import datetime, timedelta, timezone
import subprocess
import sys
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Aborted
from google.cloud import firestore

from database import (
    action_items,
    legal_holds,
    review_changes,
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
    monkeypatch.setattr(erasure, '_DELETE_GRACE', timedelta())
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
    removed.append(_save(plane, 'new', {**rows[0], 'created_at': job.create_time + timedelta(seconds=1)}))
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
    rewrite = erasure._rewrite

    def fail_after_one(uid, ref, matches, patch, client):
        if ref == proposal:
            raise RuntimeError('interrupted')
        return rewrite(uid, ref, matches, patch, client)

    with monkeypatch.context() as scope:
        scope.setattr(erasure, '_rewrite', fail_after_one)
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
    rewrite = erasure._rewrite

    def replace(*args):
        ref.set({'before': {'memory_id': 'different'}})
        return rewrite(*args)

    monkeypatch.setattr(erasure, '_rewrite', replace)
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
    counter = erasure._EVENTS.labels(outcome='notice_failed')
    before = counter._value.get()
    assert action_items.delete_action_item(plane.uid, 'task')
    assert counter._value.get() == before + 1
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


def test_compound_history_is_removed_without_writing_to_the_other_task_or_memory(plane):
    owner = review_store.user(plane.uid)
    deleted = owner.collection('action_items').document('deleted')
    deleted.set({'description': 'obsolete'})
    task = owner.collection('action_items').document('neighbor')
    memory = owner.collection('memory_items').document('neighbor')
    task.set({'description': 'still active'})
    memory.set({'content': 'unrelated fact', 'status': 'active'})
    before = [ref.get() for ref in (task, memory)]
    history = _save(
        plane,
        'compound',
        {
            'edits': [
                {'collection': ref.parent.id, 'document_id': ref.id, 'before': 'previous'}
                for ref in (deleted, task, memory)
            ]
        },
    )
    unrelated = _save(plane, 'unrelated', {'before': {'memory_id': 'neighbor'}})
    assert action_items.delete_action_item(plane.uid, 'deleted')
    assert erasure.reconcile() == 1
    assert not history.get().exists and unrelated.get().exists
    for ref, prior in zip((task, memory), before):
        current = ref.get()
        assert current.to_dict() == prior.to_dict() and current.update_time == prior.update_time


@pytest.mark.parametrize('committed', [False, True])
def test_process_stops_on_either_side_of_delete_commit(plane, monkeypatch, committed):
    task = review_store.user(plane.uid).collection('action_items').document('t')
    task.set({'description': 'example'})
    edit = _save(plane, 'edit', {'edits': [{'collection': 'action_items', 'document_id': 't'}]})
    commit = firestore.Transaction._commit

    def crash(tx):
        assert len(_pending(plane)) == 1
        if committed:
            commit(tx)
        raise SystemExit

    with monkeypatch.context() as scope:
        scope.setattr(firestore.Transaction, '_commit', crash)
        with pytest.raises(SystemExit):
            action_items.delete_action_item(plane.uid, 't')
    assert erasure.reconcile() == int(committed)
    assert edit.get().exists is not committed
    assert task.get().exists is not committed
    if not committed:
        assert _pending(plane)[0].to_dict()['review_attempts'] == 1
        task.delete()
        _retry(plane)
        assert not edit.get().exists


def test_unreadable_does_not_hide_other_work_or_turn_into_a_success(plane, caplog):
    journal = review_store.user(plane.uid).collection('review_changes')
    bad = journal.document('b')
    bad.set({'before': {'review_encrypted_v1': 'never log this'}})
    removed = _save(plane, 'c', {'before': {'memory_id': 'gone'}})
    _save(plane, 'a', {'before': {'memory_id': 'neighbor'}})
    erasure.schedule(plane.uid, 'memory', ['gone'], plane.client)
    [job] = _pending(plane)
    counter = erasure._EVENTS.labels(outcome='unreadable')
    initial = counter._value.get()
    for attempt in range(1, erasure._ATTEMPTS + 1):
        job.reference.update({'review_due_at': firestore.SERVER_TIMESTAMP})
        assert erasure.reconcile() == 0
        if attempt == 1:
            [job] = _pending(plane)
        state = job.reference.get().to_dict()
        assert state['review_cursor']['phase'] == 0 and state['review_cursor']['after'] == 'a'
        assert state['review_attempts'] == attempt
        assert bad.get().exists and not removed.get().exists
    assert state['review_state'] == 'blocked' and 'review_due_at' not in state
    assert counter._value.get() - initial == erasure._ATTEMPTS
    assert 'outcome=blocked' in caplog.text and 'never log this' not in caplog.text
    assert erasure.reconcile() == 0
    assert job.reference.get().to_dict() == state


def test_cursor_resumes_past_a_deleted_row_across_all_three_collections(plane, monkeypatch):
    monkeypatch.setattr(erasure, '_ROWS_PER_JOB', 2)
    for collection, _ in erasure._REVIEW:
        for i in range(3):
            _save(plane, str(i), {'source': {'memory_id': 'm'}, 'state': 'answered'}, collection)
    erasure.schedule(plane.uid, 'memory', ['m'], plane.client)
    seen = []
    page = erasure._page

    def observe(*args):
        rows = page(*args)
        seen.extend((args[1], row.id) for row in rows)
        return rows

    monkeypatch.setattr(erasure, '_page', observe)
    for _ in range(4):
        assert erasure.reconcile() == 0
        assert _pending(plane)[0].to_dict()['review_attempts'] == 0
    assert erasure.reconcile() == 1
    assert seen == [(name, str(i)) for name, _ in erasure._REVIEW for i in range(3)]
    assert not _pending(plane)


def test_restart_catches_inserts_behind_the_cursor_and_in_finished_collections(plane, monkeypatch):
    row = {'source': {'memory_id': 'gone'}, 'state': 'answered'}
    _save(plane, 'm', row)
    _save(plane, 'n', row, 'review_proposals')
    _save(plane, 'z', row, 'review_proposals')
    erasure.schedule(plane.uid, 'memory', ['gone'], plane.client)
    with monkeypatch.context() as scope:
        scope.setattr(erasure, '_ROWS_PER_JOB', 2)
        assert erasure.reconcile() == 0
    [active] = _pending(plane)
    cursor = active.get('review_cursor')
    assert cursor['phase'] == 1 and cursor['after'] == 'n'

    # One request timestamp, several keys. Evidence creation dates are deliberately old.
    owner = review_store.user(plane.uid)
    write = plane.client.batch()
    for collection, _ in erasure._REVIEW:
        for key in ('a', 'b', 'y'):
            fields = {**row, 'created_at': datetime(2000, 1, 1, tzinfo=timezone.utc)}
            write.set(owner.collection(collection).document(key), review_store.encode_history(plane.uid, fields))
    write.commit()
    control = _save(plane, 'c', {'source': {'memory_id': 'other'}})
    # A request started before the first page but only becomes visible now.
    changes = owner.collection('review_changes')
    prior = cursor['since'] + erasure._WRITE_WINDOW - timedelta(milliseconds=1)
    changes.document('delayed').set({**review_store.encode_doc(plane.uid, row), 'review_written_at': prior})
    assert erasure.reconcile() == 0
    waiting = active.reference.get().to_dict()
    assert waiting['review_attempts'] == 0
    assert waiting['review_cursor']['phase'] == len(erasure._REVIEW)
    assert not waiting['review_cursor'].get('recent')
    # A different commit has the same server stamp as 'a', but sorts before it.
    stamp = changes.document('a').get().get('review_written_at')
    changes.document('0').set({**review_store.encode_doc(plane.uid, row), 'review_written_at': stamp})
    active.reference.update({'review_due_at': firestore.SERVER_TIMESTAMP})
    # Simulate the end of the settling window and resume in a new interpreter.
    subprocess.run(
        [
            sys.executable,
            '-c',
            """
import os, sys
from datetime import timedelta
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from database import _client, review_item_erasure as worker
assert os.environ['FIRESTORE_EMULATOR_HOST'].startswith(('127.0.0.1:', 'localhost:'))
assert sys.argv[1].startswith('demo-purge-')
client = firestore.Client(project=sys.argv[1], credentials=AnonymousCredentials())
_client._data_plane_firestore_client = _client._firestore_client = client
worker._WRITE_WINDOW = timedelta()
worker._ROWS_PER_JOB = 2
assert any(worker.reconcile() for _ in range(16))
""",
            plane.client.project,
        ],
        check=True,
        timeout=60,
    )
    assert not _pending(plane)
    assert [doc.id for doc in owner.collection('review_changes').stream()] == [control.id]
    for collection, expected in [('review_proposals', 5), ('review_answers', 3)]:
        rows = list(owner.collection(collection).stream())
        assert len(rows) == expected
        assert all(review_store.require_doc(plane.uid, doc.to_dict())['source'] == {} for doc in rows)


def test_time_limit_yields_after_the_last_completed_row(plane, monkeypatch):
    first = _save(plane, 'a', {'before': {'memory_id': 'gone'}})
    second = _save(plane, 'b', {'before': {'memory_id': 'gone'}})
    erasure.schedule(plane.uid, 'memory', ['gone'], plane.client)
    clock = Mock()
    clock.monotonic.return_value = 0
    rewrite = erasure._rewrite

    def tick(*args):
        result = rewrite(*args)
        clock.monotonic.return_value = 21
        return result

    with monkeypatch.context() as scope:
        scope.setattr(erasure, 'time', clock)
        scope.setattr(erasure, '_rewrite', tick)
        assert erasure.reconcile(budget_seconds=20) == 0
    assert not first.get().exists and second.get().exists
    [job] = _pending(plane)
    assert job.get('review_cursor.phase') == 0 and job.get('review_cursor.after') == 'a'
    assert erasure.reconcile() == 1
    assert not second.get().exists


@pytest.mark.parametrize('collection', ['memory_items', 'memories', 'people'])
def test_an_aborted_intent_cannot_erase_a_live_target(plane, collection):
    owner = review_store.user(plane.uid)
    item = owner.collection(collection).document('retained')
    item.set({'status': 'active'})
    history = _save(plane, 'change', {'edits': [{'collection': collection, 'document_id': item.id}]})
    erasure.schedule(plane.uid, 'person' if collection == 'people' else 'memory', [item.id], plane.client)
    assert erasure.reconcile() == 0
    assert history.get().exists
    if collection == 'memory_items':
        item.update({'status': 'tombstoned'})
    elif collection == 'memories':
        owner.collection('memory_historical_overrides').document(item.id).set({'status': 'tombstoned'})
    else:
        item.delete()
    _retry(plane)
    assert not history.get().exists


def test_twenty_deletes_share_a_pass_but_an_arrival_during_it_starts_over(plane, monkeypatch):
    owner = review_store.user(plane.uid)
    first = _save(plane, '000', {'edits': [{'collection': 'action_items', 'document_id': 'next'}]})
    targets = []
    for i in range(20):
        key = f'task-{i:02}'
        owner.collection('action_items').document(key).set({'description': 'example'})
        targets.append(_save(plane, key, {'edits': [{'collection': 'action_items', 'document_id': key}]}))
        assert action_items.delete_action_item(plane.uid, key)
    [pending] = _pending(plane)
    assert len(pending.to_dict()['review_targets']) == 20
    owner.collection('action_items').document('next').set({'description': 'another example'})
    with monkeypatch.context() as scope:
        scope.setattr(erasure, '_ROWS_PER_JOB', 5)
        assert erasure.reconcile() == 0
    [started] = _pending(plane)
    assert started.id != pending.id and started.to_dict()['review_cursor']['after'] == 'task-03'
    assert first.get().exists
    assert action_items.delete_action_item(plane.uid, 'next')
    assert len(_pending(plane)) == 2
    assert erasure.reconcile() == 2
    assert all(not doc.get().exists for doc in [first, *targets])


def test_append_racing_freeze_is_never_lost(plane):
    erasure.schedule(plane.uid, 'task', ['first'], plane.client)
    [snapshot] = _pending(plane)
    erasure.schedule(plane.uid, 'person', ['second'], plane.client)
    with pytest.raises(erasure.FailedPrecondition):
        erasure._freeze(snapshot, plane.client)
    [pending] = _pending(plane)
    assert len(pending.to_dict()['review_targets']) == 2


@pytest.mark.parametrize(
    'source',
    [
        {'suggested_person_id': 'p', 'suggested_person_name': 'previous name'},
        {'fences': {'people/p': {'name': 'previous name'}}},
        {'records': {'conversations/c': {'transcript_segments': [{'person_id': 'p', 'person_name': 'old'}]}}},
        {'suggested_person_ids': ['different', 'p']},
        {'candidates': [{'person_id': 'other'}] * 4 + [{'person_id': 'p', 'name': 'previous name'}]},
    ],
)
def test_source_only_person_references_are_cleared(plane, source):
    ref = _save(plane, 'answer', {'state': 'answered', 'source': source}, 'review_answers')
    erasure.schedule(plane.uid, 'person', ['p'], plane.client)
    assert erasure.reconcile() == 1
    assert review_store.require_doc(plane.uid, ref.get().to_dict()) == {'source': {}, 'item': {}, 'state': 'answered'}


def test_hold_is_read_in_the_transaction_that_writes_the_history(plane, monkeypatch):
    journal = _save(plane, 'memory', {'before': {'memory_id': 'gone'}})
    erasure.schedule(plane.uid, 'memory', ['gone'], plane.client)
    check = legal_holds.assert_legal_hold_inactive_transaction

    def arrive(tx, client, *, uid):
        _hold(plane)
        check(tx, client, uid=uid)

    monkeypatch.setattr(legal_holds, 'assert_legal_hold_inactive_transaction', arrive)
    assert erasure.reconcile() == 0
    assert journal.get().exists and _pending(plane)[0].to_dict()['review_attempts'] == 0


@pytest.mark.parametrize('stage', ['freeze', 'cursor', 'acknowledge', 'all_updates'])
def test_one_jobs_write_error_does_not_starve_another_owner(plane, monkeypatch, stage, caplog):
    from google.api_core.exceptions import ServiceUnavailable

    other = 'second-owner'
    erasure.schedule(plane.uid, 'task', ['gone'], plane.client)
    [first] = _pending(plane)
    first.reference.update({'review_due_at': datetime.now(timezone.utc) - timedelta(minutes=1)})
    erasure.schedule(other, 'task', ['gone'], plane.client)
    real_freeze = erasure._freeze
    real_update = firestore.DocumentReference.update
    real_delete = firestore.Transaction.delete
    failed = set()

    def freeze(snap, client):
        if snap.id == first.id and stage == 'freeze':
            raise ServiceUnavailable('synthetic')
        active = real_freeze(snap, client)
        if snap.id == first.id:
            failed.add(active.id)
            if stage in {'cursor', 'all_updates'}:
                review_store.user(plane.uid).collection('action_items').document('gone').set({'status': 'live'})
                _save(plane, 'wait', {'edits': [{'collection': 'action_items', 'document_id': 'gone'}]})
        return active

    def update(ref, data, *args, **kwargs):
        if ref.id in failed and (stage == 'all_updates' or 'review_cursor' in data):
            raise ServiceUnavailable('synthetic')
        return real_update(ref, data, *args, **kwargs)

    def delete(tx, ref, *args, **kwargs):
        if ref.id in failed and stage == 'acknowledge':
            raise ServiceUnavailable('synthetic')
        return real_delete(tx, ref, *args, **kwargs)

    monkeypatch.setattr(erasure, '_freeze', freeze)
    monkeypatch.setattr(firestore.DocumentReference, 'update', update)
    monkeypatch.setattr(firestore.Transaction, 'delete', delete)
    assert erasure.reconcile() == 1
    [remaining] = _pending(plane)
    assert remaining.to_dict()['uid'] == plane.uid
    if stage == 'all_updates':
        assert 'outcome=state_failed' in caplog.text
    else:
        assert remaining.to_dict()['review_attempts'] == 1
        assert remaining.to_dict()['review_due_at'] > datetime.now(timezone.utc)


def test_freeze_leaves_room_for_cursors_and_keeps_overflow_due(plane, monkeypatch):
    monkeypatch.setattr(erasure, '_MAX_ACTIVE_TARGETS', 2)
    erasure.schedule(plane.uid, 'task', ['one', 'two', 'three'], plane.client)
    [pending] = _pending(plane)
    active = erasure._freeze(pending, plane.client)
    assert len(active.to_dict()['review_targets']) == 2
    remainder = pending.reference.get().to_dict()
    assert len(remainder['review_targets']) == 1
    assert set(remainder['review_targets'] + active.to_dict()['review_targets']) == set(
        pending.to_dict()['review_targets']
    )
    assert erasure.reconcile() == 2
    assert not _pending(plane)


def test_task_fallback_schedules_existing_keys_even_before_first_transaction_read(plane, monkeypatch):
    from google.api_core.exceptions import InvalidArgument

    uid = plane.uid
    tasks = review_store.user(uid).collection('action_items')
    tasks.document('live').set({'description': 'test'})
    error = InvalidArgument(
        "Document 'test' cannot be written because its size (1,069,442 bytes) exceeds the maximum allowed size of 1,048,576 bytes."
    )
    monkeypatch.setattr(action_items, 'run_in_transaction', Mock(side_effect=error))
    remove = action_items.FirestoreActionItems.delete_documents

    def checked(store, ids):
        [notice] = _pending(plane)
        assert len(notice.to_dict()['review_targets']) == 1
        assert tasks.document('live').get().exists
        return remove(store, ids)

    monkeypatch.setattr(action_items.FirestoreActionItems, 'delete_documents', checked)
    assert action_items._remove(uid, ['live', 'old']) == 1
    assert not tasks.document('live').get().exists


@pytest.mark.parametrize('path', ['bulk', 'batch', 'single'])
def test_legacy_override_alone_prevents_a_new_review_notice(plane, monkeypatch, path):
    from utils.memory import memory_service

    uid = plane.uid
    user = review_store.user(uid)
    user.collection('memories').document('old').set({'content': 'test'})
    user.collection('memory_historical_overrides').document('old').set({'status': 'tombstoned'})
    service = memory_service.MemoryService(db_client=plane.client)
    assert not user.collection('memory_items').document('old').get().exists
    assert service._canonical_statuses_by_query(uid, ['old'], search_receipts=True) == {
        'old': memory_service.MemoryItemStatus.tombstoned
    }
    monkeypatch.setattr(memory_service.HistoricalMemoryAdapter, 'cleanup', Mock())
    if path == 'bulk':
        service._queue_new_history(uid, {'old'})
    elif path == 'batch':
        service.delete_batch(uid, ['old'])
    else:
        service.delete(uid, 'old')
    assert not _pending(plane)
    assert not list(plane.client.collection(erasure.COLLECTION).stream())


@pytest.mark.parametrize('key', ['people', 'people/', 'people/a/nested', 'memory_items//child'])
def test_bad_source_is_not_accepted_or_used_as_a_path(plane, key):
    from models.review import ReviewItem, SpellingItem

    item = ReviewItem(
        item_id='spelling:example',
        kind='spelling',
        title='Example',
        created_at=datetime.now(timezone.utc),
        spelling=SpellingItem(term_id='abc', options=['Blue', 'Bleu'], allow_custom=True),
    )
    with pytest.raises(review_store.ReviewStale):
        review_store.enqueue_review_proposal(plane.uid, item, source={'records': {key: {}}}, evidence_version='v1')
    assert not review_store.offer_item(plane.uid, item, {'auxiliary': {key: {}}}, 'v1')


@pytest.mark.parametrize('candidate, source', [('', {}), ('a/b/c', {}), ('a', None), ('a', ['invalid'])])
def test_invalid_task_candidate_is_rejected_before_lookup(plane, candidate, source):
    from models.review import ReviewItem, TaskItem

    item = ReviewItem(
        item_id='task:example',
        kind='task',
        title='Example',
        created_at=datetime.now(timezone.utc),
        task=TaskItem(candidate_id=candidate, description='Example'),
    )
    with pytest.raises(review_store.ReviewStale):
        erasure.require_live_sources(plane.uid, None, item, source)
    assert not review_store.offer_item(plane.uid, item, source, 'v1')
    assert not list(review_store.user(plane.uid).collection('review_answers').stream())


def test_empty_journal_waits_for_inflight_delete_and_starts_with_its_own_retry_budget(plane, monkeypatch):
    from database import review_erasure

    task = review_store.user(plane.uid).collection('action_items').document('live')
    task.set({'description': 'pending deletion'})
    erasure.schedule(plane.uid, 'task', [task.id], plane.client)
    [pending] = _pending(plane)
    pending.reference.update({'review_attempts': erasure._ATTEMPTS - 1})
    with monkeypatch.context() as scope:
        scope.setattr(erasure, '_DELETE_GRACE', review_erasure.UNFINISHED_AFTER)
        assert erasure.reconcile() == 0
    [active] = _pending(plane)
    assert active.id != pending.id
    assert active.to_dict().get('review_attempts', 0) == 0
    assert active.get('review_due_at') > datetime.now(timezone.utc)
    edit = _save(plane, 'late', {'edits': [{'collection': 'action_items', 'document_id': task.id}]})
    task.delete()
    _retry(plane)
    assert not edit.get().exists


def test_conversation_and_item_workers_never_take_each_others_jobs(plane):
    from database import review_erasure

    erasure.schedule(plane.uid, 'task', ['gone'], plane.client)
    [item] = _pending(plane)
    assert review_erasure.reconcile() == 0
    assert item.reference.get().update_time == item.update_time
    conversation, fields = review_erasure.job(plane.uid, {'test': None}, plane.client)
    conversation.set({**fields, 'due_at': firestore.SERVER_TIMESTAMP})
    before = conversation.get()
    assert erasure.reconcile() == 1
    assert not item.reference.get().exists
    assert conversation.get().update_time == before.update_time

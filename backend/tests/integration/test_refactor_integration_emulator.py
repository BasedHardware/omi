"""Cross-lane lifecycle transactions against a loopback-only Firestore emulator."""

import asyncio
from unittest.mock import Mock
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import action_item_refresh
from database import action_items
from database import candidates
from database import conversation_merge_jobs as merges
from database import conversation_tombstones
from database import conversations
from models.candidate import CandidateCreate, SummaryTaskReference
from models.conversation import Conversation
from models.structured import ActionItem, Structured
from utils.conversations import action_item_refresh as refresh_flow
from utils.conversations import merge_conversations as worker
from utils.conversations import merge_conversations_job as coordinator
from utils.conversations import process_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.llm import conversation_processing
from utils import notification_dispatch
from database import conversation_quiet_checks as checks
from database import recording_sessions
from database import review_overlay_merge
from database import summary_task_links

pytestmark = pytest.mark.integration


@pytest.fixture
def world():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if urlparse(f'//{host}').hostname not in {'127.0.0.1', 'localhost', '::1'}:
        pytest.fail('requires loopback Firestore emulator')
    client = firestore.Client(project='demo-refactor-integration', credentials=AnonymousCredentials())
    owner = uuid4().hex
    user = client.collection('users').document(owner)
    yield client, owner, user
    client.close()


def seed_empty(world):
    client, owner, user = world
    now = datetime.now(timezone.utc)
    user.collection('conversations').document('empty').set(
        {
            'source': 'omi',
            'status': 'in_progress',
            'has_content': False,
            'finished_at': now - timedelta(minutes=10),
            'external_data': {'recording_session_id': 'recording'},
        }
    )
    user.collection('recording_sessions').document('recording').set(
        {
            'uid': owner,
            'recording_session_id': 'recording',
            'conversation_id': 'empty',
            'lifecycle_phase': 'in_progress',
            'lease_expires_at': now - timedelta(minutes=5),
        }
    )
    return now


@pytest.mark.parametrize('race', ['none', 'reconnect', 'content'])
def test_empty_cleanup_rechecks_lease_and_content_after_evaluation(world, monkeypatch, race):
    client, owner, user = world
    now = seed_empty(world)
    monkeypatch.setenv('LIFECYCLE_V2_MODE', 'serve')
    check = checks.arm_quiet_check(owner, 'empty', 120, firestore_client=client)
    result = checks.evaluate_quiet_check(check['job_id'], check['dispatch_generation'], firestore_client=client)
    assert result['status'] == 'empty_ready'
    if race == 'reconnect':
        user.collection('recording_sessions').document('recording').update(
            {'lease_expires_at': now + timedelta(minutes=10)}
        )
    elif race == 'content':
        user.collection('conversations').document('empty').update({'has_content': True})
    deleted = recording_sessions.tombstone_and_delete_empty_conversation(
        owner,
        'empty',
        'recording',
        firestore_client=client,
        recovery_cutoff=result['recovery_cutoff'],
        require_expired_recording_lease=True,
    )
    assert deleted is (race == 'none')
    assert user.collection('conversations').document('empty').get().exists is (race != 'none')


def test_racing_merge_admissions_claim_every_source_or_none(world):
    client, owner, user = world
    for cid in ('a', 'b'):
        user.collection('conversations').document(cid).set({'status': 'completed'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: merges.admit(owner, ['a', 'b'], False, firestore_client=client), range(2)))
    winner = next(result for result in results if result is not None)
    assert sum(result is not None for result in results) == 1
    assert all(
        user.collection('conversations').document(cid).get().to_dict()['merge_job_id'] == winner['job_id']
        for cid in ('a', 'b')
    )


def seed_merge(world):
    client, owner, user = world
    for index, cid in enumerate(('a', 'b')):
        user.collection('conversations').document(cid).set(
            {
                'status': 'completed',
                'transcript_segments': [
                    {'id': cid, 'text': 'synthetic fixture', 'start': index, 'end': index + 1, 'is_user': False}
                ],
            }
        )
    job = merges.admit(owner, ['a', 'b'], False, firestore_client=client)
    claimed = merges.claim(job['job_id'], firestore_client=client)
    target = user.collection('conversations').document(job['merge_target_id'])
    segments = [
        user.collection('conversations').document(cid).get().to_dict()['transcript_segments'][0] for cid in ('a', 'b')
    ]
    target.set({'status': 'completed', 'transcript_segments': segments})
    assert merges.renew(job['job_id'], claimed['lease_epoch'], phase='source_retraction', firestore_client=client)
    return job, claimed, target


def test_correction_transfer_atomically_seals_cleanup_and_expiry_requeues_without_rollback(world, monkeypatch):
    client, owner, user = world
    job, claimed, target = seed_merge(world)
    assert review_overlay_merge.transfer(
        owner,
        ['a', 'b'],
        target.id,
        placements=[[0], [1]],
        firestore_client=client,
        merge_job_id=job['job_id'],
        merge_lease_epoch=claimed['lease_epoch'],
    )
    persisted = client.collection(merges.COLLECTION).document(job['job_id']).get().to_dict()
    assert persisted['phase'] == 'source_cleanup'
    assert all(
        user.collection('conversations').document(cid).get().to_dict()['transcript_corrections_moved_to'] == target.id
        for cid in ('a', 'b')
    )
    monkeypatch.setattr(merges, '_now', lambda: datetime.now(timezone.utc) + merges.LEASE + timedelta(seconds=1))
    replay = merges.begin_recovery(job['job_id'], firestore_client=client)
    assert replay['recovery'] == 'resume_cleanup' and replay['dispatch_generation'] == 2
    assert target.get().exists
    assert all(
        user.collection('conversations').document(cid).get().to_dict()['status'] == 'merging' for cid in ('a', 'b')
    )


def test_stale_worker_cannot_move_corrections_after_lease_recovery(world, monkeypatch):
    client, owner, user = world
    job, claimed, target = seed_merge(world)
    monkeypatch.setattr(merges, '_now', lambda: datetime.now(timezone.utc) + merges.LEASE + timedelta(seconds=1))
    recovery = merges.begin_recovery(job['job_id'], firestore_client=client)
    assert recovery['recovery'] == 'rollback'
    with pytest.raises(Exception, match='lease expired'):
        review_overlay_merge.transfer(
            owner,
            ['a', 'b'],
            target.id,
            placements=[[0], [1]],
            firestore_client=client,
            merge_job_id=job['job_id'],
            merge_lease_epoch=claimed['lease_epoch'],
        )
    assert all(
        not user.collection('conversations').document(cid).get().to_dict().get('transcript_corrections_moved_to')
        for cid in ('a', 'b')
    )


@pytest.mark.parametrize('deleted', ['a', 'b'])
def test_a_source_deleted_after_the_last_check_keeps_its_text_out_of_the_merge(world, monkeypatch, deleted):
    client, owner, user = world
    job, claimed, target = seed_merge(world)
    marker = user.collection('deleted_conversations').document(deleted)
    marker.set({'client_session_id': None})
    with pytest.raises(Exception, match='Merge source deleted'):
        review_overlay_merge.transfer(
            owner,
            ['a', 'b'],
            target.id,
            placements=[[0], [1]],
            firestore_client=client,
            merge_job_id=job['job_id'],
            merge_lease_epoch=claimed['lease_epoch'],
        )
    assert client.collection(merges.COLLECTION).document(job['job_id']).get().to_dict()['phase'] == 'source_retraction'
    assert all(
        not user.collection('conversations').document(cid).get().to_dict().get('transcript_corrections_moved_to')
        for cid in ('a', 'b')
    )
    monkeypatch.setattr(merges, '_now', lambda: datetime.now(timezone.utc) + merges.LEASE + timedelta(seconds=1))
    # The merged conversation got its notes before the transfer, so it has tasks of its own.
    living = 'b' if deleted == 'a' else 'a'
    tasks = user.collection('action_items')
    wrote, later = datetime.now(timezone.utc), datetime.now(timezone.utc) + timedelta(minutes=1)

    def task(name, cid, *words, fields=None, **edit):
        row = {
            'description': 'synthetic',
            'conversation_id': cid,
            'source': 'conversation',
            'completed': False,
            'created_at': wrote - timedelta(seconds=1),  # The notes stamp it, before the writer.
            'updated_at': wrote,
            'provenance': [{'kind': 'conversation', 'id': cid, 'transcript_segment_ids': list(words)}],
            **(fields or {}),
        }
        tasks.document(name).set(row)
        if edit:
            tasks.document(name).update({**edit, 'updated_at': later})
        return tasks.document(name).get().to_dict()

    done = {'completed': True, 'completed_at': later}
    own = {
        'own-a': task('own-a', 'a', 'a'),
        'own-b': task('own-b', 'b', 'b'),
        'own-done': task('own-done', living, living, **done),
    }
    for name, words in (('living', [living]), ('deleted', [deleted]), ('both', ['a', 'b']), ('unnamed', [])):
        task(f'untouched-{name}', target.id, *words)
        task(f'done-{name}', target.id, *words, **done)
        task(f'edited-{name}', target.id, *words, description='synthetic edit')
    task('added-by-hand', target.id, fields={'source': 'manual', 'provenance': None})
    task('accepted', target.id, living, fields={'candidate_id': 'synthetic'})
    task('removed-by-owner', target.id, living, deleted=True)
    for module in (action_items, conversations, conversation_tombstones):
        monkeypatch.setattr(module, 'db', client)
    monkeypatch.setattr(worker, 'firestore_db', client)
    for name in (
        'MemoryService',
        'delete_conversation_audio_files',
        'delete_vector',
        'delete_action_item_vectors_batch',
    ):
        monkeypatch.setattr(worker, name, Mock())
    monkeypatch.setattr(worker, '_erase_later', dict)
    count = lambda outcome: action_item_refresh.UNDONE.labels(outcome)._value.get()
    before = {outcome: count(outcome) for outcome in ('deleted', 'kept', 'kept_unknown')}
    reminders = Mock()
    monkeypatch.setattr(worker, '_cancel_open_dated_task_reminders', reminders)
    delete = action_items.delete_action_items_for_conversation
    monkeypatch.setattr(action_items, 'delete_action_items_for_conversation', Mock(side_effect=RuntimeError('stopped')))
    assert coordinator.reconcile(job['job_id'], firestore_client=client) == 'cleanup_pending'
    assert target.get().exists and tasks.document('untouched-living').get().to_dict()['deleted']
    monkeypatch.setattr(action_items, 'delete_action_items_for_conversation', delete)
    monkeypatch.setattr(merges, '_now', lambda: datetime.now(timezone.utc) + merges.LEASE * 2 + timedelta(seconds=2))
    assert coordinator.reconcile(job['job_id'], firestore_client=client) == 'rolled_back'
    first, again = ({row['id'] for row in call.args[1]} for call in reminders.call_args_list)
    assert first == again and len(first) == 9
    assert not target.get().exists and marker.get().exists
    assert {outcome: count(outcome) - before[outcome] for outcome in before} == {
        'deleted': 8,
        'kept': 4,
        'kept_unknown': 2,
    }
    left = {row.id: row.to_dict() for row in tasks.stream()}
    assert {name: left.pop(name) for name in own} == own
    # What the owner did not touch goes. What they did stays, unless it repeats the deleted words.
    stays = {'done-living', 'edited-living', 'done-unnamed', 'edited-unnamed', 'added-by-hand', 'accepted'}
    assert set(left) == stays
    assert all(row['conversation_id'] is None for row in left.values())
    assert left['done-living']['completed'] and left['edited-living']['description'] == 'synthetic edit'
    assert user.collection('conversations').document(living).get().to_dict()['status'] == 'completed'


def test_a_rollback_knows_an_untouched_task_as_the_notes_store_it(world, monkeypatch):
    """The notes stamp ``created_at`` before the writer stamps ``updated_at``: that is not an edit."""
    client, owner, user = world
    _job, _claimed, target = seed_merge(world)
    for module in (action_items, conversation_tombstones):
        monkeypatch.setattr(module, 'db', client)
    monkeypatch.setattr(action_item_refresh, 'get_firestore_client', lambda: client)
    for name in (
        'delete_action_item_vectors_batch',
        'emit_product_event',
        'send_action_item_data_message',
        'submit_with_context',
        'sync_action_item_reminder',
        'upsert_action_item_vectors_batch',
    ):
        monkeypatch.setattr(process_conversation, name, Mock())
    monkeypatch.setattr(conversation_processing, 'finish_notes_contract', lambda structured, **_: structured)
    prefix = SimpleNamespace(transcript_body='synthetic', context='synthetic')
    found = [ActionItem(description=f'synthetic {cid}', source_segment_ids=[cid]) for cid in ('a', 'b')]
    notes = conversation_processing._finish_shaped_notes(
        Structured(title='synthetic', overview='synthetic', action_items=found),
        prefix,
        False,
        'UTC',
        uid=owner,
        words=1,
    )
    now = datetime.now(timezone.utc)
    process_conversation._write_action_items(
        owner,
        Conversation(
            id=target.id,
            created_at=now,
            started_at=now,
            finished_at=now,
            structured=notes,
            transcript_segments=target.get().to_dict()['transcript_segments'],
        ),
        ProcessingTrigger.MERGE,
    )
    rows = {row.to_dict()['description']: row for row in user.collection('action_items').stream()}
    assert rows['synthetic a'].get('created_at') < rows['synthetic a'].get('updated_at')
    action_items.update_action_item(owner, rows['synthetic b'].id, {'description': 'synthetic edit'})
    going = action_item_refresh.undo_merge(owner, target.id, from_deleted=lambda _task: False, firestore_client=client)
    assert [row['id'] for row in going] == [rows['synthetic a'].id]
    kept = action_items.get_action_item(owner, rows['synthetic b'].id)
    assert kept['description'] == 'synthetic edit' and kept['conversation_id'] is None


def test_a_rollback_keeps_a_task_its_owner_already_had_from_another_conversation(world, monkeypatch):
    """The owner adds a task from the merged summary, and already has the same one from an unrelated conversation."""
    client, owner, user = world
    job, _claimed, target = seed_merge(world)
    user.collection('task_intelligence_control').document('state').set({'account_generation': 1})
    row = {'description': 'synthetic task', 'completed': False}
    target.update({'structured': {'title': 'synthetic', 'action_items': [row]}})
    for module in (action_items, candidates, conversations, conversation_tombstones):
        monkeypatch.setattr(module, 'db', client)
    monkeypatch.setattr(summary_task_links, 'get_firestore_client', lambda: client)

    def add(cid, words, summary_item=None):
        proposal = CandidateCreate.model_validate(
            {
                'subject_kind': 'task',
                'proposed_action': 'create',
                'capture_confidence': 1,
                'ownership_confidence': 1,
                'source_surface': 'conversation',
                'evidence_refs': [
                    {'kind': 'conversation', 'id': cid, 'scope': 'canonical', 'transcript_segment_ids': words}
                ],
                'task_change': {'description': 'synthetic task'},
            }
        )
        suggested = candidates.create_candidate(owner, proposal, idempotency_key=cid, account_generation=1)
        candidates.resolve_task_candidate(
            owner, suggested.candidate_id, account_generation=1, summary_item=summary_item
        )

    add('unrelated', ['u1'])
    chosen = SummaryTaskReference(conversation_id=target.id, action_item_index=0, expected_description='synthetic task')
    add(target.id, ['b'], chosen)
    (had,) = [item.to_dict() for item in user.collection('action_items').stream()]
    assert had['conversation_id'] == target.id and {ref['id'] for ref in had['provenance']} == {'unrelated', target.id}
    user.collection('deleted_conversations').document('a').set({'client_session_id': None})
    says = worker._says_deleted_words(owner, target.id, ['a', 'b'])
    assert action_item_refresh.undo_merge(owner, target.id, from_deleted=says, firestore_client=client) == []
    (left,) = [item.to_dict() for item in user.collection('action_items').stream()]
    assert left['conversation_id'] is None and left['description'] == 'synthetic task'


def _merged_world(world, monkeypatch, listed=()):
    """A committed merge of a and b, with the outside world cut off."""
    client, owner, user = world
    job, claimed, target = seed_merge(world)
    user.collection('conversations').document('a').update(
        {'structured': {'action_items': [{'description': text} for text in listed]}}
    )
    assert review_overlay_merge.transfer(
        owner,
        ['a', 'b'],
        target.id,
        placements=[[0], [1]],
        firestore_client=client,
        merge_job_id=job['job_id'],
        merge_lease_epoch=claimed['lease_epoch'],
    )
    for module in (action_items, conversations, conversation_tombstones):
        monkeypatch.setattr(module, 'db', client)
    monkeypatch.setattr(action_item_refresh, 'get_firestore_client', lambda: client)
    for name in (
        'delete_action_item_vectors_batch',
        'emit_product_event',
        'send_action_item_data_message',
        'submit_with_context',
        'sync_action_item_reminder',
        'upsert_action_item_vectors_batch',
    ):
        monkeypatch.setattr(process_conversation, name, Mock())
    monkeypatch.setattr(refresh_flow, 'submit_with_context', Mock())
    monkeypatch.setattr(worker, '_forget_deleted_tasks', Mock())
    return client, owner, user, target


def _notes_write(owner, cid, *texts, trigger=ProcessingTrigger.MERGE):
    now = datetime.now(timezone.utc)
    process_conversation._write_action_items(
        owner,
        Conversation(
            id=cid,
            created_at=now,
            started_at=now,
            finished_at=now,
            structured=Structured(
                title='synthetic',
                overview='synthetic',
                action_items=[ActionItem(description=text, source_segment_ids=['a']) for text in texts],
            ),
            transcript_segments=[{'id': 'a', 'text': 'synthetic', 'start': 0, 'end': 1, 'is_user': False}],
        ),
        trigger,
    )


def _tasks(user, cid):
    rows = [row.to_dict() for row in user.collection('action_items').stream()]
    return {row['description']: row for row in rows if row['conversation_id'] == cid and not row.get('deleted')}


def _task_id(user, description):
    (row,) = [row for row in user.collection('action_items').stream() if row.to_dict()['description'] == description]
    return row.id


@pytest.mark.parametrize('by_refresh', [False, True])
def test_a_merge_keeps_the_tasks_its_owner_touched_and_writes_no_second_copy(world, monkeypatch, by_refresh):
    said = ['Call the plumber', 'Send the draft', 'Water the plants', 'Order 3 lamps', 'Pay the rent']
    client, owner, user, target = _merged_world(world, monkeypatch, listed=said)
    if by_refresh:  # The other writer: it claims each new task for delivery after creating it.
        action_items.create_action_item(owner, {'description': 'Older', 'conversation_id': 'a', 'source': 'manual'})
        _notes_write(owner, 'a', *said, trigger=ProcessingTrigger.SYNC_UPDATE)
    else:
        _notes_write(owner, 'a', *said)
        action_items.create_action_item(owner, {'description': 'Older', 'conversation_id': 'a', 'source': 'manual'})
    due = datetime(2027, 1, 2, tzinfo=timezone.utc)
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    action_items.update_action_item(owner, _task_id(user, 'Send the draft'), {'description': 'Send Ann the contract'})
    action_items.update_action_item(owner, _task_id(user, 'Order 3 lamps'), {'due_at': due})
    action_items.retire_action_items_for_conversation(
        owner, 'a', active_ids=[_task_id(user, text) for text in _tasks(user, 'a') if text != 'Pay the rent']
    )
    target.update({'structured': {'action_items': [{'description': 'Call the plumber', 'completed': False}]}})
    ids = {text: _task_id(user, text) for text in _tasks(user, 'a')}
    user.collection('task_intelligence_control').document('state').set({'account_generation': 1})

    for cid in ('a', 'b'):
        worker._keep_touched_tasks(owner, cid, target.id)
    _notes_write(owner, target.id, *said, 'Book a room')
    worker._delete_conversation_tasks(owner, 'a', target.id)

    after = _tasks(user, target.id)
    assert _tasks(user, 'a') == {}
    # 'Water the plants' is the new notes' own: the owner never touched the old one.
    assert set(after) == {
        'Call the plumber',
        'Send Ann the contract',
        'Order 3 lamps',
        'Older',
        'Water the plants',
        'Book a room',
    }
    kept = {'Call the plumber', 'Send Ann the contract', 'Order 3 lamps', 'Older'}
    assert {text for text in ids if text in after and ids[text] == _task_id(user, text)} == kept
    assert after['Call the plumber']['completed'] and after['Order 3 lamps']['due_at'] == due
    assert target.get().to_dict()['structured']['action_items'][0]['completed']


def test_a_task_touched_while_the_merge_cleans_up_replaces_the_new_copy(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber', 'Water the plants')
    worker._keep_touched_tasks(owner, 'a', target.id)
    _notes_write(owner, target.id, 'Call the plumber', 'Water the plants')
    (copy,), (old,) = (
        [
            row.id
            for row in user.collection('action_items').where('conversation_id', '==', cid).stream()
            if row.to_dict()['description'] == 'Call the plumber'
        ]
        for cid in (target.id, 'a')
    )
    action_items.mark_action_item_completed(owner, old)
    user.collection('action_items').document(old).update({'refresh_delivery': 'pending'})
    forget = worker._forget_deleted_tasks
    forget.reset_mock()
    worker._delete_conversation_tasks(owner, 'a', target.id)

    after = _tasks(user, target.id)
    assert set(after) == {'Call the plumber', 'Water the plants'} and after['Call the plumber']['completed']
    kept = user.collection('action_items').document(old).get().to_dict()
    assert kept['conversation_id'] == target.id and kept['refresh_delivery'] == 'transferred'
    # The new copy had a reminder and a vector of its own.
    assert [row['id'] for row in forget.call_args_list[0].args[2]] == [copy]


def test_a_merge_keeps_and_counts_a_task_that_does_not_say_who_wrote_it(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    count = lambda outcome: action_item_refresh.CARRIED.labels(outcome)._value.get()
    before = {outcome: count(outcome) for outcome in ('kept', 'kept_unknown', 'copy_hidden')}
    for number, fields in enumerate(({'description': 'Old one'}, {'description': '', 'source': 'manual'})):
        user.collection('action_items').document(f't{number}').set({'conversation_id': 'a', **fields})
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert set(_tasks(user, target.id)) == {'Old one', ''}
    assert {outcome: count(outcome) - before[outcome] for outcome in before} == {
        'kept': 1,
        'kept_unknown': 1,
        'copy_hidden': 0,
    }


def test_a_task_without_words_is_kept_too(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    user.collection('action_items').document('t').set({'conversation_id': 'a', 'description': '', 'source': 'manual'})
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert set(_tasks(user, target.id)) == {''}


def test_a_merge_without_touched_tasks_writes_its_own_as_before(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    worker._keep_touched_tasks(owner, 'a', target.id)
    assert 'action_item_refresh' not in target.get().to_dict()
    _notes_write(owner, target.id, 'Call the plumber')
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert set(_tasks(user, target.id)) == {'Call the plumber'} and _tasks(user, 'a') == {}


def test_a_task_that_moves_while_the_new_ones_are_written_stays(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, 'a', 'Call the plumber')
    looked = process_conversation.preserve_refresh_tasks

    def then_moves(*args):
        found = looked(*args)
        action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
        worker._keep_touched_tasks(owner, 'a', target.id)
        return found

    monkeypatch.setattr(process_conversation, 'preserve_refresh_tasks', then_moves)
    _notes_write(owner, target.id, 'Book a room')
    assert set(_tasks(user, target.id)) == {'Call the plumber', 'Book a room'}


def test_deleting_the_merged_conversation_takes_the_touched_tasks_too(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, 'a', 'Call the plumber')
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    user.collection('deleted_conversations').document(target.id).set({'client_session_id': None})
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert [*user.collection('action_items').stream()] == []


def test_preexisting_partial_merge_receipt_fences_new_admission(world):
    client, owner, user = world
    user.collection('conversations').document('a').set(
        {'status': 'completed', 'transcript_corrections_moved_to': 'retained-target'}
    )
    user.collection('conversations').document('b').set({'status': 'completed'})
    assert merges.admit(owner, ['a', 'b'], False, firestore_client=client) is None
    assert all(
        user.collection('conversations').document(cid).get().to_dict()['status'] == 'completed' for cid in ('a', 'b')
    )


def test_sealed_cleanup_failure_recovers_same_target_through_real_coordinator(world, monkeypatch):
    """Real transactions/transfer/leases/recovery; external artifact deletion is synthetic."""
    client, owner, user = world
    job, claimed, target = seed_merge(world)
    assert review_overlay_merge.transfer(
        owner,
        ['a', 'b'],
        target.id,
        placements=[[0], [1]],
        firestore_client=client,
        merge_job_id=job['job_id'],
        merge_lease_epoch=claimed['lease_epoch'],
    )
    before = target.get().to_dict()
    now = datetime.now(timezone.utc) + merges.LEASE + timedelta(seconds=1)
    monkeypatch.setattr(merges, '_now', lambda: now)
    monkeypatch.setattr(merges, 'get_firestore_client', lambda: client)
    first = merges.begin_recovery(job['job_id'], firestore_client=client)
    assert first['recovery'] == 'resume_cleanup'
    monkeypatch.setattr(
        conversations,
        'get_conversation',
        lambda _uid, cid: user.collection('conversations').document(cid).get().to_dict(),
    )
    fail_once = True

    def delete_source(_uid, cid, target_id):
        nonlocal fail_once
        assert _uid == owner and target_id == target.id
        if cid == 'b' and fail_once:
            fail_once = False
            raise RuntimeError('synthetic artifact outage')
        user.collection('conversations').document(cid).delete()

    monkeypatch.setattr(worker, 'delete_merged_source', delete_source)
    reprocess = Mock(side_effect=AssertionError('cleanup must not rerun paid processing'))
    monkeypatch.setattr(worker, 'perform_merge_async', reprocess)
    notify = Mock()
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', notify)
    with pytest.raises(RuntimeError, match='synthetic artifact outage'):
        asyncio.run(coordinator.run(job['job_id'], first['dispatch_generation']))
    notify.assert_not_called()
    assert target.get().to_dict() == before
    assert not user.collection('conversations').document('a').get().exists
    assert user.collection('conversations').document('b').get().exists
    now += merges.LEASE + timedelta(seconds=1)
    retry = merges.begin_recovery(job['job_id'], firestore_client=client)
    assert retry['recovery'] == 'resume_cleanup'
    assert asyncio.run(coordinator.run(job['job_id'], retry['dispatch_generation'])) == 'completed'
    assert target.get().to_dict() == before
    assert all(not user.collection('conversations').document(cid).get().exists for cid in ('a', 'b'))
    reprocess.assert_not_called()
    notify.assert_called_once_with(owner, target.id, ['a', 'b'])
    assert client.collection(merges.COLLECTION).document(job['job_id']).get().to_dict()['status'] == 'completed'


def test_semantic_duplicate_remains_admissible_without_a_transfer_receipt(world):
    client, owner, user = world
    user.collection('conversations').document('a').set(
        {'status': 'completed', 'dream_duplicate': True, 'dream_duplicate_of': 'similar-conversation'}
    )
    user.collection('conversations').document('b').set({'status': 'completed'})
    assert merges.admit(owner, ['a', 'b'], False, firestore_client=client) is not None

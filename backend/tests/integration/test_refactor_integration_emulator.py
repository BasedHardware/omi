"""Cross-lane lifecycle transactions against a loopback-only Firestore emulator."""

import asyncio
from unittest.mock import Mock
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import NAMESPACE_OID, uuid4, uuid5

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import action_item_refresh
from database import action_items
from database import candidates
from database import conversation_merge_jobs as merges
from database import conversation_tombstones
from database import conversations
from database import go_conversation_purge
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
    result = checks.evaluate_quiet_check(
        check['job_id'],
        check['dispatch_generation'],
        firestore_client=client,
        empty_storage_proof=lambda *args: True,
    )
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
    target.set({'status': 'completed', 'transcript_segments': segments, merges.TARGET_JOB: job['job_id']})
    assert merges.renew(job['job_id'], claimed['lease_epoch'], phase='source_retraction', firestore_client=client)
    return job, claimed, target


@pytest.mark.parametrize('winner', ['replacement', 'listen', 'in_progress', 'sync', 'go_sync'])
def test_rollback_loses_the_id_before_retraction(world, monkeypatch, winner):
    client, owner, user = world
    job, claimed, target = seed_merge(world)
    checked = coordinator._deleted_card
    effects = Mock()
    monkeypatch.setattr(worker, 'MemoryService', effects.memory)
    monkeypatch.setattr(action_item_refresh, 'undo_merge', effects.undo)
    monkeypatch.setattr(action_items, 'delete_action_items_for_conversation', effects.tasks)
    monkeypatch.setattr(conversations, 'delete_conversation_photos', effects.photos)
    monkeypatch.setattr(worker, 'delete_vector', effects.vector)
    monkeypatch.setattr(conversations, 'delete_conversation', effects.delete)

    def take_id(*args, **kwargs):
        assert not checked(*args, **kwargs)
        if winner == 'replacement':
            target.set({'status': 'in_progress'})
        elif winner == 'listen':
            user.collection('recording_sessions').document(target.id).set({'conversation_id': target.id})
        elif winner == 'in_progress':
            target.update({'status': 'in_progress'})
        elif winner == 'go_sync':
            target.update({'sync_batch_session_id': 'session'})
        else:
            target.update({'sync_content_revision': 1})
        return False

    monkeypatch.setattr(coordinator, '_deleted_card', take_id)
    result = coordinator.reconcile(job['job_id'], owner_epoch=claimed['lease_epoch'], firestore_client=client)
    assert not effects.mock_calls
    assert result == 'target_kept'
    assert not target.get().to_dict().get('deleted')


def test_rollback_resumes_after_mark_even_if_listen_has_since_named_the_id(world, monkeypatch):
    client, owner, user = world
    job, claimed, target = seed_merge(world)
    with monkeypatch.context() as patch:
        patch.setattr(worker, 'cleanup_failed_merge_target', Mock(side_effect=RuntimeError('stopped')))
        with pytest.raises(RuntimeError, match='stopped'):
            coordinator.reconcile(job['job_id'], owner_epoch=claimed['lease_epoch'], firestore_client=client)
    binding = recording_sessions.create_or_get_recording_session(
        owner, target.id, target.id, firestore_client=client, include_conversation_snapshot=True
    )
    assert binding['conversation_snapshot']['deleted'] is True
    assert not user.collection('deleted_conversations').document(target.id).get().exists
    monkeypatch.setattr(merges, '_now', lambda: datetime.now(timezone.utc) + merges.LEASE + timedelta(seconds=1))
    for module in (action_items, conversations, conversation_tombstones):
        monkeypatch.setattr(module, 'db', client)
    monkeypatch.setattr(worker, 'firestore_db', client)
    monkeypatch.setattr(worker, 'MemoryService', Mock())
    monkeypatch.setattr(worker, 'delete_vector', Mock())
    assert coordinator.reconcile(job['job_id'], firestore_client=client) == 'rolled_back'
    assert not target.get().exists
    for cid in ('a', 'b'):
        assert user.collection('conversations').document(cid).get().to_dict()['status'] == 'completed'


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


# Only wordings from the same transcript line should compete with a removed task's salted sketch.
_NOTE_ORIGINAL = {
    'Call plumber': 'Call the plumber',
    'Ring the plumber': 'Call the plumber',
    'Call the plumber about the leak': 'Call the plumber',
    'Send draft': 'Send the draft',
    'Give the plants water': 'Water the plants',
    'Give the plants some water': 'Water the plants',
    'Water the plants on the balcony': 'Water the plants',
    'Send the final sales report to Ann': 'Send the sales report to Ann',
}


def _notes_write(owner, cid, *texts, trigger=ProcessingTrigger.MERGE):
    now = datetime.now(timezone.utc)
    heard = now - timedelta(seconds=2)  # The notes stamp a task before the writer runs.
    lines = {text: uuid5(NAMESPACE_OID, _NOTE_ORIGINAL.get(text, text)).hex for text in texts}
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
                action_items=[
                    ActionItem(description=text, source_segment_ids=[lines[text]], created_at=heard) for text in texts
                ],
            ),
            transcript_segments=[
                {'id': line, 'text': 'synthetic', 'start': 0, 'end': 1, 'is_user': False}
                for line in dict.fromkeys(lines.values())
            ],
        ),
        trigger,
    )


def _tasks(user, cid):
    rows = [row.to_dict() for row in user.collection('action_items').stream()]
    return {row['description']: row for row in rows if row['conversation_id'] == cid and not row.get('deleted')}


def _tasks_with_ids(user, cid):
    rows = {row.id: row.to_dict() for row in user.collection('action_items').stream()}
    return {task_id: row for task_id, row in rows.items() if row['conversation_id'] == cid}


def _task_id(user, description):
    (row,) = [row for row in user.collection('action_items').stream() if row.to_dict()['description'] == description]
    return row.id


def _living(user, cid):
    rows = [row.to_dict() for row in user.collection('action_items').stream()]
    return sorted(row['description'] for row in rows if row['conversation_id'] == cid and not row.get('deleted'))


def _absorb(owner, user, *texts):
    """An older conversation with its own notes, which an automatic merge put into a."""
    donor = user.collection('conversations').document('d')
    donor.set({'status': 'completed'})
    _notes_write(owner, 'd', *texts)
    donor.set({'deleted': True, 'smart_merge': {'survivor_id': 'a'}})
    refresh_flow.transfer_donor(owner, 'd', 'a')


def _merge(owner, target, *texts):
    """What a manual merge does to the tasks of a and b, in its order."""
    for cid in ('a', 'b') * 2:
        worker._keep_touched_tasks(owner, cid, target.id)
    _notes_write(owner, target.id, *texts)
    for cid in ('a', 'b'):
        worker._delete_conversation_tasks(owner, cid, target.id)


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
    now = datetime.now(timezone.utc)
    for number, fields in enumerate(
        (
            {'description': 'Old one'},
            {'description': 'Another', 'updated_at': now},
            {'description': '', 'source': 'manual'},
        )
    ):
        user.collection('action_items').document(f't{number}').set({'conversation_id': 'a', **fields})
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert set(_tasks(user, target.id)) == {'Old one', 'Another', ''}
    assert {outcome: count(outcome) - before[outcome] for outcome in before} == {
        'kept': 1,
        'kept_unknown': 2,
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


@pytest.mark.parametrize('by_refresh', [False, True])
def test_a_merge_keeps_tasks_whose_times_went_lost_in_a_database_copy(world, monkeypatch, by_refresh):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    if by_refresh:
        action_items.create_action_item(owner, {'description': 'Older', 'conversation_id': 'a', 'source': 'manual'})
    _notes_write(owner, 'a', 'Call the plumber', trigger=ProcessingTrigger.SYNC_UPDATE)
    task = _task_id(user, 'Call the plumber')
    action_items.update_action_item(owner, task, {'description': 'Call Bob the plumber'})
    row = action_items.mark_action_item_completed(owner, task) and user.collection('action_items').document(task)
    copied = row.get().to_dict()
    copied.update({name: copied[name] - timedelta(days=9) for name in ('created_at', 'updated_at')})
    row.delete()
    row.set(copied)
    unknown = action_item_refresh.CARRIED.labels('kept_unknown')._value.get()
    _merge(owner, target, 'Call the plumber', 'Book a room')
    assert _tasks(user, target.id)['Call Bob the plumber']['completed']
    assert action_item_refresh.CARRIED.labels('kept_unknown')._value.get() == unknown + 1
    # Its first wording is in the notes only, so the merged notes do not write it again.
    assert _living(user, target.id) == ['Book a room', 'Call Bob the plumber'] + ['Older'] * by_refresh


def test_a_merge_keeps_a_task_that_took_over_a_completion(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, 'a', 'Call the plumber')
    # As when a copy its owner had done was joined to it: nothing says when.
    user.collection('action_items').document(_task_id(user, 'Call the plumber')).update({'completed': True})
    _merge(owner, target, 'Call the plumber')
    assert _tasks(user, target.id)['Call the plumber']['completed']


def test_a_merge_keeps_a_task_that_is_in_a_task_app_already(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    task = _task_id(user, 'Call the plumber')
    action_items.update_action_item(owner, task, {'exported': True, 'export_platform': 'synthetic'})
    _notes_write(owner, 'a', 'Call the plumber', trigger=ProcessingTrigger.USER_REPROCESS)  # Written anew, same id.
    _merge(owner, target, 'Call the plumber')
    (left,) = user.collection('action_items').stream()
    assert left.id == task and left.to_dict()['exported']


@pytest.mark.parametrize('case', ['own removed', 'absorbed removed', 'removed in the other source', 'hidden copy'])
def test_a_task_goes_on_when_its_owner_removed_an_equal_one(world, monkeypatch, case):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    task = _task_id(user, 'Call the plumber')
    if case == 'removed in the other source':
        _notes_write(owner, 'a', 'Call the plumber', trigger=ProcessingTrigger.SYNC_UPDATE)  # Remembers it.
        action_items.delete_action_item(owner, task)
        _notes_write(owner, 'b', 'Call the plumber')
    else:
        _absorb(owner, user, 'Call the plumber')
        (other,) = {row.id for row in user.collection('action_items').stream()} - {task}
        if case == 'hidden copy':
            user.collection('action_items').document(other).update({'deleted': True})
        else:
            action_items.delete_action_item(owner, task if case == 'own removed' else other)
    _merge(owner, target, 'Call the plumber')
    worker._delete_conversation_tasks(owner, 'a', target.id)  # A repeat changes nothing.
    assert _living(user, target.id) == ['Call the plumber'] and _living(user, 'a') == _living(user, 'b') == []


def test_a_removed_task_does_not_come_back_with_the_merged_notes(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    for trigger in (ProcessingTrigger.MERGE, ProcessingTrigger.SYNC_UPDATE):
        _notes_write(owner, 'a', 'Call the plumber', 'Water the plants', trigger=trigger)
    action_items.delete_action_item(owner, _task_id(user, 'Call the plumber'))
    _merge(owner, target, 'Call the plumber', 'Water the plants')
    assert _living(user, target.id) == ['Water the plants']


def test_notes_written_anew_silence_no_task_nobody_touched(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Send draft', 'Call plumber'])
    _notes_write(owner, 'a', 'Send the draft', 'Call the plumber')
    _notes_write(owner, 'a', 'Send draft', 'Call plumber', trigger=ProcessingTrigger.SYNC_UPDATE)
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    _merge(owner, target, 'Send draft', 'Call plumber')
    assert _living(user, target.id) == ['Call the plumber', 'Send draft']


def test_tasks_of_an_absorbed_conversation_that_nobody_touched_go_with_the_source(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    _absorb(owner, user, 'Water the plants')
    _merge(owner, target, 'Ring the plumber', 'Give the plants some water')
    assert _living(user, target.id) == ['Give the plants some water', 'Ring the plumber']


def test_a_done_task_does_not_come_back_in_other_words(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber', 'Water the plants'])
    _notes_write(owner, 'a', 'Call the plumber', 'Water the plants')
    for text in ('Call the plumber', 'Water the plants'):
        action_items.mark_action_item_completed(owner, _task_id(user, text))
    _merge(owner, target, 'Call the plumber about the leak', 'Water the plants', 'Water the plants on the balcony')
    # One item repeats the second task as it is, so the longer one is another task.
    assert _living(user, target.id) == ['Call the plumber', 'Water the plants', 'Water the plants on the balcony']


def test_a_task_touched_during_the_removal_goes_on_or_is_refused(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    task, taken = _task_id(user, 'Call the plumber'), []
    remove = action_item_refresh.carry_touched

    def then_done(*args, **kwargs):
        found = remove(*args, **kwargs)
        taken.append(action_items.mark_action_item_completed(owner, task))
        return found

    monkeypatch.setattr(action_item_refresh, 'carry_touched', then_done)
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert taken == [False] and [*user.collection('action_items').stream()] == []


def test_a_repeated_removal_hides_none_of_the_new_tasks(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    for trigger in (ProcessingTrigger.MERGE, ProcessingTrigger.SYNC_UPDATE):
        _notes_write(owner, 'a', 'Call the plumber', trigger=trigger)
    _merge(owner, target, 'Call the plumber')
    for _ in range(2):  # The source is still there: removing its audio failed.
        worker._delete_conversation_tasks(owner, 'a', target.id)
    assert _living(user, target.id) == ['Call the plumber']


def test_a_merge_takes_any_number_of_tasks_and_old_notes(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    user.collection('conversations').document('a').update({'structured': {'action_items': ['Call the plumber']}})
    batch = client.batch()
    for number in range(201):
        task = {'conversation_id': 'a', 'description': f'Order part {number}', 'source': 'manual'}
        batch.set(user.collection('action_items').document(f't{number}'), task)
    batch.commit()
    _merge(owner, target, 'Book a room', 'Order part 7')
    assert len(_living(user, target.id)) == 202 and 'Book a room' in _living(user, target.id)
    says = [{'description': text} for text in ('Order part 7', 'Pay the rent', '')]
    assert action_item_refresh.are_new(owner, target.id, says) == [False, True, True]


@pytest.mark.parametrize('deleted', [False, True])
def test_touched_tasks_follow_a_merged_conversation_that_another_one_absorbed(world, monkeypatch, deleted):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, 'a', 'Call the plumber', 'Water the plants')
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    user.collection('conversations').document('later').set({'status': 'completed'})
    target.update({'deleted': True, 'sync_merged_into': 'later'})
    if deleted:
        user.collection('deleted_conversations').document(target.id).set({'client_session_id': None})
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert _living(user, 'later') == ([] if deleted else ['Call the plumber'])
    assert len([*user.collection('action_items').stream()]) == (0 if deleted else 1)


def test_deleting_the_merged_conversation_takes_the_touched_tasks_too(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, 'a', 'Call the plumber')
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    user.collection('deleted_conversations').document(target.id).set({'client_session_id': None})
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert [*user.collection('action_items').stream()] == []


def _absorb_with_history(owner, user, *texts):
    """Like ``_absorb``, but d was refreshed before, so it has a receipt of its own."""
    donor = user.collection('conversations').document('d')
    donor.set({'status': 'completed'})
    _notes_write(owner, 'd', *texts)
    _notes_write(owner, 'd', *texts, trigger=ProcessingTrigger.SYNC_UPDATE)
    assert donor.get().to_dict()['action_item_refresh']['keys']
    donor.update({'deleted': True, 'sync_merged_into': 'a', 'smart_merge': {'survivor_id': 'a'}})
    user.collection('conversations').document('a').update({'sync_merged_from': ['d']})
    refresh_flow.transfer_donor(owner, 'd', 'a')
    worker._delete_conversation_tasks(owner, 'd')


def test_a_receipt_of_an_absorbed_conversation_hides_no_merged_task(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _absorb_with_history(owner, user, 'Call the plumber')
    for cid in ('a', 'b'):
        worker._keep_touched_tasks(owner, cid, target.id)
    _notes_write(owner, target.id, 'Call the plumber')
    monkeypatch.setattr(worker, 'MemoryService', Mock())
    monkeypatch.setattr(worker, 'retraction_can_be_skipped', lambda *a, **k: True)
    monkeypatch.setattr(worker, 'fence_record_audio_removal', lambda *a, **k: False)
    monkeypatch.setattr(worker, '_purge_rederive_priors', Mock())
    monkeypatch.setattr(worker, 'record_survivor_deleted', Mock())
    monkeypatch.setattr(worker, 'delete_conversation_audio_files', Mock())
    monkeypatch.setattr(worker, 'delete_vector', Mock())
    monkeypatch.setattr(worker, 'firestore_db', client)
    monkeypatch.setattr(conversation_tombstones, 'record_deletion', Mock())
    monkeypatch.setattr(conversations, 'delete_conversation', Mock())
    monkeypatch.setattr(conversations, 'delete_conversation_photos', Mock())
    for cid in ('a', 'b'):
        worker._delete_conversation_and_related_data(owner, cid, merged_into=target.id)
    assert _living(user, target.id) == ['Call the plumber']


def test_tasks_a_reprocess_replaced_are_not_removed_by_their_owner(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    for trigger in (ProcessingTrigger.MERGE, ProcessingTrigger.SYNC_UPDATE):
        _notes_write(owner, 'a', 'Call the plumber', 'Water the plants', trigger=trigger)
    _notes_write(owner, 'a', 'Call the plumber', 'Give the plants water', trigger=ProcessingTrigger.USER_REPROCESS)
    assert _living(user, 'a') == ['Call the plumber', 'Give the plants water']
    _merge(owner, target, 'Call the plumber', 'Water the plants')
    assert _living(user, target.id) == ['Call the plumber', 'Water the plants']


def test_an_open_task_goes_on_beside_an_equal_done_one_of_another_source(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    _notes_write(owner, 'b', 'Call the plumber')
    _merge(owner, target, 'Call the plumber')
    rows = [r.to_dict() for r in user.collection('action_items').stream()]
    assert sorted(bool(r['completed']) for r in rows if not r.get('deleted')) == [False, True]


def test_a_touched_task_stays_when_the_merged_conversation_was_merged_on_by_hand(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    worker._keep_touched_tasks(owner, 'a', target.id)
    user.collection('conversations').document('later').set({'status': 'completed'})
    # What merging the merged conversation by hand does to its row at the end.
    go_conversation_purge.delete_document(client, target, owner, target.id, 'later')
    assert not target.get().exists
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    worker._delete_conversation_tasks(owner, 'a', target.id)
    left = [r.to_dict() for r in user.collection('action_items').stream()]
    assert [r['description'] for r in left] == ['Call the plumber']


def test_a_task_that_moves_after_the_notes_were_written_replaces_their_copy(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    worker._keep_touched_tasks(owner, 'a', target.id)
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    looked = process_conversation.preserve_refresh_tasks

    def then_removed(*args):
        found = looked(*args)
        worker._delete_conversation_tasks(owner, 'a', target.id)
        return found

    monkeypatch.setattr(process_conversation, 'preserve_refresh_tasks', then_removed)
    _notes_write(owner, target.id, 'Call the plumber')
    assert _living(user, target.id) == ['Call the plumber']


@pytest.mark.parametrize('source', ['conversation', 'manual'])
def test_a_merge_source_can_have_many_tasks(world, monkeypatch, source):
    client, owner, user, target = _merged_world(world, monkeypatch)
    now = datetime.now(timezone.utc)
    for start in range(0, 1200, 400):
        batch = client.batch()
        for number in range(start, start + 400):
            batch.set(
                user.collection('action_items').document(f't{number}'),
                {'conversation_id': 'a', 'description': f'Order part {number}', 'source': source, 'updated_at': now},
            )
        batch.commit()
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert len(_living(user, target.id)) == (1200 if source == 'manual' else 0) and _living(user, 'a') == []


def test_later_words_join_a_merged_conversation_with_many_tasks(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    target.update({'external_data': {'merge_metadata': {'source_conversation_ids': ['a', 'b']}}})
    batch = client.batch()
    for number in range(201):
        task = {'conversation_id': 'a', 'description': f'Order part {number}', 'source': 'manual'}
        batch.set(user.collection('action_items').document(f't{number}'), task)
    batch.commit()
    _merge(owner, target, 'Book a room')
    _notes_write(owner, target.id, 'Book a room', 'Pay the rent', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert 'Pay the rent' in _living(user, target.id)


def test_a_task_removed_from_the_merged_conversation_stays_removed(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber', 'Water the plants'])
    _notes_write(owner, 'a', 'Call the plumber', 'Water the plants')
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    worker._keep_touched_tasks(owner, 'a', target.id)
    _notes_write(owner, target.id, 'Call the plumber', 'Water the plants')
    (copy,) = [
        r.id
        for r in user.collection('action_items').where('conversation_id', '==', target.id).stream()
        if r.to_dict()['description'] == 'Water the plants'
    ]
    action_items.delete_action_item(owner, copy)
    worker._delete_conversation_tasks(owner, 'a', target.id)
    assert _living(user, target.id) == ['Call the plumber']


def test_a_task_whose_first_move_failed_replaces_the_copy(world, monkeypatch):
    """The first move fails, the writer is between its look and its write when the removal moves the task."""
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    action_items.mark_action_item_completed(owner, _task_id(user, 'Call the plumber'))
    looked = process_conversation.preserve_refresh_tasks

    def then_removed(*args):
        found = looked(*args)
        worker._delete_conversation_tasks(owner, 'a', target.id)
        return found

    monkeypatch.setattr(process_conversation, 'preserve_refresh_tasks', then_removed)
    _notes_write(owner, target.id, 'Call the plumber')
    worker._delete_conversation_tasks(owner, 'b', target.id)
    assert _living(user, target.id) == ['Call the plumber']


def _act(owner, task, act):
    if act == 'done':
        action_items.mark_action_item_completed(owner, task)
    elif act == 'removed in the chat':  # As its tool does.
        action_items.update_action_item(owner, task, {'deleted': True, 'deleted_at': datetime.now(timezone.utc)})
    else:
        action_items.delete_action_item(owner, task)


def _clean_up(owner, target):
    for cid in ('a', 'b'):
        worker._delete_conversation_tasks(owner, cid, target.id)


@pytest.mark.parametrize('act', ['done', 'removed', 'removed in the chat'])
@pytest.mark.parametrize('old', ['Send the sales report to Ann', 'Send the final sales report to Ann'])
def test_what_its_owner_does_with_a_new_task_counts_for_the_old_one_it_repeats(world, monkeypatch, old, act):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=[old])
    _notes_write(owner, 'a', old)
    for cid in ('a', 'b') * 2:
        worker._keep_touched_tasks(owner, cid, target.id)
    _notes_write(owner, target.id, 'Send the sales report to Ann')
    (new,) = user.collection('action_items').where('conversation_id', '==', target.id).stream()
    _act(owner, new.id, act)
    _clean_up(owner, target)
    left = [row['completed'] for row in _tasks(user, target.id).values() if not row.get('deleted')]
    assert left == ([True] if act == 'done' else [])


@pytest.mark.parametrize('act', ['done', 'removed'])
@pytest.mark.parametrize('touched, other', [('a', 'b'), ('b', 'a')])
def test_what_its_owner_does_with_a_moved_task_counts_for_an_equal_one(world, monkeypatch, act, touched, other):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, touched, 'Call the plumber')
    task = _task_id(user, 'Call the plumber')
    action_items.update_action_item(owner, task, {'due_at': datetime(2027, 1, 2, tzinfo=timezone.utc)})
    _notes_write(owner, other, 'Call the plumber')
    for cid in ('a', 'b') * 2:
        worker._keep_touched_tasks(owner, cid, target.id)
    _notes_write(owner, target.id, 'Call the plumber')
    assert _living(user, target.id) == ['Call the plumber']
    _act(owner, task, act)
    _clean_up(owner, target)
    assert [row['completed'] for row in _tasks(user, target.id).values()] == ([True] if act == 'done' else [])


@pytest.mark.parametrize('noted', [[], ['Book the room']])
def test_a_task_removed_in_the_chat_does_not_take_an_open_one_of_another_source(world, monkeypatch, noted):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Send the final sales report to Ann'])
    _notes_write(owner, 'a', 'Send the final sales report to Ann')
    _act(owner, _task_id(user, 'Send the final sales report to Ann'), 'removed in the chat')
    _notes_write(owner, 'b', 'Send the sales report to Ann')
    for cid in ('a', 'b') * 2:
        worker._keep_touched_tasks(owner, cid, target.id)
    _notes_write(owner, target.id, *noted)
    _clean_up(owner, target)
    assert _living(user, target.id) == [*noted, 'Send the sales report to Ann']


@pytest.mark.parametrize('said', ['Call the plumber', 'Book the room'])
def test_a_new_task_that_stood_for_an_old_one_is_up_to_the_next_merge(world, monkeypatch, said):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    _merge(owner, target, 'Call the plumber')
    user.collection('conversations').document('later').set({'status': 'completed'})
    for removing in (False, True):
        worker._keep_touched_tasks(owner, target.id, 'later', removing=removing)
    _notes_write(owner, 'later', said)
    assert _living(user, 'later') == [said]


def _write_tasks(owner, cid, *tasks, trigger=ProcessingTrigger.MERGE):
    now = datetime.now(timezone.utc)
    process_conversation._write_action_items(
        owner,
        Conversation(
            id=cid,
            created_at=now,
            started_at=now,
            finished_at=now,
            structured=Structured(title='synthetic', overview='synthetic', action_items=list(tasks)),
            transcript_segments=[{'id': 'a', 'text': 'synthetic', 'start': 0, 'end': 1, 'is_user': False}],
        ),
        trigger,
    )


def test_a_merge_writes_every_task_of_its_notes(world, monkeypatch):
    """Two that say the same are two tasks, as a first processing writes them."""
    client, owner, user, target = _merged_world(world, monkeypatch)
    tasks = [
        ActionItem(description='Call mom', due_at=datetime(2027, 1, 2, tzinfo=timezone.utc)),
        ActionItem(description='Call mom', due_at=datetime(2027, 1, 9, tzinfo=timezone.utc)),
        ActionItem(description='Send the quarterly sales report to Ann'),
        ActionItem(description='Send the final quarterly sales report to Ann'),
        ActionItem(description='Book the room', completed=True),
    ]
    for _ in range(2):  # A repeat adds nothing.
        _write_tasks(owner, target.id, *tasks)
        rows = [row.to_dict() for row in user.collection('action_items').stream()]
        assert sorted((row['description'], row['due_at']) for row in rows if row['due_at']) == [
            ('Call mom', datetime(2027, 1, 2, tzinfo=timezone.utc)),
            ('Call mom', datetime(2027, 1, 9, tzinfo=timezone.utc)),
        ]
        assert len(rows) == 5 and [bool(row['completed_at']) for row in rows if row['completed']] == [True]
    twice = [ActionItem(description='Water the plants') for _ in range(2)]
    _write_tasks(owner, target.id, *twice, trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id).count('Water the plants') == 1  # Later words, as before.


def test_later_words_bring_a_task_back_that_a_reprocess_left_out(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, target.id, 'Call the plumber', 'Water the plants', 'Pay the rent')
    action_items.delete_action_item(owner, _task_id(user, 'Pay the rent'))
    _notes_write(owner, target.id, 'Call the plumber', trigger=ProcessingTrigger.USER_REPROCESS)
    later = ('Call the plumber', 'Water the plants', 'Pay the rent')
    _notes_write(owner, target.id, *later, trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id) == ['Call the plumber', 'Water the plants']


@pytest.mark.parametrize('then', ['later words', 'merge'])
@pytest.mark.parametrize('act', ['removed', 'removed in the chat'])
def test_a_removed_task_stays_removed_after_a_reprocess_left_it_out(world, monkeypatch, act, then):
    said = ('Call the plumber', 'Water the plants')
    client, owner, user, target = _merged_world(world, monkeypatch, listed=said)
    for trigger in (ProcessingTrigger.MERGE, ProcessingTrigger.SYNC_UPDATE):
        _notes_write(owner, 'a', *said, trigger=trigger)
    _act(owner, _task_id(user, 'Water the plants'), act)
    _notes_write(owner, 'a', 'Call the plumber', trigger=ProcessingTrigger.USER_REPROCESS)
    if then == 'merge':
        _merge(owner, target, *said)
    else:
        _notes_write(owner, 'a', *said, trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id if then == 'merge' else 'a') == ['Call the plumber']


@pytest.mark.parametrize('act', ['removed', 'reworded'])
def test_a_reprocess_records_its_tasks_when_the_owner_had_removed_all(world, monkeypatch, act):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, target.id, 'Call the plumber')
    action_items.delete_action_item(owner, _task_id(user, 'Call the plumber'))
    _notes_write(owner, target.id, 'Water the plants', 'Pay the rent', trigger=ProcessingTrigger.USER_REPROCESS)
    task = _task_id(user, 'Water the plants')
    if act == 'removed':
        action_items.delete_action_item(owner, task)
    else:
        action_items.update_action_item(owner, task, {'description': 'Paint the garden fence'})
    later = ('Call the plumber', 'Water the plants', 'Pay the rent')
    _notes_write(owner, target.id, *later, trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id) == (['Paint the garden fence'] if act == 'reworded' else []) + ['Pay the rent']


def test_the_record_of_a_reprocess(world, monkeypatch):
    """A task it keeps has all its wordings, one it left out has none, and what its owner removed stays."""
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, target.id, 'Call the plumber', 'Water the plants', 'Pay the rent', 'Order 3 lamps')
    receipt = user.collection('conversations').document(target.id)
    ids = {text: _task_id(user, text) for text in ('Call the plumber', 'Water the plants', 'Pay the rent')}
    recorded = receipt.get().to_dict()['action_item_refresh']
    keys = {**recorded['keys'], 'older wording': [ids['Call the plumber']], 'other wording': [ids['Water the plants']]}
    keys['shared wording'] = [ids['Call the plumber'], ids['Pay the rent']]
    receipt.update({'action_item_refresh': {**recorded, 'keys': keys}})
    _act(owner, ids['Pay the rent'], 'removed in the chat')
    action_items.update_action_item(owner, _task_id(user, 'Order 3 lamps'), {'status': 'cancelled'})
    _notes_write(owner, target.id, 'Call the plumber', 'Book the room', trigger=ProcessingTrigger.USER_REPROCESS)
    left = receipt.get().to_dict()['action_item_refresh']['keys']
    assert left['older wording'] == [ids['Call the plumber']] == [_task_id(user, 'Call the plumber')]
    assert left['shared wording'] == [ids['Call the plumber'], ids['Pay the rent']]
    assert 'other wording' not in left and ids['Water the plants'] not in sum(left.values(), [])
    assert [ids['Pay the rent']] in left.values() and [_task_id(user, 'Book the room')] in left.values()


def test_a_crowded_store_stops_a_reprocess_before_anything_goes(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, target.id, 'Call the plumber')
    crowded = Mock(side_effect=ValueError('Failed to commit transaction in 5 attempts.'))
    with monkeypatch.context() as broken:
        broken.setattr(action_item_refresh, 'stage_rewrite', crowded)
        with pytest.raises(ValueError):
            _notes_write(owner, target.id, 'Water the plants', trigger=ProcessingTrigger.USER_REPROCESS)
        assert not process_conversation.delete_action_item_vectors_batch.called
    assert _living(user, target.id) == ['Call the plumber']


def test_later_words_do_not_repeat_a_task_reworded_after_a_reprocess(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, target.id, 'Call the plumber', 'Water the plants')
    _notes_write(owner, target.id, 'Call the plumber', trigger=ProcessingTrigger.USER_REPROCESS)
    action_items.update_action_item(owner, _task_id(user, 'Call the plumber'), {'description': 'Fix the kitchen tap'})
    _notes_write(owner, target.id, 'Call the plumber', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id) == ['Fix the kitchen tap']


@pytest.mark.parametrize('before', ['reworded', 'in a task app'])
@pytest.mark.parametrize('after', ['removed', 'reworded'])
def test_what_its_owner_does_after_a_reprocess_stays_done(world, monkeypatch, before, after):
    """The reprocess keeps the task its owner changed. Later words must not bring that back."""
    client, owner, user, target = _merged_world(world, monkeypatch)
    said = ['Call the plumber', 'Water the plants']
    _notes_write(owner, 'a', *said)
    _notes_write(owner, 'a', *said, trigger=ProcessingTrigger.SYNC_UPDATE)
    change = {'description': 'Fix the kitchen tap'} if before == 'reworded' else {'apple_reminder_id': 'x'}
    action_items.update_action_item(owner, _task_id(user, 'Call the plumber'), change)
    _notes_write(owner, 'a', *said, trigger=ProcessingTrigger.USER_REPROCESS)
    kept = change.get('description', 'Call the plumber')
    assert _living(user, 'a') == [kept, 'Water the plants']
    if after == 'removed':
        action_items.delete_action_item(owner, _task_id(user, kept))
    else:
        action_items.update_action_item(owner, _task_id(user, kept), {'description': 'Paint the garden fence'})
    _notes_write(owner, 'a', *said, trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, 'a') == (['Paint the garden fence'] if after == 'reworded' else []) + ['Water the plants']


@pytest.mark.parametrize('then', ['later words', 'merge'])
def test_the_tasks_of_a_reprocess_that_wrote_none_come_back(world, monkeypatch, then):
    said = ('Call the plumber', 'Water the plants', 'Pay the rent')
    client, owner, user, target = _merged_world(world, monkeypatch, listed=said)
    for trigger in (ProcessingTrigger.MERGE, ProcessingTrigger.SYNC_UPDATE):
        _notes_write(owner, 'a', *said, trigger=trigger)
    action_items.delete_action_item(owner, _task_id(user, 'Pay the rent'))
    with monkeypatch.context() as broken:
        create = Mock(side_effect=RuntimeError('synthetic'))
        broken.setattr(action_items.FirestoreActionItems, 'create_batch', create)
        with pytest.raises(RuntimeError):
            _notes_write(owner, 'a', *said, trigger=ProcessingTrigger.USER_REPROCESS)
    if then == 'merge':
        _merge(owner, target, *said)
    else:
        _notes_write(owner, 'a', *said, trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id if then == 'merge' else 'a') == ['Call the plumber', 'Water the plants']


def test_a_merge_that_looks_while_a_reprocess_writes_loses_none_of_its_tasks(world, monkeypatch):
    said = ('Call the plumber', 'Water the plants')
    client, owner, user, target = _merged_world(world, monkeypatch, listed=said)
    for trigger in (ProcessingTrigger.MERGE, ProcessingTrigger.SYNC_UPDATE):
        _notes_write(owner, 'a', *said, trigger=trigger)
    create = action_item_refresh.replace

    def late(*args, **kwargs):
        for cid in ('a', 'b') * 2:
            worker._keep_touched_tasks(owner, cid, target.id)
        return create(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(action_item_refresh, 'replace', late)
        _notes_write(owner, 'a', 'Call the plumber', 'Mow the lawn', trigger=ProcessingTrigger.USER_REPROCESS)
    _notes_write(owner, target.id, *said, 'Mow the lawn')
    _clean_up(owner, target)
    assert _living(user, target.id) == ['Call the plumber', 'Mow the lawn', 'Water the plants']


@pytest.mark.parametrize('failing', ['create_batch', 'delete_documents'])
def test_a_reprocess_that_stops_halfway_loses_no_task(world, monkeypatch, failing):
    client, owner, user, target = _merged_world(world, monkeypatch)
    _notes_write(owner, target.id, 'Call the plumber', 'Water the plants')
    action_items.delete_action_item(owner, _task_id(user, 'Water the plants'))
    with monkeypatch.context() as broken:
        broken.setattr(action_items.FirestoreActionItems, failing, Mock(side_effect=RuntimeError('synthetic')))
        with pytest.raises(RuntimeError, match='synthetic'):
            _notes_write(owner, target.id, 'Order 3 lamps', trigger=ProcessingTrigger.USER_REPROCESS)
    left = _living(user, target.id)
    assert left == ['Call the plumber']
    _notes_write(owner, target.id, *left, 'Water the plants', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id) == left


def test_a_reprocess_keeps_the_task_whose_copy_was_hidden(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    _notes_write(owner, target.id, 'Call the plumber', 'Water the plants')
    (old,) = _tasks_with_ids(user, 'a')
    action_items.update_action_item(owner, old, {'due_at': datetime(2027, 1, 5, tzinfo=timezone.utc)})
    _clean_up(owner, target)
    _notes_write(owner, target.id, 'Water the plants', trigger=ProcessingTrigger.USER_REPROCESS)
    assert _living(user, target.id) == ['Call the plumber', 'Water the plants']
    assert not _tasks_with_ids(user, target.id)[old].get('deleted')
    _notes_write(owner, target.id, 'Call the plumber', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id) == ['Call the plumber', 'Water the plants']


@pytest.mark.parametrize('late', [False, True])
def test_of_two_equal_tasks_due_on_two_days_a_merge_keeps_both(world, monkeypatch, late):
    """Its owner moved one of them to a third day, before the merged notes were written or after."""
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call mom', 'Call mom'])
    day = lambda number: datetime(2027, 1, number, tzinfo=timezone.utc)
    said = lambda: [ActionItem(description='Call mom', due_at=day(number)) for number in (2, 9)]
    _write_tasks(owner, 'a', *said())
    (first,) = [i for i, row in _tasks_with_ids(user, 'a').items() if row['due_at'] == day(2)]
    move = lambda: action_items.update_action_item(owner, first, {'due_at': day(3)})
    if not late:
        move()
    for cid in ('a', 'b') * 2:
        worker._keep_touched_tasks(owner, cid, target.id)
    _write_tasks(owner, target.id, *said())
    if late:
        move()
    _clean_up(owner, target)
    left = [row['due_at'] for row in _tasks_with_ids(user, target.id).values() if not row.get('deleted')]
    assert sorted(left) == [day(3), day(9)]


@pytest.mark.parametrize(
    'act, day, left',
    [
        ('done', 9, [(3, False), (9, True)]),
        ('done', 2, [(2, True), (3, False), (9, False)]),
        ('removed', 2, [(3, False), (9, False)]),
        # Which of the two it was, nothing says. Rather back than lost.
        ('removed', 9, [(3, False), (9, False)]),
    ],
)
def test_of_two_equal_new_tasks_what_happened_to_one_counts_once(world, monkeypatch, act, day, left):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call mom', 'Call mom'])
    due = lambda number: datetime(2027, 1, number, tzinfo=timezone.utc)
    on = lambda cid, number: [i for i, row in _tasks_with_ids(user, cid).items() if row['due_at'] == due(number)][0]
    said = [ActionItem(description='Call mom', due_at=due(number)) for number in (2, 9)]
    _write_tasks(owner, 'a', *said)
    for cid in ('a', 'b') * 2:
        worker._keep_touched_tasks(owner, cid, target.id)
    _write_tasks(owner, target.id, *said)
    action_items.update_action_item(owner, on('a', 2), {'due_at': due(3)})
    _act(owner, on(target.id, day), act)
    _clean_up(owner, target)
    rows = [row for row in _tasks_with_ids(user, target.id).values() if not row.get('deleted')]
    assert sorted((row['due_at'].day, bool(row.get('completed'))) for row in rows) == left


def test_a_new_task_done_after_the_account_generation_moved_on_stays_done(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    worker._keep_touched_tasks(owner, 'a', target.id)
    _notes_write(owner, target.id, 'Call the plumber')
    (new,) = _tasks_with_ids(user, target.id)
    user.collection('task_intelligence_control').document('state').set({'account_generation': 1})
    action_items.mark_action_item_completed(owner, new)
    _clean_up(owner, target)
    assert [row.get('completed') for row in _tasks_with_ids(user, target.id).values()] == [True]


def test_a_new_task_retired_during_the_merge_does_not_come_back(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    worker._keep_touched_tasks(owner, 'a', target.id)
    _notes_write(owner, target.id, 'Call the plumber')
    action_items.retire_action_items_for_conversation(owner, target.id, active_ids=[])
    _clean_up(owner, target)
    assert _living(user, target.id) == []


def test_a_record_from_before_a_reprocess_silences_no_task_at_any_look(world, monkeypatch):
    """The reprocess ran before replaced tasks were recorded. Only the task it wrote anew shows that, and it moves."""
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber', 'Pay the rent'])
    for trigger in (ProcessingTrigger.MERGE, ProcessingTrigger.SYNC_UPDATE):
        _notes_write(owner, 'a', 'Call the plumber', 'Water the plants', trigger=trigger)
    ref = user.collection('conversations').document('a')
    earlier = ref.get().to_dict()['action_item_refresh']
    _notes_write(owner, 'a', 'Call the plumber', 'Pay the rent', trigger=ProcessingTrigger.USER_REPROCESS)
    ref.update({'action_item_refresh': earlier})  # Simulate an old writer that did not update its record.
    action_items.mark_action_item_completed(owner, _task_id(user, 'Pay the rent'))
    _merge(owner, target, 'Call the plumber', 'Water the plants', 'Pay the rent')
    assert _living(user, target.id) == ['Call the plumber', 'Pay the rent', 'Water the plants']


def test_a_merge_writes_its_tasks_when_the_account_generation_moved_on(world, monkeypatch):
    said = ['Call the plumber', 'Water the plants', 'Pay the rent']
    client, owner, user, target = _merged_world(world, monkeypatch, listed=said)
    _notes_write(owner, 'a', *said)
    action_items.update_action_item(owner, _task_id(user, 'Call the plumber'), {'description': 'Fix the kitchen tap'})
    worker._keep_touched_tasks(owner, 'a', target.id)
    user.collection('task_intelligence_control').document('state').set({'account_generation': 1})
    _notes_write(owner, target.id, 'Call the plumber', 'Water the plants')
    action_items.mark_action_item_completed(owner, _task_id(user, 'Pay the rent'))
    assert _living(user, target.id) == ['Fix the kitchen tap', 'Water the plants']
    _clean_up(owner, target)
    assert _living(user, target.id) == ['Fix the kitchen tap', 'Pay the rent', 'Water the plants']
    assert {row['account_generation'] for row in _tasks(user, target.id).values()} == {1}
    _notes_write(owner, target.id, 'Book the room', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id) == ['Book the room', 'Fix the kitchen tap', 'Pay the rent', 'Water the plants']


def test_an_automatic_merge_takes_a_merged_conversation_with_many_tasks(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    batch = client.batch()
    for number in range(201):
        task = {'conversation_id': target.id, 'description': f'Order part {number}', 'source': 'manual'}
        batch.set(user.collection('action_items').document(f't{number}'), task)
    batch.commit()
    user.collection('conversations').document('later').set({'status': 'completed', 'sync_merged_from': [target.id]})
    target.update({'deleted': True, 'sync_merged_into': 'later'})
    refresh_flow.transfer_donor(owner, target.id, 'later')
    _notes_write(owner, 'later', 'Pay the rent', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert len(_living(user, 'later')) == 202


def test_a_merge_whose_notes_have_no_usable_task_replaces_none(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch)
    task = {'conversation_id': target.id, 'description': 'Call the plumber', 'source': 'manual'}
    replaced = Mock()
    monkeypatch.setattr(process_conversation.action_items_db, 'delete_action_items_for_conversation', replaced)
    _notes_write(owner, target.id, ' ')
    assert not replaced.called and _living(user, target.id) == []
    user.collection('action_items').document('t').set(task)
    _notes_write(owner, target.id, ' ')
    assert not replaced.called and _living(user, target.id) == ['Call the plumber']


def test_a_reworded_task_that_moved_does_not_come_back_with_later_words(world, monkeypatch):
    client, owner, user, target = _merged_world(world, monkeypatch, listed=['Call the plumber'])
    _notes_write(owner, 'a', 'Call the plumber')
    action_items.update_action_item(owner, _task_id(user, 'Call the plumber'), {'description': 'Fix the kitchen tap'})
    _merge(owner, target, 'Book the room')
    _notes_write(owner, target.id, 'Call the plumber', 'Book the room', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert _living(user, target.id) == ['Book the room', 'Fix the kitchen tap']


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
    for reader in ('get_conversation', 'get_conversation_raw_snapshot'):
        monkeypatch.setattr(
            conversations, reader, lambda _uid, cid: user.collection('conversations').document(cid).get().to_dict()
        )
    bucket = Mock(spec=['list_blobs'], list_blobs=Mock(return_value=[]))
    monkeypatch.setattr('utils.other.storage.get_private_cloud_sync_bucket', lambda: bucket)
    fail_once = True

    def delete_source(_uid, cid, target_id, *, cleanup=None):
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
    bucket.list_blobs.assert_called()
    notify.assert_called_once_with(owner, target.id, ['a', 'b'])
    assert client.collection(merges.COLLECTION).document(job['job_id']).get().to_dict()['status'] == 'completed'


def test_semantic_duplicate_remains_admissible_without_a_transfer_receipt(world):
    client, owner, user = world
    user.collection('conversations').document('a').set(
        {'status': 'completed', 'dream_duplicate': True, 'dream_duplicate_of': 'similar-conversation'}
    )
    user.collection('conversations').document('b').set({'status': 'completed'})
    assert merges.admit(owner, ['a', 'b'], False, firestore_client=client) is not None

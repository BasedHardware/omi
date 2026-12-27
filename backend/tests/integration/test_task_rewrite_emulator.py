"""Writing a conversation's notes again never undoes what a person did to its tasks.

The real writer against real Firestore transactions. Only reminders, search vectors and task apps are stubbed.

FIRESTORE_EMULATOR_HOST=127.0.0.1:8798 .venv/bin/python -m pytest tests/integration/test_task_rewrite_emulator.py
"""

import os
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from google.api_core.exceptions import Aborted, InvalidArgument
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.batch import WriteBatch
from google.cloud.firestore_v1.transaction import Transaction

from config.action_item_similarity import sketch
from database import _client, action_item_refresh, action_items, conversations, go_conversation_purge, space_store
from database import conversations_v3, conversations_v3_leases as leases
from database.firestore_transaction_retry import DEFAULT_MAX_ATTEMPTS, FirestoreContentionExhausted
from database.home_feed_writer import augment_home_writes
from routers import action_items as routes
from database.action_item_sync import get_action_items_sync_page
from models.transcript_segment import TranscriptSegment
from models.structured import ActionItem, Structured
from models.conversation import Conversation
from utils.conversations import action_item_refresh as refresh_flow
from utils.conversations import process_conversation as writer
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.v3 import size_check
from utils.firestore_document_size import estimate_firestore_value_bytes

NOW = datetime.now(timezone.utc)
REPROCESS = ProcessingTrigger.USER_REPROCESS
REWRITES = [REPROCESS, ProcessingTrigger.SYNC_UPDATE, 'second finish']


@pytest.fixture(scope='session', autouse=True)
def initialize_firebase():
    """The loopback fixture uses anonymous Firestore."""
    yield


class Person:
    """One synthetic account with one conversation, 'c'."""

    def __init__(self, client):
        self.client = client
        self.uid = f'task-rewrite-{uuid4().hex}'
        self.user = client.collection('users').document(self.uid)
        self.ref = self.user.collection('conversations').document('c')
        self.tasks = self.user.collection('action_items')

    def notes(self, *tasks, trigger=REPROCESS):
        """Write the conversation's notes, then its tasks. ``tasks`` are texts, or (text, due) pairs."""
        write_tasks = self.save(*tasks, trigger=trigger)
        return write_tasks()

    def save(self, *tasks, trigger=REPROCESS):
        items = [
            (
                t
                if isinstance(t, ActionItem)
                else ActionItem(description=t) if isinstance(t, str) else ActionItem(description=t[0], due_at=t[1])
            )
            for t in tasks
        ]
        structured = Structured(title='Paint', overview='', action_items=items)
        conversation = Conversation(
            id='c',
            created_at=NOW,
            started_at=NOW,
            finished_at=NOW,
            structured=structured,
            sync_content_revision=1,
            transcript_segments=[TranscriptSegment(id='s1', text='A turn', is_user=True, start=0, end=1)],
        )
        saved = {'id': 'c', 'sync_content_revision': 1, 'structured': structured.model_dump()}
        job = None
        if trigger == 'second finish':
            trigger, job = ProcessingTrigger.CAPTURE_END, uuid4().hex
            saved.update(task_capture_pending_job_id=job, finalization_job_id=job)
        self.ref.set(saved, merge=True)

        def write_tasks():
            writer._write_action_items(self.uid, conversation, trigger, finalization_job_id=job)
            return conversation

        return write_tasks

    def rows(self):
        return {row.id: row.to_dict() for row in self.tasks.stream()}

    def said(self):
        return sorted(row['description'] for row in self.rows().values() if not row.get('deleted'))

    def task(self, text):
        return next(task_id for task_id, row in self.rows().items() if row['description'] == text)

    def edit(self, text, **fields):
        assert action_items.update_action_item(self.uid, self.task(text), fields)

    def delete(self, text):
        action_items.delete_action_item(self.uid, self.task(text))

    def type(self, text):
        return action_items.create_action_item(
            self.uid, {'description': text, 'completed': False, 'conversation_id': 'c', 'source': 'manual'}
        )

    def listed(self):
        return [(i['description'], i['completed']) for i in self.ref.get().to_dict()['structured']['action_items']]


@pytest.fixture
def person(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('requires a loopback Firestore emulator')
    assert urlsplit('http://' + host).hostname in {'127.0.0.1', 'localhost', '::1'}
    client = firestore.Client(project='demo-task-rewrite', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(action_items, '_purge_proactivity_source', lambda *args: None)
    for name in ('upsert_action_item_vectors_batch', 'delete_action_item_vectors_batch', 'emit_product_event'):
        monkeypatch.setattr(writer, name, MagicMock())
    for name in ('send_action_item_data_message', 'sync_action_item_reminder', 'submit_with_context'):
        monkeypatch.setattr(writer, name, MagicMock())
    monkeypatch.setattr('utils.conversations.action_item_refresh.submit_with_context', MagicMock())
    monkeypatch.setattr('database.conversations._sync_conversation_search_index', MagicMock())
    yield Person(client)
    client.close()


CHANGES = {
    'finished': lambda p: p.edit('Buy paint', completed=True),
    'cancelled': lambda p: p.edit('Buy paint', status='cancelled'),
    'reworded': lambda p: p.edit('Buy paint', description='Ask Kim about colours'),
    'new due': lambda p: p.edit('Buy paint', due_at=NOW + timedelta(days=3)),
    'exported': lambda p: p.edit('Buy paint', exported=True, export_platform='todoist', export_date=NOW),
    'reworded, then exported': lambda p: p.edit(
        'Buy paint', description='Ask Kim about colours', exported=True, export_platform='asana', export_date=NOW
    ),
    'reworded in Apple Reminders': lambda p: p.edit(
        'Buy paint', description='Ask Kim about colours', apple_reminder_id='r', export_platform='apple_reminders'
    ),
    'waiting for Apple Reminders': lambda p: p.edit('Buy paint', sync_requested=True),
}


@pytest.mark.parametrize('trigger', REWRITES)
@pytest.mark.parametrize('change', CHANGES)
def test_a_changed_task_stays_exactly_as_it_was_left(person, change, trigger):
    person.notes('Buy paint', 'Call the plumber', trigger='second finish')
    CHANGES[change](person)
    before = {i: row for i, row in person.rows().items() if row['description'] != 'Call the plumber'}
    for again in (['Buy paint', 'Call the plumber'], ['Call the plumber'], ['Buy paint', 'Call the plumber']):
        person.notes(*again, trigger=trigger)
        rows = person.rows()
        assert {i: rows.pop(i, None) for i in before} == before
        assert [row['description'] for row in rows.values()] == ['Call the plumber']


@pytest.mark.parametrize('trigger', REWRITES)
@pytest.mark.parametrize('others', [[], ['Call the plumber']])
def test_a_deleted_task_does_not_come_back(person, trigger, others):
    person.notes('Buy paint', *others, trigger='second finish')
    person.delete('Buy paint')
    for _ in range(2):
        person.notes('Buy paint', *others, trigger=trigger)
        assert person.said() == others
        assert [text for text, _ in person.listed()] == others


@pytest.mark.parametrize('trigger', REWRITES)
def test_a_typed_task_stays_and_is_not_repeated(person, trigger):
    person.notes('Call the plumber', trigger='second finish')
    typed = person.type('Buy paint')
    before = person.rows()[typed]
    person.notes('Buy paint', 'Call the plumber', trigger=trigger)
    assert person.rows()[typed] == before
    assert person.said() == ['Buy paint', 'Call the plumber']


@pytest.mark.parametrize('trigger', REWRITES)
def test_an_accepted_suggestion_is_the_persons_own(person, trigger):
    person.notes('Call the plumber', trigger='second finish')
    accepted = {'description': 'Buy paint', 'completed': False, 'conversation_id': 'c', 'source': 'conversation'}
    person.tasks.document('accepted').set({**accepted, 'candidate_id': 'suggestion', 'account_generation': 0})
    before = person.rows()['accepted']
    person.notes('Send the quote', trigger=trigger)
    assert person.rows()['accepted'] == before


def test_a_task_with_an_unknown_history_survives_a_rewrite(person):
    person.notes('Buy paint')
    task = person.task('Buy paint')
    person.tasks.document(task).update({'updated_at': None})
    person.notes('Call the plumber')
    assert person.task('Buy paint') == task
    assert person.said() == ['Buy paint', 'Call the plumber']


def test_untouched_tasks_follow_the_new_notes_and_the_same_ones_keep_their_row(person):
    due = NOW + timedelta(days=1)
    person.notes('Buy paint', ('Call the plumber', due), 'Send the quote')
    before = person.rows()
    kept = person.task('Buy paint')
    person.notes('Buy paint', ('Call the plumber', due + timedelta(days=1)), 'Measure the hall')
    assert person.rows()[kept] == before[kept]
    assert person.said() == ['Buy paint', 'Call the plumber', 'Measure the hall']
    assert len(person.rows()) == 3
    cancelled = {call.kwargs['action_item_id'] for call in writer.sync_action_item_reminder.call_args_list}
    assert cancelled == {i for i, row in before.items() if row['description'] == 'Call the plumber'}


def test_the_new_notes_list_shows_what_the_person_did(person):
    person.notes('Buy paint', 'Call the plumber', 'Send the quote')
    person.edit('Buy paint', completed=True)
    person.edit('Call the plumber', description='Call Kim')
    person.delete('Send the quote')
    conversation = person.notes('Buy paint', 'Call the plumber', 'Send the quote', 'Measure the hall')
    expected = [('Buy paint', True), ('Call Kim', False), ('Measure the hall', False)]
    assert person.listed() == expected
    assert [(item.description, item.completed) for item in conversation.structured.action_items] == expected


def _before_the_commit(monkeypatch, act):
    """Run ``act`` once per thread at the last moment before the writer's transaction (or after its first list)."""
    ran = threading.local()

    def once():
        if not getattr(ran, 'done', False):
            ran.done = True
            act()

    listed, run = action_items.get_action_items_by_conversation, space_store.FirestoreSpaceStore._run

    def list_then_act(*args, **kwargs):
        rows = listed(*args, **kwargs)
        once()
        return rows

    def act_then_run(*args, **kwargs):
        once()
        return run(*args, **kwargs)

    monkeypatch.setattr(action_items, 'get_action_items_by_conversation', list_then_act)
    monkeypatch.setattr(space_store.FirestoreSpaceStore, '_run', act_then_run)


@pytest.mark.parametrize('change', ['finished', 'reworded', 'deleted', 'typed', 'moved'])
def test_a_change_made_while_the_notes_were_being_written_wins(person, monkeypatch, change):
    person.notes('Buy paint')
    paint = person.task('Buy paint')
    acts = {
        **CHANGES,
        'deleted': lambda p: p.delete('Buy paint'),
        'typed': lambda p: p.type('Ask Kim about colours'),
        'moved': lambda p: p.edit('Buy paint', conversation_id='other'),
    }
    _before_the_commit(monkeypatch, lambda: acts[change](person))
    person.notes('Buy paint')
    rows = person.rows()
    if change == 'deleted':
        assert rows == {}
    elif change == 'typed':
        assert person.said() == ['Ask Kim about colours', 'Buy paint']
    else:
        assert list(rows) == [paint]
        assert rows[paint]['completed'] == (change == 'finished')
        assert rows[paint]['conversation_id'] == ('other' if change == 'moved' else 'c')


@pytest.mark.parametrize('earlier', [[], ['Send the quote']])
def test_two_workers_write_the_tasks_once(person, monkeypatch, earlier):
    person.notes(*earlier)
    together = threading.Barrier(2)
    _before_the_commit(monkeypatch, lambda: together.wait(timeout=20))
    with ThreadPoolExecutor(2) as pool:
        for work in [pool.submit(person.notes, 'Buy paint', 'Call the plumber') for _ in range(2)]:
            work.result(timeout=60)
    assert person.said() == ['Buy paint', 'Call the plumber']


class Stopped(BaseException):
    """The worker's process is gone: no handler runs."""


@pytest.mark.parametrize('trigger', [REPROCESS, 'second finish'])
@pytest.mark.parametrize('when', ['before', 'after'])
def test_a_worker_stopped_at_any_commit_loses_no_task_and_a_retry_finishes(person, monkeypatch, when, trigger):
    person.notes('Buy paint', 'Send the quote', 'Call the plumber')
    person.edit('Call the plumber', completed=True)
    commits, stop_at = 0, 0  # Zero: never stop.

    def stopping(commit):
        def wrapped(*args, **kwargs):
            nonlocal commits
            commits += 1
            if when == 'before' and commits == stop_at:
                raise Stopped()
            result = commit(*args, **kwargs)
            if commits == stop_at:
                raise Stopped()
            return result

        return wrapped

    monkeypatch.setattr(Transaction, '_commit', stopping(Transaction._commit))
    monkeypatch.setattr(WriteBatch, 'commit', stopping(WriteBatch.commit))
    texts = [('Measure the hall', 'Buy paint'), ('Send the quote', 'Buy paint')]
    for stop in range(1, 10):
        new, previous = texts[stop % 2], person.said()
        written = sorted([*new, 'Call the plumber'])
        write_tasks = person.save(*new, trigger=trigger)
        commits, stop_at = 0, stop
        try:
            write_tasks()
        except (Stopped, ValueError):  # The SDK cannot roll back what it has committed: ValueError.
            assert person.said() in (previous, written)
            stop_at = 0
            write_tasks()
            assert person.said() == written
        else:
            assert stop > 1
            return
    pytest.fail('the writer never finished')


@pytest.mark.parametrize('trigger', REWRITES)
def test_a_deleted_task_stays_deleted_when_there_are_too_many_to_remember(person, trigger):
    many = [f'Paint wall {number}' for number in range(201)]
    person.notes(*many, trigger='second finish')
    assert len(person.rows()) == 201
    person.delete('Paint wall 7')
    person.edit('Paint wall 8', description='Ask Kim about colours')
    before = person.rows()
    person.notes(*many, 'Buy a ladder', trigger=trigger)
    assert person.rows() == before


@pytest.mark.parametrize('trigger', [REPROCESS, 'second finish'])
@pytest.mark.parametrize('gone', ['removed', 'marked', 'deleted', 'discarded'])
def test_a_conversation_deleted_while_its_notes_were_being_written_gets_no_tasks(person, monkeypatch, gone, trigger):
    person.notes('Send the quote')
    before = person.rows()
    remove = {
        'removed': person.ref.delete,
        # A delete writes its marker first, and can stop there.
        'marked': lambda: person.user.collection('deleted_conversations').document('c').set({}),
        'deleted': lambda: person.ref.update({'deleted': True}),
        'discarded': lambda: person.ref.update({'discarded': True, 'sync_relevance_user_kept': False}),
    }
    _before_the_commit(monkeypatch, remove[gone])
    person.notes('Buy paint', trigger=trigger)
    assert person.rows() == before
    writer.sync_action_item_reminder.assert_not_called()
    writer.delete_action_item_vectors_batch.assert_not_called()


def test_a_discarded_conversation_being_restored_gets_its_tasks(person):
    person.ref.set({'discarded': True, 'sync_relevance_user_kept': True})  # Hidden until the restore finishes.
    person.notes('Buy paint')
    assert person.said() == ['Buy paint']


def test_tasks_with_the_same_words_each_show_their_own_state(person):
    monday, friday, sunday = (NOW + timedelta(days=days) for days in (1, 5, 7))
    twice = [('Buy paint', monday), ('Buy paint', friday)]
    person.notes(*twice, 'Call the plumber', 'Send the quote')
    ids = {row['due_at']: i for i, row in person.rows().items()}
    assert action_items.update_action_item(person.uid, ids[friday], {'completed': True})
    person.edit('Call the plumber', due_at=sunday)
    person.edit('Send the quote', status='cancelled')
    conversation = person.notes(*reversed(twice), 'Call the plumber', 'Send the quote')
    listed = person.ref.get().to_dict()['structured']['action_items']
    assert [(i['description'], i['due_at'], i['completed'], i['target_task_id']) for i in listed] == [
        ('Buy paint', friday, True, ids[friday]),
        ('Buy paint', monday, False, ids[monday]),
        ('Call the plumber', sunday, False, person.task('Call the plumber')),
    ]
    assert [item.model_dump() for item in conversation.structured.action_items] == listed


@pytest.mark.parametrize('trigger', [REPROCESS, 'second finish'])
@pytest.mark.parametrize('left', ['task', 'full receipt'])
def test_a_task_from_before_an_account_reset_does_not_block_a_new_one(person, left, trigger):
    person.notes('Buy paint', trigger='second finish')
    person.edit('Buy paint', completed=True)
    if left == 'full receipt':
        person.ref.update({'action_item_refresh.full': True})
    old = person.rows()
    person.user.collection('task_intelligence_control').document('state').set({'account_generation': 1})
    for _ in range(2):
        person.notes('Buy paint', trigger=trigger)
        rows = person.rows()
        assert {i: rows.pop(i, None) for i in old} == old
        assert [(row['description'], row['account_generation']) for row in rows.values()] == [('Buy paint', 1)]
        assert person.listed() == [('Buy paint', False)]


def test_notes_without_tasks_leave_the_tasks_and_no_receipt(person):
    person.notes(trigger='second finish')
    assert 'action_item_refresh' not in person.ref.get().to_dict()
    person.notes('Buy paint')
    person.notes()
    assert person.said() == ['Buy paint']


def _merge_source(person, name, task_id, text, **fields):
    person.user.collection('conversations').document(name).set({'id': name, **fields})
    row = {'description': text, 'completed': False, 'conversation_id': name, 'source': 'conversation'}
    person.tasks.document(task_id).set({**row, 'account_generation': 0, 'created_at': NOW, 'updated_at': NOW})


@pytest.mark.parametrize('task_id', ['0000-hidden', 'zzzz-hidden'])
def test_the_hidden_copy_of_an_automatic_merge_never_replaces_the_live_task(person, task_id):
    person.notes('Buy paint', 'Call the plumber')
    _merge_source(person, 'source', task_id, 'Buy paint', deleted=True, smart_merge={'survivor_id': 'c'})
    action_item_refresh.reconcile(person.uid, 'c', [], expected_revision=None, donor_id='source')
    assert person.rows()[task_id]['deleted']

    person.notes('Buy paint', 'Call the plumber')
    assert person.said() == ['Buy paint', 'Call the plumber']


@pytest.mark.parametrize('due', [None, NOW + timedelta(days=2)])
def test_the_hidden_copy_of_a_manual_merge_does_not_come_back_as_an_open_task(person, due):
    person.notes('Buy the new paint')
    _merge_source(person, 'source', 'finished', 'Buy new paint')
    assert action_items.update_action_item(person.uid, 'finished', {'completed': True})
    action_item_refresh.carry_touched(person.uid, 'source', 'c', removing=True)
    before = person.said()
    assert before == ['Buy new paint']

    writer.upsert_action_item_vectors_batch.reset_mock()
    person.notes(('Buy the new paint', due))
    assert person.said() == before
    writer.upsert_action_item_vectors_batch.assert_not_called()


def test_requests_for_one_rewrite(person, monkeypatch):
    person.notes('Buy paint', 'Send the quote', 'Call the plumber')
    write_tasks = person.save('Buy paint', 'Send the quote', 'Measure the hall')
    commits = Counter()

    def counted(name, commit):
        def wrapped(self, *args, **kwargs):
            commits[name] += 1
            commits['writes'] += len(self._write_pbs)
            return commit(self, *args, **kwargs)

        return wrapped

    monkeypatch.setattr(Transaction, '_commit', counted('commits', Transaction._commit))
    monkeypatch.setattr(WriteBatch, 'commit', counted('commits', WriteBatch.commit))
    write_tasks()
    # One new task, one replaced one and the conversation's receipt.
    assert commits == {'commits': 1, 'writes': 3}


def cited(text):
    return ActionItem(description=text, source_segment_ids=['s1'])


@pytest.mark.parametrize(
    'trigger', [*REWRITES, ProcessingTrigger.SERVER_RECOVERY, ProcessingTrigger.MERGE, ProcessingTrigger.CAPTURE_END]
)
@pytest.mark.parametrize('many', [False, True])
def test_the_record_of_a_removal_holds_no_words(person, trigger, many):
    person.notes(cited('Call the plumber'))
    task = person.task('Call the plumber')
    person.ref.update({'action_item_refresh': firestore.DELETE_FIELD})  # From before enrollment.
    if many:
        action_items.delete_action_items_batch(person.uid, [task, 'missing'])
    else:
        person.delete('Call the plumber')
    record = person.ref.get().to_dict()['action_item_refresh']
    entry = record['removed'][task]
    assert entry['lines'] == ['s1'] and entry['sketch'] == sketch('Call the plumber', task)
    assert list(record['keys'].values()) == [[task]] and 'plumber' not in str(record)
    for _ in range(2):
        person.notes(cited('Call-the-plumber'), cited('Pay rent'), trigger=trigger)
        assert person.said() == ['Pay rent']
        assert person.listed() == [('Pay rent', False)]
    person.tasks.document('lone').set({'conversation_id': 'nowhere', 'description': 'Call mom'})
    assert action_items.delete_action_item(person.uid, 'lone')
    assert not person.user.collection('conversations').document('nowhere').get().exists


def test_a_republished_card_keeps_deletions_and_edits(person):
    person.notes('Call the plumber', 'Pay rent')
    person.ref.update({'started_at': NOW, 'finished_at': NOW, 'created_at': NOW, 'status': 'completed'})
    person.delete('Call the plumber')
    person.edit('Pay rent', description='Ask Kim')
    receipt = person.ref.get().to_dict()['action_item_refresh']
    token = leases.acquire(person.uid, 'builder', firestore_client=person.client)
    card = conversations_v3.decode_row(person.uid, person.ref.get())
    assert card is not None
    row = {**card, 'status': 'processing', 'kind': 'conversation', 'v3_recording_ids': []}
    encoded, field, size = size_check.sizes(person.uid, row, card)
    _, _, without = size_check.sizes(person.uid, row, {k: v for k, v in card.items() if k != '_v3_task_receipt_bytes'})
    assert 'action_item_refresh' not in card and 'action_item_refresh' not in encoded
    assert field >= estimate_firestore_value_bytes(receipt)
    assert size - without == len('action_item_refresh') + 1 + estimate_firestore_value_bytes(receipt)
    conversations_v3.commit_projection(person.uid, token, {}, {'c': card}, [row], {}, firestore_client=person.client)
    stored = person.ref.get().to_dict()
    assert stored.get('action_item_refresh') == receipt
    assert '_v3_task_receipt_bytes' not in stored and '_v3_revision' not in stored
    person.notes('Call the plumber', 'Pay rent')
    assert person.said() == ['Ask Kim']


def _translate_size_error(monkeypatch):
    commit = getattr(Transaction, '_commit')
    oversized = []

    def production_error(tx):
        try:
            return commit(tx)
        except InvalidArgument as error:
            if 'maximum entity size' not in str(error):
                raise
            oversized.append(True)
            raise InvalidArgument('Document exceeds the maximum allowed size') from error

    monkeypatch.setattr(Transaction, '_commit', production_error)
    return oversized


@pytest.mark.parametrize('bulk', [False, True])
def test_a_full_conversation_does_not_block_delete_or_cleanup(person, monkeypatch, bulk):
    person.ref.set({'id': 'c', 'padding': b'x' * (1024 * 1024 - 4096)})
    # The conversation fits until the receipt includes the task's cited lines.
    person.tasks.document('one').set(
        {
            'description': 'Call the plumber',
            'conversation_id': 'c',
            'provenance': [{'transcript_segment_ids': [uuid4().hex for _ in range(150)]}],
        }
    )
    if bulk:
        person.user.collection('conversations').document('other').set({'id': 'other'})
        person.tasks.document('two').set({'description': 'Pay rent', 'conversation_id': 'other'})
    oversized = _translate_size_error(monkeypatch)
    vectors, reminders, cache = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(action_items, 'bump_action_items_list_version', cache)
    monkeypatch.setattr(routes, 'record_product_event', MagicMock())
    if bulk:
        ids = ['one', 'two']
        monkeypatch.setattr(routes, 'delete_action_item_vectors_batch', vectors)
        monkeypatch.setattr(routes, 'send_action_items_batch_deletion_message', reminders)
        result = routes.batch_delete_action_items(routes.BatchDeleteActionItemsRequest(ids=ids), uid=person.uid)
        assert result['deleted_ids'] == ids
        vectors.assert_called_once_with(person.uid, ids)
        reminders.assert_called_once_with(user_id=person.uid, action_item_ids=ids)
    else:
        monkeypatch.setattr(routes, 'delete_action_item_vector', vectors)
        monkeypatch.setattr(routes, 'send_action_item_deletion_message', reminders)
        routes.delete_action_item('one', uid=person.uid)
        vectors.assert_called_once_with(person.uid, 'one')
        reminders.assert_called_once_with(user_id=person.uid, action_item_id='one')
    assert oversized and person.rows() == {}
    assert 'action_item_refresh' not in person.ref.get().to_dict()
    cache.assert_called_once_with(person.uid)


def test_a_delete_retried_after_commit_still_counts(person, monkeypatch):
    person.notes('Pay rent')
    commit = getattr(Transaction, '_commit')
    attempts = []

    def lost_reply(tx):
        result = commit(tx)
        attempts.append(True)
        if len(attempts) == 1:
            raise Aborted('lost reply')
        return result

    cache = MagicMock()
    monkeypatch.setattr(Transaction, '_commit', lost_reply)
    monkeypatch.setattr(action_items, 'bump_action_items_list_version', cache)
    assert action_items.delete_action_item(person.uid, person.task('Pay rent'))
    assert len(attempts) == 2 and person.rows() == {}
    cache.assert_called_once_with(person.uid)


def test_recording_a_deletion_does_not_invalidate_home(person, monkeypatch):
    person.notes('Pay rent')
    commit = getattr(Transaction, '_commit')

    def count(tx):
        assert len(augment_home_writes(tx._write_pbs)) == 2
        return commit(tx)

    monkeypatch.setattr(Transaction, '_commit', count)
    person.delete('Pay rent')


@pytest.mark.parametrize('many', [False, True])
def test_an_interrupted_delete_writes_neither_half(person, monkeypatch, many):
    person.notes(cited('Call the plumber'))
    task = person.task('Call the plumber')
    before = person.ref.get().to_dict()

    def stop(tx):
        assert len(tx._write_pbs) == 2
        raise Stopped()

    with monkeypatch.context() as patch:
        patch.setattr(Transaction, '_commit', stop)
        with pytest.raises(Stopped):
            if many:
                action_items.delete_action_items_batch(person.uid, [task])
            else:
                person.delete('Call the plumber')
    assert person.ref.get().to_dict() == before and person.task('Call the plumber') == task


@pytest.mark.parametrize('ending', ['conversation deleted', 'merged into another', 'account deleted'])
def test_the_record_of_a_removal_goes_with_its_conversation(person, ending):
    person.notes(cited('Call the plumber'))
    person.ref.update({go_conversation_purge.GO_SESSION_BINDING: 'session'})
    person.delete('Call the plumber')
    assert person.ref.get().to_dict()['action_item_refresh']['removed']
    client = person.client
    if ending == 'account deleted':
        for collection in person.user.collections():
            _client.delete_collection_recursive(collection, client=client)
    else:
        merged_into = 'next' if ending == 'merged into another' else None
        if merged_into:
            person.user.collection('conversations').document(merged_into).set({'id': merged_into})
        go_conversation_purge.delete_document(client, person.ref, person.uid, 'c', merged_into)
    assert person.ref.get().exists == (ending == 'merged into another')
    assert 'action_item_refresh' not in (person.ref.get().to_dict() or {})


def test_conversation_detail_and_mcp_reads_omit_the_receipt(person):
    person.notes(cited('Call the plumber'))
    person.delete('Call the plumber')
    for prepare in (conversations.prepare_conversation_for_read, conversations.prepare_mcp_card_for_read):
        row = person.ref.get().to_dict()
        assert row['action_item_refresh']['removed']
        assert 'action_item_refresh' not in prepare(row, person.uid)


def test_reworded_notes_reuse_the_row_until_a_person_changes_it(person):
    person.notes(cited('Send Ann the report'))
    task_id = person.task('Send Ann the report')
    for text in ('Mail the report to Ann', 'Send Ann the report'):
        person.notes(cited(text))
        assert person.task(text) == task_id
    person.edit('Send Ann the report', completed=True)
    person.notes(cited('Mail the report to Ann'), cited('Pay rent'))
    assert person.listed() == [('Send Ann the report', True), ('Pay rent', False)]
    assert person.rows()[task_id]['completed']


def test_disabled_preservation_does_not_record_deletion(person, monkeypatch):
    person.notes(cited('Call the plumber'))
    monkeypatch.setenv('ACTION_ITEM_REFRESH_PRESERVE_ENABLED', 'off')
    person.delete('Call the plumber')
    assert 'removed' not in person.ref.get().to_dict()['action_item_refresh']
    monkeypatch.setenv('ACTION_ITEM_REFRESH_PRESERVE_ENABLED', 'on')
    person.notes(cited('Call-the-plumber'))
    assert person.said() == ['Call-the-plumber']


def test_readers_of_changes_see_what_a_reprocess_changed_and_nothing_else(person):
    original = 'Send the report to Ann'
    person.notes(cited(original), cited('Book a table'))
    before = person.rows()
    task = person.task(original)
    seen = datetime.now(timezone.utc)

    def changes():
        page, _ = get_action_items_sync_page(person.uid, updated_since=seen, limit=9, firestore_client=person.client)
        return [row['id'] for row in page]

    person.notes(cited(original), cited('Book a table'))
    assert person.rows() == before and changes() == []
    person.notes(cited('Mail the report to Ann'), cited('Book a table'))
    assert changes() == [task]
    assert person.rows()[task]['created_at'] == before[task]['created_at']
    person.notes(cited(original), cited('Book a table'))
    assert person.task(original) == task
    due = NOW + timedelta(days=7)
    person.edit(original, due_at=due)
    person.notes(cited('Book a table'))
    assert person.rows()[task]['due_at'] == due


def test_a_manual_merge_keeps_only_the_newest_removals_and_uses_them_in_its_notes(person):
    person.notes(cited('Call the plumber'))
    task = person.task('Call the plumber')
    person.delete('Call the plumber')
    old = {str(i): {'at': i, 'lines': []} for i in range(100)}
    target = person.user.collection('conversations').document('merged')
    target.set({'id': 'merged', 'action_item_refresh': {'generation': 0, 'removed': old}})
    for removing in (False, True):
        action_item_refresh.carry_touched(person.uid, 'c', target.id, removing=removing)
        assert set(target.get().to_dict()['action_item_refresh']['removed']) == (old.keys() - {'0'}) | {task}
    items = [{'description': 'Call-the-plumber', 'provenance': [{'transcript_segment_ids': ['s1']}]}]
    assert action_item_refresh.are_new(person.uid, target.id, items) == [False]
    action_item_refresh.reconcile(person.uid, target.id, items, expected_revision=None, merged=True)
    assert not person.said()
    assert task in target.get().to_dict()['action_item_refresh']['removed']


def test_a_rewrite_never_redelivers_the_survivor_of_a_hidden_copy(person):
    person.notes('Buy paint')
    _merge_source(person, 'source', 'copy', 'Buy paint', deleted=True, smart_merge={'survivor_id': 'c'})
    action_item_refresh.reconcile(person.uid, 'c', [], expected_revision=None, donor_id='source')
    before = person.rows()
    assert before['copy']['deleted']
    writer.upsert_action_item_vectors_batch.reset_mock()
    person.notes('Buy paint')
    assert person.rows() == before
    writer.upsert_action_item_vectors_batch.assert_not_called()


def test_automatic_merge_hides_a_duplicate_reworded_by_notes(person):
    person.notes(cited('Send the report to Ann'))
    donor = person.task('Send the report to Ann')
    person.notes(cited('Mail the report to Ann'))
    assert person.task('Mail the report to Ann') == donor
    _merge_source(person, 'target', 'original', 'Mail the report to Ann')
    person.ref.update({'deleted': True, 'smart_merge': {'survivor_id': 'target'}})

    action_item_refresh.reconcile(person.uid, 'target', [], expected_revision=None, donor_id='c')
    assert person.said() == ['Mail the report to Ann']
    assert person.rows()[donor]['deleted']


def test_desktop_merge_keeps_a_second_suggestion_from_the_same_line(person):
    conversation = person.notes(cited('Call Mom'))
    person.edit('Call Mom', completed=True)
    target = person.user.collection('conversations').document('merged')
    target.set({'id': target.id})
    action_item_refresh.carry_touched(person.uid, 'c', target.id)

    conversation.id = target.id
    conversation.structured.action_items = [cited('Call Mom'), cited('Call Tom')]
    refresh_flow.drop_known(person.uid, conversation)
    assert [item.description for item in conversation.structured.action_items] == ['Call Tom']


def test_manual_merge_keeps_a_deletion_from_before_receipts(person):
    person.notes(cited('Call the plumber'), cited('Pay the rent'))
    person.ref.update({'action_item_refresh': firestore.DELETE_FIELD})
    person.delete('Call the plumber')
    target = person.user.collection('conversations').document('merged')
    target.set({'id': target.id})
    action_item_refresh.carry_touched(person.uid, 'c', target.id)
    items = [{'description': text, 'conversation_id': target.id} for text in ('Call the plumber', 'Pay the rent')]
    action_item_refresh.reconcile(person.uid, target.id, items, expected_revision=None, merged=True)
    action_item_refresh.carry_touched(person.uid, 'c', target.id, removing=True)
    assert person.said() == ['Pay the rent']
    assert person.rows()[person.task('Pay the rent')]['conversation_id'] == target.id


def test_manual_merge_into_a_full_card_still_moves_the_owners_tasks(person, monkeypatch):
    person.notes('Pay rent', 'Buy paint')
    person.edit('Pay rent', completed=True)
    person.tasks.document(person.task('Buy paint')).update(
        {'provenance': [{'transcript_segment_ids': [uuid4().hex for _ in range(150)]}]}
    )
    person.delete('Buy paint')
    target = person.user.collection('conversations').document('merged')
    prior = {'generation': 0, 'removed': {'older': {'at': 1, 'lines': []}}}
    target.set({'id': target.id, 'action_item_refresh': prior, 'padding': b'x' * (1024 * 1024 - 4096)})
    oversized = _translate_size_error(monkeypatch)

    action_item_refresh.carry_touched(person.uid, 'c', target.id, removing=True)
    assert oversized and target.get().to_dict()['action_item_refresh'] == prior
    assert person.said() == ['Pay rent']
    row = person.rows()[person.task('Pay rent')]
    assert row['completed'] and row['conversation_id'] == target.id


def test_contended_delete_stops_at_the_shared_retry_limit(person, monkeypatch):
    person.notes('Pay rent')
    commit = MagicMock(side_effect=Aborted('contention'))
    monkeypatch.setattr(Transaction, '_commit', commit)
    with pytest.raises(FirestoreContentionExhausted):
        person.delete('Pay rent')
    assert commit.call_count == DEFAULT_MAX_ATTEMPTS
    assert person.said() == ['Pay rent']


def test_automatic_merge_into_a_full_card_keeps_both_prior_receipts(person, monkeypatch):
    person.notes('Pay rent', 'Buy paint')
    person.tasks.document(person.task('Buy paint')).update(
        {'provenance': [{'transcript_segment_ids': [uuid4().hex for _ in range(150)]}]}
    )
    person.delete('Buy paint')
    donor = person.ref.get().to_dict()['action_item_refresh']
    person.ref.update({'deleted': True, 'smart_merge': {'survivor_id': 'target'}})
    target = person.user.collection('conversations').document('target')
    prior = {'generation': 0, 'removed': {'older': {'at': 1, 'lines': []}}}
    target.set({'id': target.id, 'action_item_refresh': prior, 'padding': b'x' * (1024 * 1024 - 4096)})
    oversized = _translate_size_error(monkeypatch)
    action_item_refresh.reconcile(person.uid, target.id, [], expected_revision=None, donor_id='c')
    assert oversized and target.get().to_dict()['action_item_refresh'] == prior
    assert person.ref.get().to_dict()['action_item_refresh'] == donor
    assert person.rows()[person.task('Pay rent')]['conversation_id'] == target.id


@pytest.mark.parametrize('trigger', REWRITES)
def test_full_card_retries_without_replacing_removal_history(person, monkeypatch, trigger):
    person.notes('Buy paint')
    person.delete('Buy paint')
    prior = person.ref.get().to_dict()['action_item_refresh']
    write = person.save('Buy paint', 'Pay rent', trigger=trigger)
    commit = Transaction._commit
    rejected = []

    def refuse_once(tx):
        if not rejected:
            rejected.append(True)
            raise InvalidArgument('Document exceeds the maximum allowed size')
        return commit(tx)

    monkeypatch.setattr(Transaction, '_commit', refuse_once)
    write()
    stored = person.ref.get().to_dict()
    assert rejected and stored['action_item_refresh'] == prior
    assert not stored.get('task_capture_pending_job_id')
    assert person.said() == ['Pay rent']
    if trigger == 'second finish':
        committed = person.rows()
        write()
        assert person.rows() == committed


def test_reword_only_invalidates_the_list_after_commit(person, monkeypatch):
    person.notes(cited('Send Ann the report'))
    seen = []
    monkeypatch.setattr(action_item_refresh, 'bump_action_items_list_version', lambda uid: seen.append(person.said()))
    person.notes(cited('Mail the report to Ann'))
    assert seen == [['Mail the report to Ann']]

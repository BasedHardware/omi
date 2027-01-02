"""Real preservation writer/transactions with synthetic task rows and fake integrations only."""

import fakeredis
from database import action_item_versions, conversations

from copy import deepcopy
from datetime import datetime, timezone
from itertools import repeat
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import socket
from google.api_core.exceptions import Aborted

from config.action_item_identity import action_item_refresh_preserve_enabled
from database import action_item_refresh as db
from config.action_item_similarity import sketch, sketch_likeness
from database import action_item_refresh_policy as policy
from database.action_item_refresh_policy import RECEIPT, carry, current_receipt, kept_wordings, key, pair, rewordings
from models.conversation import Conversation, SharedConversationResponse
from routers.mcp import FullConversation
from database.conversation_markers import ConversationMarkersUnavailable
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreTransaction
from utils.conversations import action_item_refresh as flow, export_marker
from utils.conversations import process_conversation as pc, smart_merge
from utils.conversations.action_item_extraction import tasks_left_out
from utils.conversations.processing_trigger import ProcessingTrigger as Trigger

UID = 'synthetic-refresh'
NOW = datetime(2026, 10, 2, tzinfo=timezone.utc)


def task_path(task_id):
    return ('users', UID, 'action_items', task_id)


def conv_path(cid):
    return ('users', UID, 'conversations', cid)


def item(description, **extra):
    return {
        'description': description,
        'conversation_id': 'survivor',
        'completed': False,
        'created_at': NOW,
        'updated_at': NOW,
        'due_at': None,
        'completed_at': None,
        **extra,
    }


class AtomicTransaction(StrictFirestoreTransaction):
    """Strict ordering plus staged writes/atomic commit and conservative conflict retry.

    The whole synthetic store is the read set (stronger than production). This is
    failure injection, not proof of Firestore's real contention/query planner.
    """

    def _begin(self, retry_id=None):
        super()._begin(retry_id)
        self.before = deepcopy(self._database.rows)
        self.ops = []
        self.has_written = False

    def _stage(self, kind, ref, data):
        self._assert_reference_belongs(ref)
        self.has_written = True
        self.ops.append((kind, ref.path, deepcopy(data)))
        if self._database.fail_after == len(self.ops):
            self._database.fail_after = None
            raise RuntimeError('injected before commit')

    def create(self, ref, data):
        self._stage('create', ref, data)

    def update(self, ref, data):
        self._stage('update', ref, data)

    def _commit(self):
        callback, self._database.before_commit = self._database.before_commit, None
        if callback:
            callback()
        if self._database.rows != self.before:
            raise Aborted('synthetic concurrent edit')
        next_rows = deepcopy(self.before)
        for kind, path, data in self.ops:
            if kind == 'create':
                assert path not in next_rows
                next_rows[path] = data
            else:
                assert path in next_rows
                next_rows[path].update(data)
        self._database.rows = next_rows


class Store(StrictFirestore):
    fail_after = None
    before_commit = None

    def transaction(self):
        txn = AtomicTransaction(self)
        txn._max_attempts = 3
        self.transactions.append(txn)
        return txn


@pytest.fixture
def world(monkeypatch):
    fake_redis = fakeredis.FakeRedis()
    monkeypatch.setattr(action_item_versions, '_redis', lambda: fake_redis)
    monkeypatch.setenv('ACTION_ITEM_REFRESH_PRESERVE_ENABLED', 'true')
    monkeypatch.setattr(socket.socket, 'connect', lambda *a: pytest.fail('network forbidden'))
    monkeypatch.setattr(
        pc.action_items_db,
        'get_action_items_by_conversation',
        lambda *a, **k: pytest.fail('unexpected legacy fallback'),
    )
    store = Store(
        {
            conv_path('survivor'): {'id': 'survivor', 'sync_content_revision': 1},
            task_path('original'): item('Send report', exported=True),
        }
    )
    monkeypatch.setattr(db, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(db, 'bump_action_items_list_version', lambda uid: None)
    monkeypatch.setattr(db, 'run_transactional', lambda client, fn: fn(client.transaction()))
    monkeypatch.setattr(pc.conversation_capture, 'canonical_conversation_fields', lambda *a: {})
    effects, queue, external = [], [], []
    monkeypatch.setattr(flow, 'submit_with_context', lambda executor, fn, *args: queue.append(lambda: fn(*args)))
    monkeypatch.setattr(flow, 'dispatch_action_item_reminder', lambda **kwargs: effects.append(('reminder', kwargs)))

    async def sync(uid, rows):
        for row in rows:
            current = store.rows[task_path(row['id'])]
            if not current.get('exported'):
                external.append(row['id'])
                current['exported'] = True

    monkeypatch.setattr(flow, 'auto_sync_action_items_batch', sync)
    monkeypatch.setattr(pc, 'upsert_action_item_vectors_batch', lambda uid, rows: effects.append(('vectors', rows)))

    def write(descriptions, trigger=Trigger.SMART_MERGE, cid='survivor'):
        items = [SimpleNamespace(**item(desc)) for desc in descriptions]
        conversation = SimpleNamespace(
            id=cid, is_locked=False, sync_content_revision=1, structured=SimpleNamespace(action_items=items)
        )
        pc._write_action_items(UID, conversation, trigger)

    def drain():
        while queue:
            queue.pop(0)()

    return SimpleNamespace(store=store, write=write, effects=effects, queue=queue, external=external, drain=drain)


@pytest.mark.parametrize(
    ('marker', 'sent'),
    [(set(), True), ({'survivor'}, False), (ConversationMarkersUnavailable('down'), False)],
    ids=['live', 'deleted', 'unreadable'],
)
def test_a_delivery_that_waited_in_the_pool_reads_the_marker_first(world, monkeypatch, marker, sent):
    """The rows were claimed while the conversation was live; the reminder must not go out before that look."""
    world.write(['Send report', 'Book room'])
    new = next(p for p in world.store.rows if p[-2] == 'action_items' and p != task_path('original'))
    world.store.rows[new]['due_at'] = NOW
    monkeypatch.setattr(export_marker.time, 'sleep', lambda _seconds: None)
    monkeypatch.setattr(export_marker, 'deleted_ids', MagicMock(side_effect=repeat(marker)))
    world.drain()
    assert [e[1]['action_item_id'] for e in world.effects if e[0] == 'reminder'] == ([new[-1]] if sent else [])
    assert world.external == ([new[-1]] if sent else [])


def test_a_refresh_adds_nothing_to_a_conversation_marked_deleted(world):
    """The delete can stop after its marker, so the conversation row still looks live."""
    world.store.rows[('users', UID, 'deleted_conversations', 'survivor')] = {'conversation_id': 'survivor'}
    before = deepcopy(world.store.rows)
    with pytest.raises(db.RefreshConversationUnavailable):
        world.write(['Send report', 'Book room'])
    assert world.store.rows == before and not world.queue


@pytest.mark.parametrize('trigger', [Trigger.SMART_MERGE, Trigger.SYNC_UPDATE])
def test_repeated_refresh_preserves_all_state_and_adds_once(world, trigger):
    row = world.store.rows[task_path('original')]
    row.update(
        completed=True,
        completed_at=NOW,
        due_at=NOW,
        folder_id='folder',
        manual_assignment='person',
        external_task_id='external-1',
        apple_reminder_id='reminder-1',
        provenance=[{'kind': 'conversation', 'id': 'survivor'}],
    )
    original = deepcopy(row)
    for _ in range(5):
        world.write(['SEND REPORT.', 'Book room'], trigger)
        world.drain()
    assert world.store.rows[task_path('original')] == original
    assert len(world.external) == 1
    assert len([p for p in world.store.rows if p[-2] == 'action_items']) == 2


def test_a_manual_merge_repeats_none_of_the_tasks_it_brought_whatever_the_switch_says(world, monkeypatch):
    monkeypatch.setenv('ACTION_ITEM_REFRESH_PRESERVE_ENABLED', 'false')
    world.store.rows[conv_path('survivor')]['sync_content_revision'] = 2  # Late words have joined since.
    world.write(['Send report', '', 'Book room'], Trigger.MERGE)
    texts = [row['description'] for path, row in world.store.rows.items() if path[-2] == 'action_items']
    assert sorted(texts) == ['Book room', 'Send report']
    world.store.rows[conv_path('survivor')]['deleted'] = True
    before = deepcopy(world.store.rows)
    world.write(['Call Ann'], Trigger.MERGE)
    assert world.store.rows == before


def test_a_merged_desktop_conversation_suggests_only_what_no_task_says(world, monkeypatch):
    proposed = []
    monkeypatch.setattr(pc, 'exclude_from_derived', lambda *a, **k: False)
    monkeypatch.setattr(
        pc, '_propose_action_items', lambda uid, conversation, people, **k: proposed.append(conversation.structured)
    )
    notes = SimpleNamespace(action_items=[SimpleNamespace(description=text) for text in ('Send report', 'Book room')])
    merged = SimpleNamespace(id='survivor', source=pc.ConversationSource.desktop, structured=notes)
    pc._save_action_items(UID, merged, trigger=Trigger.MERGE)
    assert [[task.description for task in structured.action_items] for structured in proposed] == [['Book room']]
    assert [task.description for task in tasks_left_out(merged)] == ['Send report']
    notes.action_items = [SimpleNamespace(description=text) for text in ('Send report', '')]
    monkeypatch.setattr(db, 'get_firestore_client', MagicMock(side_effect=RuntimeError('store unavailable')))
    pc._save_action_items(UID, merged, trigger=Trigger.MERGE)
    assert [task.description for task in proposed[-1].action_items] == ['Send report', '']  # Rather twice than never.


A, B, C, D = (key(text) for text in ('Send the draft', 'Water the plants', 'Pay the rent', 'Send Ann the contract'))


@pytest.mark.parametrize(
    'rows, kept, listed, receipt, wordings',
    [
        (
            {'a': 'Send the draft', 'b': 'Water the plants'},
            ['a'],
            ['Send the draft', 'Water the plants'],
            {},
            {A: ['a']},
        ),
        # Reworded in the task list: its first wording is left in the notes only.
        (
            {'a': 'Send Ann the contract', 'b': 'Water the plants'},
            ['a'],
            ['Send the draft', 'Water the plants'],
            {},
            {A: ['a'], D: ['a']},
        ),
        # Nothing is known of a wording without a task, unless a task was reworded.
        ({'a': 'Water the plants'}, ['a'], ['Send the draft', 'Water the plants'], {}, {B: ['a']}),
        ({}, [], ['Send the draft'], {}, {}),
        # The notes lack an untouched task's wording too: they were written anew, and tell nothing of the other.
        ({'a': 'Pay the rent', 'b': 'Water the plants'}, ['a'], ['Send the draft'], {}, {C: ['a']}),
        # The receipt knows whose the other wording is.
        ({'a': 'Pay the rent', 'b': 'Send the draft'}, ['a'], ['Send the draft'], {A: ['b'], C: ['a']}, {C: ['a']}),
        # The same with a second wording of an untouched task.
        (
            {'a': 'Pay the rent', 'b': 'Water the plants'},
            ['a'],
            ['Send the draft', 'Water the plants'],
            {A: ['b'], B: ['b'], C: ['a']},
            {C: ['a']},
        ),
        # One that lacks a task the notes wrote is from before a reprocess: nobody removed what it misses.
        (
            {'a': 'Send the draft', 'b': 'Water the plants'},
            ['a'],
            ['Send the draft', 'Water the plants'],
            {A: ['old'], C: ['gone']},
            {A: ['a']},
        ),
        # A receipt remembers older wordings, and tasks removed since. The untouched task's own go with it.
        (
            {'a': 'Send the draft', 'b': 'Water the plants'},
            ['a'],
            ['Send the draft', 'Water the plants'],
            {A: ['a'], D: ['a'], B: ['b'], C: ['gone']},
            {A: ['a'], D: ['a'], C: ['gone']},
        ),
    ],
)
def test_the_wordings_a_merge_must_not_repeat(rows, kept, listed, receipt, wordings):
    rows = {task_id: {'description': text, 'source': 'conversation'} for task_id, text in rows.items()}
    current = current_receipt(rows, {'keys': receipt})
    assert kept_wordings(rows, {i: rows[i] for i in kept}, listed, current) == wordings


@pytest.mark.parametrize(
    'kept, said, repeated',
    [
        (['Call the plumber'], ['Call the plumber about the leak'], [0]),
        (['Call the plumber about the leak'], ['Call plumber'], [0]),
        # Another person, another object, another number, or one common word: another task.
        (['Call Ann'], ['Call Bob', 'Call Ann and Bob'], []),
        (['Order 3 lamps'], ['Order lamps', 'Order 4 lamps'], []),
        (['Call'], ['Call the plumber'], []),
        # The first item is the task as it is, so the longer one is another.
        (['Call the plumber'], ['Call the plumber', 'Call the plumber about the leak'], []),
        # One task has one other wording at most.
        (['Call the plumber'], ['Call the plumber about the leak', 'Call the plumber about the bill'], [0]),
    ],
)
def test_a_merge_knows_a_kept_task_in_longer_or_shorter_words(kept, said, repeated):
    heard = lambda text, line: {'description': text, 'provenance': [{'transcript_segment_ids': [line]}]}
    rows = {f'k{index}': heard(text, 'line') for index, text in enumerate(kept)}
    found = rewordings(rows, [heard(text, 'line') for text in said], {})
    assert found == {key(said[index]): ['k0'] for index in repeated}
    assert rewordings(rows, [heard(text, 'other') for text in said], {}) == {}
    assert rewordings({i: {**row, 'deleted': True} for i, row in rows.items()}, [heard(said[0], 'line')], {}) == {}
    # Another kept task was heard there, not this one.
    apart = {'k0': heard(kept[0], 'other'), 'k1': heard('Book the room', 'line')}
    assert rewordings(apart, [heard(text, 'line') for text in said], {}) == {}


@pytest.mark.parametrize(
    'source, kept, receipt, own, moving, copies',
    [
        # The merged notes put a kept task in other words, or in the words it had once.
        ({'a': 'Call the plumber'}, ['a'], {}, 'Call the plumber about the leak', ['a'], ['new']),
        ({'a': 'Ring Bob'}, ['a'], {A: ['a']}, 'Send the draft', ['a'], ['new']),
        # Nobody touched b. No other task says it, and the merged notes will not: an equal one is done or removed.
        ({'a!': 'Send Ann Lee the contract', 'b': 'Send Ann Lee the final contract'}, ['a'], {}, '', ['a', 'b'], []),
        ({'a': 'Call the plumber', 'b': 'Call the plumber about the leak'}, ['a'], {}, '', ['a', 'b'], []),
        # A hidden copy of a removed task comes back with nothing.
        ({'a!': 'Send the draft', 'b!': 'Send the draft'}, ['a'], {}, '', ['a'], []),
        # The merged notes' own copy goes, so it does not stand for b.
        (
            {'a!': 'Ring Bob', 'b': 'Send Ann Lee the final contract'},
            ['a'],
            {key('Send Ann Lee the contract'): ['a'], key('Send Ann Lee the final contract'): ['b']},
            'Send Ann Lee the contract',
            ['a', 'b'],
            ['new'],
        ),
    ],
)
def test_which_tasks_of_a_source_go_on(source, kept, receipt, own, moving, copies):
    said = lambda text, **more: {
        'description': text,
        'source': 'conversation',
        'provenance': [{'transcript_segment_ids': ['line']}],
        **more,
    }
    rows = {i.rstrip('!'): said(text, deleted=i.endswith('!')) for i, text in source.items()}
    new = {'new': said(own)} if own else {}
    listed = [row['description'] for row in rows.values()]
    found = carry(rows, {i: rows[i] for i in kept}, listed, {'keys': receipt}, new, new, {}, lambda *_: '')
    assert (sorted(found[1]), sorted(found[2])) == (moving, copies)


@pytest.mark.parametrize('gone', [{'deleted': True, 'deleted_at': NOW}, {'status': 'cancelled'}])
@pytest.mark.parametrize('noted, moving', [(False, ['b']), (True, [])])
def test_a_task_its_owner_removed_takes_only_what_the_merged_notes_wrote_for_it(gone, noted, moving):
    """The one of another source is another task, unless the notes wrote one for both and its owner removed that."""
    said = lambda text, **more: {'description': text, 'source': 'conversation', **more}
    removed = said('Send the final sales report to Ann', **gone)
    rows = {'b': said('Send the sales report to Ann')}
    ledger = {key(removed['description']): ['a']}
    named = lambda _identity, _number: 'a' if noted else 'new'
    found = carry(rows, {}, ['Send the sales report to Ann'], {}, {'a': removed}, {}, ledger, named)
    assert list(found[1]) == moving


@pytest.mark.parametrize('mine, its, moving', [(None, 3, 2), (3, None, 2), (2, 3, 2), (3, 3, 1), (None, None, 1)])
def test_an_equal_task_on_another_day_goes_on_too(mine, its, moving):
    due = lambda day: day and datetime(2027, 1, day, tzinfo=timezone.utc)
    rows = {
        i: {'description': 'Call mom', 'source': 'conversation', 'due_at': due(day)}
        for i, day in (('touched', its), ('other', mine))
    }
    moved = carry(rows, {'touched': rows['touched']}, ['Call mom'], {}, {}, {}, {}, lambda *_: '')[1]
    assert len(moved) == moving


@pytest.mark.parametrize('others, moving', [([], []), ([None], ['old'])])
def test_a_done_new_task_with_another_date_stands_for_the_old_one(others, moving):
    """The merged notes can date a task anew. Only if they wrote one with the old date too is the done one another."""
    said = lambda due_at, **more: {'description': 'Call mom', 'source': 'conversation', 'due_at': due_at, **more}
    new = {'new0': said(datetime(2027, 1, 2, tzinfo=timezone.utc), completed=True)}
    new.update({f'new{number}': said(due, deleted=True) for number, due in enumerate(others, 1)})
    ledger = {key('Call mom'): [*new]}
    found = carry({'old': said(None)}, {}, ['Call mom'], {}, new, {}, ledger, lambda _, number: f'new{number}')
    assert list(found[1]) == moving


def test_edits_and_hard_deletion_after_enrollment_are_not_recreated(world):
    world.write(['Send report'])
    world.store.rows[task_path('original')].update(description='My edited title', due_at=NOW, completed=True)
    edited = deepcopy(world.store.rows[task_path('original')])
    world.write(['Send report'])
    assert world.store.rows[task_path('original')] == edited
    del world.store.rows[task_path('original')]
    world.write(['Send report'])
    assert not [p for p in world.store.rows if p[-2] == 'action_items']
    assert not world.queue


def test_soft_deleted_tasks_are_suppressors_and_omitted_tasks_stay(world):
    world.store.rows[task_path('original')]['deleted'] = True
    original = deepcopy(world.store.rows[task_path('original')])
    world.write(['Send report', 'New task'])
    world.write([])
    assert world.store.rows[task_path('original')] == original
    assert len([p for p in world.store.rows if p[-2] == 'action_items']) == 2


def test_same_description_in_another_conversation_never_matches(world):
    world.store.rows[task_path('foreign')] = item('Book room', conversation_id='other', exported=True)
    world.write(['Book room'])
    world.drain()
    assert len(world.external) == 1
    assert world.external[0] != 'foreign'


def test_duplicate_occurrences_do_not_create_more_tasks(world):
    world.write(['Send report', 'Send report'])
    world.drain()
    world.write(['Send report', 'Send report'])
    world.drain()
    assert not world.external
    assert len([p for p in world.store.rows if p[-2] == 'action_items']) == 1


def test_user_edit_at_commit_retries_and_does_not_clobber(world):
    world.store.before_commit = lambda: world.store.rows[task_path('original')].update(completed=True, due_at=NOW)
    world.write(['Send report', 'Book room'])
    assert world.store.rows[task_path('original')]['completed'] is True
    assert world.store.rows[task_path('original')]['due_at'] == NOW
    world.drain()
    assert len(world.external) == 1


@pytest.mark.parametrize('step', [1, 2])
def test_failure_before_persist_never_queues_and_retry_loses_nothing(world, step):
    before = deepcopy(world.store.rows)
    world.store.fail_after = step
    with pytest.raises(RuntimeError):
        world.write(['Send report', 'Book room'])
    assert world.store.rows == before
    assert not world.queue
    world.write(['Send report', 'Book room'])
    world.drain()
    assert len(world.external) == 1


def test_vector_failure_then_empty_extraction_retries_pending_once(world, monkeypatch):
    monkeypatch.setattr(
        pc, 'upsert_action_item_vectors_batch', lambda *a: (_ for _ in ()).throw(RuntimeError('vector'))
    )
    with pytest.raises(RuntimeError):
        world.write(['Book room'])
    assert not world.queue
    monkeypatch.setattr(pc, 'upsert_action_item_vectors_batch', lambda *a: None)
    world.write([])
    world.drain()
    world.write(['Book room'])
    world.drain()
    assert len(world.external) == 1


def test_preserve_refresh_zero_vector_count_fails_when_index_available(world, monkeypatch):
    monkeypatch.setattr(flow, 'vector_index_available', lambda: True)
    monkeypatch.setattr(pc, 'upsert_action_item_vectors_batch', lambda *a: 0)
    with pytest.raises(RuntimeError, match='Action item vector batch upsert failed'):
        world.write(['Book room'])
    assert not world.queue
    monkeypatch.setattr(flow, 'vector_index_available', lambda: False)
    world.write(['Book room'])
    world.drain()
    assert len(world.external) == 1


def test_replay_while_delivery_queued_and_export_guard(world):
    world.write(['Book room'])
    world.write(['Book room'])
    assert len(world.queue) == 1
    new_id = next(p[-1] for p in world.store.rows if p[-2] == 'action_items' and p[-1] != 'original')
    world.store.rows[task_path(new_id)]['exported'] = True
    world.drain()
    assert not world.external


def seed_donor(world):
    world.store.rows[conv_path('donor')] = {
        'deleted': True,
        'smart_merge': {'role': 'donor', 'survivor_id': 'survivor'},
    }
    world.store.rows[task_path('donor-task')] = item(
        'Call vendor',
        conversation_id='donor',
        exported=True,
        completed=True,
        due_at=NOW,
        external_task_id='external-donor',
        provenance=[{'kind': 'conversation', 'id': 'donor', 'transcript_segment_ids': ['s2']}],
    )
    world.store.rows[task_path('donor-duplicate')] = item('Send report', conversation_id='donor', exported=True)


@pytest.mark.parametrize('step', [1, 2, 3])
def test_transfer_atomic_failure_retry_and_duplicate_alias(world, step):
    seed_donor(world)
    before = deepcopy(world.store.rows)
    world.store.fail_after = step
    with pytest.raises(RuntimeError):
        flow.transfer_donor(UID, 'donor', 'survivor')
    assert world.store.rows == before
    flow.transfer_donor(UID, 'donor', 'survivor')
    transferred = deepcopy(world.store.rows)
    flow.transfer_donor(UID, 'donor', 'survivor')
    assert world.store.rows == transferred
    row = world.store.rows[task_path('donor-task')]
    assert row == {**before[task_path('donor-task')], 'conversation_id': 'survivor'}
    assert world.store.rows[task_path('donor-duplicate')]['refresh_duplicate_of'] == 'original'
    world.write(['Send report', 'Call vendor'])
    world.drain()
    assert not world.external


def test_real_cleanup_transfers_before_retraction_and_retry(world, monkeypatch):
    seed_donor(world)
    donor = {'sync_content_revision': 1}
    monkeypatch.setattr(smart_merge.conversations_db, 'get_conversation', lambda *a, **k: {'id': 'survivor'})
    calls = []

    def cleanup(uid, donor_id):
        assert not [
            r for p, r in world.store.rows.items() if p[-2] == 'action_items' and r.get('conversation_id') == donor_id
        ]
        calls.append('cleanup')
        if len(calls) == 1:
            raise RuntimeError('before donor cleanup')

    monkeypatch.setattr(smart_merge, 'retract_sync_bridge_source', cleanup)
    monkeypatch.setattr(smart_merge, 'mark_sync_bridge_cleaned', lambda *a: True)
    with pytest.raises(RuntimeError):
        smart_merge._cleanup_donor(UID, 'donor', donor, 'survivor')
    smart_merge._cleanup_donor(UID, 'donor', donor, 'survivor')
    assert calls == ['cleanup', 'cleanup']
    assert world.store.rows[task_path('donor-task')]['completed']


@pytest.mark.parametrize('trigger', [Trigger.USER_REPROCESS, Trigger.SERVER_RECOVERY, Trigger.CAPTURE_END, None])
def test_other_triggers_never_touch_preservation_store(monkeypatch, trigger):
    monkeypatch.setattr(db, 'reconcile', lambda *a, **k: pytest.fail('new store reached'))
    assert flow.preserve(UID, SimpleNamespace(id='survivor'), [], trigger, lambda *a: None) is False


@pytest.mark.parametrize(
    'raw,enabled', [('', True), ('true', True), ('on', True), ('off', False), ('false', False), ('typo', False)]
)
def test_flag_parse_and_disabled_path(monkeypatch, raw, enabled):
    monkeypatch.setenv('ACTION_ITEM_REFRESH_PRESERVE_ENABLED', raw)
    assert action_item_refresh_preserve_enabled() is enabled
    if not enabled:
        monkeypatch.setattr(db, 'reconcile', lambda *a, **k: pytest.fail('disabled store reached'))
        assert not flow.preserve(UID, SimpleNamespace(id='survivor'), [], Trigger.SMART_MERGE, lambda *a: None)
        flow.transfer_donor(UID, 'donor', 'survivor')


def test_first_processing_no_prior_rows_returns_legacy(world):
    del world.store.rows[task_path('original')]
    before = deepcopy(world.store.rows)
    assert db.reconcile(UID, 'survivor', [item('New')], expected_revision=1) is None
    assert world.store.rows == before


def test_revision_and_generation_fences(world):
    with pytest.raises(ValueError, match='revision'):
        db.reconcile(UID, 'survivor', [item('New')], expected_revision=0)
    world.store.rows[('users', UID, 'task_intelligence_control', 'state')] = {'account_generation': 2}
    with pytest.raises(ValueError, match='generation'):
        world.write(['New'])
    assert not world.queue


def test_deleted_after_queue_is_not_delivered(world):
    world.write(['Book room'])
    for path in list(world.store.rows):
        if path[-2] == 'action_items' and path[-1] != 'original':
            del world.store.rows[path]
    world.drain()
    world.write(['Book room'])
    assert not world.external and not world.queue


@pytest.mark.parametrize('field', ['exported', 'completed', 'deleted', 'sync_requested', 'apple_reminder_id'])
def test_claim_does_not_deliver_user_handled_tasks(world, field):
    world.store.rows[task_path('original')].update(refresh_delivery='pending', exported=False)
    world.store.rows[task_path('original')][field] = True
    assert db.claim_delivery(UID, 'survivor', ['original']) == []


def test_donor_deleted_receipt_transfers_without_resurrection(world):
    seed_donor(world)
    world.store.rows[conv_path('donor')][RECEIPT] = {'generation': 0, 'keys': {key('User deleted'): ['gone']}}
    flow.transfer_donor(UID, 'donor', 'survivor')
    world.write(['User deleted'])
    assert not world.queue
    assert not any(row.get('description') == 'User deleted' for row in world.store.rows.values())


def test_overflow_is_atomic_and_does_not_fall_through_to_replace(world, monkeypatch):
    monkeypatch.setattr('database.action_item_refresh_policy.LIMIT', 200)
    before = deepcopy(world.store.rows)
    with pytest.raises(ValueError, match='budget'):
        world.write([f'Unique task {i}' for i in range(201)])
    assert world.store.rows == before and not world.queue


def test_hard_deleted_all_rows_cannot_cross_account_generation(world):
    world.write(['Send report'])
    del world.store.rows[task_path('original')]
    world.store.rows[('users', UID, 'task_intelligence_control', 'state')] = {'account_generation': 1}
    with pytest.raises(ValueError, match='generation'):
        world.write(['Send report'])
    assert not world.queue


def test_donor_cannot_resurrect_survivor_deleted_identity(world):
    world.write(['Send report'])
    del world.store.rows[task_path('original')]
    seed_donor(world)
    flow.transfer_donor(UID, 'donor', 'survivor')
    duplicate = world.store.rows[task_path('donor-duplicate')]
    assert duplicate['deleted'] and duplicate['refresh_duplicate_of'] == 'original'
    world.write(['Send report', 'Call vendor'])
    assert not world.queue


def test_empty_donor_transfer_keeps_first_processing_legacy(world):
    del world.store.rows[task_path('original')]
    world.store.rows[conv_path('donor')] = {'deleted': True, 'smart_merge': {'survivor_id': 'survivor'}}
    before = deepcopy(world.store.rows)
    flow.transfer_donor(UID, 'donor', 'survivor')
    assert world.store.rows == before
    assert db.reconcile(UID, 'survivor', [item('New')], expected_revision=1) is None


def said(description, *lines, **extra):
    return {'description': description, 'provenance': [{'transcript_segment_ids': list(lines)}], **extra}


def gone(description, *lines):
    return {'removed': {'x': {'lines': list(lines), 'sketch': sketch(description, 'x')}}}


@pytest.mark.parametrize(
    'items, rows, receipt, found',
    [
        # Alike words from the same line. Neither tells anything alone.
        ([said('Mail the report to Ann', 's1')], {'t': said('Send Ann the report', 's1')}, {}, {0: 't'}),
        ([said('Mail the report to Ann', 's2')], {'t': said('Send Ann the report', 's1')}, {}, {}),
        ([said('Mow the lawn', 's1')], {'t': said('Send Ann the report', 's1')}, {}, {}),
        ([said('明日までに牛乳を買う', 's1')], {'t': said('牛乳を買う', 's1')}, {}, {0: 't'}),
        # One line with several tasks: alike words decide, and what is left over stays apart, also if it is one and one.
        (
            [said('Mow the lawn', 's1'), said('Call the plumber today', 's1'), said('Pay the rent', 's1')],
            {'call': said('Call the plumber', 's1'), 'reworded': said('Ask Tom', 's1')},
            {},
            {1: 'call'},
        ),
        (
            [said('Call the plumber today', 's1'), said('Pay the rent', 's1')],
            {'call': said('Call the plumber', 's1'), 'reworded': said('Ask Tom', 's1')},
            {},
            {0: 'call'},
        ),
        # A removed task has no row: its sketch tells that the words are alike, in its line only.
        ([said('Pay the rent today', 's1'), said('Buy milk', 's1')], {}, gone('Pay the rent', 's1'), {0: 'x'}),
        ([said('Pay the rent today', 's2')], {}, gone('Pay the rent', 's1'), {}),
        ([said('Buy milk', 's1')], {}, gone('Pay the rent', 's1'), {}),
        # A record without one knows the exact words only.
        ([said('Pay the rent today', 's1')], {}, {'removed': {'x': {'lines': ['s1']}}}, {}),
        ([said('Pay the rent', 's9')], {}, {'keys': {key('Pay the rent'): ['gone']}}, {0: 'gone'}),
        (
            [said('Renew insurance', 's1')],
            {},
            {'keys': {key('Water plants'): ['x']}, 'removed': {'x': {'lines': ['s1']}}},
            {},
        ),
        # One that came back since stands for itself, whatever day the notes give it now.
        (
            [said('Pay the rent')],
            {'back': said('Pay the rent', due_at=1)},
            {'keys': {key('Pay the rent'): ['gone', 'back']}, 'removed': {'gone': {'lines': []}}},
            {0: 'back'},
        ),
        # No two items are the same task.
        ([said('Call mom', due_at=2), said('Call mom', due_at=1)], {'t': said('Call mom', due_at=1)}, {}, {1: 't'}),
        # Of two equal ones the day decides, then the open one: a done task must not cost the open one its place.
        (
            [said('Call mom', due_at=2), said('Call mom', due_at=1)],
            {'a': said('Call mom', due_at=1), 'b': said('Call mom', due_at=2)},
            {},
            {0: 'b', 1: 'a'},
        ),
        (
            [said('Call mom')],
            {'done': said('Call mom', completed=True), 'open': said('Call mom')},
            {},
            {0: 'open'},
        ),
        # The hidden copy of a task stands for nothing.
        ([said('Buy milk', 's1')], {'copy': said('Call mom', 's1', deleted=True, refresh_duplicate_of='t')}, {}, {}),
        ([said('', 's1')], {'t': said('Call mom', 's2')}, {}, {}),
    ],
)
def test_which_task_the_new_notes_say_again(items, rows, receipt, found):
    assert pair(items, rows, receipt) == found


def test_a_sketch_recognizes_a_paraphrase_but_not_just_shared_filler_words():
    def matches(left, right):
        return sum(sketch_likeness(sketch(left, str(i)), sketch(right, str(i))) >= 0.5 for i in range(1000))

    assert matches('Send the report to Ann', 'Mail the report to Ann') >= 990
    assert matches('Water the plants', 'Call the plumber') <= 20


def test_a_sketch_is_32_bytes_and_of_one_task_and_one_server_only(monkeypatch):
    text = 'Send the report to Ann'
    assert len(sketch(text, 'a')) == 32 and sketch(text, 'a') == sketch(text.upper(), 'a') and not sketch('', 'a')
    assert sketch_likeness(sketch(text, 'a'), sketch(text, 'b')) < 0.3
    stored = sketch(text, 'a')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'another')
    assert sketch_likeness(stored, sketch(text, 'a')) < 0.3


def test_no_answer_of_the_app_or_the_mcp_holds_the_record():
    for model in (Conversation, SharedConversationResponse, FullConversation):
        assert RECEIPT not in model.model_fields and model.model_config.get('extra', 'ignore') == 'ignore'


def test_no_words_of_a_task_stay_in_memory_after_a_look():
    from config import action_item_similarity

    assert not [name for name, value in vars(action_item_similarity).items() if hasattr(value, 'cache_info')]


@pytest.mark.parametrize('count, expected', [(20, 100), (200, 10)])
def test_only_recent_deletions_are_compared(monkeypatch, count, expected):
    gone = {str(i): dict(at=i, lines=['s'], sketch=b'z' * 32) for i in reversed(range(500))}
    seen = []
    monkeypatch.setattr(policy, 'sketch', lambda text, task: seen.append(int(task)) or b'x' * 32)
    pair([said('new', 's')] * count, {}, {'removed': gone})
    assert len(seen) == 2000
    assert set(seen) == set(range(500 - expected, 500))


def test_a_rewording_keeps_the_finished_task_and_does_not_hide_its_neighbour():
    rows = {'a': said('Send Ann the report', 's1', completed=True)}
    items = [said('Mail the report to Ann', 's1'), said('Call Dave', 's1')]
    ledger, creates, stay, removed = policy.rewrite(rows, set(), items, {})
    assert creates == items[1:] and not stay and not removed
    assert ledger[key(items[0]['description'])] == ['a']
    assert policy.follow_person(items, ledger, rows)[0]['completed']
    assert policy.rewrite({}, set(), items, {'keys': ledger})[1] == items[1:]


def test_the_refresh_of_a_survivor_knows_a_removed_donor_task(world):
    seed_donor(world)
    receipt = dict(generation=0, keys={key('Pay the rent'): ['x']}, **gone('Pay the rent', 's'))
    world.store.rows[conv_path('donor')][RECEIPT] = receipt
    flow.transfer_donor(UID, 'donor', 'survivor')
    assert world.store.rows[conv_path('survivor')][RECEIPT]['removed'] == receipt['removed']
    for _ in range(2):
        result = db.reconcile(UID, 'survivor', [said('Pay the rent today', 's')], expected_revision=1)
        assert result['counts']['added_new'] == 0
        assert world.store.rows[conv_path('survivor')][RECEIPT]['removed'] == receipt['removed']


def test_several_phrasings_of_one_finished_task_stay_finished():
    rows = {'done': said('Send the budget report to Morgan', 's', completed=True)}
    items = [said(text, 's') for text in ('Email Morgan the budget report', 'Share the budget report to Morgan')]
    ledger, creates, _, _ = policy.rewrite(rows, set(), items, {})
    assert not creates and all(ledger[key(item['description'])] == ['done'] for item in items)


@pytest.mark.parametrize('edited', [True, False])
def test_completion_only_folds_onto_untouched_open_target(edited):
    from datetime import timedelta

    target = item('Call', updated_at=NOW + timedelta(minutes=int(edited)))
    _, _, changes, _ = policy.plan(
        'survivor', {'target': target}, [], {}, 0, donor_rows={'source': item('Call', completed=True)}
    )
    assert bool(changes.get('target', {}).get('completed')) is not edited


def test_side_receipts_only_suppress_matching_generation(world):
    del world.store.rows[task_path('original')]
    for generation, desc in enumerate(['Send report', 'Call Sam']):
        world.store.rows[('users', UID, 'action_item_deletions', str(generation))] = {
            'conversation_id': 'survivor',
            'generation': generation,
            'description_key': key(desc),
        }
    world.write(['Send report', 'Call Sam'])
    assert [row['description'] for path, row in world.store.rows.items() if path[-2] == 'action_items'] == ['Call Sam']


@pytest.mark.parametrize('failure', [False, True])
def test_oversize_delete_stages_side_receipt_before_delete(monkeypatch, failure):
    from contextlib import nullcontext
    from database import action_items as tasks
    from google.api_core.exceptions import InvalidArgument

    client, tx = MagicMock(), MagicMock()
    task, conv = MagicMock(id='task'), MagicMock(id='survivor')
    task.to_dict.return_value = item('Call')
    conv.to_dict.return_value = {}
    client.get_all.side_effect = [[task], [conv], [task], [conv]]
    tx.update.side_effect = InvalidArgument(
        'Document cannot be written because its size (1,100,000 bytes) exceeds the maximum allowed size of 1,048,576 bytes.'
    )
    if failure:
        tx.set.side_effect = RuntimeError('unavailable')
    monkeypatch.setattr(tasks, 'db', client)
    monkeypatch.setattr(tasks, 'run_in_transaction', lambda db, fn: fn(tx))
    monkeypatch.setattr(tasks, 'fenced_action_item_commit', lambda uid: nullcontext())
    monkeypatch.setattr(tasks, '_purge_proactivity_source', MagicMock())
    monkeypatch.setattr(tasks, 'bump_action_items_list_version', MagicMock())
    assert tasks._remove(UID, ['task']) == int(not failure)
    assert tx.set.call_args.args[1] == {'description_key': key('Call'), 'generation': 0, 'conversation_id': 'survivor'}
    assert tx.delete.call_count == int(not failure)

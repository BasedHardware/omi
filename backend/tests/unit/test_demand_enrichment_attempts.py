"""An unanswered paid call stays owed, is made a fixed number of times, and survives a worker on the last release."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import FailedPrecondition, NotFound

from database import conversations as conversations_db
from database.conversation_disclosure import UNMARKED
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    ConversationEffectSource,
    ConversationEffectSourceChanged,
)
from models.conversation import AppResult
from models.memory_contracts import MemoryExtractionError

# The worker of the release before this one, unchanged. Both run side by side while a deploy rolls out.
from tests.unit.fixtures import previous_lazy_enrichment as previous
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.conversations import lazy_enrichment, process_conversation as processor
from utils.sync.processing_hold import ProcessingDeferred

PATH = ('users', 'u', 'conversations', 'c')
START = datetime(2026, 1, 5, 9, tzinfo=timezone.utc)


class World:
    """One settled conversation, a clock, and a provider that is up or down."""

    def __init__(self, monkeypatch):
        self.store = StrictFirestore(
            {
                PATH: dict(
                    id='c',
                    uid='u',
                    status='completed',
                    language='en',
                    source='omi',
                    sync_content_revision=1,
                    created_at=START,
                    started_at=START,
                    finished_at=START,
                    updated_at=START,
                    summary_completed_at=START,
                    structured={'title': 'Trip', 'overview': 'Plan a trip.', 'action_items': [{'description': 'Book'}]},
                    transcript_segments=[
                        {
                            'id': 's',
                            'text': 'We leave on Tuesday',
                            'speaker_id': 1,
                            'is_user': False,
                            'start': 0,
                            'end': 1,
                        }
                    ],
                )
            }
        )
        self.now = 1_000_000.0
        self.down = False
        self.app_selected = True
        self.paid = self.app_calls = 0
        self.writes: list[dict] = []
        self.tasks, self.vector, self.goals = Mock(), Mock(return_value=True), Mock()
        self.during_call = self.during_app = lambda: None
        self.fallbacks = Mock()
        database = SimpleNamespace(
            get_conversation=lambda *_a, **_k: deepcopy(self.row),
            update_unchanged_conversation=self._update_unchanged,
            record_demand_enrichment_checkpoint=self._checkpoint,
            record_batch_enrichment=self._record_batch,
        )
        monkeypatch.setattr(conversations_db, 'get_firestore_client', lambda: self.store)
        monkeypatch.setattr(previous, 'conversations_db', database)
        monkeypatch.setattr(lazy_enrichment, 'conversations_db', database)
        monkeypatch.setattr(lazy_enrichment, 'time', SimpleNamespace(time=lambda: self.now))
        monkeypatch.setattr(lazy_enrichment, 'record_fallback', self.fallbacks)
        monkeypatch.setattr(processor, 'extract_memories', self._extract)
        monkeypatch.setattr(processor, 'trigger_conversation_apps', self._app)
        monkeypatch.setattr(processor, '_save_action_items', self.tasks)
        monkeypatch.setattr(processor, 'save_structured_vector', self.vector)
        monkeypatch.setattr(processor, 'update_goal_progress', self.goals)
        monkeypatch.setattr(processor.ai_profile_refresh, 'refresh_for_finalization', lambda *_a, **_k: None)

    @property
    def row(self) -> dict:
        return self.store.rows[PATH]

    @property
    def memories(self) -> dict:
        return self.row[lazy_enrichment.MEMORIES]

    def touch(self, **change) -> datetime:
        """Any write moves the row's version."""
        self.row.update(change)
        self.row['updated_at'] += timedelta(seconds=1)
        return self.row['updated_at']

    def _write(self, patch) -> datetime:
        self.writes.append(patch)
        document = self.store.collection('users').document('u').collection('conversations').document('c')
        self.store.transaction().update(document, patch)
        return self.touch()

    def _update_unchanged(self, _uid, _conversation_id, version, patch):
        if version != self.row['updated_at']:
            raise ConversationEffectSourceChanged('changed')
        return self._write(patch)

    def _checkpoint(self, _uid, _conversation_id, digest, **marks):
        self._write({lazy_enrichment.CHECKPOINT: digest, **marks})

    def _record_batch(self, uid, source, version, results):
        if version is None:
            conversations_db.record_batch_enrichment(uid, source, None, results)
            self.writes.append(results)
            self.touch()
        elif version != self.row['updated_at']:
            raise FailedPrecondition('the stored version does not match the required base version')
        else:
            self._write(results)

    def _extract(
        self, _uid, _conversation, *, raise_when_extractor_unavailable=False, before_model_call=None, **_kwargs
    ):
        # The real extractor answers an outage with an empty result unless it is asked to raise.
        if before_model_call is not None:
            before_model_call()
        self.paid += 1
        self.during_call()
        if self.down and raise_when_extractor_unavailable:
            raise MemoryExtractionError('l1')
        if not self.down:
            self.touch()  # success writes the input digest on the row

    def _app(self, _uid, conversation, *, resumable_effect_authorizer=None, **_kwargs):
        # The real runner reports a failed app without raising it.
        conversation.apps_results = []
        if not self.app_selected:
            return True
        try:
            if resumable_effect_authorizer is not None:
                resumable_effect_authorizer()
        except Exception:
            return False
        self.app_calls += 1
        self.during_app()
        conversation.apps_results = [AppResult(app_id='mine', content='A trip.')]
        return True

    def run(self, worker=lazy_enrichment, **kwargs) -> float | None:
        """Deliver once. Returns when to come back, or None when the row is finished."""
        try:
            worker.enrich_settled('u', 'c', 'en', **kwargs)
        except ProcessingDeferred as deferred:
            return deferred.available_at
        return None

    def run_until_finished(self, **kwargs) -> int:
        for deliveries in range(1, 100):
            due = self.run(**kwargs)
            if due is None:
                return deliveries
            assert due > self.now
            self.now = due
        raise AssertionError('never finished')

    def say(self, text: str) -> None:
        self.row['transcript_segments'][0]['text'] = text
        self.touch()


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


BOTH = pytest.mark.parametrize('eager', [{}, {'eager_revision': 1}], ids=['lazy', 'eager'])
FINISHED = {lazy_enrichment.CHECKPOINT, 'go_eager_applied_revision', 'derived_effects_transcript_sha256'}


def closed(world) -> str | None:
    """How the memories of the current words ended."""
    names = [name for name in ('done', 'given_up') if world.memories.get(name) == world.memories['source']]
    return names[0] if names else None


@BOTH
def test_an_outage_leaves_only_the_memories_owed(world, eager):
    world.down = True
    assert world.run(**eager) == world.now + 5 * 60
    assert closed(world) is None and not FINISHED & set(world.row)

    world.now += 5 * 60
    world.down = False
    assert world.run(**eager) is None
    assert closed(world) == 'done' and world.paid == 2
    assert world.tasks.call_count == 1
    assert world.app_calls == world.goals.call_count == (1 if eager else 0)
    assert world.vector.call_count == (0 if eager else 1)
    assert world.run(**eager) is None and world.paid == 2


@BOTH
@pytest.mark.parametrize('when', ['before', 'during the paid call'])
def test_a_deleted_conversation_is_not_read_again(world, monkeypatch, eager, when):
    """A delete writes its marker first and can stop there, so the row still looks live."""
    deleted = set()
    monkeypatch.setattr(lazy_enrichment, 'deleted_ids', lambda _uid, ids: deleted & set(ids))
    if when == 'before':
        deleted.add('c')
    else:
        world.down, world.during_call = True, lambda: deleted.add('c')
        world.now = world.run(**eager)
        assert world.paid == 1
    calls = world.paid, world.app_calls, world.tasks.call_count, len(world.writes)
    assert world.run(**eager) is None
    assert (world.paid, world.app_calls, world.tasks.call_count, len(world.writes)) == calls


@BOTH
def test_a_line_deleted_beside_the_conversation_is_read_by_nothing(world, eager):
    world.touch(**{UNMARKED: [{'conversation_id': 'gone', 'ids': ['s']}]})
    assert world.run(**eager) is None
    assert not world.paid and not world.app_calls and not world.tasks.call_count and not world.writes
    world.touch(**{UNMARKED: None})  # The summary written without the line owes the work again.
    assert world.run(**eager) is None and world.paid == 1


@BOTH
def test_a_previous_worker_that_takes_the_retry_still_reads_the_memories(world, eager):
    world.down = True
    world.now = world.run(**eager)
    world.down = False
    # Its own eager success trips over the row it just changed, and comes back. That is how it behaves today.
    try:
        assert world.run(previous, **eager) is None
    except FailedPrecondition:
        assert eager
    assert world.paid == 2


@BOTH
def test_memories_a_previous_worker_called_finished_during_the_outage_are_still_owed(world, eager):
    world.down = True
    world.now = world.run(**eager)
    assert world.run(previous, **eager) is None  # it hides the failure and marks the version finished
    assert lazy_enrichment.CHECKPOINT in world.row
    world.down = False
    assert world.run(**eager) is None
    assert closed(world) == 'done' and world.paid == 3


def test_an_ordinary_conversation_costs_one_extra_write_and_no_finished_parts(world):
    assert world.run() is None
    claim, close = world.writes
    assert set(claim) == {lazy_enrichment.MEMORIES}
    assert set(close) == {lazy_enrichment.CHECKPOINT, 'demand_memories.done'}

    world.writes.clear()
    world.app_selected = False
    world.say('We leave on Friday')
    assert world.run(eager_revision=1) is None
    assert [set(write) for write in world.writes] == [{lazy_enrichment.MEMORIES}, FINISHED | {'demand_memories.done'}]


def test_the_same_words_cost_at_most_eight_calls(world):
    world.down = True
    started = world.now
    world.run_until_finished()
    assert world.paid == 8
    assert 18 * 3600 < world.now - started < 20 * 3600
    assert closed(world) == 'given_up'
    assert world.fallbacks.call_args.kwargs['outcome'] == 'exhausted'

    # Not again: not on a repeat, not after new tasks, not when the provider is back.
    world.down = False
    world.row['structured']['action_items'].append({'description': 'Pack'})
    assert world.run() is None and world.run() is None
    assert world.paid == 8


def test_going_back_to_earlier_words_does_not_buy_a_new_set_of_calls(world):
    world.down = True
    for text in ('We leave on Tuesday', 'We leave on Friday') * 4:
        world.say(text)
        world.run_until_finished()
    assert world.paid == 16
    assert closed(world) == 'given_up'


def test_a_conversation_costs_at_most_forty_calls_in_its_whole_life(world):
    world.down = True
    for number in range(30):
        world.say(f'Changed words {number}')
        world.run_until_finished()
    assert world.paid == 40


@pytest.mark.parametrize('outcome', ['success after an outage', 'given up'])
def test_a_task_edit_after_the_memories_closed_does_the_tasks_and_search_once_and_pays_nothing(world, outcome):
    world.down = True
    if outcome == 'given up':
        world.run_until_finished()
    else:
        world.now = world.run()
        world.down = False
        assert world.run() is None
    paid = world.paid
    items = world.row['structured']['action_items']
    for number, edited in enumerate(([], [*items, {'description': 'Pack'}], items), start=1):
        world.row['structured']['action_items'] = edited
        assert world.run() is None and world.run() is None
        assert world.tasks.call_count == world.vector.call_count == 1 + number
    assert world.paid == paid


def test_an_edit_while_waiting_does_not_bring_the_paid_call_forward(world):
    world.down = True
    due = world.run()
    world.row['structured']['action_items'].append({'description': 'Pack'})
    world.now += 60
    assert world.run() == due
    assert (world.paid, world.tasks.call_count) == (1, 2)


def test_a_failed_search_write_repeats_only_the_search_write(world):
    world.vector.return_value = False
    with pytest.raises(RuntimeError, match='vector'):
        world.run()
    world.vector.return_value = True
    assert world.run() is None
    assert (world.paid, world.tasks.call_count, world.vector.call_count) == (1, 1, 2)


def test_a_crash_during_the_memory_call_still_counts(world):
    world.during_call = Mock(side_effect=SystemExit)
    with pytest.raises(SystemExit):
        world.run()
    assert world.run() == world.now + 5 * 60
    assert world.paid == 1 and list(world.memories['tried'].values()) == [1]


@pytest.mark.parametrize('call', ['app', 'memories'])
def test_two_workers_make_one_paid_call(world, call):
    entered = []

    def second_worker():
        if not entered:
            entered.append(True)
            entered.append(world.run(eager_revision=1))

    setattr(world, 'during_app' if call == 'app' else 'during_call', second_worker)
    world.run(eager_revision=1)
    assert world.app_calls == world.paid == 1
    assert entered[1] == world.now + 5 * 60


def test_a_worker_with_an_old_copy_of_the_row_pays_nothing(world):
    stale = deepcopy(world.row)
    assert world.run(eager_revision=1) is None
    current, world.store.rows[PATH] = world.row, stale
    read = lazy_enrichment.conversations_db.get_conversation

    def read_then_catch_up(*_args, **_kwargs):
        row = read()
        world.store.rows[PATH] = current
        return row

    lazy_enrichment.conversations_db.get_conversation = read_then_catch_up
    assert world.run(eager_revision=1) == world.now + lazy_enrichment.SOURCE_CHANGED_SECONDS
    assert world.app_calls == world.paid == 1


def test_a_previous_worker_buys_the_app_again_where_this_one_does_not(world):
    world.during_app = Mock(side_effect=SystemExit)
    for worker, bought in ((lazy_enrichment, 1), (previous, 4)):
        world.app_calls = 0
        for _ in range(4):
            try:
                world.run(worker, eager_revision=1)
            except SystemExit:
                pass
        assert world.app_calls == bought


def test_an_app_that_never_returns_is_bought_at_most_eight_times_and_does_not_block_the_memories(world):
    world.during_app = Mock(side_effect=SystemExit)
    for _ in range(40):
        try:
            due = world.run(eager_revision=1)
        except SystemExit:
            continue
        if due is None:
            break
        world.now = due
    assert (world.app_calls, world.paid) == (8, 1)
    assert 'done' not in world.row[lazy_enrichment.APP] and closed(world) == 'done'


def test_an_edit_while_the_app_runs_discards_its_result_and_counts_the_call(world):
    world.during_app = lambda: world.touch(starred=True)
    assert world.run(eager_revision=1) == world.now + lazy_enrichment.SOURCE_CHANGED_SECONDS
    assert 'apps_results' not in world.row and world.paid == 0
    assert world.run(eager_revision=1) == world.now + 5 * 60
    assert world.app_calls == 1


@pytest.mark.parametrize('change', [{'sync_content_revision': 2}, {'deleted': True}])
def test_a_result_for_an_older_version_is_not_written(world, change):
    world.down = True
    world.during_call = lambda: world.touch(**change)
    assert world.run(eager_revision=1) == world.now + 5 * 60
    assert closed(world) is None and not FINISHED & set(world.row) and 'finished' not in world.memories


def test_new_words_are_read_even_after_the_old_ones_were_given_up(world):
    world.down = True
    world.run_until_finished()
    world.down = False
    world.say('We leave on Friday')
    assert world.run() is None
    assert world.paid == 9 and closed(world) == 'done'


def test_a_late_result_for_old_words_does_not_close_newer_ones(world):
    newer = {'source': 'newer words', 'tried': {'newer words': 1}, 'retry_at': 5.0}
    world.during_call = lambda: world.touch(**{lazy_enrichment.MEMORIES: dict(newer)})
    world.run()
    assert world.memories['done'] != 'newer words' and newer.items() <= world.memories.items()


def test_an_eager_success_closes_the_row_so_the_paid_app_runs_once(world):
    assert world.run(eager_revision=1) is None
    assert world.row['go_eager_applied_revision'] == 1
    assert world.row['apps_results'][0]['content'] == 'A trip.'
    assert world.run(eager_revision=1) is None
    assert (world.app_calls, world.paid) == (1, 1)


@pytest.mark.parametrize(
    'rows',
    [
        {},
        {PATH: {'sync_content_revision': 2}},
        {PATH: {'sync_content_revision': 1, 'sync_merged_into': 'other'}},
        {PATH: {'sync_content_revision': 1}, ('account_deletions', 'u'): {'wipe_status': 'pending'}},
    ],
    ids=['gone', 'newer version', 'merged away', 'account being deleted'],
)
def test_progress_is_written_only_to_the_version_it_describes(rows, monkeypatch):
    store = StrictFirestore(rows)
    monkeypatch.setattr(conversations_db, 'get_firestore_client', lambda: store)
    with pytest.raises(ConversationEffectFenced):
        conversations_db.record_batch_enrichment('u', ConversationEffectSource('c', 1, None), None, {'x': 1})
    assert store.rows == rows


@pytest.mark.parametrize('error', [FailedPrecondition('moved'), NotFound('gone')])
def test_a_claim_is_refused_without_a_read_when_the_row_moved(error):
    client, document = Mock(), Mock()
    client.collection.return_value.document.return_value.collection.return_value.document.return_value = document
    document.update.return_value.update_time = 'next'
    update = conversations_db.update_unchanged_conversation
    assert update('u', 'c', START, {'x': 1}, firestore_client=client) == 'next'
    document.get.assert_not_called()
    assert document.update.call_args.kwargs['option']._last_update_time == START
    document.update.side_effect = error
    with pytest.raises(ConversationEffectSourceChanged):
        update('u', 'c', START, {'x': 1}, firestore_client=client)


def test_a_call_is_counted_only_after_the_version_check_passed(monkeypatch):
    count = Mock()
    monkeypatch.setattr(processor, 'require_active_account', lambda *_a: None)
    guard = processor._memory_model_dispatch_guard(
        'u', Mock(), Mock(validate=Mock(side_effect=ConversationEffectFenced('gone'))), count
    )
    with pytest.raises(ConversationEffectFenced):
        guard()
    count.assert_not_called()

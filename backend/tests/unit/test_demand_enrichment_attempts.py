"""An unanswered memory call stays owed, is tried a fixed number of times, and never repeats the other work."""

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from google.api_core.exceptions import FailedPrecondition

from database import conversations as conversations_db
from database.conversation_effect_fence import ConversationEffectFenced, ConversationEffectSource
from models.memory_contracts import MemoryExtractionError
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
        self.paid = 0
        self.apps, self.tasks, self.vector, self.goals = Mock(), Mock(), Mock(return_value=True), Mock()
        self.during_call = lambda: None
        self.fallbacks = Mock()
        monkeypatch.setattr(conversations_db, 'get_firestore_client', lambda: self.store)
        monkeypatch.setattr(conversations_db, 'get_conversation', lambda *_a, **_k: deepcopy(self.row))
        monkeypatch.setattr(conversations_db, 'record_batch_enrichment', self._save_apps)
        monkeypatch.setattr(lazy_enrichment, 'time', SimpleNamespace(time=lambda: self.now))
        monkeypatch.setattr(lazy_enrichment, 'record_fallback', self.fallbacks, raising=False)
        monkeypatch.setattr(processor, 'extract_memories', self._extract)
        monkeypatch.setattr(processor, 'trigger_conversation_apps', self.apps)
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

    def _save_apps(self, _uid, _source, version, results):
        if version != self.row['updated_at']:
            raise FailedPrecondition('the stored version does not match the required base version')
        self.store.transaction().update(
            self.store.collection('users').document('u').collection('conversations').document('c'), results
        )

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
        # Success writes the input digest on the row, which moves its version.
        if not self.down:
            self.row['updated_at'] = datetime.now(timezone.utc)

    def run(self, **kwargs) -> float | None:
        """Deliver once. Returns when to come back, or None when the row is finished."""
        try:
            lazy_enrichment.enrich_settled('u', 'c', 'en', **kwargs)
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


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


@pytest.mark.parametrize('eager', [{}, {'eager_revision': 1}], ids=['lazy', 'eager'])
def test_an_outage_leaves_only_the_memories_owed(world, eager):
    world.down = True
    assert world.run(**eager) == world.now + 5 * 60
    assert world.memories['state'] == lazy_enrichment.OWED
    assert lazy_enrichment.CHECKPOINT not in world.row

    world.now += 5 * 60
    world.down = False
    assert world.run(**eager) is None
    assert world.memories['state'] == lazy_enrichment.DONE
    assert world.paid == 2
    assert world.tasks.call_count == 1
    assert world.apps.call_count == world.goals.call_count == (1 if eager else 0)
    assert world.vector.call_count == (0 if eager else 1)
    assert world.run(**eager) is None and world.paid == 2


def test_the_same_words_cost_at_most_eight_calls(world):
    world.down = True
    started = world.now
    world.run_until_finished()
    assert world.paid == 8
    assert 18 * 3600 < world.now - started < 20 * 3600
    assert world.memories['state'] == lazy_enrichment.GIVEN_UP
    assert world.fallbacks.call_args.kwargs['outcome'] == 'exhausted'

    # Not again: not on a repeat, not after new tasks, not when the provider is back.
    world.down = False
    world.row['structured']['action_items'].append({'description': 'Pack'})
    assert world.run() is None and world.run() is None
    assert world.paid == 8


def test_a_conversation_costs_at_most_forty_calls_in_its_whole_life(world):
    world.down = True
    for number in range(30):
        world.say(f'Changed words {number}')
        world.row['sync_content_revision'] += 1
        world.run_until_finished()
    assert world.paid == 40
    assert world.memories['state'] == lazy_enrichment.GIVEN_UP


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
    for number in range(1, 4):
        world.row['structured']['action_items'].append({'description': f'Edit {number}'})
        assert world.run() is None and world.run() is None
        assert world.tasks.call_count == world.vector.call_count == 1 + number
    assert world.paid == paid


def test_ticking_a_task_refreshes_search_but_does_not_write_the_tasks_again(world):
    assert world.run() is None
    world.row['structured']['action_items'][0]['completed'] = True
    assert world.run() is None
    assert (world.paid, world.tasks.call_count, world.vector.call_count) == (1, 1, 2)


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


def test_a_crash_during_the_paid_call_still_counts(world):
    world.during_call = Mock(side_effect=SystemExit)
    with pytest.raises(SystemExit):
        world.run()
    assert (world.memories['state'], world.memories['calls']) == (lazy_enrichment.OWED, 1)
    assert world.run() == world.now + 5 * 60
    assert world.paid == 1


@pytest.mark.parametrize('down', [False, True])
def test_two_workers_make_one_paid_call(world, down):
    world.down = down
    entered = []

    def second_worker():
        if not entered:
            entered.append(True)
            entered.append(world.run())

    world.during_call = second_worker
    world.run()
    assert world.paid == 1
    assert entered[1] == world.now + 5 * 60
    assert world.memories['calls'] == 1


def test_a_worker_that_read_the_row_before_another_finished_does_not_pay_again(world):
    stale = deepcopy(world.row)
    assert world.run() is None
    with patch.object(conversations_db, 'get_conversation', lambda *_a, **_k: deepcopy(stale)):
        assert world.run() is None
    assert world.paid == 1


@pytest.mark.parametrize('change', [{'sync_content_revision': 2}, {'deleted': True}])
def test_a_result_for_an_older_version_is_not_written(world, change):
    world.during_call = lambda: world.row.update(change)
    assert world.run() == world.now + lazy_enrichment.SOURCE_CHANGED_SECONDS
    assert world.memories['state'] == lazy_enrichment.OWED
    assert lazy_enrichment.CHECKPOINT not in world.row and lazy_enrichment.STEPS not in world.row
    world.tasks.assert_not_called()


def test_new_words_are_read_even_after_the_old_ones_were_given_up(world):
    world.down = True
    world.run_until_finished()
    world.down = False
    world.say('We leave on Friday')
    assert world.run() is None
    assert (world.paid, world.memories['state'], world.memories['calls']) == (9, lazy_enrichment.DONE, 9)


def test_a_late_result_for_old_words_does_not_close_newer_ones(world):
    newer = {'source': 'newer words', 'state': lazy_enrichment.OWED, 'attempts': 1, 'calls': 2, 'retry_at': 5.0}
    world.during_call = lambda: world.row.update({lazy_enrichment.MEMORIES: dict(newer)})
    world.run()
    assert world.memories == newer


def test_an_eager_success_closes_the_row_so_the_paid_app_runs_once(world):
    assert world.run(eager_revision=1) is None
    assert world.row['go_eager_applied_revision'] == 1
    assert world.run(eager_revision=1) is None
    assert (world.apps.call_count, world.paid) == (1, 1)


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
def test_progress_is_written_only_to_the_version_it_describes(rows):
    store, change = StrictFirestore(rows), Mock(return_value={'x': 1})
    source = ConversationEffectSource('c', 1, None)
    with pytest.raises(ConversationEffectFenced):
        conversations_db.update_demand_enrichment('u', source, change, firestore_client=store)
    change.assert_not_called()
    assert store.rows == rows


def test_a_call_is_counted_only_after_the_version_check_passed(monkeypatch):
    count, fence = Mock(), Mock(side_effect=ConversationEffectFenced('gone'))
    monkeypatch.setattr(processor, 'require_active_account', lambda *_a: None)
    guard = processor._memory_model_dispatch_guard('u', Mock(), Mock(validate=fence), count)
    with pytest.raises(ConversationEffectFenced):
        guard()
    count.assert_not_called()
    fence.side_effect = None
    guard()
    count.assert_called_once_with()

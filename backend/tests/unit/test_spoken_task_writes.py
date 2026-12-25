"""What each kind of extracted task does to the stored tasks: saved, changed, or dropped and counted."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from config import action_item_counts
from models.structured_extraction import StructuredExtraction
from utils.conversations import action_item_extraction, existing_tasks, process_conversation as pc
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.spoken_due import SpokenClock
from utils.llm.action_item_normalization import normalize_action_item_due_dates
from utils.llm.notes_output_contract import repair_notes
from utils.task_intelligence import conversation_capture

NOW = datetime.now(timezone.utc)
START = NOW - timedelta(minutes=30)
END = NOW - timedelta(minutes=5)
BEFORE = START - timedelta(days=2)
IN_A_WEEK = (START + timedelta(days=7)).date().isoformat()


def answer(description='Call the bank', **fields):
    return {'description': description, 'source_segment_ids': ['s1']} | fields


def stored(task_id='t1', description='call the bank', **fields):
    return {
        'id': task_id,
        'description': description,
        'status': 'active',
        'created_at': BEFORE,
        'updated_at': BEFORE,
        'due_at': NOW + timedelta(hours=3),
    } | fields


class World:
    def __init__(self, monkeypatch):
        self.rows, self.created, self.changed, self.reminders, self.proposed = [], [], [], [], []
        self.dropped, self.altered = {}, {}
        fakes = {
            pc.action_items_db: {
                'get_active_action_items_by_description': self._find,
                'mark_action_item_completed': lambda uid, tid: self._change(tid, completed=True),
                'update_action_item': lambda uid, tid, data: self._change(tid, **data),
                'get_action_items_by_conversation': lambda *a, **k: [],
                'delete_action_items_for_conversation': lambda *a: None,
                'create_action_items_batch': self._create,
            },
            pc: {
                'preserve_refresh_tasks': lambda *a: False,
                '_deliver_written_action_items': lambda *a: None,
                'emit_product_event': lambda **k: None,
                'sync_action_item_reminder': lambda **k: self.reminders.append(k),
            },
            action_item_extraction: {
                'exclude_from_derived': lambda *a, **k: False,
                'get_user_full_name': lambda uid: 'Riley Chen',
            },
            conversation_capture: {'capture_enabled': lambda uid: True},
            conversation_capture.task_control_db: {
                'get_task_workflow_control': lambda uid: SimpleNamespace(account_generation=1)
            },
            conversation_capture.candidate_service: {
                'create_candidate': lambda uid, proposal, **k: self.proposed.append((proposal, k['idempotency_key']))
            },
            action_item_counts: {
                'OMI_ACTION_ITEM_EXTRACTION_DROPPED_TOTAL': Sink(self.dropped),
                'OMI_ACTION_ITEM_EXTRACTION_CHANGED_TOTAL': Sink(self.altered),
            },
        }
        for owner, names in fakes.items():
            for name, fake in names.items():
                monkeypatch.setattr(owner, name, fake)

    def _find(self, uid, description, *, limit):
        return [row for row in self.rows if row['description'].casefold() == description.casefold()][:limit]

    def _change(self, task_id, **data):
        self.changed.append((task_id, data))
        self.rows = [row for row in self.rows if row['id'] != task_id or not data.get('completed')]
        for row in self.rows:
            if row['id'] == task_id:
                row.update(data, updated_at=datetime.now(timezone.utc))
        return True

    def _create(self, uid, items, **kwargs):
        self.created.extend(items)
        return [f'new-{index}' for index, _ in enumerate(items)]

    def process(
        self, *answers, source='omi', text='call the bank by then', trigger=ProcessingTrigger.CAPTURE_END, **over
    ):
        items = [item.to_action_item() for item in StructuredExtraction(action_items=list(answers)).action_items]
        segment = SimpleNamespace(
            id='s1',
            start=0.0,
            end=5.0,
            text=text,
            speaker_id=0,
            is_user=True,
            person_id=None,
            speaker_label_source='manual',
        )
        values = dict(
            id='c1',
            source=source,
            started_at=START,
            finished_at=END,
            capture_timezone='UTC',
            is_locked=False,
            transcript_segments=[segment],
            structured=SimpleNamespace(action_items=items),
        )
        conversation = SimpleNamespace(**{**values, **over})
        normalize_action_item_due_dates(items, clock=SpokenClock.of(conversation, 'UTC', text), now=NOW)
        pc._save_action_items('u1', conversation, trigger=trigger)
        return conversation


class Sink:
    def __init__(self, counts):
        self.counts = counts

    def labels(self, reason):
        return SimpleNamespace(inc=lambda n=1: self.counts.__setitem__(reason, self.counts.get(reason, 0) + n))


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


# ------------------------------------------------------------------------------------------------- reminders


def test_a_task_tagged_as_a_reminder_is_saved_with_its_day(world):
    world.process(answer(due_at=IN_A_WEEK, due_words='by then', reminder_intent={'kind': 'explicit_reminder'}))
    (row,) = world.created
    assert row['due_at'].isoformat() == f'{IN_A_WEEK}T09:00:00+00:00'
    assert world.dropped == {}


@pytest.mark.parametrize('kind', ['quoted', 'hypothetical', 'current_session', 'status', 'waiting_on'])
def test_words_the_model_itself_says_are_no_reminder_are_dropped_and_counted(world, kind):
    world.process(answer(reminder_intent={'kind': kind}), answer('Buy milk'))
    assert [row['description'] for row in world.created] == ['Buy milk']
    assert world.dropped == {'not_a_reminder': 1}


@pytest.mark.parametrize(
    'tag',
    ['yes', {}, {'kind': 'reminder'}, {'kind': 'explicit_reminder', 'due_expression': 4, 'note': 'x'}],
)
def test_a_misspelled_reminder_tag_does_not_cost_the_task(world, tag):
    world.process(answer(reminder_intent=tag))
    assert [row['description'] for row in world.created] == ['Call the bank'] and world.dropped == {}


@pytest.mark.parametrize('flag', ['true', 'false'])
def test_a_desktop_reminder_that_does_not_validate_is_still_proposed(world, monkeypatch, flag):
    monkeypatch.setenv(conversation_capture.reminder_policy.FLAG, flag)
    reminder = answer(
        capture_kind='explicit_command',
        capture_owner='user',
        capture_confidence=0.9,
        ownership_confidence=0.9,
        concrete_deliverable=True,
        due_at=IN_A_WEEK,
        due_words='el viernes',
        reminder_intent={'kind': 'explicit_reminder'},
    )
    # Spanish: the direct-request check reads English only.
    world.process(reminder, source='desktop', text='recuérdame llamar al banco el viernes')
    ((proposal, _key),) = world.proposed
    assert proposal.task_change.description == 'Call the bank'
    assert proposal.task_change.due_at.isoformat() == f'{IN_A_WEEK}T09:00:00+00:00'
    assert proposal.reminder_origin is None
    assert world.altered == {'reminder_as_task': 1} and world.created == []


def test_a_desktop_retry_proposes_a_day_only_task_under_the_same_key(world, monkeypatch):
    today = NOW.date().isoformat()
    kept = answer(capture_kind='clear_commitment', capture_owner='user', concrete_deliverable=True, due_words='by then')
    keys = []
    for hour in (8, 11):
        clock = datetime.combine(NOW.date(), datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=hour)
        item = StructuredExtraction(action_items=[kept | {'due_at': today}]).action_items[0].to_action_item()
        conversation = SimpleNamespace(started_at=clock, finished_at=clock)
        spoken = SpokenClock.of(conversation, 'UTC', 'by then')
        normalize_action_item_due_dates([item], clock=spoken, now=clock)
        assert item.due_at.hour == {8: 9, 11: 18}[hour]
        keys.append(conversation_capture._semantic_key(item))
    assert keys[0] == keys[1]


# ------------------------------------------------------------------------------- "that one is done", "move that one"


def test_complete_finishes_the_one_open_match_and_writes_no_new_task(world):
    world.rows = [stored()]
    world.process(answer(candidate_action='complete'))
    assert world.changed == [('t1', {'completed': True})]
    assert world.reminders[0]['completed'] is True and world.created == []
    assert world.altered == {'existing_completed': 1}


def test_update_moves_the_one_open_match_to_the_spoken_day(world):
    world.rows = [stored()]
    world.process(answer(candidate_action='update', due_at=IN_A_WEEK, due_words='by then'))
    ((task_id, data),) = world.changed
    assert task_id == 't1' and data['due_at'].isoformat() == f'{IN_A_WEEK}T09:00:00+00:00'
    assert data['due']['instant'] == data['due_at'] == world.reminders[0]['due_at']
    assert world.created == [] and world.altered == {'existing_rescheduled': 1}


@pytest.mark.parametrize('action', ['complete', 'update'])
@pytest.mark.parametrize(
    'rows, fields, overrides, reason',
    [
        ([], {}, {}, 'existing_no_match'),
        ([stored(description='Call the bank manager')], {}, {}, 'existing_no_match'),
        ([stored('t1'), stored('t2')], {}, {}, 'existing_ambiguous'),
        ([stored(is_locked=True)], {}, {}, 'existing_no_match'),
        ([stored(exported=True)], {}, {}, 'existing_linked'),
        ([stored(apple_reminder_id='ek')], {}, {}, 'existing_linked'),
        ([stored(sync_requested=True)], {}, {}, 'existing_linked'),
        ([stored(updated_at=NOW)], {}, {}, 'existing_newer'),
        ([stored(created_at=NOW, updated_at=NOW)], {}, {}, 'existing_newer'),
        ([stored(created_at=None, updated_at=None)], {}, {}, 'existing_newer'),
        ([stored()], {'target_task_id': 'another'}, {}, 'existing_no_match'),
        ([stored()], {'source_segment_ids': []}, {}, 'existing_no_match'),
        ([stored()], {'source_segment_ids': ['invented']}, {}, 'existing_no_match'),
        ([stored()], {'capture_owner': 'other'}, {}, 'other_owner'),
        ([stored()], {}, {'capture_time_trust': 'untrusted'}, 'existing_newer'),
        (
            [stored(created_at=BEFORE - timedelta(days=30), updated_at=BEFORE - timedelta(days=30))],
            {},
            {'started_at': NOW - timedelta(days=9), 'finished_at': NOW - timedelta(days=9)},
            'existing_old_recording',
        ),
    ],
)
def test_an_uncertain_match_changes_nothing_and_is_counted(world, action, rows, fields, overrides, reason):
    world.rows = rows
    due = {'due_at': IN_A_WEEK, 'due_words': 'by then'}
    world.process(answer(candidate_action=action, **due, **fields), **overrides)
    assert world.changed == [] and world.created == [] and world.reminders == []
    assert world.dropped == {reason: 1}


@pytest.mark.parametrize('date', [{}, {'due_at': 'friday', 'due_words': 'never said'}])
def test_an_update_without_a_usable_date_changes_nothing(world, date):
    world.rows = [stored()]
    world.process(answer(candidate_action='update', **date))
    assert world.changed == [] and world.created == [] and world.dropped == {'existing_unchanged': 1}


def test_a_replayed_instruction_changes_the_task_once(world):
    world.rows = [stored()]
    move = answer(candidate_action='update', due_at=IN_A_WEEK, due_words='by then')
    world.process(move)
    world.process(move)
    assert len(world.changed) == 1 and world.created == []


def test_the_task_store_error_does_not_leave_a_new_task_behind(world, monkeypatch):
    world.rows = [stored()]
    monkeypatch.setattr(pc.action_items_db, 'mark_action_item_completed', lambda uid, tid: False)
    world.process(answer(candidate_action='complete'))
    assert world.created == [] and world.reminders == [] and world.dropped == {'existing_no_match': 1}


def test_a_failed_reminder_message_does_not_fail_the_save(world, monkeypatch):
    world.rows = [stored()]

    def refuse(**kwargs):
        raise RuntimeError('push is down')

    monkeypatch.setattr(pc, 'sync_action_item_reminder', refuse)
    world.process(answer(candidate_action='complete'), answer('Buy milk'))
    assert world.changed and [row['description'] for row in world.created] == ['Buy milk']


def test_desktop_only_proposes_the_change_for_a_certain_match(world):
    world.rows = [stored()]
    fields = dict(capture_owner='user', capture_kind='clear_commitment', concrete_deliverable=True)
    done = answer(candidate_action='complete', **fields)
    world.process(done, answer('Water the plants', candidate_action='complete', **fields), source='desktop')
    ((proposal, _key),) = world.proposed
    assert (proposal.proposed_action.value, proposal.task_id) == ('complete', 't1')
    assert world.changed == [] and world.created == [] and world.dropped == {'existing_no_match': 1}


# ---------------------------------------------------------------------------------------------- nothing leaves uncounted


def test_every_other_way_out_is_counted(world, monkeypatch):
    world.process(answer('User is testing the feature'), answer(owner_name='Morgan Vale'), {'owner_name': 'Riley'})
    assert world.created == []
    assert world.dropped == {'status_statement': 1, 'other_owner': 1, 'malformed': 1}
    world.dropped.clear()

    repair_notes(
        {'action_items': [answer('Buy milk'), answer('Buy milk'), answer()]},
        open_tasks=[{'description': 'Call the bank'}],
    )
    assert world.dropped == {'duplicate': 2}
    world.dropped.clear()

    monkeypatch.setattr(action_item_extraction, 'exclude_from_derived', lambda *a, **k: True)
    world.process(answer())
    assert world.dropped == {'media': 1} and world.created == []


def test_a_quiet_repair_touches_no_task_and_counts_what_it_left_out(world, monkeypatch):
    world.rows = [stored()]
    monkeypatch.setattr(pc.v3_policy, 'flag', lambda conversation, name: name == 'v3_quiet_repair')
    world.process(answer('Buy milk'), answer(candidate_action='complete'))
    assert world.created == [] and world.changed == [] and world.dropped == {'quiet_repair': 2}


def test_an_ignored_desktop_proposal_is_counted(world):
    world.process(answer(capture_owner='other', capture_kind='inferred_next_step'), source='desktop')
    assert world.proposed == [] and world.dropped == {'capture_policy': 1}


def test_existing_task_module_never_creates():
    source = open(existing_tasks.__file__, encoding='utf-8').read()
    assert 'create_action_item' not in source

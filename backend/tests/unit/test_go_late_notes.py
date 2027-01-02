"""Notes rebuilt for words that joined a Go conversation late (SCA-10978).

The real processor, persistence and task writer run on the strict store. Only the model, app and
delivery boundaries are faked. The rows hold synthetic text.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import action_item_refresh, action_items as action_items_db, conversations as conversations_db
from database import summary_ready_push
from models.structured import ActionItem, Section, Structured
from tests.unit.test_restore_recording_obligation import restore_store  # noqa: F401
from tests.unit.test_restore_recording_obligation import CID, ROW_PATH, UID
from utils.conversations import action_item_refresh as refresh_flow
from utils.conversations import process_conversation as processor
from utils.conversations.factory import deserialize_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.enrichment import late_words
from utils.metrics import OMI_ACTION_ITEM_REFRESH_TOTAL

NOW = datetime.now(timezone.utc).replace(microsecond=0)
ENDED = NOW - timedelta(hours=1)
PAST, AHEAD = NOW - timedelta(minutes=5), NOW + timedelta(days=2)
NEW, KEEP = {'tasks': 'new', 'quiet': False}, {'tasks': 'keep', 'quiet': False}
QUIET = {'tasks': 'new', 'quiet': True}
SPEECH = [{'id': 's1', 'text': 'word ' * 60, 'start': 0, 'end': 40, 'speaker': 'SPEAKER_00', 'is_user': True}]


def task_path(task_id):
    return ('users', UID, 'action_items', task_id)


def task(description, **extra):
    return {
        'description': description,
        'conversation_id': CID,
        'completed': False,
        'created_at': ENDED,
        'updated_at': ENDED,
        'due_at': None,
        'completed_at': None,
        **extra,
    }


@pytest.fixture
def world(restore_store, monkeypatch):  # noqa: F811
    store = restore_store
    store.rows[ROW_PATH] = {
        'id': CID,
        'status': 'completed',
        'source': 'omi',
        'language': 'en',
        'created_at': ENDED,
        'started_at': ENDED - timedelta(minutes=10),
        'finished_at': ENDED,
        'discarded': False,
        'has_photos': False,
        'data_protection_level': 'standard',
        'sync_content_revision': 4,
        'summary_output_present': True,
        'structured': {
            'title': 'Old title',
            'overview': 'Old overview.',
            'sections': [],
            'action_items': [],
            'events': [],
        },
        'transcript_segments': deepcopy(SPEECH),
        'photos': [],
    }
    notes = Structured(title='New title', overview='New overview with late words.')
    during = []  # What the owner does while the model runs.

    def model(*_args, **_kwargs):
        for act in during:
            act()
        return deepcopy(notes), False

    monkeypatch.setattr(processor, '_get_structured', model)
    monkeypatch.setattr(action_item_refresh, 'get_firestore_client', lambda: store)

    def tasks():
        return {path[-1]: row for path, row in store.rows.items() if path[2:3] == ('action_items',)}

    def create(uid, items, **_):
        ids = [f'made-{len(tasks()) + index}' for index in range(len(items))]
        store.rows.update({task_path(task_id): dict(item) for task_id, item in zip(ids, items)})
        return ids

    # The first-capture writer, used while a conversation has no tasks at all.
    monkeypatch.setattr(action_items_db, 'create_action_items_batch', create)
    monkeypatch.setattr(action_items_db, 'get_action_items_by_conversation', lambda *a, **k: [])
    monkeypatch.setattr(action_items_db, 'delete_action_items_for_conversation', lambda *a: None)
    monkeypatch.setattr(
        action_items_db,
        'get_action_items_by_ids',
        lambda uid, ids: [{**tasks()[task_id], 'id': task_id} for task_id in ids],
    )
    monkeypatch.setattr(
        conversations_db,
        'update_conversation',
        lambda uid, cid, data, **kwargs: store.rows[ROW_PATH].update(deepcopy(data)) or True,
    )
    sent = {
        name: MagicMock(name=name)
        for name in ('send_action_item_data_message', 'sync_action_item_reminder', 'conversation_created_webhook')
    }
    for name, fake in sent.items():
        monkeypatch.setattr(processor, name, fake)
    sent['reminder'], sent['export'], sent['apps'] = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(refresh_flow, 'dispatch_action_item_reminder', sent['reminder'])

    async def export(uid, rows):
        sent['export'](uid, rows)

    monkeypatch.setattr(processor, 'auto_sync_action_items_batch', export)
    monkeypatch.setattr(processor, 'trigger_conversation_apps', sent['apps'])
    for name in (
        '_extract_memories',
        'save_structured_vector',
        'update_goal_progress',
        '_enrich_meeting_context',
        'record_usage',
        'record_final',
    ):
        monkeypatch.setattr(processor, name, MagicMock())
    monkeypatch.setattr(processor, 'submit_with_context', lambda _executor, fn, *a, **k: fn(*a, **k))
    monkeypatch.setattr(refresh_flow, 'submit_with_context', lambda _executor, fn, *a, **k: fn(*a, **k))

    def rebuild(late=None):
        row = {'uid': UID, 'conversation_id': CID, 'version': 7, 'go_late': late}
        # The store holds the encoded transcript after the first pass.
        read = {**deepcopy(store.rows[ROW_PATH]), 'transcript_segments': deepcopy(SPEECH), 'user_corrections': []}
        with late_words.applied(row):
            return processor.process_conversation(
                UID,
                'en',
                deserialize_conversation(read),
                trigger=ProcessingTrigger.SYNC_UPDATE,
            )

    def propose(*items):
        notes.action_items = [ActionItem(description=text, due_at=due) for text, due in items]

    return SimpleNamespace(
        store=store,
        card=store.rows[ROW_PATH],
        tasks=tasks,
        sent=sent,
        rebuild=rebuild,
        propose=propose,
        during=during,
        notes=notes,
    )


def silent(world):
    for name in ('send_action_item_data_message', 'sync_action_item_reminder', 'reminder', 'export'):
        world.sent[name].assert_not_called()
    world.sent['conversation_created_webhook'].assert_not_called()


def unmatched():
    return OMI_ACTION_ITEM_REFRESH_TOTAL.labels(outcome='late_unmatched')._value.get()


# ------------------------------------------------------------------ the owner's tasks


def test_every_task_stays_field_by_field(world):
    owned = {
        'ticked': task('Send the report', completed=True, status='completed', completed_at=NOW),
        'edited': task('Call Sam on Friday instead', due_at=AHEAD, updated_at=NOW),
        'by-hand': task('Buy stamps', source='manual', folder_id='folder'),
        'deleted': task('Book the room', deleted=True, deleted_at=NOW),
    }
    world.store.rows.update({task_path(task_id): row for task_id, row in owned.items()})
    listed = [{'description': text, 'completed': False} for text in ('Send the report', 'Call Sam', 'Book the room')]
    world.card['structured']['action_items'] = deepcopy(listed)
    before = deepcopy(owned)
    # The new notes repeat each task, reword one and add one.
    world.propose(
        ('Send the report', AHEAD),
        ('Call Sam', AHEAD),
        ('Buy stamps', None),
        ('Book the room', None),
        ('Ask Kim for the invoice', PAST),
    )
    counted = unmatched()
    for _ in range(2):  # The second pass is a retry of the same request.
        world.rebuild(KEEP)
    assert world.tasks() == before
    assert world.card['structured']['overview'] == 'New overview with late words.'
    assert world.card['structured']['action_items'] == listed
    assert unmatched() == counted + 2
    silent(world)


@pytest.mark.parametrize('row', [task('Buy stamps', source='manual'), task('Book the room', deleted=True)])
def test_a_hand_added_or_deleted_task_alone_blocks_new_ones(world, row):
    world.store.rows[task_path('only')] = deepcopy(row)
    world.propose(('Ask Kim for the invoice', AHEAD))
    world.rebuild(NEW)
    assert world.tasks() == {'only': row}
    silent(world)


@pytest.mark.parametrize('field', ['action_item_refresh', 'user_action_items_revision'])
def test_tasks_the_owner_removed_for_good_are_not_remade(world, field):
    world.card[field] = {'generation': 0, 'keys': {}} if field == 'action_item_refresh' else 'edit'
    world.propose(('Book the room', None))
    world.rebuild(NEW)
    assert world.tasks() == {}


def test_notes_without_tasks_get_their_first_ones_once(world):
    world.propose(('Ask Kim for the invoice', AHEAD))
    for _ in range(2):
        world.rebuild(NEW)
    assert [row['description'] for row in world.tasks().values()] == ['Ask Kim for the invoice']
    world.sent['send_action_item_data_message'].assert_called_once()
    world.sent['export'].assert_called_once()


def test_only_tasks_that_nothing_matches_are_counted(world):
    world.store.rows[task_path('only')] = task('Send the report')
    world.card['structured']['action_items'] = [{'description': 'Book the room'}]  # Its row is gone for good.
    world.propose(('send the report', None), ('Book the room', None))
    counted = unmatched()
    world.rebuild(KEEP)
    assert unmatched() == counted


def test_other_rebuilds_add_tasks_as_before(world):
    world.store.rows[task_path('only')] = task('Send the report', exported=True)
    world.propose(('Send the report', None), ('Ask Kim for the invoice', PAST))
    counted = unmatched()
    world.rebuild(None)
    assert len(world.tasks()) == 2 and unmatched() == counted
    world.sent['reminder'].assert_called_once()  # Python sync reminds about a time that has passed, too.
    assert len(world.card['structured']['action_items']) == 2


# ------------------------------------------------------------------ the owner's other edits


def test_an_edited_title_and_summary_stay(world):
    world.card.update(user_title='My title', user_overview='My words.')
    world.card['structured'].update(title='My title', overview='My words.')
    world.rebuild(KEEP)
    assert (world.card['structured']['title'], world.card['structured']['overview']) == ('My title', 'My words.')
    assert (world.card['user_title'], world.card['user_overview']) == ('My title', 'My words.')


@pytest.mark.parametrize('marked', [False, True])
def test_notes_with_a_rewritten_summary_stay_whole(world, marked):
    """The edit route drops the ``sections`` key. Before R1-05 that was the only trace it left."""
    mine = {'title': 'Old title', 'overview': 'My words.', 'category': 'work', 'gist': 'Mine', 'events': []}
    world.card['structured'] = {**mine, 'action_items': []}
    world.card['user_overview'] = 'My words.' if marked else None
    world.rebuild(KEEP)
    kept = world.card['structured']
    assert {name: kept[name] for name in mine} == mine and not kept.get('sections')
    assert world.card['user_overview'] == 'My words.'
    world.rebuild(KEEP)
    assert world.card['structured']['overview'] == 'My words.'


def headings(world):
    return [section['heading'] for section in world.card['structured'].get('sections') or []]


@pytest.mark.parametrize('writer', ['process', 'upsert'])
def test_an_ordinary_rebuild_adds_no_sections_beside_the_owners_summary(world, writer):
    """Shared pages show sections before the overview, so new ones would hide the owner's words."""
    world.notes.sections = [Section(heading='Generated', body_markdown='Generated text.')]

    def regenerate():
        if writer == 'process':
            return world.rebuild()
        structured = world.notes.model_dump()
        conversations_db.upsert_conversation_with_lifecycle(UID, {'id': CID, 'structured': structured})

    world.card['user_overview'] = 'My words.'
    regenerate()
    assert world.card['structured']['overview'] == 'My words.' and headings(world) == []
    world.card['user_overview'] = None  # The owner cleared the text.
    regenerate()
    assert world.card['structured']['overview'] == 'New overview with late words.'
    assert headings(world) == ['Generated']


def test_a_late_rebuild_keeps_the_sections_beside_the_owners_summary(world):
    world.notes.sections = [Section(heading='Generated', body_markdown='Generated text.')]
    world.card['user_overview'] = 'My words.'
    world.card['structured'].update(overview='My words.', sections=[{'heading': 'Stored', 'body_markdown': 'Old.'}])
    world.rebuild(KEEP)
    assert world.card['structured']['overview'] == 'My words.' and headings(world) == ['Stored']


@pytest.mark.parametrize('kept', [{'sections': []}, {'overview': ''}])
def test_generated_and_title_only_notes_are_rebuilt(world, kept):
    world.card['structured'].pop('sections')
    world.card['structured'].update(kept)
    world.rebuild(KEEP)
    assert world.card['structured']['overview'] == 'New overview with late words.'
    assert world.card.get('user_overview') is None


def test_a_chosen_template_stays(world):
    chosen = [{'app_id': 'template', 'content': 'Template text.'}]
    world.card['apps_results'] = deepcopy(chosen)
    world.rebuild(KEEP)
    world.sent['apps'].assert_not_called()
    assert [{name: row[name] for name in ('app_id', 'content')} for row in world.card['apps_results']] == chosen
    world.rebuild(None)
    world.sent['apps'].assert_called_once()


def test_a_conversation_without_a_template_result_runs_its_apps(world):
    world.rebuild(NEW)
    world.sent['apps'].assert_called_once()


def test_a_deleted_conversation_stays_deleted(world):
    row = deepcopy(world.card)
    world.during.append(lambda: world.card.update(deleted=True))
    world.rebuild(KEEP)
    assert world.card == {**row, 'deleted': True}
    silent(world)


# ------------------------------------------------------------------ quiet old conversations


@pytest.mark.parametrize('late, reminded', [(NEW, ['past', 'ahead']), (QUIET, ['ahead'])])
def test_no_reminder_for_a_time_that_passed(world, late, reminded):
    world.propose(('past', PAST), ('ahead', AHEAD))
    world.rebuild(late)
    calls = world.sent['send_action_item_data_message'].call_args_list
    assert [call.kwargs['description'] for call in calls] == reminded
    assert len(world.tasks()) == 2


def test_no_past_reminder_when_a_task_appears_during_the_rebuild(world):
    world.propose(('Water plants', PAST), ('Pay rent', AHEAD))
    world.during.append(
        lambda: world.store.rows.update({task_path('by-hand'): task('Buy stamps', exported=True)}),
    )
    world.rebuild(QUIET)
    assert [call.kwargs['description'] for call in world.sent['reminder'].call_args_list] == ['Pay rent']
    assert world.tasks()['by-hand'] == task('Buy stamps', exported=True)


def test_quiet_notes_are_never_announced(world):
    world.card.update(summary_output_present=False, summary_first_pending_at=ENDED.timestamp())
    world.card['structured'] = {'title': 'Clip'}
    ready = lambda: summary_ready_push._early_conversation(CID, world.card)  # noqa: E731
    original = deepcopy(world.card)
    world.rebuild(QUIET)
    assert world.card['summary_completed_at'] and not ready().summary_stored
    world.card.clear()
    world.card.update(original)
    world.rebuild(NEW)
    assert world.card['summary_completed_at'] and ready().summary_stored


def test_a_rebuild_does_not_restart_the_summary_clock(world):
    world.card['summary_completed_at'] = 1234.0
    world.rebuild(KEEP)
    assert world.card['summary_completed_at'] == 1234.0  # The push and the app read this as the first summary.
    silent(world)


# ------------------------------------------------------------------ lazy effects


@pytest.mark.parametrize(
    'earlier, applied, tasks, keeps',
    [(True, None, 0, False), (True, 'hash', 0, True), (False, 'hash', 0, False), (False, None, 1, True)],
)
def test_lazy_effects_make_the_tasks_that_are_still_owed(world, earlier, applied, tasks, keeps):
    world.card['demand_enrichment_applied_hash'] = applied
    if tasks:
        world.store.rows[task_path('only')] = task('Buy stamps')
    assert keeps is action_item_refresh.keeps_tasks(UID, CID, earlier_notes_made_any=earlier, effects_only=True)
